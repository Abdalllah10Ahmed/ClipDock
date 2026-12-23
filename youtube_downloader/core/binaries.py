"""Finding the helper programs and files ClipDock needs."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from .dependencies import locate_device_ffmpeg
from .errors import failure

_FFMPEG_LAYOUTS = ("vendor/ffmpeg/bin/ffmpeg.exe", "vendor/ffmpeg/ffmpeg.exe", "vendor/ffmpeg.exe", "ffmpeg.exe")


def application_roots() -> list[Path]:
    """Folders that may hold bundled files, most specific first."""

    roots = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        roots.append(Path(bundle).resolve())
    roots.append(Path(__file__).resolve().parents[2])
    return list(dict.fromkeys(roots))


def _first_file(roots: list[Path], layouts: tuple[str, ...]) -> Path | None:
    return next((root / layout for root in roots for layout in layouts if (root / layout).is_file()), None)


def find_ffmpeg(root: Path | None = None) -> Path | None:
    """FFmpeg from the override, the bundle, or anywhere on this computer.

    An explicit ``root`` limits the search to that folder and PATH, so a test
    does not depend on what the machine running it has installed.
    """

    override = os.environ.get("YTDOWNLOADER_FFMPEG")
    if override and Path(override).is_file():
        return Path(override)
    found = _first_file([root] if root is not None else application_roots(), _FFMPEG_LAYOUTS)
    if found is not None:
        return found
    if root is not None:
        on_path = shutil.which("ffmpeg")
        return Path(on_path) if on_path else None
    return locate_device_ffmpeg()


def require_ffmpeg(root: Path | None = None) -> Path:
    executable = find_ffmpeg(root)
    if executable is None:
        raise failure("missing_dependency")
    return executable


def find_quickjs() -> Path | None:
    """The small JavaScript runtime YouTube's challenge is solved with."""

    found = _first_file(application_roots(), ("vendor/quickjs/qjs.exe", "qjs.exe"))
    if found is not None:
        return found
    on_path = shutil.which("qjs")
    return Path(on_path) if on_path else None


def find_icon() -> Path | None:
    return _first_file(application_roots(), ("assets/app.ico", "app.ico"))


def find_browser_page() -> Path | None:
    """The page that helps people add the browser button."""

    return _first_file(application_roots(), ("browser/index.html",))
