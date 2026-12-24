"""Preferences, kept as a small JSON file of strings.

Reading and writing never raise: a damaged settings file must not stop the
program from starting.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

SETTINGS_FILENAME = "settings.json"
_DATA_DIRECTORY = "ClipDock"

THEME = "theme"
DESTINATION = "destination_folder"
WINDOW = "window_geometry"
EMBED_COVER = "embed_cover"
PARALLEL = "parallel_downloads"
SIGN_IN_BROWSER = "sign_in_browser"
SIGN_IN_FILE = "sign_in_file"
CHECK_APP_UPDATES = "update_check"
SKIPPED_APP_VERSION = "update_skip_version"
AUTO_UPDATE_ENGINE = "engine_auto_update"
LAST_QUALITY = "last_quality"
LAST_BITRATE = "last_bitrate"
PHOTO_FORMAT = "photo_format"
PHOTO_SIDE = "photo_side"
PHOTO_FOLDER = "photo_folder"


def default_settings_directory() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / _DATA_DIRECTORY


def default_settings_path() -> Path:
    return default_settings_directory() / SETTINGS_FILENAME


def write_json(target: Path, document: Any) -> bool:
    """Replace a JSON file in one step, so a crash cannot leave half of it."""

    temporary: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, prefix=f"{target.name}.", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(document, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, target)
        return True
    except (OSError, TypeError, ValueError) as error:
        _LOGGER.warning("file_write_failed file=%s category=%s", target.name, type(error).__name__)
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        return False


def read_settings(path: Path | None = None) -> dict[str, str]:
    """The stored settings, or an empty mapping.  Only strings are kept."""

    try:
        document: Any = json.loads((path or default_settings_path()).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        _LOGGER.warning("settings_unreadable category=%s", type(error).__name__)
        return {}
    if not isinstance(document, dict):
        return {}
    return {key: value for key, value in document.items() if isinstance(value, str)}


def write_setting(key: str, value: str, path: Path | None = None) -> bool:
    """Store one setting and keep the others.  Returns whether it is on disk."""

    target = path or default_settings_path()
    settings = read_settings(target)
    if settings.get(key) == value:
        return True
    settings[key] = value
    return write_json(target, dict(sorted(settings.items())))


class Preferences:
    """Typed access to the settings file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._values = read_settings(path)

    def text(self, key: str, default: str = "") -> str:
        return self._values.get(key, default)

    def flag(self, key: str, default: bool) -> bool:
        value = self._values.get(key)
        return default if value is None else value == "1"

    def number(self, key: str, default: int, low: int, high: int) -> int:
        try:
            return max(low, min(high, int(self._values[key])))
        except (KeyError, ValueError):
            return default

    def put(self, key: str, value: str | int | bool) -> None:
        text = ("1" if value else "0") if isinstance(value, bool) else str(value)
        self._values[key] = text
        write_setting(key, text, self._path)
