"""Finding FFmpeg on this computer, and installing it when it is missing."""

from __future__ import annotations

import hashlib
import http.client
import logging
import os
import shutil
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Callable

from .. import __version__
from .errors import CancelledError, DependencyError
from .models import ProgressEvent
from .settings import default_settings_directory

_LOGGER = logging.getLogger(__name__)

# Pinned by checksum.  tools/fetch_dependencies.py uses the same values.
FFMPEG_VERSION = "9.0.2"
FFMPEG_BUILD = "n9.0.2-39-g7adfbe40dc"
# Upstream deletes daily builds after two weeks and keeps the end-of-month ones.
FFMPEG_URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
    "autobuild-2026-10-31-12-59/"
    "ffmpeg-n9.0.2-39-g7adfbe40dc-win64-gpl-9.0.zip"
)
FFMPEG_ARCHIVE_SHA256 = "693f3e224bc184b40524a62ca47526cfebaf2504414021b92fe75f677ad868b9"
FFMPEG_BINARY_SHA256 = "c930b63cb1ee8b7e2eaf9c15161160edd5c9acad34f0303b5855c8eb142a7e8d"

# Shown to the user before they agree to the download.
FFMPEG_DOWNLOAD_BYTES = 195_110_184
FFMPEG_INSTALLED_BYTES = 165_984_256

_RUNTIME_FOLDER = "runtime"
_DATA_DIRECTORY = "ClipDock"

# The device-wide install location.
SHARED_FOLDER = "ClipDock"

# The layouts an FFmpeg install is found in, in the order they are trusted.
_DEVICE_LAYOUTS = (
    "ffmpeg/bin/ffmpeg.exe",
    "ffmpeg/ffmpeg.exe",
    "ffmpeg.exe",
    "bin/ffmpeg.exe",
    "FFmpeg/bin/ffmpeg.exe",
)


def shared_directory() -> Path:
    """The device-wide folder a downloaded FFmpeg is installed into."""

    program_data = os.environ.get("ProgramData")
    base = Path(program_data) if program_data else Path("C:/ProgramData")
    return base / SHARED_FOLDER / _RUNTIME_FOLDER


def per_user_directory() -> Path:
    """The fallback install location when the shared folder is not writable."""

    return default_settings_directory() / _RUNTIME_FOLDER


def install_targets() -> tuple[Path, Path]:
    """Where an installed FFmpeg may be written, best first."""

    return (shared_directory(), per_user_directory())


def installed_ffmpeg() -> Path | None:
    """The FFmpeg this application installed, wherever it happened to put it."""

    for folder in install_targets():
        candidate = folder / "ffmpeg.exe"
        if candidate.is_file():
            return candidate
    return None


def _writable_target() -> Path:
    """The first install folder this process can actually write to."""

    for folder in install_targets():
        if _is_writable_directory(folder):
            return folder
    # Neither is writable, which should not be reachable but must not be an
    # unhandled crash.  The per-user folder is returned so the caller's error
    # message describes one concrete path it can act on.
    return per_user_directory()


def _is_writable_directory(path: Path) -> bool:
    """Whether a directory can be created and written to, tested for real."""

    probe: Path | None = None
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".clipdock-write-probe"
        probe.write_bytes(b"")
        return True
    except OSError as error:
        _LOGGER.info("install_folder_unusable category=%s", type(error).__name__)
        return False
    finally:
        if probe is not None:
            try:
                probe.unlink()
            except OSError:
                pass


