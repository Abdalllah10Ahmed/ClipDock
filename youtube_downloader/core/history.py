"""The list of downloads, on disk.

A record is written when a download starts and updated as it goes, so one that
was running when the computer lost power is still there to continue.
"""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from .links import site_name
from .models import (
    AnyRequest, DownloadMode, DownloadRequest, LinkDownloadRequest, PhotoFormat, PlaylistDownloadRequest, PlaylistInfo, PlaylistMedia, PlaylistQuality,
    StreamPreference, SubtitleFormat, SubtitleSource, Trim, VideoInfo,
)
from .settings import default_settings_directory, write_json

_LOGGER = logging.getLogger(__name__)

HISTORY_FILENAME = "history.json"
MAX_RECORDS = 300

QUEUED = "queued"
RUNNING = "running"
PAUSED = "paused"
COMPLETE = "complete"
PARTIAL = "partial"
FAILED = "failed"
CANCELLED = "cancelled"
INTERRUPTED = "interrupted"

ACTIVE_STATES = frozenset({QUEUED, RUNNING})
UNFINISHED_STATES = frozenset({PAUSED, INTERRUPTED, FAILED, PARTIAL, CANCELLED})

SAVED_ITEM = "saved"
FAILED_ITEM = "failed"

_CHOICES = (
    "audio_bitrate", "audio_track_id", "merge_audio_track", "keep_original_audio", "preference", "subtitle_format", "subtitle_source",
    "subtitle_language", "embed_cover", "photo_numbers", "photo_format", "photo_side", "photo_folder",
)


def default_history_path() -> Path:
    return default_settings_directory() / HISTORY_FILENAME


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class Record:
    """One download, and everything needed to run it again."""

    title: str
    url: str
    mode: str
    folder: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    state: str = QUEUED
    site: str = ""
    thumbnail: str = ""
    duration: float | None = None
    detail: str = ""
    reason: str = ""
    action: str = ""
    started: str = field(default_factory=now)
    finished: str = ""
    # Files, and for a playlist also the videos that failed.
    items: list[dict[str, str]] = field(default_factory=list)
    total: int = 1
    # Folders that hold what has arrived of an unfinished download.
    pieces: list[str] = field(default_factory=list)
    # How far it got: percent, bytes that are here, and bytes there will be.
    percent: float = 0.0
    done: int = 0
    size: int = 0
    # False while the size is an estimate.
    exact: bool = True
    request: dict[str, Any] = field(default_factory=dict)

    @property
    def files(self) -> list[Path]:
        return [Path(item["path"]) for item in self.items if item.get("state") == SAVED_ITEM and item.get("path")]

    @property
    def failures(self) -> list[dict[str, str]]:
        return [item for item in self.items if item.get("state") == FAILED_ITEM]

    def note_item(self, video_id: str, title: str, state: str, path: Path | None = None, reason: str = "") -> None:
        """Remember what happened to one file, replacing an earlier attempt."""

        self.items = [item for item in self.items if not video_id or item.get("id") != video_id]
        self.items.append({"id": video_id, "title": title, "state": state, "path": str(path or ""), "reason": reason})


# ------------------------------------------------------------------- requests


