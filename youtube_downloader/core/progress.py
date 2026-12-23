"""Turning yt-dlp's hooks into one bar that only moves forward."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .errors import CancelledError
from .models import CancelCheck, ItemUpdate, PlaylistInfo, ProgressCallback, ProgressEvent, VideoInfo, format_size

# Joining and converting come after the last byte, so 100% is only for a file
# that is really there.
ALMOST = 99.0
# The speed shown is the average of this many seconds.
SPEED_WINDOW = 6.0
# Starting over with less than this is not worth a word.
START_OVER_BYTES = 1_000_000

_STEPS = {
    "Merger": "Joining video and sound",
    "ExtractAudio": "Converting to MP3",
    "CoverArt": "Adding cover art",
    "SubtitlesConvertor": "Converting subtitles",
}


class ProgressRelay:
    """Rate-limits events and stops the job when a cancel was asked for."""

    def __init__(self, callback: ProgressCallback | None, cancel_check: CancelCheck | None) -> None:
        self._callback = callback
        self._cancel_check = cancel_check
        self._last_emit: float | None = None

    @property
    def cancelled(self) -> bool:
        return bool(self._cancel_check and self._cancel_check())

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise CancelledError()

    def emit(
        self,
        phase: str,
        percent: float | None,
        message: str,
        *,
        speed: str | None = None,
        eta: str | None = None,
        info: VideoInfo | PlaylistInfo | None = None,
        item: ItemUpdate | None = None,
        work: str = "",
        done: float = 0,
        size: float = 0,
        exact: bool = True,
        force: bool = False,
    ) -> None:
        self.check_cancelled()
        if self._callback is None:
            return
        now = time.monotonic()
        if not (force or info or item or work) and self._last_emit is not None and now - self._last_emit < 0.1:
            return
        self._last_emit = now
        if percent is not None:
            percent = max(0.0, min(100.0, percent))
        try:
            self._callback(ProgressEvent(phase, percent, message, speed, eta, info, item, work, int(done), int(size), exact))
        except Exception:
            pass  # drawing progress must never stop a download

    def wait(self, seconds: float) -> None:
        """Sleep, but notice a cancel straight away."""

        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            self.check_cancelled()
            time.sleep(min(0.25, remaining))


def format_speed(speed: Any) -> str | None:
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return None
    return f"{format_size(value)}/s" if value > 0 else None


def format_eta(eta: Any) -> str | None:
    try:
        seconds = int(eta)
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    if seconds < 60:
        return f"{seconds}s left"
    if seconds < 3600:
        return f"{seconds // 60} min left"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min left"


@dataclass
class _Part:
    """One file of a download."""

    done: float = 0.0
    size: float = 0.0
    exact: bool = False
    # Its size came from how much of it is there, not from the site.
    guessed: bool = False


class Meter:
    """The bytes of one download, which may arrive as several files.

    Picture and sound are separate files on many sites.  What each will weigh is
    asked for in advance, so the total is right from the first moment instead of
    growing when the second file starts.
    """

    def __init__(self, relay: ProgressRelay) -> None:
        self._relay = relay
        self._parts: dict[str, _Part] = {}
        self._highest = 0.0
        self._recent: deque[tuple[float, float]] = deque()
        self._earlier: dict[str, int] = {}
        # Pieces arrive on several threads.
        self._lock = threading.Lock()

    def expect(self, streams: list[dict[str, Any]], duration: float | None = None) -> None:
        """Note the files that are about to be fetched."""

        for stream in streams:
            size = _number(stream.get("filesize"))
            guess = _number(stream.get("filesize_approx")) or (duration or 0) * _number(stream.get("tbr") or stream.get("abr")) * 125
            self._parts.setdefault(str(stream.get("format_id") or ""), _Part(size=size or guess, exact=bool(size)))

    def continue_from(self, folder: Path) -> None:
        """Remember how far an earlier try got, to notice a site that starts over."""

        self._earlier = {piece.name: piece.stat().st_size for piece in folder.glob("*.part")}

    def hook(self, data: dict[str, Any]) -> None:
        """What yt-dlp calls for every block."""

        self._relay.check_cancelled()
        status = data.get("status")
        if status == "converting":
            self._relay.emit("processing", ALMOST, "Converting to MP4", force=True)
            return
        if status not in {"downloading", "finished"}:
            return
        done, total = _number(data.get("downloaded_bytes")), _number(data.get("total_bytes"))
        earlier = self._earlier.pop(Path(str(data.get("tmpfilename") or "")).name, 0)
        if earlier > START_OVER_BYTES and done < earlier / 2:
            self._relay.emit("restarted", 0.0, "This site cannot continue a download, so it starts again", force=True)
        with self._lock:
            part = self._parts.setdefault(str((data.get("info_dict") or {}).get("format_id") or data.get("filename") or ""), _Part())
            part.done = max(part.done, done or (total if status == "finished" else 0.0))
            if total:
                part.size, part.exact = total, True
            elif not part.exact and (guess := _whole_size(data, part.done)):
                # Every new piece makes the guess better, but the number on the
                # screen should not jump with each of them.
                part.size = part.size * 0.85 + guess * 0.15 if part.guessed else guess
                part.guessed = True
            part.size = max(part.size, part.done)
        self.report("Downloading", force=status == "finished")

    def note(self, key: str, done: float, size: float, *, exact: bool) -> None:
        """The same, for a file that yt-dlp does not fetch."""

        with self._lock:
            self._parts[key] = _Part(done, max(size, done), exact)

    def report(self, message: str, *, percent: float | None = None, force: bool = False) -> None:
        with self._lock:
            parts = list(self._parts.values())
            done, size = sum(part.done for part in parts), sum(part.size for part in parts)
            known = bool(parts) and all(part.size for part in parts)
            if percent is None and size:
                percent = done / size * 100
            if percent is not None:
                self._highest = percent = max(self._highest, min(ALMOST, percent))
            speed = self._speed(done)
        self._relay.emit(
            "downloading", percent, message, speed=format_speed(speed), eta=format_eta((size - done) / speed) if speed and known and size > done else None,
            done=done, size=size if known else 0, exact=known and all(part.exact for part in parts), force=force,
        )

    def _speed(self, done: float) -> float:
        now = time.monotonic()
        if not self._recent or now - self._recent[-1][0] >= 0.1:
            self._recent.append((now, done))
        while len(self._recent) > 2 and now - self._recent[0][0] > SPEED_WINDOW:
            self._recent.popleft()
        since, earlier = self._recent[0]
        return max(0.0, (done - earlier) / (now - since)) if now - since > 0.5 else 0.0


def _number(value: Any) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def _whole_size(data: dict[str, Any], done: float) -> float:
    """The size of a file that comes in many small pieces, from those that are here.

    yt-dlp works it out from the piece it is on, which is far off at first.
    Several arrive at once, so those are counted as half done.
    """

    count, finished = _number(data.get("fragment_count")), _number(data.get("fragment_index"))
    if count and finished >= min(4.0, count / 2):
        return done * count / min(count, finished + min(4.0, count - finished) / 2)
    return 0.0


def step_hook(relay: ProgressRelay) -> Callable[[dict[str, Any]], None]:
    def hook(data: dict[str, Any]) -> None:
        relay.check_cancelled()
        step = _STEPS.get(str(data.get("postprocessor")))
        if step and data.get("status") == "started":
            relay.emit("processing", ALMOST, step, force=True)

    return hook


# ----------------------------------------------------------- helper processes

_context = threading.local()


def _track_processes(popen_type: Any) -> None:
    """Let a job know which helper programs (FFmpeg) it started."""

    if getattr(popen_type, "_clipdock_tracked", False):
        return
    original = popen_type.__init__

    def tracked(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        started = getattr(_context, "processes", None)
        if started is not None:
            started.append(self)

    popen_type.__init__ = tracked
    popen_type._clipdock_tracked = True


class HelperWatch:
    """Stops FFmpeg when the job is cancelled.

    yt-dlp waits for FFmpeg without calling any hook, so without this a cancel
    during a long cut or conversion would do nothing until it finished.
    """

    def __init__(self, relay: ProgressRelay, popen_type: Any) -> None:
        self._relay = relay
        self._processes: list[Any] = []
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="helper-watch", daemon=True)
        _track_processes(popen_type)

    def __enter__(self) -> "HelperWatch":
        _context.processes = self._processes
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._done.set()
        _context.processes = None
        self._thread.join(timeout=5)

    def _watch(self) -> None:
        while not self._done.wait(0.1):
            if self._relay.cancelled:
                for process in [process for process in list(self._processes) if process.poll() is None]:
                    try:
                        process.kill(timeout=0)
                    except (OSError, TypeError):
                        pass
