"""Where unfinished files live, and which names are free.

Every download works in its own folder inside ``.clipdock-parts``.  Beside the
pieces lies a note of what the site said about them, so continuing needs neither
the page nor the same luck twice: it asks for exactly the file it began.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from .links import expires_at
from .settings import write_json

STAGING_DIRNAME = ".clipdock-parts"
# The name of every file while it is worked on.  Titles change between two
# visits to a page and make paths too long; this does neither.
MEDIA = "media"
_NOTE = "source.json"
_TAIL = 32 * 1024
# How long links are trusted that do not say when they stop working.
_TRUSTED_SECONDS = 1800
# Large, and of no use for fetching the file.
_NOT_KEPT = frozenset({"automatic_captions", "subtitles", "requested_subtitles", "comments", "heatmap"})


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


def has_older_pieces(folder: Path) -> bool:
    """Whether an older ClipDock left loose pieces in the shared folder."""

    return any(folder.parent.glob("*.part"))


def adopt_older_pieces(folder: Path, stem: str) -> None:
    """Move pieces an older ClipDock left loose in the shared folder."""

    try:
        for piece in folder.parent.iterdir():
            if piece.is_file() and piece.name.startswith(f"{stem}.") and piece.name.endswith((".part", ".ytdl")):
                piece.replace(folder / f"{MEDIA}{piece.name.removeprefix(stem)}")
    except OSError:
        pass


def loosen_ends(folder: Path) -> None:
    """Take the last few bytes off every unfinished file.

    They may be damaged after a crash.  And a site that is asked for what comes
    after the last byte, because all of them had arrived, answers with an error.
    """

    for piece in folder.glob("*.part"):
        if piece.name.startswith("clip-") or piece.with_suffix(".ytdl").exists():
            continue  # these two keep count of what they hold
        try:
            size = piece.stat().st_size
            if size > _TAIL:
                os.truncate(piece, size - _TAIL)
            else:
                piece.unlink()
        except OSError:
            continue


@dataclass(frozen=True)
class Kept:
    """What an earlier try left behind for one item."""

    folder: Path
    url: str
    entry: int
    # The yt-dlp format expression the pieces were made with.
    format: str
    via: tuple[str, ...]
    # What the site said, or None when its links no longer work.
    raw: dict[str, Any] | None


def keep(folder: Path, *, url: str, entry: int, format: str, via: tuple[str, ...], raw: dict[str, Any] | None) -> None:
    """Leave a note beside the pieces for whoever continues them."""

    limits = [limit for stream in (raw or {}).get("formats") or [raw or {}] if (limit := expires_at(str(stream.get("url") or "")))]
    write_json(folder / _NOTE, {
        "url": url, "entry": entry, "format": format, "via": list(via), "good_until": min(limits, default=time.time() + _TRUSTED_SECONDS),
        "raw": {key: value for key, value in raw.items() if key not in _NOT_KEPT} if raw else None,
    })


def find(folders: Iterable[str], url: str, entry: int | None = None) -> Kept | None:
    """The unfinished folder that belongs to this address, and place in its post."""

    for folder in map(Path, folders):
        try:
            note = json.loads((folder / _NOTE).read_text(encoding="utf-8"))
            if note["url"] == url and entry in {None, note["entry"]}:
                fresh = note["good_until"] - 120 > time.time()
                return Kept(folder, url, note["entry"], str(note["format"]), tuple(note["via"]), note["raw"] if fresh else None)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def kept_bytes(folder: Path) -> int:
    """How much of an unfinished download is on disk."""

    total = 0
    try:
        for piece in folder.rglob("*"):
            if piece.is_file() and piece.suffix != ".ytdl" and piece.name != _NOTE:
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
        # Path, and whether its owner has been told to stop.
        self._taken: dict[str, Callable[[], bool]] = {}

    @staticmethod
    def _key(path: Path) -> str:
        return os.path.normcase(os.path.abspath(path))

    def claim(self, *paths: Path, may_exist: bool = False, leaving: Callable[[], bool] = lambda: False) -> bool:
        """Reserve every path, or none if one is on disk or already reserved."""

        keys = {self._key(path) for path in paths}
        with self._lock:
            if keys & self._taken.keys() or (not may_exist and any(os.path.exists(path) for path in paths)):
                return False
            self._taken.update(dict.fromkeys(keys, leaving))
            return True

    def is_leaving(self, path: Path) -> bool:
        """Whether the path is free, or about to be."""

        with self._lock:
            owner = self._taken.get(self._key(path))
        return owner is None or owner()

    def release(self, *paths: Path) -> None:
        with self._lock:
            for path in paths:
                self._taken.pop(self._key(path), None)


names = _Names()
