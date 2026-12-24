"""Thumbnails: fetched in the background, kept small on disk."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage

from ..core.engine import fetch_image
from ..core.settings import default_settings_directory
from .tasks import Task

_SIZE = QSize(480, 270)
_LIMIT = 8 * 1024 * 1024


def _folder() -> Path:
    return default_settings_directory() / "thumbnails"


def _load(address: str, referer: str) -> QImage:
    picture = QImage.fromData(fetch_image(address, referer=referer, limit=_LIMIT))
    if picture.isNull():
        raise ValueError("not a picture Qt can read")
    return picture.scaled(_SIZE, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)


def fetch(address: str, referer: str, ready: Callable[[QImage], object], ended: Callable[[], object] | None = None) -> None:
    """Load a picture and hand it over.  A missing one is simply not shown."""

    if address:
        task = Task(lambda progress, cancelled: _load(address, referer))
        task.done.connect(ready)
        if ended is not None:
            task.finished.connect(ended)
        task.start()


def keep(record_id: str, picture: QImage) -> None:
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    picture.save(str(folder / f"{record_id}.jpg"), "JPEG", 82)


def stored(record_id: str) -> QImage | None:
    picture = QImage(str(_folder() / f"{record_id}.jpg"))
    return None if picture.isNull() else picture


def forget(record_id: str) -> None:
    (_folder() / f"{record_id}.jpg").unlink(missing_ok=True)


def tidy(record_ids: set[str]) -> None:
    """Remove pictures of downloads that are no longer listed."""

    try:
        for path in _folder().glob("*.jpg"):
            if path.stem not in record_ids:
                path.unlink(missing_ok=True)
    except OSError:
        pass
