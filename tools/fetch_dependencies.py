"""Download the Windows programs ClipDock ships with, verified by checksum."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from youtube_downloader.core.dependencies import FFMPEG_ARCHIVE_SHA256, FFMPEG_BINARY_SHA256, FFMPEG_BUILD, FFMPEG_URL, FFMPEG_VERSION

QUICKJS_VERSION = "0.18.0"
QUICKJS_URL = f"https://github.com/quickjs-ng/quickjs/releases/download/v{QUICKJS_VERSION}/qjs-windows-x86_64.exe"
QUICKJS_SHA256 = "ff03398d74ea6e6bd3a8e58058f7003225abcac229d7d57775b7aaae812a49c7"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url: str, destination: Path, expected: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(f"{destination.name}.part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "ClipDock/dependency-setup"})
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as stream:
            shutil.copyfileobj(response, stream, length=1024 * 1024)
        actual = sha256(partial)
        if actual != expected:
            raise RuntimeError(f"Checksum mismatch for {url}: expected {expected}, got {actual}")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


def install_ffmpeg(vendor: Path) -> None:
    target = vendor / "ffmpeg" / "bin" / "ffmpeg.exe"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ffmpeg-") as folder:
        archive = Path(folder) / "ffmpeg.zip"
        download(FFMPEG_URL, archive, FFMPEG_ARCHIVE_SHA256)
        with zipfile.ZipFile(archive) as package:
            member = next(name for name in package.namelist() if name.endswith("/ffmpeg.exe"))
            target.write_bytes(package.read(member))
    if sha256(target) != FFMPEG_BINARY_SHA256:
        target.unlink()
        raise RuntimeError("The FFmpeg program does not match its checksum")
    (vendor / "ffmpeg" / "VERSION.txt").write_text(
        f"FFmpeg {FFMPEG_VERSION}\nBuild: {FFMPEG_BUILD}\nSource: {FFMPEG_URL}\nLicence: GPL-3.0-or-later\n", encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor", type=Path, default=Path("vendor"))
    parser.add_argument("--force", action="store_true", help="download even if the files are already there")
    options = parser.parse_args()
    vendor = options.vendor.resolve()

    quickjs = vendor / "quickjs" / "qjs.exe"
    if options.force or not quickjs.is_file() or sha256(quickjs) != QUICKJS_SHA256:
        download(QUICKJS_URL, quickjs, QUICKJS_SHA256)
    print(f"QuickJS {QUICKJS_VERSION} is ready")
    ffmpeg = vendor / "ffmpeg" / "bin" / "ffmpeg.exe"
    if options.force or not ffmpeg.is_file() or sha256(ffmpeg) != FFMPEG_BINARY_SHA256:
        install_ffmpeg(vendor)
    print(f"FFmpeg {FFMPEG_VERSION} is ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
