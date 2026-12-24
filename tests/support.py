"""A small website for the tests: real yt-dlp, real FFmpeg, no internet."""

from __future__ import annotations

import atexit
import http.server
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from unittest import mock

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError

from youtube_downloader.core import engine as engine_module
from youtube_downloader.core import ytdlp
from youtube_downloader.core.binaries import find_ffmpeg

FFMPEG = find_ffmpeg()
VTT = "WEBVTT\n\n00:00.000 --> 00:01.000\nhello\n"
LONG = 20  # seconds of the longer test video
PHOTOS = {
    "photo-1.jpg": "1200x900", "photo-2.jpg": "900x1200", "photo-3.png": "800x800", "photo-4.webp": "640x480", "photo-5.gif": "500x400", "photo-6.bmp": "300x200", "photo-1-small.jpg": "320x240",
}


def ffmpeg(*arguments: str, folder: Path | None = None) -> str:
    done = subprocess.run([str(FFMPEG), "-hide_banner", "-y", *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=folder)
    return done.stderr


def streams(path: Path) -> str:
    """FFmpeg's description of a file, for checking what is really in it."""

    return ffmpeg("-i", str(path))


@lru_cache(maxsize=1)
def media_folder() -> Path:
    """A few seconds of generated video and sound, made once per run."""

    folder = Path(tempfile.mkdtemp(prefix="clipdock-media-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    picture = ["-f", "lavfi", "-i", "testsrc=duration=6:size=320x180:rate=10"]
    sound = ["-f", "lavfi", "-i", "sine=frequency=440:duration=6"]
    ffmpeg(*picture, *sound, "-c:v", "libx264", "-g", "50", "-c:a", "aac", "-shortest", str(folder / "full.mp4"))
    ffmpeg(*picture, "-c:v", "libx264", "-g", "50", str(folder / "silent.mp4"))
    ffmpeg(*sound, "-c:a", "aac", str(folder / "sound.m4a"))
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=6", "-c:a", "aac", str(folder / "dub.m4a"))
    ffmpeg(*picture, *sound, "-c:v", "libvpx", "-c:a", "libvorbis", "-shortest", str(folder / "full.webm"))
    for name in ("cover.jpg", "cover.png"):
        ffmpeg("-f", "lavfi", "-i", "color=c=red:size=320x180", "-frames:v", "1", str(folder / name))
    for name, size in PHOTOS.items():
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={size}", "-frames:v", "1", str(folder / name))
    # Something of a few megabytes, in the shapes that sites hand out.
    noise = ["-f", "lavfi", "-i", f"testsrc2=duration={LONG}:size=640x360:rate=25,noise=alls=30:allf=t"]
    tone = ["-f", "lavfi", "-i", f"sine=frequency=440:duration={LONG}"]
    ffmpeg(*noise, *tone, "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2M", "-g", "50", "-c:a", "aac", "-shortest", str(folder / "long.mp4"))
    whole = ["-i", str(folder / "long.mp4")]
    ffmpeg(*whole, "-map", "0:v", "-c", "copy", str(folder / "long-picture.mp4"))
    ffmpeg(*whole, "-map", "0:a", "-c", "copy", str(folder / "long-sound.m4a"))
    pieces = ["-c", "copy", "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod"]
    ffmpeg(*whole, *pieces, "-hls_segment_filename", "piece%02d.ts", "long.m3u8", folder=folder)
    ffmpeg(*whole, "-map", "0:v", *pieces, "-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", "start.mp4", "-hls_segment_filename", "part%02d.m4s", "parts.m3u8", folder=folder)
    return folder


class _Handler(http.server.SimpleHTTPRequestHandler):
    # Addresses answered with an error, and how many times: {"/x.mp4": [403, 2]}
    refusals: dict[str, list[int]] = {}
    refusal_text = "Refused"
    # Addresses answered with another file than their name says.
    instead: dict[str, str] = {}
    # Addresses that lead to another one.
    moved: dict[str, str] = {}
    # Addresses whose connection breaks after so many bytes, and how many times.
    cuts: dict[str, list[int]] = {}
    delay = 0.0
    served: list[str] = []
    # Bytes sent of every file, and which part of it each call asked for: (address, start, end).
    sent: Counter[str] = Counter()
    asked: list[tuple[str, int, int]] = []
    # Whether a part of a file can be asked for, and how long a slice takes.
    parts = True
    slice_time = 0.0
    browsers_only = False

    def do_HEAD(self) -> None:
        if not self.lead_on():
            super().do_HEAD()

    def lead_on(self) -> bool:
        target = self.moved.get(self.path.split("?", 1)[0])
        if target:
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
        return bool(target)

    def do_GET(self) -> None:
        if self.lead_on():
            return
        path = self.path.split("?", 1)[0]
        if self.browsers_only and not self.headers.get("sec-ch-ua"):
            self.send_error(406)
            return
        refusal = self.refusals.get(path)
        if refusal and refusal[1] > 0:
            refusal[1] -= 1
            self.send_error(refusal[0], explain=self.refusal_text)
            return
        self.served.append(path)
        if self.delay:
            threading.Event().wait(self.delay)
        if path in self.instead:
            self.path = f"/{self.instead[path]}"
        file = Path(self.translate_path(self.path))
        if not file.is_file():
            self.send_error(404)
            return
        content = file.read_bytes()
        part = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "") if self.parts else None
        start = int(part[1]) if part else 0
        end = min(len(content), int(part[2]) + 1) if part and part[2] else len(content)
        self.asked.append((path, start, end))
        if start >= len(content):
            self.send_error(416)
            return
        self.send_response(206 if part else 200)
        self.send_header("Content-Type", self.guess_type(str(file)))
        self.send_header("Content-Length", str(end - start))
        if part:
            self.send_header("Content-Range", f"bytes {start}-{end - 1}/{len(content)}")
        self.end_headers()
        cut = self.cuts.get(path)
        if cut and cut[1] > 0:
            cut[1] -= 1
            end, self.close_connection = min(end, start + cut[0]), True
        try:
            for place in range(start, end, 32768):
                piece = content[place : min(end, place + 32768)]
                # Counted first, so that whoever has all of it finds the right number.
                self.sent[path] += len(piece)
                self.wfile.write(piece)
                if self.slice_time:
                    time.sleep(self.slice_time)
        except OSError:
            pass  # the download was stopped

    def log_message(self, *_: object) -> None:
        pass


class SiteIE(InfoExtractor):
    """https://site.test/<name>, where the name picks the behaviour."""

    _VALID_URL = r"https?://site\.test/(?P<id>[\w-]+)"
    base = ""
    reads: list[str] = []
    titles: dict[str, str] = {}

    def _real_extract(self, url: str) -> dict:
        name = self._match_id(url)
        SiteIE.reads.append(name)
        if name == "list":
            entries = [
                {"_type": "url", "url": "https://site.test/one", "id": "one", "title": "One", "duration": 6},
                {"_type": "url", "url": "https://site.test/private", "id": "private", "title": "Looks fine", "duration": 6},
                {"_type": "url", "url": "https://site.test/hidden", "id": "hidden", "title": "Hidden", "availability": "unlisted"},
                {"_type": "url", "url": "https://site.test/gone", "id": "gone", "title": "[Private video]"},
                {"_type": "url", "url": "https://site.test/two", "id": "two", "title": "Two", "duration": 6},
            ]
            return self.playlist_result(entries, "list", "My list")
        if name == "gallery":
            return self.playlist_result([self._video("part1"), self._video("part2")], "gallery", "Two in one post")
        if name == "wrapped":
            return self.playlist_result([self._video("inner")], "wrapped", "Wrapper")
        if name in {"photo", "album", "both", "mixed"}:
            pictures = [
                {"url": f"{self.base}/photo-1.jpg", "width": 1200, "height": 900, "preview": f"{self.base}/photo-1-small.jpg"}, {"url": f"{self.base}/photo-2.jpg"}, {"url": f"{self.base}/photo-3.png"},
            ]
            more = {"photos": pictures[:1] if name == "photo" else pictures}
            if name == "both":
                return {**self._video(name), **more}
            if name == "mixed":
                return {**self.playlist_result([self._video("part1"), self._video("part2")], name, "Two videos and photos"), **more}
            return {"id": name, "title": f"My {name}", "uploader": "Tester", "formats": [], **more}
        if name == "private":
            raise ExtractorError("Private video. Sign in if you've been granted access", expected=True)
        if name == "broken":
            raise ExtractorError("Unable to extract video info")
        if name == "nothing":
            return self.playlist_result([], "nothing", "No media")
        return self._video(name)

    def _video(self, name: str) -> dict:
        def file(format_id: str, filename: str, **extra: object) -> dict:
            return {"format_id": format_id, "url": f"{self.base}/{filename}", "ext": filename.rsplit(".", 1)[1], **extra}

        video = {"height": 180, "width": 320, "vcodec": "avc1", "acodec": "none", "tbr": 300}
        sound = {"vcodec": "none", "acodec": "mp4a.40.2", "abr": 96}
        shapes = {
            "ready": [file("full", "full.mp4", height=180, width=320, vcodec="avc1", acodec="mp4a.40.2")],
            "webm": [file("web", "full.webm", height=180, width=320, vcodec="vp8", acodec="vorbis")],
            "song": [file("m4a", "sound.m4a", **sound)],
            "plain": [file("0", "full.mp4")],
            "dubbed": [file("v", "silent.mp4", **video), file("a", "sound.m4a", language="en", **sound), file("dub", "dub.m4a", language="es", **{**sound, "abr": 64})],
            "nosound": [file("silent", "silent.mp4", **video), file("hd", "full.mp4", height=180)],
            "long": [file("v", "long-picture.mp4", filesize=(media_folder() / "long-picture.mp4").stat().st_size, **video), file("a", "long-sound.m4a", filesize=(media_folder() / "long-sound.m4a").stat().st_size, **sound)],
            "longsong": [file("a", "long-sound.m4a", **sound)],
            "list-of-pieces": [{**file("hls", "long.m3u8", height=360, width=640, vcodec="avc1", acodec="mp4a.40.2"), "ext": "mp4", "protocol": "m3u8_native"}],
            "parts": [{**file("dash", "start.mp4", height=360, width=640, vcodec="avc1", acodec="none"), "protocol": "http_dash_segments", "fragment_base_url": f"{self.base}/", "fragments": [{"path": "start.mp4"}, *({"path": f"part{number:02d}.m4s", "duration": 2.0} for number in range(LONG // 2))]}, file("a", "long-sound.m4a", **sound)],
        }
        return {
            "id": name,
            "title": self.titles.get(name, f"Clip {name}"),
            "duration": None if name == "untimed" else LONG if name.startswith("long") or name in {"list-of-pieces", "parts"} else 6,
            "uploader": "Tester",
            "formats": shapes.get(name, [file("v", "silent.mp4", **video), file("a", "sound.m4a", **sound)]),
            "thumbnails": [{"url": f"{self.base}/cover.jpg", "width": 320, "height": 180}],
            "subtitles": {code: [{"ext": "vtt", "url": f"{self.base}/{code}.vtt"}] for code in ("de", "en", "fr")},
            "automatic_captions": {"en": [{"ext": "vtt", "data": VTT}]},
        }


def serve(case: unittest.TestCase, folder: Path) -> str:
    """Put a folder on a small website until the test ends.  Gives its address."""

    _Handler.refusals, _Handler.instead, _Handler.moved, _Handler.cuts, _Handler.served, _Handler.sent, _Handler.asked, _Handler.delay = {}, {}, {}, {}, [], Counter(), [], 0.0
    _Handler.parts, _Handler.slice_time, _Handler.browsers_only, _Handler.refusal_text = True, 0.0, False, "Refused"
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: _Handler(*args, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return f"http://127.0.0.1:{server.server_port}"


SITE = _Handler


@unittest.skipIf(FFMPEG is None, "needs FFmpeg; run scripts/setup.ps1")
class SiteTestCase(unittest.TestCase):
    """Runs each test against the local site with a folder of its own."""

    def setUp(self) -> None:
        self._folder = tempfile.TemporaryDirectory(prefix="clipdock-test-", ignore_cleanup_errors=True)
        self.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name) / "Downloads"
        profile = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(Path(self._folder.name) / "profile")})
        profile.start()
        self.addCleanup(profile.stop)

        source = media_folder()
        for code in ("de", "en", "fr"):
            (source / f"{code}.vtt").write_text(VTT, encoding="utf-8")
        self.site = SITE
        SiteIE.base, SiteIE.reads, SiteIE.titles = serve(self, source), [], {}

        real = ytdlp.load()

        class LocalYoutubeDL(real.YoutubeDL):  # type: ignore[name-defined, misc]
            def __init__(self, params: dict | None = None, auto_init: bool = True) -> None:
                super().__init__(params, auto_init=False)
                self.add_info_extractor(SiteIE())

        for patcher in (
            mock.patch.object(ytdlp, "load", lambda: replace(real, YoutubeDL=LocalYoutubeDL)),
            mock.patch.object(engine_module, "_backoff", lambda n: 0.0),
            mock.patch.object(engine_module, "MEDIA_RATE_LIMIT_WAITS", (0.0, 0.0)),
            mock.patch.object(engine_module, "SMALL_RATE_LIMIT_WAITS", (0.0, 0.0)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.engine = engine_module.Engine(ffmpeg_path=FFMPEG)

    def files(self) -> list[str]:
        return sorted(path.name for path in self.folder.iterdir() if path.is_file()) if self.folder.exists() else []

    def leftovers(self) -> list[Path]:
        return [path for path in self.folder.rglob("*") if ".clipdock-parts" in path.parts and path.is_file()]
