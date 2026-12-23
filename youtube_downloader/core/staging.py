"""Where unfinished files live, and which names are free.

Every download works in its own folder inside ``.clipdock-parts``.  The folder
is named after the item and the chosen format, so continuing finds its own
pieces again after a restart, and two downloads never share one.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import threading
from pathlib import Path

STAGING_DIRNAME = ".clipdock-parts"


def work_folder(output_dir: Path, *identity: object) -> Path:
    key = hashlib.sha256("\x1f".join(map(str, identity)).encode("utf-8")).hexdigest()[:16]
    return Path(output_dir) / STAGING_DIRNAME / key


def prepare(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(folder.parent), 0x2)  # hidden
        except (AttributeError, OSError):
            pass


def adopt_older_pieces(folder: Path, stem: str) -> None:
    """Move pieces an older ClipDock left loose in the shared folder."""

    try:
        for piece in folder.parent.iterdir():
            if piece.is_file() and piece.name.startswith(f"{stem}.") and piece.name.endswith((".part", ".ytdl")):
                piece.replace(folder / piece.name)
    except OSError:
        pass


def kept_bytes(folder: Path) -> int:
    """How much of an unfinished download is on disk."""

    total = 0
    try:
        for piece in folder.rglob("*"):
            if piece.is_file() and piece.suffix != ".ytdl":
                total += piece.stat().st_size
    except OSError:
        pass
    return total


def discard(folder: Path) -> None:
    """Delete one download's pieces, and the shared folder once it is empty."""

    if folder.parent.name != STAGING_DIRNAME:
        return
    shutil.rmtree(folder, ignore_errors=True)
    remove_if_empty(folder)


def remove_if_empty(folder: Path) -> None:
    for candidate in (folder, folder.parent):
        try:
            candidate.rmdir()
        except OSError:
            return


class _Names:
    """Final paths taken by downloads that have not finished yet."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._taken: set[str] = set()

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(path))

    def claim(self, *paths: Path, may_exist: bool = False) -> bool:
        """Reserve every path, or none if one is on disk or already reserved."""

        keys = {self._key(path) for path in paths}
        with self._lock:
            if keys & self._taken or (not may_exist and any(os.path.exists(path) for path in paths)):
                return False
            self._taken |= keys
            return True

    def release(self, *paths: Path) -> None:
        with self._lock:
            self._taken -= {self._key(path) for path in paths}


names = _Names()