def _device_search_roots() -> list[Path]:
    """Everywhere an already-installed FFmpeg is looked for on this machine."""

    roots: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path | None) -> None:
        if candidate is None:
            return
        key = str(candidate).lower()
        if key not in seen:
            seen.add(key)
            roots.append(candidate)

    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = os.environ.get(variable)
        if value:
            add(Path(value))
    add(Path("C:/ffmpeg"))
    add(Path("C:/Program Files/ffmpeg"))
    # Chocolatey, Scoop and WinGet each install into their own tree, and all three
    # are common enough on a machine that already has FFmpeg to be worth naming.
    chocolatey = os.environ.get("ChocolateyInstall")
    add(Path(chocolatey) / "bin" if chocolatey else None)
    # Guarded because the per-profile lookups are a bonus, not the point.
    try:
        profiles = _local_profiles()
    except OSError as error:
        _LOGGER.info("profile_scan_failed category=%s", type(error).__name__)
        profiles = []
    for user in profiles:
        add(user / "scoop" / "apps" / "ffmpeg" / "current" / "bin")
        add(user / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages")
    add(shared_directory())
    add(per_user_directory())
    return roots


def _local_profiles() -> list[Path]:
    """The local user profile folders, which is where package managers land."""

    profiles: list[Path] = []
    users = Path(os.environ.get("SystemDrive", "C:") + "/Users")
    skipped = {"Public", "All Users", "Default", "Default User", "DefaultAppPool", "desktop.ini"}

    def add(candidate: Path) -> None:
        # Compared case-insensitively, because a Windows filesystem does not care
        # about the case and two spellings of one profile would be searched twice.
        if any(os.path.normcase(str(candidate)) == os.path.normcase(str(seen)) for seen in profiles):
            return
        profiles.append(candidate)

    own = Path.home()
    if own.parent == users:
        add(own)
    try:
        entries = sorted(users.iterdir())
    except OSError as error:
        _LOGGER.info("profile_scan_failed category=%s", type(error).__name__)
        return profiles
    for entry in entries:
        if not entry.is_dir() or entry.name.lower() in {name.lower() for name in skipped}:
            continue
        add(entry)
    return profiles


def ffmpeg_version(executable: Path) -> str | None:
    """Run a candidate and return its version, or None if it is not usable."""

    try:
        completed = subprocess.run(
            [str(executable), "-hide_banner", "-version"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        _LOGGER.info("ffmpeg_probe_failed category=%s", type(error).__name__)
        return None
    # Exit status alone is not enough.  Some broken builds print a banner and
    # then fail on a missing DLL, and some unrelated programs exit zero for
    # arguments they do not understand, so the identification is checked too.
    if completed.returncode != 0:
        return None
    lines = (completed.stdout or "").splitlines()
    if not lines or "ffmpeg version" not in lines[0].lower():
        return None
    return lines[0].strip()


def _scan_device() -> tuple[Path, str] | None:
    """Find an FFmpeg this machine already has, and say where and what version."""

    for folder in install_targets():
        candidate = folder / "ffmpeg.exe"
        if not candidate.is_file():
            continue
        version = ffmpeg_version(candidate)
        if version is not None:
            return candidate.resolve(), version
        _LOGGER.info("installed_ffmpeg_did_not_run")

    on_path = shutil.which("ffmpeg")
    if on_path:
        version = ffmpeg_version(Path(on_path))
        if version is not None:
            return Path(on_path).resolve(), version
        _LOGGER.info("ffmpeg_on_path_did_not_run")

    for root in _device_search_roots():
        for layout in _DEVICE_LAYOUTS:
            candidate = root / layout
            if not candidate.is_file():
                continue
            version = ffmpeg_version(candidate)
            if version is None:
                continue
            _LOGGER.info("ffmpeg_discovered_on_device")
            return candidate.resolve(), version
        # WinGet nests each package under a package folder, a version folder and an
        # architecture folder before the binary, none of which the fixed layouts above
        # can name, so the tree is walked instead - to a bound of four, which is the
        # deepest a WinGet package reaches.
        if root.name == "Packages":
            for match in _walk_for_ffmpeg(root, depth=4):
                version = ffmpeg_version(match)
                if version is not None:
                    return match.resolve(), version
    return None


_CACHED_SCAN = lru_cache(maxsize=1)(_scan_device)


def forget_discovery() -> None:
    """Drop the cached device scan, because the answer may have changed."""

    _CACHED_SCAN.cache_clear()


discover_ffmpeg = _CACHED_SCAN


def locate_device_ffmpeg() -> Path | None:
    """An FFmpeg anywhere on this device, or None.  Resolved for comparison."""

    found = discover_ffmpeg()
    return found[0] if found is not None else None


def _walk_for_ffmpeg(root: Path, depth: int) -> list[Path]:
    """Find ffmpeg.exe under a package-manager tree, to a bounded depth."""

    found: list[Path] = []
    if depth <= 0:
        return found
    try:
        entries = list(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.is_dir():
            continue
        candidate = entry / "ffmpeg.exe"
        if candidate.is_file():
            found.append(candidate)
        found.extend(_walk_for_ffmpeg(entry, depth - 1))
        if len(found) >= 4:
            break
    return found


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _report(progress: Callable[[object], None], downloaded: int, total: int, note: str) -> None:
    """Send one progress event."""

    done = f"{note}, {downloaded / 1_048_576:.0f} of {total / 1_048_576:.0f} MB" if total > 1 else note
    progress(ProgressEvent("installing", downloaded * 100 / total if total else None, done))


# Seconds to wait before each new attempt after a dropped connection.
_DOWNLOAD_RETRY_WAITS = (2.0, 6.0)

# Only causes another attempt can change.  A 404 means the pinned link is gone
# and a certificate failure will be identical next time, so both are reported
# immediately instead of making the person wait for the same answer twice.
_RETRYABLE_DOWNLOAD_REASONS = frozenset(
    {"rate_limited", "server_error", "timeout", "unreachable", "download_failed"}
)


def _download_failure(error: BaseException) -> tuple[str, str]:
    """Return a closed-set reason and the sentence the person should read."""

    if isinstance(error, urllib.error.HTTPError):
        status = error.code
        if status == 429:
            return (
                "rate_limited",
                "The FFmpeg download server asked this computer to slow down (HTTP 429). "
                "Wait a few minutes and try again.",
            )
        if 500 <= status <= 599:
            return (
                "server_error",
                f"The FFmpeg download server failed to answer (HTTP {status}). The connection "
                "is fine; the server is not. Try again in a few minutes.",
            )
        if status == 404:
            return (
                "not_found",
                "The FFmpeg download link no longer exists. Update ClipDock to get a current one.",
            )
        if status in {401, 403}:
            return (
                "refused",
                f"The FFmpeg download server refused the request (HTTP {status}). This is not "
                "an internet-connection problem; try again, and if it persists, update ClipDock.",
            )
        return (
            "http_error",
            f"The FFmpeg download server answered with HTTP {status} instead of the file.",
        )

    cause = getattr(error, "reason", error)
    text = f"{type(cause).__name__} {cause}".lower()
    if isinstance(cause, ssl.SSLError) or "certificate" in text or "ssl" in text:
        return (
            "tls_failure",
            "ClipDock could not establish a secure connection to the FFmpeg download server. "
            "A proxy, antivirus, or the system certificate store may be intercepting it - the "
            "internet connection itself can be fine.",
        )
    if isinstance(cause, TimeoutError) or "timed out" in text:
        return (
            "timeout",
            "The FFmpeg download timed out before it finished. Check the connection and try again.",
        )
    if isinstance(error, urllib.error.URLError):
        return (
            "unreachable",
            "The FFmpeg download server could not be reached. Check the internet connection and try again.",
        )
    return (
        "download_failed",
        "The FFmpeg download stopped before it finished. Check the internet connection and try again.",
    )


def _wait_before_retry(seconds: float, is_cancelled: Callable[[], bool]) -> None:
    """Sleep in short steps so Cancel during the wait takes effect at once."""

    deadline = time.monotonic() + seconds
    while True:
        if is_cancelled():
            raise CancelledError()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.25, remaining))


def _download_archive(
    destination: Path,
    progress: Callable[[object], None],
    is_cancelled: Callable[[], bool],
) -> None:
    for attempt in range(len(_DOWNLOAD_RETRY_WAITS) + 1):
        try:
            _download_archive_once(destination, progress, is_cancelled)
            return
        except CancelledError:
            raise
        except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
            reason, message = _download_failure(error)
            # Recorded by category and reason, not by message: the message can
            # contain the URL, and records are not allowed to contain local
            # paths or addresses.
            _LOGGER.warning(
                "dependency_download_failed category=%s reason=%s attempt=%d",
                type(error).__name__,
                reason,
                attempt + 1,
            )
            if reason not in _RETRYABLE_DOWNLOAD_REASONS or attempt >= len(_DOWNLOAD_RETRY_WAITS):
                raise DependencyError(message) from error
            wait = _DOWNLOAD_RETRY_WAITS[attempt]
            _report(
                progress,
                0,
                FFMPEG_DOWNLOAD_BYTES,
                f"Downloading FFmpeg - connection lost, retrying in {int(wait)}s "
                f"(attempt {attempt + 2} of {len(_DOWNLOAD_RETRY_WAITS) + 1})",
            )
            _wait_before_retry(wait, is_cancelled)


def _download_archive_once(
    destination: Path,
    progress: Callable[[object], None],
    is_cancelled: Callable[[], bool],
) -> None:
    request = urllib.request.Request(FFMPEG_URL, headers={"User-Agent": f"ClipDock/{__version__}"})
    connection = urllib.request.urlopen(request, timeout=60)
    written = 0
    with connection:
        total = int(connection.headers.get("Content-Length") or FFMPEG_DOWNLOAD_BYTES)
        with destination.open("wb") as stream:
            while True:
                if is_cancelled():
                    raise CancelledError()
                chunk = connection.read(256 * 1024)
                if not chunk:
                    break
                stream.write(chunk)
                written += len(chunk)
                _report(progress, written, total, "Downloading FFmpeg")
    _report(progress, written, total, "Downloading FFmpeg")


def _verify_archive(archive: Path) -> None:
    actual = _sha256(archive)
    if actual.lower() != FFMPEG_ARCHIVE_SHA256.lower():
        _LOGGER.warning("dependency_checksum_failed stage=archive")
        raise DependencyError(
            "The downloaded FFmpeg archive did not match its expected checksum, so it was discarded. Try again."
        )


def _extract_ffmpeg(archive: Path, destination: Path, progress: Callable[[object], None], is_cancelled: Callable[[], bool]) -> None:
    """Take ffmpeg.exe out of the archive and verify the binary on its own."""

    _report(progress, 0, 1, "Unpacking FFmpeg")
    try:
        with zipfile.ZipFile(archive) as package:
            members = [
                member
                for member in package.infolist()
                if Path(member.filename).name == "ffmpeg.exe"
            ]
            if not members:
                _LOGGER.warning("dependency_archive_incomplete")
                raise DependencyError(
                    "The downloaded FFmpeg archive did not contain ffmpeg.exe, so it was discarded. Try again."
                )
            if is_cancelled():
                raise CancelledError()
            payload = package.read(members[0])
    except zipfile.BadZipFile as error:
        _LOGGER.warning("dependency_archive_corrupt category=%s", type(error).__name__)
        raise DependencyError(
            "The downloaded FFmpeg archive was damaged and was discarded. Check the connection and try again."
        ) from error

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".exe.part")
    try:
        temporary.write_bytes(payload)
        actual = _sha256(temporary)
        if actual.lower() != FFMPEG_BINARY_SHA256.lower():
            _LOGGER.warning("dependency_checksum_failed stage=binary")
            raise DependencyError(
                "The FFmpeg binary did not match its expected checksum, so it was discarded. Try again."
            )
        # Replaced rather than written in place, so an interrupted install leaves
        # either the previous working binary or nothing, never a half-written
        # file that the next launch would treat as present and then fail to run.
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    _report(progress, 1, 1, "Unpacking FFmpeg")


def install_ffmpeg(
    progress: Callable[[object], None],
    is_cancelled: Callable[[], bool],
) -> Path:
    """Download, verify, and install FFmpeg. Returns the installed path."""

    existing = installed_ffmpeg()
    if existing is not None and ffmpeg_version(existing) is None:
        # Damaged or incomplete.  Keeping it would leave every download failing.
        _LOGGER.warning("installed_ffmpeg_replaced")
        existing.unlink(missing_ok=True)
        existing = None
    if existing is not None:
        _LOGGER.info("dependency_already_present name=ffmpeg")
        return existing

    # Decided here, at the moment of writing, rather than assumed from the
    # lookup: only this call actually needs somewhere writable, and this is the
    # one place that can fall back without the caller having to care.
    target = _writable_target() / "ffmpeg.exe"

    with tempfile.TemporaryDirectory(prefix="clipdock-ffmpeg-") as directory:
        archive = Path(directory) / "ffmpeg.zip"
        _download_archive(archive, progress, is_cancelled)
        if is_cancelled():
            raise CancelledError()
        _verify_archive(archive)
        _extract_ffmpeg(archive, target, progress, is_cancelled)
    # The device scan is now out of date: it may have concluded that nothing was
    # installed, which is exactly the state that led to this download.
    forget_discovery()
    _LOGGER.info("dependency_installed name=ffmpeg")
    return target


def clear_cached_ffmpeg() -> bool:
    """Delete a downloaded FFmpeg.  Returns whether anything was removed."""

    target = installed_ffmpeg()
    if target is None:
        return False
    try:
        target.unlink()
    except OSError as error:
        _LOGGER.warning("dependency_remove_failed category=%s", type(error).__name__)
        return False
    forget_discovery()
    _LOGGER.info("dependency_removed name=ffmpeg")
    return True


def free_space_bytes(directory: Path) -> int | None:
    """Free space on the volume holding ``directory``, or None if unknowable."""

    try:
        usage = shutil.disk_usage(directory if directory.exists() else directory.parent)
    except OSError as error:
        _LOGGER.warning("dependency_disk_probe_failed category=%s", type(error).__name__)
        return None
    return usage.free