def _plain(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


def describe(request: AnyRequest) -> dict[str, Any]:
    """The choices behind a download, as plain data."""

    choices = {name: _plain(getattr(request, name)) for name in _CHOICES if hasattr(request, name)}
    if request.quality is not None:
        choices["height"], choices["fps"] = request.quality.height, request.quality.fps
    trim = getattr(request, "trim", None)
    if trim is not None:
        choices["trim"] = [trim.start, trim.end]
    if isinstance(request, PlaylistDownloadRequest):
        wanted = None if request.selected_video_ids is None else set(request.selected_video_ids)
        choices["media"] = request.media.value
        choices["videos"] = [
            {"id": video.video_id, "title": video.title, "url": video.normalized_url, "index": video.entry_index}
            for video in request.info.selectable_videos
            if wanted is None or video.video_id in wanted
        ]
    return choices


def record_for(request: AnyRequest) -> Record:
    if isinstance(request, PlaylistDownloadRequest):
        info: VideoInfo | PlaylistInfo | None = request.info
        mode = DownloadMode.PLAYLIST
    elif isinstance(request, DownloadRequest):
        info, mode = request.info, request.mode
    else:
        info, mode = None, request.media
    choices = describe(request)
    if mode is DownloadMode.PHOTOS and isinstance(info, VideoInfo):
        count = len(info.photos if choices["photo_numbers"] is None else choices["photo_numbers"])
    else:
        count = len(choices.get("videos") or [None])
    return Record(
        title=info.title if info else request.url,
        url=request.url,
        mode=mode.value,
        folder=str(request.output_dir),
        site=(info.site if info else "") or site_name(request.url),
        thumbnail=(info.thumbnail_url or "") if info else "",
        duration=getattr(info, "duration", None),
        detail=detail_of(mode, choices),
        total=max(1, count),
        request=choices,
    )


def detail_of(mode: DownloadMode, choices: dict[str, Any]) -> str:
    """The short description under a title, such as "1080p" or "MP3, 320 kbps"."""

    kind = choices.get("media") or mode.value
    parts = {
        "video": [f"{choices['height']}p" if choices.get("height") else "Video"],
        "audio": ["MP3", f"{choices.get('audio_bitrate')} kbps"],
        "thumbnail": ["Thumbnail"],
        "photos": ["Photos", {"jpg": "JPG", "png": "PNG"}.get(str(choices.get("photo_format")), ""), f"up to {choices['photo_side']} px" if choices.get("photo_side") else ""],
        "subtitles": ["Subtitles", str(choices.get("subtitle_format") or "").upper()],
    }.get(kind, [])
    if choices.get("trim"):
        start, end = choices["trim"]
        parts.append(Trim(start, end).text)
    return ", ".join(part for part in parts if part)


def _enum(kind: type[Enum], value: Any, default: Any) -> Any:
    try:
        return kind(value)
    except ValueError:
        return default


def request_from(record: Record, *, everything: bool = False) -> AnyRequest:
    """Rebuild a request from its record.

    What was already saved of a playlist or an album is skipped, unless
    ``everything`` is wanted again.
    """

    stored = record.request
    saved = [] if everything else [item for item in record.items if item.get("state") == SAVED_ITEM and item.get("path") and Path(item["path"]).exists()]
    height = stored.get("height")
    quality = PlaylistQuality(int(height), stored.get("fps")) if height is not None else None
    shared: dict[str, Any] = {
        "url": record.url,
        "output_dir": Path(record.folder),
        "quality": quality,
        "audio_bitrate": stored.get("audio_bitrate"),
        "preference": _enum(StreamPreference, stored.get("preference"), StreamPreference.QUALITY),
        "subtitle_format": _enum(SubtitleFormat, stored.get("subtitle_format"), SubtitleFormat.SRT),
        "subtitle_source": _enum(SubtitleSource, stored.get("subtitle_source"), SubtitleSource.MANUAL),
        "subtitle_language": str(stored.get("subtitle_language") or ""),
        "embed_cover": bool(stored.get("embed_cover", True)),
        "pieces": () if everything else tuple(record.pieces),
    }
    if record.mode == DownloadMode.PLAYLIST.value and stored.get("videos"):
        videos = tuple(
            VideoInfo(video_id=str(item["id"]), title=str(item["title"]), normalized_url=str(item["url"]), audio_available=True, entry_index=int(item.get("index") or 0))
            for item in stored["videos"]
        )
        done = tuple(item.get("id") or item.get("url", "") for item in saved)
        return PlaylistDownloadRequest(
            info=PlaylistInfo(record.id, record.title, videos, record.url, record.site), media=_enum(PlaylistMedia, stored.get("media"), PlaylistMedia.VIDEO),
            completed_video_ids=done, **shared,
        )
    trim = stored.get("trim")
    return LinkDownloadRequest(
        media=_enum(DownloadMode, stored.get("media") or record.mode, DownloadMode.VIDEO),
        audio_track_id=str(stored.get("audio_track_id") or ""),
        merge_audio_track=bool(stored.get("merge_audio_track", True)),
        keep_original_audio=bool(stored.get("keep_original_audio", True)),
        trim=Trim(float(trim[0]), trim[1]) if trim else None,
        photo_numbers=None if stored.get("photo_numbers") is None else tuple(int(number) for number in stored["photo_numbers"]),
        photo_format=_enum(PhotoFormat, stored.get("photo_format"), PhotoFormat.ORIGINAL),
        photo_side=int(stored.get("photo_side") or 0),
        photo_folder=bool(stored.get("photo_folder", True)),
        saved_photos=tuple((int(item["id"]), item["path"]) for item in saved if str(item.get("id") or "").isdigit()),
        **shared,
    )


# -------------------------------------------------------------------- storage


def _from_older_version(entry: dict[str, Any]) -> list[Record]:
    """Records made by ClipDock 0.5 and earlier.

    Their batches become one record per link, which is how batches work now.
    """

    stored = entry.get("request") if isinstance(entry.get("request"), dict) else {}
    quality = stored.pop("quality", None)
    if isinstance(quality, dict):
        stored["height"], stored["fps"] = quality.get("height"), quality.get("fps")
    mode = str(entry.get("mode") or "video")
    outcome = str(entry.get("outcome") or COMPLETE)
    common = {"folder": str(entry.get("folder") or ""), "started": str(entry.get("started") or ""), "finished": str(entry.get("finished") or "")}
    items = []
    for item in entry.get("items") or []:
        if isinstance(item, dict):
            saved = item.get("outcome") == "saved"
            items.append({
                "id": "", "title": str(item.get("title") or ""), "url": str(item.get("url") or ""), "state": SAVED_ITEM if saved else FAILED_ITEM,
                "path": str(item.get("destination") or "") if saved else "", "reason": str(item.get("reason") or ""),
            })
    if mode == DownloadMode.QUEUE.value:
        media = str(stored.get("media") or "video")
        return [
            Record(
                title=item["title"] or item["url"], url=item["url"], mode=media, site=site_name(item["url"]) if item["url"] else "", items=[item],
                state=COMPLETE if item["state"] == SAVED_ITEM else FAILED, reason=item["reason"], detail=detail_of(_enum(DownloadMode, media, DownloadMode.VIDEO), {**stored, "media": media}),
                request=dict(stored), **common,
            )
            for item in items
        ]
    url = str(stored.get("url") or entry.get("requested") or "")
    playlist = mode == DownloadMode.PLAYLIST.value
    title = "Playlist" if playlist else next((item["title"] for item in items if item["title"]), url)
    return [Record(
        title=title, url=url, mode=mode, site=site_name(url) if url else "", state=outcome, reason=str(entry.get("reason") or ""), items=items,
        total=int(entry.get("total") or len(items) or 1), detail=detail_of(_enum(DownloadMode, mode, DownloadMode.VIDEO), stored), request=stored, **common,
    )]


def _load_one(entry: Any) -> list[Record]:
    if not isinstance(entry, dict):
        return []
    if "id" not in entry:
        return _from_older_version(entry)
    known = {name: value for name, value in entry.items() if name in Record.__dataclass_fields__}
    record = Record(**known)
    if not isinstance(record.items, list) or not isinstance(record.request, dict):
        return []
    record.items = [item for item in record.items if isinstance(item, dict)]
    record.percent, record.done, record.size = float(record.percent or 0), int(record.done or 0), int(record.size or 0)
    return [record]


class History:
    """Every remembered download, oldest first."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or default_history_path()
        self.records: list[Record] = []
        try:
            document = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            document = []
        except (OSError, ValueError) as error:
            _LOGGER.warning("history_unreadable category=%s", type(error).__name__)
            self._keep_damaged_copy()
            document = []
        entries = document if isinstance(document, list) else []
        if any(isinstance(entry, dict) and "id" not in entry for entry in entries):
            self._keep_old_copy()
        for entry in entries:
            try:
                self.records.extend(_load_one(entry))
            except (TypeError, ValueError, KeyError, AttributeError):
                _LOGGER.warning("history_entry_skipped")
        for record in self.records:
            if record.state in ACTIVE_STATES:
                record.state, record.reason = INTERRUPTED, "ClipDock closed before it finished"

    def _keep_old_copy(self) -> None:
        """Version 0.5 cannot read the new list, so going back needs the old one."""

        copy = self._path.with_suffix(".0.5.json")
        try:
            if not copy.exists():
                shutil.copyfile(self._path, copy)
        except OSError as error:
            _LOGGER.warning("history_copy_failed category=%s", type(error).__name__)

    def _keep_damaged_copy(self) -> None:
        try:
            self._path.replace(self._path.with_suffix(".damaged.json"))
        except OSError:
            pass

    def save(self) -> bool:
        if len(self.records) > MAX_RECORDS:
            removable = [record for record in self.records if record.state not in ACTIVE_STATES][: len(self.records) - MAX_RECORDS]
            self.records = [record for record in self.records if record not in removable]
        return write_json(self._path, [asdict(record) for record in self.records])
