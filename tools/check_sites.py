"""Try real links from tests/sites.json with ClipDock's own engine.

    python tools/check_sites.py                      read every link
    python tools/check_sites.py --only Vimeo Reddit  just these sites
    python tools/check_sites.py --save               save each one too and look inside the file
    python tools/check_sites.py --report docs/SITES.md

Sites change, links get deleted and connections fail, so a result is one of:

    works    the link opened as the kind of thing it should be
    refused  a copy-protected service, and ClipDock said so
    known    listed as not working, and it still does not
    gone     the link itself was deleted; it needs a new one
    offline  the site could not be reached, which says nothing about ClipDock
    FAILS    a site that should work does not
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from youtube_downloader.core import photos, ytdlp  # noqa: E402
from youtube_downloader.core.binaries import find_ffmpeg  # noqa: E402
from youtube_downloader.core.engine import Engine  # noqa: E402
from youtube_downloader.core.errors import AppError  # noqa: E402
from youtube_downloader.core.links import guess  # noqa: E402
from youtube_downloader.core.models import DownloadMode, LinkDownloadRequest, PlaylistInfo, PlaylistQuality, Trim, VideoInfo  # noqa: E402
from youtube_downloader.core.network import prefer_answering_addresses  # noqa: E402

SITES = ROOT / "tests" / "sites.json"
PLAYABLE = ("video", "photos", "audio", "list")
LONG = 300
_OFFLINE = {"network_failure", "site_down", "rate_limited"}
_HOW = {(): "directly", ("quick",): "directly", ("impersonate",): "as a browser", ("impersonate", "page"): "from the page"}


@dataclass(frozen=True)
class Site:
    name: str
    kind: str
    links: tuple[str, ...]
    because: str = ""
    silent: bool = False


@dataclass(frozen=True)
class Result:
    site: Site
    outcome: str
    detail: str
    seconds: float
    how: str = ""


def listed(only: list[str] | None = None) -> list[Site]:
    wanted = {name.lower() for name in only or []}
    sites = []
    for kind, entries in json.loads(SITES.read_text(encoding="utf-8")).items():
        for name, value in entries.items():
            details = value if isinstance(value, dict) else {"links": value}
            if not wanted or name.lower() in wanted:
                sites.append(Site(name, kind, tuple(details["links"]), details.get("because", ""), details.get("silent", False)))
    return sites


def _kind_of(info: VideoInfo | PlaylistInfo, link: str) -> str:
    if isinstance(info, PlaylistInfo):
        return "list"
    if info.only_photos:
        return "photos"
    if info.audio_available and (guess(link).mode is DownloadMode.AUDIO or not info.qualities):
        return "audio"
    return "video" if info.qualities else "picture"


def _save(engine: Engine, site: Site, link: str, folder: Path, duration: float | None) -> str:
    """Save a small version and say what FFmpeg finds in it.  Long ones are cut short."""

    mode = DownloadMode.AUDIO if site.kind == "audio" else DownloadMode.VIDEO
    trim = Trim(0, 10) if (duration or 0) > LONG else None
    result = engine.download(LinkDownloadRequest(link, folder / re.sub(r"\W+", "_", site.name), mode, PlaylistQuality(360), audio_bitrate=128, trim=trim))
    report = subprocess.run([str(find_ffmpeg()), "-hide_banner", "-i", str(result.path)], capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    found = sorted(set(re.findall(r"Stream #\S+?: (Video|Audio): (\w+)", report)))
    if ("Audio" not in dict(found) and not site.silent) or (mode is DownloadMode.VIDEO and "Video" not in dict(found)):
        raise AppError(f"saved without {'sound' if 'Audio' not in dict(found) else 'a picture'}", code="incomplete")
    return f"{'10 s, ' if trim else ''}{result.path.stat().st_size / 1e6:.1f} MB, " + " + ".join(codec for _, codec in found)


def _save_photo(engine: Engine, site: Site, link: str, folder: Path) -> str:
    """Save the first photo and say what it is."""

    result = engine.download(LinkDownloadRequest(link, folder / re.sub(r"\W+", "_", site.name), DownloadMode.PHOTOS, photo_numbers=(0,)))
    payload = result.path.read_bytes()
    return f"{' x '.join(map(str, photos.dimensions_of(payload) or ('?',)))}, {len(payload) / 1e6:.1f} MB {photos.kind_of(payload)[1:]}"


def _described(info: VideoInfo | PlaylistInfo) -> str:
    if isinstance(info, PlaylistInfo):
        return f"{len(info.videos)} items"
    if info.only_photos:
        return f"{len(info.photos)} photos"
    return ", ".join(quality.resolution_label for quality in info.qualities[:3]) or "sound"


def check(engine: Engine, site: Site, folder: Path | None = None) -> Result:
    started = time.monotonic()
    outcome, detail, how = "FAILS", "", ""
    # A site that should work gets a second chance, since connections drop.
    for link in (*site.links, site.links[0]) if site.kind in PLAYABLE else site.links:
        try:
            info = engine.inspect(link)
            kind = _kind_of(info, link)
            how = _HOW.get(getattr(info, "via", ()), "another way")
            detail = _described(info)
            outcome = "works" if kind == site.kind or site.kind not in PLAYABLE else "FAILS"
            if site.kind == "not working" and kind == "photos":
                outcome, detail = "known", "only the pictures around it"
            elif outcome == "FAILS":
                detail = f"opened as {kind}"
            elif folder is not None and site.kind in {"video", "audio"}:
                detail = _save(engine, site, link, folder, info.duration)
            elif folder is not None and site.kind == "photos":
                detail += f", {_save_photo(engine, site, link, folder)}"
        except AppError as error:
            detail, how = f"{error.code}: {error.message}", ""
            if error.code == "unexpected":
                detail += f" ({type(error.__cause__).__name__}: {error.__cause__})"
            if site.kind == "copy-protected":
                outcome = "refused" if error.code in {"not_possible", "drm_protected"} else "FAILS"
            elif site.kind == "not working":
                outcome = "known"
            else:
                outcome = "offline" if error.code in _OFFLINE else "gone" if error.code in {"unavailable", "not_found"} else "FAILS"
        if outcome in {"works", "refused"}:
            break
    return Result(site, outcome, detail, time.monotonic() - started, how)


def check_all(sites: list[Site], *, save: bool = False, workers: int = 6) -> Iterator[Result]:
    """Results in the order they come in."""

    logging.disable(logging.CRITICAL)
    prefer_answering_addresses()
    ytdlp.load()
    engine = Engine()
    with tempfile.TemporaryDirectory(prefix="clipdock-sites-", ignore_cleanup_errors=True) as folder, ThreadPoolExecutor(workers) as pool:
        for job in as_completed([pool.submit(check, engine, site, Path(folder) if save else None) for site in sites]):
            yield job.result()


def report(results: list[Result]) -> str:
    """The results as a page for the repository."""

    def names(kind: str) -> str:
        return ", ".join(result.site.name for result in results if result.site.kind == kind and result.outcome == "works")

    unsure = [result.site.name for result in results if result.outcome in {"offline", "gone", "FAILS"}]
    lines = [
        "# Which sites work",
        "",
        f"Checked on {date.today():%d %B %Y} with yt-dlp {ytdlp.load().version}, one real link per site, without signing in anywhere. "
        "This page is written by `tools/check_sites.py`, so it lists what was seen that day and not what should work. "
        "yt-dlp knows far more sites than these, and ClipDock reads the page itself where yt-dlp has no answer.",
        "",
        "**Video:** " + names("video"),
        "",
        "**Photos:** " + names("photos"),
        "",
        "**Music and podcasts:** " + names("audio"),
        "",
        "**Playlists, channels and albums:** " + names("list"),
        "",
        "## What does not work",
        "",
        "Copy-protected, so nothing can save them: " + ", ".join(result.site.name for result in results if result.outcome == "refused") + ".",
        "",
        *[f"- {result.site.name}: {result.site.because}" for result in results if result.outcome == "known"],
    ]
    if unsure:
        lines += ["", "No answer that day: " + ", ".join(unsure) + "."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Try real links with ClipDock's engine.")
    parser.add_argument("--only", nargs="+", metavar="SITE")
    parser.add_argument("--save", action="store_true", help="download each one as well")
    parser.add_argument("--report", type=Path, help="write the results to this file")
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sites, results = listed(options.only), []
    for result in check_all(sites, save=options.save):
        results.append(result)
        print(f"{result.outcome:8} {result.site.name:20} {result.seconds:6.1f}s  {result.how:14} {result.detail}", flush=True)
    counts = {outcome: sum(result.outcome == outcome for result in results) for outcome in ("works", "refused", "known", "gone", "offline", "FAILS")}
    print("\n" + ", ".join(f"{count} {outcome}" for outcome, count in counts.items() if count))
    if options.report:
        options.report.write_text(report(sorted(results, key=lambda result: sites.index(result.site))), encoding="utf-8")
    return 1 if counts["FAILS"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
