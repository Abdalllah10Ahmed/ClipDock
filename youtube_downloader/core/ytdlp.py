"""Loading yt-dlp, and replacing it with a newer copy between releases.

Sites change every few weeks and yt-dlp follows them.  ClipDock ships one
version, and can fetch a newer one from PyPI into the user's own folder.  A new
copy is checked against PyPI's SHA-256 and has to start in a separate process
before it is used, so a bad release leaves the working one in place.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from . import network, pages
from .errors import CancelledError, DependencyError, DownloadFailure
from .logging_setup import get_logger
from .settings import default_settings_directory

LATEST_RELEASE_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
PACKAGE_URL = "https://pypi.org/pypi/{name}/{version}/json"
WHEEL_HOST = "https://files.pythonhosted.org/"
MAX_WHEEL_BYTES = 30 * 1024 * 1024
MODULE_NAMES = ("yt_dlp", "yt_dlp_ejs", "yt_dlp_plugins")

_VERSION = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?")
_lock = threading.RLock()
_loaded: "YtDlp | None" = None
_active_folder: Path | None = None


@dataclass(frozen=True)
class YtDlp:
    """The parts of yt-dlp that ClipDock uses."""

    version: str
    YoutubeDL: Any
    EmbedThumbnailPP: Any
    FFmpegPostProcessor: Any
    FFmpegThumbnailsConvertorPP: Any
    PostProcessingError: Any
    ImpersonateTarget: Any
    download_range_func: Any
    Popen: Any
    Request: Any
    extractors: Callable[[], list[Any]]


def engine_directory() -> Path:
    return default_settings_directory() / "engine"


def version_key(text: str) -> tuple[int, ...]:
    """Compare as numbers: 2026.8.19 and 2026.08.19 are the same version."""

    return tuple(int(part) for part in re.findall(r"\d+", text or ""))


def bundled_version() -> str:
    """The version ClipDock was built with, whatever is active now."""

    from importlib.metadata import PackageNotFoundError, distributions

    engine_root = str(engine_directory()).lower()
    try:
        for found in distributions(name="yt-dlp"):
            if not str(found.locate_file("")).lower().startswith(engine_root):
                return found.version
    except PackageNotFoundError:
        pass
    return ""


def _selected_folder() -> Path | None:
    """The downloaded copy to use, when it is newer than the built-in one."""

    root = engine_directory()
    try:
        version = (root / "current.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    folder = root / version
    if not _VERSION.fullmatch(version) or not (folder / "yt_dlp" / "__init__.py").is_file():
        return None
    return folder if version_key(version) > version_key(bundled_version()) else None


def _use(folder: Path | None) -> None:
    global _active_folder
    root = str(engine_directory()).lower()
    sys.path[:] = [entry for entry in sys.path if not entry.lower().startswith(root)]
    if folder is not None:
        sys.path.insert(0, str(folder))
    _active_folder = folder
    importlib.invalidate_caches()


def _forget_modules() -> None:
    global _loaded
    _loaded = None
    for name in list(sys.modules):
        if name.split(".", 1)[0] in MODULE_NAMES:
            del sys.modules[name]
    sys.meta_path[:] = [finder for finder in sys.meta_path if not type(finder).__module__.startswith("yt_dlp")]


def _customised(base: Any, extractors: Callable[[], list[Any]]) -> Any:
    """yt-dlp's main class with ClipDock's page reader and manners added."""

    from yt_dlp.networking import Request

    try:
        page_reader = pages.make_extractor()
    except (ImportError, AttributeError) as error:
        # A newer yt-dlp is worth more than this extra, so go on without it.
        get_logger().warning("page_reader_unavailable exception=%s", type(error).__name__)
        page_reader = None

    class ClipDockYoutubeDL(base):  # type: ignore[misc]
        def add_default_info_extractors(self) -> None:
            if page_reader is not None:
                self.add_info_extractor(page_reader())
            for extractor in extractors():
                # yt-dlp marks the ones it knows are broken.  Without them the
                # page itself gets read, which often does work.
                if extractor.working():
                    self.add_info_extractor(extractor)

        def urlopen(self, req: Any) -> Any:
            return network.open_securely(Request(req) if isinstance(req, str) else req, super().urlopen)

    return ClipDockYoutubeDL


def _import() -> YtDlp:
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor import gen_extractor_classes
    from yt_dlp.networking import Request
    from yt_dlp.networking.impersonate import ImpersonateTarget
    from yt_dlp.postprocessor.embedthumbnail import EmbedThumbnailPP
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor, FFmpegThumbnailsConvertorPP
    from yt_dlp.utils import Popen, PostProcessingError, download_range_func
    from yt_dlp.version import __version__ as version

    try:
        # Off by default upstream.  Keeping YouTube's solved player code turns
        # a 15 second step into a 3 second one.
        from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP

        EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True
    except (ImportError, AttributeError):
        pass
    return YtDlp(
        version, _customised(YoutubeDL, gen_extractor_classes), EmbedThumbnailPP, FFmpegPostProcessor, FFmpegThumbnailsConvertorPP, PostProcessingError,
        ImpersonateTarget, download_range_func, Popen, Request, gen_extractor_classes,
    )


def load() -> YtDlp:
    """yt-dlp, imported on first use from the newest copy that works."""

    global _loaded
    with _lock:
        if _loaded is not None:
            return _loaded
        folder = _selected_folder()
        _use(folder)
        try:
            _loaded = _import()
        except Exception as error:
            if folder is None:
                raise DependencyError("The download engine (yt-dlp) is missing. Reinstall ClipDock.") from error
            get_logger().error("engine_load_failed version=%s exception=%s", folder.name, type(error).__name__)
            reset()
            _loaded = _import()
        get_logger().info("engine_loaded version=%s source=%s", _loaded.version, "update" if _active_folder else "bundled")
        return _loaded


def current_version() -> str:
    """The version in use, or the one that will be, without importing it."""

    if _loaded is not None:
        return _loaded.version
    folder = _selected_folder()
    return folder.name if folder else bundled_version()


def reload() -> YtDlp:
    """Switch to the selected copy now.  Only call this while nothing runs."""

    with _lock:
        _forget_modules()
        return load()


def reset() -> None:
    """Go back to the copy ClipDock shipped with."""

    with _lock:
        (engine_directory() / "current.txt").unlink(missing_ok=True)
        _forget_modules()
        _use(None)


# ------------------------------------------------------------------- updating


@dataclass(frozen=True)
class EngineUpdate:
    current: str
    latest: str

    @property
    def available(self) -> bool:
        return version_key(self.latest) > version_key(self.current)


def _get(url: str, limit: int, timeout: float = 30.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"ClipDock/{__version__}", "Accept": "application/json, */*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError("the reply was larger than expected")
    return body


def check_for_update() -> EngineUpdate:
    """Ask GitHub for the newest yt-dlp release.  Downloads nothing."""

    try:
        tag = str(json.loads(_get(LATEST_RELEASE_URL, 2 * 1024 * 1024))["tag_name"])
        if not _VERSION.fullmatch(tag):
            raise ValueError("unexpected release name")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DownloadFailure("Could not check for a newer download engine. Try again later.", code="network_failure") from error
    return EngineUpdate(current_version(), tag)


def _wheel(name: str, version: str) -> tuple[str, str, list[str]]:
    """(address, sha256, requirements) of a pure-Python wheel on PyPI."""

    document = json.loads(_get(PACKAGE_URL.format(name=name, version=version), 8 * 1024 * 1024))
    for entry in document.get("urls") or []:
        address = str(entry.get("url") or "")
        digest = str((entry.get("digests") or {}).get("sha256") or "")
        if address.endswith("-none-any.whl") and address.startswith(WHEEL_HOST) and re.fullmatch(r"[0-9a-f]{64}", digest):
            return address, digest, list((document.get("info") or {}).get("requires_dist") or [])
    raise ValueError(f"{name} {version} has no usable wheel")


def _unpack(payload: bytes, folder: Path) -> None:
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        for member in archive.infolist():
            target = (folder / member.filename).resolve()
            if not target.is_relative_to(folder.resolve()):
                raise ValueError("the package tried to write outside its folder")
        archive.extractall(folder)


def _check_command(folder: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--engine-check", str(folder)]
    return [sys.executable, "-m", "youtube_downloader", "--engine-check", str(folder)]


def _starts(folder: Path) -> bool:
    """Whether the new copy runs, tried in a process of its own."""

    try:
        done = subprocess.run(
            _check_command(folder),
            cwd=str(Path(__file__).resolve().parents[2]) if not getattr(sys, "frozen", False) else None,
            capture_output=True,
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def run_check(folder: str) -> int:
    """The body of ``--engine-check``: load a copy and exercise it a little."""

    sys.path.insert(0, folder)
    try:
        module = _import()
        ready = Path(sys.modules["yt_dlp"].__file__).resolve().is_relative_to(Path(folder).resolve())
        with module.YoutubeDL({"quiet": True}) as ydl:
            ready = ready and callable(ydl.extract_info)
        return 0 if ready and len(module.extractors()) > 500 else 1
    except Exception:
        return 1


def install(
    version: str,
    progress: Callable[[float, str], None] = lambda percent, message: None,
    is_cancelled: Callable[[], bool] = lambda: False,
) -> str:
    """Download, verify and select yt-dlp ``version``.  ``reload`` applies it."""

    if not _VERSION.fullmatch(version):
        raise DownloadFailure("That is not a yt-dlp version.", code="download_failed")
    root = engine_directory()
    folder = root / version
    staging = root / f"{version}.new"

    def step(percent: float, message: str) -> None:
        if is_cancelled():
            raise CancelledError()
        progress(percent, message)

    try:
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        step(5, "Finding the new engine")
        address, digest, requirements = _wheel("yt-dlp", ".".join(map(str, version_key(version))))
        wheels = [(address, digest)]
        # The YouTube solver has to be the exact version this yt-dlp names.
        solver = next((match.group(1) for text in requirements if (match := re.match(r"yt-dlp-ejs==([\d.]+)", text))), None)
        if solver:
            wheels.append(_wheel("yt-dlp-ejs", solver)[:2])
        for position, (wheel_url, expected) in enumerate(wheels):
            step(20 + 35 * position, "Downloading the new engine")
            payload = _get(wheel_url, MAX_WHEEL_BYTES, timeout=120.0)
            if hashlib.sha256(payload).hexdigest() != expected:
                raise ValueError("checksum mismatch")
            _unpack(payload, staging)
        step(85, "Checking that it works")
        if not _starts(staging):
            raise ValueError("the new engine did not start")
        shutil.rmtree(folder, ignore_errors=True)
        staging.rename(folder)
        pointer = root / "current.txt"
        pointer.with_suffix(".tmp").write_text(version, encoding="utf-8")
        pointer.with_suffix(".tmp").replace(pointer)
    except CancelledError:
        raise
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        get_logger().warning("engine_update_failed version=%s exception=%s", version, type(error).__name__)
        raise DownloadFailure("The new download engine could not be installed. The current one still works.", code="engine_update_failed") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    for old in root.iterdir():
        if old.is_dir() and old != folder and old != _active_folder:
            shutil.rmtree(old, ignore_errors=True)
    get_logger().info("engine_installed version=%s", version)
    return version
