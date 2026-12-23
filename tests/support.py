"""A small website for the tests: real yt-dlp, real FFmpeg, no internet."""

from __future__ import annotations

import http.server
import os
import subprocess
import tempfile
import threading
import unittest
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


def ffmpeg(*arguments: str) -> str:
    done = subprocess.run([str(FFMPEG), "-hide_banner", "-y", *arguments], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stderr


def streams(path: Path) -> str:
    """FFmpeg's description of a file, for checking what is really in it."""

    return ffmpeg("-i", str(path))


@lru_cache(maxsize=1)
def media_folder() -> Path:
    """A few seconds of generated video and sound, made once per run."""

    folder = Path(tempfile.mkdtemp(prefix="clipdock-media-"))
    picture = ["-f", "lavfi", "-i", "testsrc=duration=6:size=320x180:rate=10"]
    sound = ["-f", "lavfi", "-i", "sine=frequency=440:duration=6"]
    ffmpeg(*picture, *sound, "-c:v", "libx264", "-g", "50", "-c:a", "aac", "-shortest", str(folder / "full.mp4"))
    ffmpeg(*picture, "-c:v", "libx264", "-g", "50", str(folder / "silent.mp4"))
    ffmpeg(*sound, "-c:a", "aac", str(folder / "sound.m4a"))
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=6", "-c:a", "aac", str(folder / "dub.m4a"))
    ffmpeg(*picture, *sound, "-c:v", "libvpx", "-c:a", "libvorbis", "-shortest", str(folder / "full.webm"))
    for name in ("cover.jpg", "cover.png"):
        ffmpeg("-f", "lavfi", "-i", "color=c=red:size=320x180", "-frames:v", "1", str(folder / name))
    return folder


class _Handler(http.server.SimpleHTTPRequestHandler):
    # Addresses answered with an error, and how many times: {"/x.mp4": [403, 2]}
    refusals: dict[str, list[int]] = {}
    refusal_text = "Refused"
    # Addresses answered with another file than their name says.
    instead: dict[str, str] = {}
    delay = 0.0
    served: list[str] = []
    refuse_ffmpeg = False
    browsers_only = False

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if self.browsers_only and not self.headers.get("sec-ch-ua"):
            self.send_error(406)
            return
        if self.refuse_ffmpeg and self.headers.get("Icy-MetaData"):
            # Only FFmpeg sends that header.
            self.send_error(403)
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
        super().do_GET()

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
        }
        return {
            "id": name,
            "title": self.titles.get(name, f"Clip {name}"),
            "duration": 6,
            "uploader": "Tester",
            "formats": shapes.get(name, [file("v", "silent.mp4", **video), file("a", "sound.m4a", **sound)]),
            "thumbnails": [{"url": f"{self.base}/cover.jpg", "width": 320, "height": 180}],
            "subtitles": {code: [{"ext": "vtt", "url": f"{self.base}/{code}.vtt"}] for code in ("de", "en", "fr")},
            "automatic_captions": {"en": [{"ext": "vtt", "data": VTT}]},
        }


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
        _Handler.refusals, _Handler.instead, _Handler.served, _Handler.delay = {}, {}, [], 0.0
        _Handler.refuse_ffmpeg, _Handler.browsers_only, _Handler.refusal_text = False, False, "Refused"
        self.site = _Handler
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), lambda *args: _Handler(*args, directory=str(source)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        SiteIE.base, SiteIE.reads, SiteIE.titles = f"http://127.0.0.1:{server.server_port}", [], {}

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
