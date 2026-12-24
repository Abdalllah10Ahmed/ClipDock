"""Saving a part of a video without fetching the rest of it.

FFmpeg can jump to any moment of a file on the web, but it is slow at fetching:
it uses one connection, which big sites hold back.  So it reads from a small
server inside ClipDock instead.  That one gets what FFmpeg asks for in several
pieces at once, talks to the site the way yt-dlp does, and keeps every piece on
disk.  A clip that was paused finds them there and only fetches what is missing.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from collections import deque
from contextlib import contextmanager
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import urljoin, urlsplit

from .errors import CancelledError, DownloadFailure, StorageError
from .models import Trim
from .progress import ALMOST, Meter, ProgressRelay

BLOCK = 128 * 1024
# Requests at once for one file, and how much each asks for: a megabyte at
# first, more once the connection proves quick.
WORKERS, FIRST_STRETCH, LONGEST_STRETCH = 3, 8, 64
ATTEMPTS = 4
SAVING = "Saving the clip"

_SOFTWARE = ("-c:v", "libx264", "-crf", "20", "-preset", "veryfast")
# (name, options): the chips that encode video in most computers.
_HARDWARE = (
    ("h264_nvenc", ("-preset", "p4", "-rc", "vbr", "-cq", "29", "-b:v", "0")),
    ("h264_qsv", ("-preset", "medium", "-global_quality", "24")),
    ("h264_amf", ("-quality", "balanced", "-rc", "cqp", "-qp_i", "21", "-qp_p", "23")),
)
_QUIET = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
_broken: set[str] = set()


class NotCuttable(DownloadFailure):
    """This stream can only be fetched whole."""

    default_code = "not_cuttable"


# ----------------------------------------------------------- files on the web


class _Remote:
    """One file on the web, of which the pieces that were asked for are on disk.

    They are stored in the order they arrive, with a list of which is which, so
    the end of a huge file takes no more room than it is long.
    """

    def __init__(
        self, path: Path, url: str, headers: dict[str, str], send: Callable[[str, dict[str, str]], Any], stop: threading.Event, *, whole: bool = False, share: float = 1.0,
    ) -> None:
        self.url, self.headers = url, headers
        self.size: int | None = None
        self.problem: Exception | None = None
        # How much of the file the clip is.  Reading ahead stops about that far
        # from where it began; a reader that goes on is still served.
        self._share = share
        # A small file is fetched in one go, and to its end once that is wanted.
        self.whole, self.wanted = whole, False
        self._path, self._note = path, path.with_suffix(".map")
        self._send, self._stop = send, stop
        self._where: dict[int, int] = {}
        self._busy: set[int] = set()
        self._active = self._readers = self._latest = 0
        self._stretch = FIRST_STRETCH
        # None until the site has shown whether it hands out parts.
        self._parts: bool | None = None
        self._ready = threading.Condition()
        self._noted = 0.0
        self._file = self._open()

    def _open(self) -> Any:
        try:
            note = json.loads(self._note.read_text(encoding="utf-8"))
            stored = {int(block): place for place, block in enumerate(note["blocks"])}
            if self._path.stat().st_size > (len(stored) - 1) * BLOCK:
                self.size, self._where = note["size"], stored
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            return open(self._path, "r+b" if self._where else "w+b", buffering=0)
        except OSError as error:
            raise StorageError("The download folder cannot be written to.") from error

    @property
    def got(self) -> int:
        """Bytes that are here."""

        with self._ready:
            return min(len(self._where) * BLOCK, self.size or len(self._where) * BLOCK)

    def _write_note(self) -> None:
        self._noted = time.monotonic()
        order = sorted(self._where, key=self._where.__getitem__)
        try:
            self._note.write_text(json.dumps({"size": self.size, "blocks": order}), encoding="utf-8")
        except OSError:
            pass

    def close(self) -> None:
        with self._ready:
            if not self._file.closed:
                self._write_note()
                self._file.close()
            self._ready.notify_all()

    # -------------------------------------------------------------- reading

    def length(self, start: int) -> int | None:
        """The size of the file, once the site has answered."""

        with self._reading():
            self._wait_for(start // BLOCK, 1)
        return self.size

    def stream(self, start: int, end: int | None) -> Iterator[bytes]:
        position, served = start, 0
        with self._ready:
            self._latest = ticket = self._latest + 1
        with self._reading():
            while end is None or position < end:
                # FFmpeg often reads a little and then jumps somewhere else, so
                # the first few blocks do not set much in motion.
                ahead = 1 + min(served, 1) if served < 3 else min(FIRST_STRETCH * 2 ** (served - 3), WORKERS * self._stretch)
                block = self._wait_for(position // BLOCK, ahead, start // BLOCK, ticket)
                piece = block[position % BLOCK :][: None if end is None else end - position]
                if not piece:
                    return
                yield piece
                position += len(piece)
                served += 1

    @contextmanager
    def _reading(self) -> Iterator[None]:
        with self._ready:
            self._readers += 1
        try:
            yield
        finally:
            with self._ready:
                self._readers -= 1

    def fetch_ahead(self) -> None:
        """Start on a file that will be wanted next."""

        with self._ready:
            self.wanted = True
            self._order(0, 1)

    def _wait_for(self, block: int, ahead: int, began: int = 0, ticket: int | None = None) -> bytes:
        """One block, or nothing where the file has ended."""

        since = time.monotonic()
        with self._ready:
            while True:
                if self._stop.is_set() or self._file.closed:
                    raise CancelledError()
                here = block in self._where
                if not here and self.size is not None and block * BLOCK >= self.size:
                    return b""
                # FFmpeg hangs up its last call only once the next one is
                # answered.  An older caller is most likely about to go.
                if ticket in {None, self._latest} or time.monotonic() - since > 1.5:
                    self._order(block, ahead, began)
                if here:
                    self._file.seek(self._where[block] * BLOCK)
                    return self._file.read(BLOCK if self.size is None else min(BLOCK, self.size - block * BLOCK))
                if self.problem is not None:
                    raise self.problem
                self._ready.wait(0.5)

    # ------------------------------------------------------------- fetching

    def _order(self, first: int, ahead: int, began: int = 0) -> None:
        """Send for the missing blocks from here on.  Call with the lock held."""

        if self.problem is not None:
            return
        blocks = math.ceil(self.size / BLOCK) if self.size is not None else None
        if self.whole or self._parts is False:
            missing = next((block for block in range(first if self._parts else 0, blocks or first + 1) if block not in self._where), None)
            if not self._active and missing is not None:
                self._begin(missing, None)
            return
        # Some moments of a video weigh more than others, hence the extra.
        end = min(blocks, max(first + min(ahead, 4), began + math.ceil(blocks * self._share * 1.25) + 2)) if blocks is not None else first + ahead
        # A request takes as long to arrive as half a megabyte, so none is made
        # for less than a full stretch, except at first, when FFmpeg looks around.
        stretch = min(self._stretch, max(1, ahead))
        block = first
        while block < min(end, first + ahead):
            if block in self._where or block in self._busy:
                block += 1
                continue
            # What is needed right now does not queue behind what may be needed.
            if self._active >= WORKERS + (block == first) or self._parts is None and self._active:
                return
            last = block
            while last + 1 < min(end, block + stretch) and last + 1 not in self._where and last + 1 not in self._busy:
                last += 1
            self._begin(block, last)
            block = last + 1

    def _begin(self, first: int, last: int | None) -> None:
        wanted = set(range(first, last + 1)) if last is not None else {first}
        self._busy |= wanted
        self._active += 1
        threading.Thread(target=self._fetch, args=(first, last, wanted), name="clip-fetch", daemon=True).start()

    def _fetch(self, first: int, last: int | None, wanted: set[int]) -> None:
        problem: Exception | None = None
        try:
            for attempt in range(ATTEMPTS):
                try:
                    self._fetch_once(first, last)
                    problem = None
                    break
                except Exception as error:
                    problem = error
                    status = getattr(error, "status", None)
                    if self._stop.is_set() or isinstance(error, (StorageError, CancelledError)) or status is not None and 400 <= status < 500 and status != 429:
                        break
                    self._stop.wait(min(8.0, 0.5 * 2**attempt))
                    with self._ready:
                        while first in self._where and first != last:
                            first += 1
        finally:
            with self._ready:
                self._busy -= wanted
                self._active -= 1
                if problem is not None and not self._stop.is_set():
                    self.problem = problem
                self._ready.notify_all()

    def _fetch_once(self, first: int, last: int | None) -> None:
        position, began = first * BLOCK, time.monotonic()
        answer = self._send(self.url, {**self.headers, "Range": f"bytes={position}-{'' if last is None else (last + 1) * BLOCK - 1}"})
        try:
            place = re.match(r"bytes (\d+)-\d+/(\d+|\*)", answer.headers.get("Content-Range") or "")
            if answer.status == 206 and place and int(place[1]) == position:
                self._learn(int(place[2]) if place[2] != "*" else None, parts=True)
            else:
                # The whole file, whatever was asked for.
                length = str(answer.headers.get("Content-Length") or "")
                self._learn(int(length) if length.isdigit() else None, parts=False)
                position, last = 0, None
            waiting = bytearray()
            while piece := answer.read(BLOCK // 2):
                if self._stop.is_set() or self._not_needed():
                    return
                waiting += piece
                while len(waiting) >= BLOCK:
                    self._store(position // BLOCK, bytes(waiting[:BLOCK]))
                    del waiting[:BLOCK]
                    position += BLOCK
            end = position + len(waiting)
            if self.size is None:
                self._learn(end, parts=bool(self._parts))
            if waiting and end == self.size:
                self._store(position // BLOCK, bytes(waiting))
            elif self.size is not None and end < min(self.size, self.size if last is None else (last + 1) * BLOCK):
                raise ConnectionError("connection broken: the file ended early")
        finally:
            answer.close()
        if last is not None and last - first + 1 >= self._stretch and time.monotonic() - began < 1.0:
            self._stretch = min(LONGEST_STRETCH, self._stretch * 2)

    def _not_needed(self) -> bool:
        """FFmpeg looks into the first piece of a stream and then leaves it."""

        return self.whole and not self.wanted and not self._readers

    def _learn(self, size: int | None, *, parts: bool) -> None:
        with self._ready:
            self._parts = parts
            if size is not None and self.size not in {None, size}:
                # Not the file it was.  Nothing kept of it is any use.
                self._where.clear()
                self._note.unlink(missing_ok=True)
                raise ConnectionError("connection broken: the file on the site changed")
            if size is not None:
                self.size = size
            self._ready.notify_all()

    def _store(self, block: int, piece: bytes) -> None:
        with self._ready:
            if self._file.closed:
                raise CancelledError()
            if block not in self._where:
                place = len(self._where)
                try:
                    self._file.seek(place * BLOCK)
                    self._file.write(piece)
                except OSError as error:
                    raise StorageError("The drive is full. Free some space and try again.") from error
                self._where[block] = place
                if time.monotonic() - self._noted > 2:
                    self._write_note()
            self._ready.notify_all()


# ----------------------------------------------------------------- the server


class _Reader:
    """Hands remote files to FFmpeg as if they were on this computer.

    Only programs on this computer can reach it, and only with the word that is
    in its addresses, which is new every time.
    """

    def __init__(self, folder: Path, send: Callable[[str, dict[str, str]], Any], stop: threading.Event) -> None:
        self.remotes: dict[str, _Remote] = {}
        self._folder, self._send, self._stop = folder, send, stop
        self._names: dict[str, str] = {}
        self._texts: dict[str, bytes] = {}
        # The pieces of each list that belong to the clip, and which follow which.
        self.wanted: dict[str, list[str]] = {}
        self._next: dict[str, list[str]] = {}
        # The first failure that FFmpeg ran into.  One while reading ahead may
        # be about something nobody needs.
        self.problem: Exception | None = None
        self._word = secrets.token_urlsafe(12)
        reader = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                self.close_connection = True
                # A large buffer would hide that FFmpeg stopped reading, and
                # pieces it has no use for would be fetched.
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32 * 1024)
                try:
                    reader._answer(self)
                except (OSError, CancelledError):
                    pass  # FFmpeg jumped somewhere else, or everything stops

            def log_message(self, *_: object) -> None:
                pass

        class Server(ThreadingHTTPServer):
            def handle_error(self, *_: object) -> None:
                pass

        self._server = Server(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, name="clip-reader", daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        self._server.shutdown()
        self._server.server_close()
        for remote in self.remotes.values():
            remote.close()

    def _address(self, name: str) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/{self._word}/{name}"

    def add_file(self, key: str, url: str, headers: dict[str, str], extension: str, *, whole: bool = False, share: float = 1.0) -> str:
        """The local address of a remote file."""

        name = self._names.get(url)
        if name is None:
            name = self._names[url] = f"{key}.{extension}"
            self.remotes[name] = _Remote(self._folder / f"clip-{key}.part", url, headers, self._send, self._stop, whole=whole, share=share)
        return self._address(name)

    def add_list(self, key: str, text: str, base: str, headers: dict[str, str], trim: Trim) -> str:
        """The local address of a playlist whose pieces are remote files."""

        if "#EXT-X-STREAM-INF" in text or not re.search(r"^#EXTINF", text, re.MULTILINE):
            raise NotCuttable("not a list of pieces")
        shared = "#EXT-X-BYTERANGE" in text
        fragmented = "#EXT-X-MAP" in text
        lines, moment, length, wanted = [], 0.0, 0.0, []
        number = 0

        def local(address: str, extension: str) -> str:
            nonlocal number
            number += 1
            return self.add_file(f"{key}-{number}", urljoin(base, address), headers, extension, whole=not shared)

        for line in map(str.strip, text.splitlines()):
            if line.startswith("#EXTINF:"):
                length = float(re.match(r"#EXTINF:\s*([\d.]+)", line)[1])  # type: ignore[index]
            elif line.startswith("#"):
                line = re.sub(r'URI="([^"]+)"', lambda match: f'URI="{local(match[1], "key" if "-KEY" in line else "mp4")}"', line)
            elif line:
                address = local(line, "m4s" if fragmented else _piece_kind(line))
                if moment + length > trim.start and (trim.end is None or moment < trim.end):
                    wanted.append(address.rsplit("/", 1)[1])
                moment += length
                line = address
            lines.append(line)
        for place, name in enumerate(wanted):
            self._next[name] = wanted[place + 1 : place + 1 + WORKERS]
        self.wanted[key] = wanted
        name = f"{key}.m3u8"
        self._texts[name] = "\n".join(lines).encode("utf-8")
        return self._address(name)

    def _answer(self, request: BaseHTTPRequestHandler) -> None:
        word, _, name = request.path.lstrip("/").partition("/")
        if word != self._word or name not in self._texts and name not in self.remotes:
            request.send_error(404)
            return
        if name in self._texts:
            self._head(request, 200, {"Content-Type": "application/vnd.apple.mpegurl", "Content-Length": len(self._texts[name])})
            request.wfile.write(self._texts[name])
            return
        remote = self.remotes[name]
        if name in self._next:
            remote.wanted = True
        asked = re.match(r"bytes=(\d+)-(\d*)", request.headers.get("Range") or "")
        start = int(asked[1]) if asked else 0
        try:
            size = remote.length(start)
        except CancelledError:
            raise
        except Exception as error:
            self.problem = self.problem or error
            request.send_error(502)
            return
        for following in self._next.get(name, []):
            self.remotes[following].fetch_ahead()
        end = min(size or math.inf, int(asked[2]) + 1 if asked and asked[2] else math.inf)
        if size is None:
            self._head(request, 200, {})
        elif start >= size:
            self._head(request, 416, {"Content-Range": f"bytes */{size}", "Content-Length": 0})
            return
        else:
            place = {"Content-Range": f"bytes {start}-{int(end) - 1}/{size}"} if asked else {}
            self._head(request, 206 if asked else 200, {"Accept-Ranges": "bytes", "Content-Length": int(end) - start, **place})
        pieces = remote.stream(start, None if end == math.inf else int(end))
        while True:
            try:
                piece = next(pieces, b"")
            except CancelledError:
                raise
            except Exception as error:
                self.problem = self.problem or error
                return
            if not piece:
                return
            request.wfile.write(piece)

    @staticmethod
    def _head(request: BaseHTTPRequestHandler, status: int, headers: dict[str, object]) -> None:
        request.send_response(status)
        for name, value in {"Content-Type": "application/octet-stream", "Connection": "close", **headers}.items():
            request.send_header(name, str(value))
        request.end_headers()


def _piece_kind(address: str) -> str:
    """The extension FFmpeg should see.  Some sites call their pieces ".jpg"."""

    extension = urlsplit(address).path.lower().rsplit(".", 1)[-1]
    return extension if extension in {"ts", "aac", "mp3", "ac3", "m4s", "mp4", "m4a", "m4v"} else "ts"


def _as_list(stream: dict[str, Any]) -> tuple[str, str]:
    """A stream made of many files, written down the way FFmpeg reads one."""

    fragments = stream.get("fragments") or []
    base = str(stream.get("fragment_base_url") or stream.get("url") or "")
    if stream.get("ext") not in {"mp4", "m4a", "m4v"} or not fragments or fragments[0].get("duration") or not all(item.get("duration") for item in fragments[1:]):
        raise NotCuttable("pieces without a length")
    addresses = [str(item.get("url") or urljoin(base, str(item.get("path") or ""))) for item in fragments]
    lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{math.ceil(max(item['duration'] for item in fragments[1:]))}", "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD"]
    lines.append(f'#EXT-X-MAP:URI="{addresses[0]}"')
    for item, address in zip(fragments[1:], addresses[1:]):
        lines += [f"#EXTINF:{item['duration']:.6f},", address]
    return "\n".join([*lines, "#EXT-X-ENDLIST"]), base


# --------------------------------------------------------------------- FFmpeg


@lru_cache(maxsize=4)
def _hardware(ffmpeg: str) -> tuple[str, ...]:
    """The encoding chip of this computer that really works, if there is one."""

    for name, options in _HARDWARE:
        test = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-frames:v", "5", "-pix_fmt", "yuv420p", "-c:v", name, *options, "-f", "null", "-"]
        try:
            if subprocess.run(test, capture_output=True, stdin=subprocess.DEVNULL, timeout=15, creationflags=_QUIET).returncode == 0:
                return ("-c:v", name, *options)
        except (OSError, subprocess.SubprocessError):
            continue
    return ()


def encoders(ffmpeg: str) -> list[tuple[str, ...]]:
    """Ways to make H.264, quickest first."""

    chip = _hardware(ffmpeg)
    return [*([chip] if chip and chip[1] not in _broken else []), _SOFTWARE]


def length_of(ffmpeg: str, address: str, headers: dict[str, str], send: Callable[[str, dict[str, str]], Any], cancelled: Callable[[], bool], patience: float = 10.0) -> float | None:
    """How many seconds a file on the web plays, from its first few kilobytes."""

    with tempfile.TemporaryDirectory(prefix="clipdock-look-", ignore_cleanup_errors=True) as folder:
        reader = _Reader(Path(folder), send, threading.Event())
        try:
            # Hardly any of the file is wanted, so nothing is read ahead.
            local = reader.add_file("look", address, headers, "mp4", share=0.0)
            process = subprocess.Popen([ffmpeg, "-hide_banner", "-i", local], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=_QUIET)
            with process:
                deadline = time.monotonic() + patience
                while process.poll() is None and time.monotonic() < deadline and not cancelled():
                    time.sleep(0.03)
                if process.poll() is None:
                    process.kill()
                    return None
                found = re.search(r"Duration: (\d+):(\d+):([\d.]+)", process.stderr.read() if process.stderr else "")
        finally:
            reader.close()
    return int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3]) if found else None


def _run(command: list[str], relay: ProgressRelay, tick: Callable[[float], None], problem: Callable[[], Exception | None]) -> float:
    """Run FFmpeg, and return how many seconds it wrote."""

    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=_QUIET)
    written, said = [0.0], deque(maxlen=20)

    def listen() -> None:
        for line in process.stdout or ():
            moment = re.match(r"out_time_us=(\d+)", line)
            if moment:
                written[0] = int(moment[1]) / 1_000_000

    listeners = [threading.Thread(target=listen, daemon=True), threading.Thread(target=lambda: said.extend(process.stderr or ()), daemon=True)]
    for listener in listeners:
        listener.start()
    try:
        while True:
            try:
                process.wait(0.1)
                break
            except subprocess.TimeoutExpired:
                relay.check_cancelled()
                if problem() is not None:
                    break
                tick(written[0])
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(5)
    for listener, pipe in zip(listeners, (process.stdout, process.stderr)):
        listener.join(2)
        if pipe is not None:
            pipe.close()
    relay.check_cancelled()
    if (failure := problem()) is not None:
        raise failure
    if process.returncode != 0:
        raise DownloadFailure("The clip could not be made. Try again, or choose another quality.", code="ffmpeg_failed") from RuntimeError(" ".join(said)[-500:])
    return written[0]


def cut(
    ffmpeg: str, sources: list[str], target: Path, trim: Trim, *, relay: ProgressRelay, tick: Callable[[float], None], problem: Callable[[], Exception | None] = lambda: None,
    sound_only: bool = False, labels: list[str] | None = None, even: bool = True, expected: float | None = None,
) -> None:
    """Write one part of some files, picture from the first and sound from every one that has it.

    A clip that starts at the beginning is copied as it is.  Any other start is
    in the middle of a group of pictures that belong together, so the picture is
    encoded again, and the clip begins at exactly the moment that was asked for.
    """

    length = None if trim.end is None else trim.end - trim.start
    command = [ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
    for source in sources:
        command += [*(["-allowed_extensions", "ALL"] if source.endswith(".m3u8") else []), *(["-ss", f"{trim.start:.3f}"] if trim.start else []), "-i", source]
    if sound_only:
        command += ["-map", f"{len(sources) - 1}:a:0", "-vn"]
    else:
        command += ["-map", "0:v:0", *(part for number in range(min(1, len(sources) - 1), len(sources)) for part in ("-map", f"{number}:a:0?"))]
    command += ["-t", f"{length:.3f}"] if length is not None else []
    if sound_only or not trim.start:
        ways: list[tuple[str, ...]] = [("-c", "copy")]
    else:
        finish = ("-pix_fmt", "yuv420p", *(() if even else ("-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2")), "-c:a", "aac", "-b:a", "192k")
        ways = [(*encoder, *finish) for encoder in encoders(ffmpeg)]
    # WebM cannot hold H.264, but the same container under its general name can.
    container = ["-movflags", "+faststart"] if target.suffix.lower() in {".mp4", ".m4v", ".mov", ".m4a"} else ["-f", "matroska"] if trim.start and not sound_only else []
    unfinished = target.with_name(f"unfinished-{target.name}")
    try:
        for way in ways:
            try:
                written = _run([*command, *way, *(labels or []), *container, str(unfinished)], relay, tick, problem)
                break
            except DownloadFailure as error:
                if error.code != "ffmpeg_failed" or way is ways[-1]:
                    raise
                # A chip can pass the test and still refuse a certain size.
                _broken.add(way[1])
        if not unfinished.exists() or written <= 0 or expected and written < expected * 0.9 - 0.5:
            raise DownloadFailure("Only a part of the clip arrived. Check its start and end, or try again.", code="ffmpeg_failed")
        unfinished.replace(target)
    finally:
        unfinished.unlink(missing_ok=True)


def convert_picture(ffmpeg: str, source: Path, target: Path, side: int, relay: ProgressRelay) -> None:
    """Write a picture in another format, and no larger than ``side`` if that is given."""

    steps = [f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease:flags=lanczos"] if side else []
    if target.suffix == ".jpg":
        # JPEG has no transparency.  White is what a page would show behind it.
        steps.append("format=rgba,split[front][back];[back]drawbox=c=white:replace=1:t=fill[paper];[paper][front]overlay=format=auto")
    quality = {".jpg": ["-c:v", "mjpeg", "-q:v", "2", "-pix_fmt", "yuvj444p"], ".png": ["-c:v", "png"], ".webp": ["-c:v", "libwebp", "-quality", "92"]}[target.suffix]
    command = [ffmpeg, "-hide_banner", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", str(source), *(["-vf", ",".join(steps)] if steps else []), "-frames:v", "1", "-update", "1", *quality, str(target)]
    try:
        _run(command, relay, lambda _written: None, lambda: None)
    except DownloadFailure as error:
        raise DownloadFailure("The photo was downloaded but could not be converted. Save the original instead.", code="ffmpeg_failed") from error
    if not target.is_file() or not target.stat().st_size:
        raise DownloadFailure("The photo was downloaded but could not be converted. Save the original instead.", code="ffmpeg_failed")


# ------------------------------------------------------------------ all of it


def save(
    streams: list[dict[str, Any]], target: Path, trim: Trim, *, ffmpeg: str, send: Callable[[str, dict[str, str]], Any], relay: ProgressRelay, meter: Meter,
    duration: float | None, sound_only: bool = False, labels: list[str] | None = None,
) -> None:
    """Fetch and write one part of the chosen streams."""

    stop = threading.Event()
    reader = _Reader(target.parent, send, stop)
    end = trim.end if trim.end is not None else duration
    share = min(1.0, (end - trim.start) / duration) if duration and end else None
    try:
        sources, lists = [], False
        for number, stream in enumerate(streams):
            key = re.sub(r"[^\w-]", "_", str(stream.get("format_id") or number))[:60]
            url, headers, protocol = str(stream.get("url") or ""), dict(stream.get("http_headers") or {}), str(stream.get("protocol") or "")
            if any(stream.get(name) for name in ("extra_param_to_segment_url", "extra_param_to_key_url", "hls_aes")):
                raise NotCuttable("pieces that need a word of their own")
            if protocol.startswith("m3u8"):
                text = stream.get("hls_media_playlist_data")
                if not text:
                    answer = send(url, headers)
                    text, url = answer.read().decode("utf-8", "ignore"), answer.url
                sources.append(reader.add_list(key, text, url, headers, trim))
                lists = True
            elif protocol == "http_dash_segments" and stream.get("fragments"):
                text, base = _as_list(stream)
                sources.append(reader.add_list(key, text, base, headers, trim))
                lists = True
            elif protocol in {"http", "https", ""} or protocol == "http_dash_segments":
                sources.append(reader.add_file(key, url, headers, str(stream.get("ext") or "mp4"), share=share or 1.0))
            else:
                raise NotCuttable(protocol)

        def tick(written: float) -> None:
            done = size = 0.0
            for name, remote in list(reader.remotes.items()):
                done += remote.got
                if not lists and remote.size and share:
                    size += remote.size * share
            if lists:
                size = _list_size(reader, share)
            meter.note("clip", done, size, exact=False)
            meter.report(SAVING, percent=min(ALMOST, written / (end - trim.start) * 100) if end and end > trim.start else None)

        width, height = (int(streams[0].get(name) or 0) for name in ("width", "height"))
        cut(
            ffmpeg, sources, target, trim, relay=relay, tick=tick, problem=lambda: reader.problem, sound_only=sound_only, labels=labels,
            even=not (width % 2 or height % 2), expected=min(end, duration) - trim.start if end and duration else None,
        )
    finally:
        reader.close()


def _list_size(reader: _Reader, share: float | None) -> float:
    """What the pieces of a list will weigh, judging by those that are here."""

    total = 0.0
    for names in reader.wanted.values():
        known = [remote.size for name in names if (remote := reader.remotes[name]).size]
        if not known:
            return 0.0
        # Some lists only name places inside one big file.
        total += sum(known) / len(known) * (len(names) if len(set(names)) > 1 else share or 0)
    return total
