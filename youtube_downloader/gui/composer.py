"""From a pasted link to a download: the field, the modes and the card."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core import settings
from ..core.engine import Engine
from ..core.errors import ACTION_NONE, ACTION_RETRY, ACTION_SIGN_IN, ACTION_UPDATE_ENGINE, AppError, CancelledError
from ..core.formats import nearest_quality
from ..core.links import find_links, guess
from ..core.models import (
    AUDIO_BITRATES, COMMON_HEIGHTS, AnyRequest, DownloadMode, DownloadRequest, LinkDownloadRequest, Photo, PhotoFormat, PlaylistDownloadRequest, PlaylistInfo, PlaylistMedia,
    PlaylistQuality, StreamPreference, SubtitleFormat, SubtitleSource, Trim, VideoInfo, VideoQuality, estimate_audio_size_bytes, format_duration, format_size, parse_timestamp,
)
from . import pictures
from .photo_grid import PhotoGrid
from .sizes import SizeReader
from .style import L, M, S
from .tasks import Task
from .themes import Colours
from .widgets import Button, ElidedButton, ElidedLabel, IconButton, ModeButton, Picker, ProgressLine, RowList, Switch, Themed, Thumbnail, label, set_role

MODES = (
    (DownloadMode.VIDEO, "video", "Video"), (DownloadMode.AUDIO, "audio", "Audio"), (DownloadMode.PHOTOS, "photos", "Photos"), (DownloadMode.THUMBNAIL, "thumbnail", "Thumbnail"),
    (DownloadMode.SUBTITLES, "subtitles", "Subtitles"), (DownloadMode.PLAYLIST, "playlist", "Playlist"), (DownloadMode.QUEUE, "queue", "Batch"),
)
SINGLE_MODES = {DownloadMode.VIDEO, DownloadMode.AUDIO, DownloadMode.PHOTOS, DownloadMode.THUMBNAIL, DownloadMode.SUBTITLES}
_FIX_LABELS = {ACTION_RETRY: "Try again", ACTION_SIGN_IN: "Use my login", ACTION_UPDATE_ENGINE: "Update and try again"}
_HINTS = {
    DownloadMode.PLAYLIST: "Paste a link to a playlist, channel or album.",
    DownloadMode.QUEUE: "Paste several links, one per line. Each becomes its own download.",
}


def _counted(count: int, thing: str) -> str:
    return f"{count} {thing}{'s' if count != 1 else ''}"


def _heights() -> list[tuple[str, Any]]:
    entries: list[tuple[str, Any]] = [("Best available", PlaylistQuality(4320))]
    return entries + [(f"Up to {height}p", PlaylistQuality(height)) for height in COMMON_HEIGHTS]


class Composer(QWidget, Themed):
    """Reads what is pasted and turns it into download requests."""

    ready = Signal(object)  # a list of requests to start
    fix = Signal(str)  # an action from core.errors
    state_changed = Signal(str)

    def __init__(self, engine: Engine, preferences: settings.Preferences) -> None:
        super().__init__()
        self._engine = engine
        self._preferences = preferences
        self._task: Task | None = None
        # The closer look that brings the sizes.
        self._sizing: Task | None = None
        # The same for a list, where every video has a page of its own.
        self._size_reader: SizeReader | None = None
        self._read: dict[str, VideoInfo] = {}
        self._url = ""
        self.info: VideoInfo | PlaylistInfo | None = None
        # The videos of a post while its photos are shown.
        self._post: PlaylistInfo | None = None
        self.picture_image: QImage | None = None
        # The media kind the user chose by hand; it stays for the next link.
        self._chosen: DownloadMode | None = None
        self._mode = DownloadMode.VIDEO
        self._compact = False
        self.folder = self._starting_folder()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(M)
        layout.addWidget(self._build_link())
        layout.addLayout(self._build_modes())
        layout.addWidget(self._build_card())
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.timeout.connect(self._read_typed)
        self._show_mode(DownloadMode.VIDEO)
        self._show("hint")

    # --------------------------------------------------------------- building

    def _build_link(self) -> QWidget:
        self.link = QLineEdit()
        self.link.setProperty("role", "link")
        self.link.setPlaceholderText("Paste a link, or drop one here")
        self.link.setAccessibleName("Link")
        self.link.textEdited.connect(self._on_typed)
        self.link.returnPressed.connect(self._on_enter)
        self.link.installEventFilter(self)
        row = QHBoxLayout(self.link)
        row.setContentsMargins(M, 0, S, 0)
        self._link_icon = IconButton("link", "")
        self._link_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._link_icon.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.paste = IconButton("paste", "Paste", self.paste_from_clipboard)
        self.erase = IconButton("close", "Clear", self.reset)
        row.addWidget(self._link_icon)
        row.addStretch(1)
        row.addWidget(self.paste)
        row.addWidget(self.erase)
        self.erase.hide()
        self.link.setTextMargins(34, 0, 40, 0)
        return self.link

    def _build_modes(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(2)
        group = QButtonGroup(self)
        self.modes: dict[DownloadMode, ModeButton] = {}
        for mode, icon, text in MODES:
            button = ModeButton(icon, text)
            button.clicked.connect(lambda _checked=False, mode=mode: self._on_mode_clicked(mode))
            group.addButton(button)
            self.modes[mode] = button
            row.addWidget(button)
        row.addStretch(1)
        return row

    def _build_card(self) -> QWidget:
        self.card = QFrame()
        self.card.setProperty("role", "card")
        outer = QVBoxLayout(self.card)
        outer.setContentsMargins(L, L, L, L)
        outer.setSpacing(M)

        # What the link is.
        top = QHBoxLayout()
        top.setSpacing(L)
        self.picture = Thumbnail(160, 90)
        top.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(6)
        self.title = label(role="heading", wrap=True)
        self.title.setMaximumHeight(44)
        self.meta = ElidedLabel(role="muted")
        self.reading = ProgressLine()
        self.message = label(role="muted", wrap=True)
        self.repair = Button("", action=self._ask_for_fix)
        self.whole = Button("Get the whole playlist instead", "quiet", "playlist", self._read_whole_playlist)
        self.stills = Button("", "quiet", "photos", lambda: self.modes[DownloadMode.PHOTOS].click())
        texts.addWidget(self.title)
        texts.addWidget(self.meta)
        texts.addWidget(self.reading)
        texts.addWidget(self.message)
        texts.addWidget(self.repair, 0, Qt.AlignmentFlag.AlignLeft)
        texts.addWidget(self.whole, 0, Qt.AlignmentFlag.AlignLeft)
        texts.addWidget(self.stills, 0, Qt.AlignmentFlag.AlignLeft)
        texts.addStretch(1)
        top.addLayout(texts, 1)
        self._top = QWidget()
        self._top.setLayout(top)
        top.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._top)

        # A playlist's videos.
        self.videos = RowList(3)
        self.videos.setAccessibleName("Videos in this playlist")
        self.videos.setMinimumHeight(210)
        self.videos.setMaximumHeight(280)
        self.videos.itemChanged.connect(lambda *_: self._count_videos())
        self.grid = PhotoGrid()
        self.grid.ticks_changed.connect(lambda: self._fill_quality(self.quality.value))
        self.every = Switch("Select all", True)
        self.every.clicked.connect(self._tick_all)
        self.every_label = label("", "muted")
        self.total = label("", "muted")
        ticks = QHBoxLayout()
        ticks.setContentsMargins(0, 0, 0, 0)
        ticks.addWidget(self.every)
        ticks.addWidget(self.every_label)
        ticks.addStretch(1)
        ticks.addWidget(self.total)
        self._ticks = QWidget()
        self._ticks.setLayout(ticks)
        outer.addWidget(self._ticks)
        outer.addWidget(self.videos)
        outer.addWidget(self.grid)

        # Several links.
        self.batch = QPlainTextEdit()
        self.batch.setAccessibleName("Links, one per line")
        self.batch.setPlaceholderText("One link per line")
        self.batch.setFixedHeight(130)
        self.batch.setTabChangesFocus(True)
        self.batch.textChanged.connect(self._sync_button)
        outer.addWidget(self.batch)

        self._options = self._build_options()
        outer.addWidget(self._options)

        # The one row that is always the same.
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(S)
        self.media = Picker("What to save")
        self.media.currentIndexChanged.connect(lambda _index: self._fill_quality())
        self.quality = Picker("Quality")
        self.quality.currentIndexChanged.connect(lambda _index: self._on_quality())
        self.more = Button("Options", "quiet", "options", self._toggle_options)
        self.where = ElidedButton("", "quiet", "folder", self.choose_folder)
        self.download = Button("Download", "primary", "download", self._start)
        for widget in (self.media, self.quality, self.more, self.where):
            bottom.addWidget(widget)
        bottom.addStretch(1)
        bottom.addWidget(self.download)
        self._bottom = QWidget()
        self._bottom.setLayout(bottom)
        outer.addWidget(self._bottom)
        self._sync_folder()
        return self.card

    def _build_options(self) -> QWidget:
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(L)
        grid.setVerticalSpacing(S)
        grid.setColumnStretch(2, 1)
        self._rows: dict[str, tuple[QWidget, ...]] = {}

        def add(name: str, text: str, control: QWidget, hint: str = "") -> None:
            row = grid.rowCount()
            caption, note = label(text), label(hint, "muted")
            grid.addWidget(caption, row, 0)
            grid.addWidget(control, row, 1, Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(note, row, 2)
            self._rows[name] = (caption, control, note)

        clip = QWidget()
        times = QHBoxLayout(clip)
        times.setContentsMargins(0, 0, 0, 0)
        times.setSpacing(S)
        self.clip_start, self.clip_end = QLineEdit(), QLineEdit()
        for edit, name in ((self.clip_start, "Clip start"), (self.clip_end, "Clip end")):
            edit.setAccessibleName(name)
            edit.setFixedWidth(86)
            edit.textChanged.connect(self._sync_button)
        times.addWidget(self.clip_start)
        times.addWidget(label("to", "muted"))
        times.addWidget(self.clip_end)
        add("clip", "Only save", clip, "Leave empty for the whole thing. Example: 1:20 to 2:45")
        self.smaller = Switch("Smaller file")
        self.smaller.toggled.connect(lambda _on: self._fill_quality())
        add("smaller", "Smaller file", self.smaller, "Same resolution, a little less detail")
        self.track = Picker("Sound language")
        self.track.currentIndexChanged.connect(lambda _index: self._sync_rows())
        add("track", "Sound", self.track)
        self.original = Switch("Keep the original sound too", True)
        add("original", "Keep the original too", self.original, "Switch between them in your player")
        self.cover = Switch("Cover art", self._preferences.flag(settings.EMBED_COVER, True))
        self.cover.toggled.connect(lambda on: self._preferences.put(settings.EMBED_COVER, on))
        add("cover", "Cover art", self.cover, "Puts the picture inside the MP3")
        self.subtitle_format = Picker("Subtitle format")
        self.subtitle_format.fill([("SRT, for most players", SubtitleFormat.SRT), ("VTT, for websites", SubtitleFormat.VTT)])
        add("format", "Format", self.subtitle_format)
        self.side = Picker("Photo size")
        self.side.fill([("Full size", 0), *((f"Up to {side} pixels", side) for side in (4096, 2048, 1080))], self._preferences.number(settings.PHOTO_SIDE, 0, 0, 20_000))
        self.side.currentIndexChanged.connect(lambda _index: self._on_side())
        add("side", "Size", self.side, "The longest side. Smaller copies are quicker to share")
        self.together = Switch("A folder for each post", self._preferences.flag(settings.PHOTO_FOLDER, True))
        self.together.toggled.connect(lambda on: self._preferences.put(settings.PHOTO_FOLDER, on))
        add("together", "Own folder", self.together, "Keeps the photos of one post together")
        panel.hide()
        return panel

    # ----------------------------------------------------------------- states

    def _show(self, state: str) -> None:
        """Show the parts one state needs: hint, reading, item, list, batch, error."""

        self._state = state
        self.card.setVisible(state != "hint")
        batch, playlist, item = state == "batch", state == "list", state == "item"
        album = item and self._mode is DownloadMode.PHOTOS and self._photo_count > 1
        self._top.setVisible(not batch)
        self.picture.setVisible(not album)
        self.title.setVisible(state != "reading")
        self.meta.setVisible(item or playlist or state == "reading")
        self.reading.setVisible(state == "reading")
        self.reading.set_percent(None if state == "reading" else 0.0)
        self.message.setVisible(state == "error" or item and bool(getattr(self.info, "note", "")))
        self.whole.setVisible(item and bool(getattr(self.info, "playlist_url", "")))
        self.stills.setText(f"This also has {_counted(self._photo_count, 'photo')}" if self._photo_count else "")
        self.stills.setVisible((item or playlist) and bool(self._photo_count) and self._mode is not DownloadMode.PHOTOS)
        self.videos.setVisible(playlist)
        self.grid.setVisible(album)
        self._ticks.setVisible(playlist or album)
        self._shape_picture()
        self.batch.setVisible(batch)
        self._bottom.setVisible(item or playlist or batch)
        self.media.setVisible(playlist or batch)
        self.repair.setVisible(state == "error" and bool(self.repair.text()))
        if not (item or playlist or batch):
            self._options.hide()
        self._sync_rows()
        self._sync_modes()
        self._sync_button()
        self.state_changed.emit(state)

    @property
    def _photo_count(self) -> int:
        return len(self.info.photos) if self.info is not None else 0

    def _shape_picture(self) -> None:
        """A single photo is shown whole.  Everything else gets the shape of a video."""

        width, height = 160, 90
        if self._mode is DownloadMode.PHOTOS and self._state == "item" and self.picture_image is not None:
            ratio = self.picture_image.width() / max(1, self.picture_image.height())
            width, height = (220, round(220 / ratio)) if ratio > 220 / 160 else (max(90, round(160 * ratio)), 160)
        self.picture.setFixedSize(width, max(60, height))

    def _show_mode(self, mode: DownloadMode) -> None:
        self._mode = mode
        self.modes[mode].setChecked(True)

    def _sync_modes(self) -> None:
        """Leave a mode clickable only where the link has something for it."""

        info = self.info if self._state == "item" else None
        blocked: dict[DownloadMode, str] = {}
        if isinstance(info, VideoInfo):
            if not info.qualities:
                blocked[DownloadMode.VIDEO] = "This link has no video"
            if not info.audio_available:
                blocked[DownloadMode.AUDIO] = "This link has no sound"
            if not info.photos:
                blocked[DownloadMode.PHOTOS] = "This link has no photos"
            if info.only_photos:
                blocked[DownloadMode.THUMBNAIL] = "Photos saves this in full size"
            elif not info.thumbnail_url:
                blocked[DownloadMode.THUMBNAIL] = "This link has no thumbnail"
            if not info.subtitle_tracks:
                blocked[DownloadMode.SUBTITLES] = "This link has no subtitles"
            if self._post is not None:
                blocked = dict.fromkeys(SINGLE_MODES - {DownloadMode.PHOTOS}, "The videos of this post are under Playlist")
        elif self._state == "list":
            blocked = dict.fromkeys(SINGLE_MODES - ({DownloadMode.PHOTOS} if self._photo_count else set()), "Choose what to save in the card below")
        for mode, button in self.modes.items():
            button.setEnabled(mode not in blocked)
            button.setToolTip(blocked.get(mode, ""))

    # ---------------------------------------------------------------- reading

    def eventFilter(self, watched: Any, event: Any) -> bool:
        if watched is self.link and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.reset()
            return True
        return super().eventFilter(watched, event)

    def paste_from_clipboard(self) -> None:
        self.take(QGuiApplication.clipboard().text())

    def _on_typed(self, text: str) -> None:
        self.erase.setVisible(bool(text))
        self.paste.setVisible(not text)
        if not text.strip():
            self.reset()
            return
        # Long enough to finish typing, short enough to feel immediate.
        self._delay.start(350)

    def _read_typed(self) -> None:
        text = self.link.text()
        if find_links(text):
            self.take(text)

    def _on_enter(self) -> None:
        if self.info is not None and self.download.isEnabled():
            self._start()
        else:
            self._delay.stop()
            if not self.take(self.link.text()):
                self._show_error(AppError("That does not look like a link.", action=ACTION_NONE))

    def take(self, text: str) -> bool:
        """Use some pasted or dropped text.  Returns whether it had a link."""

        found = find_links(text)
        if not found:
            return False
        if len(found) > 1 or self._mode is DownloadMode.QUEUE:
            known = find_links(self.batch.toPlainText())
            self.batch.setPlainText("\n".join([*known, *(url for url in found if url not in known)]))
            self._clear_link()
            self._cancel_reading()
            self.info = None
            self._show_mode(DownloadMode.QUEUE)
            self._open_batch()
            return True
        self.link.setText(found[0])
        self.erase.show()
        self.paste.hide()
        self.read(found[0])
        return True

    def read(self, url: str) -> None:
        """Find out what a link is.  A newer link replaces an older one."""

        if url == self._url and (self._task is not None or self.info is not None):
            return
        self._cancel_reading()
        self._url, self.info, self._post, self.picture_image = url, None, None, None
        self.picture.set_picture(None)
        self.picture.set_badge("")
        first = guess(url)
        self._show_mode(first.mode if first.mode is DownloadMode.PLAYLIST or self._chosen is None else self._chosen)
        self.picture.set_icon({DownloadMode.PLAYLIST: "playlist", DownloadMode.AUDIO: "audio", DownloadMode.PHOTOS: "photos"}.get(first.mode, "video"))
        self.meta.setText(f"Reading from {first.site}")
        self._show("reading")
        task = Task(lambda progress, cancelled: self._engine.inspect(url, progress=progress, cancel_check=cancelled))
        # A slow answer for a link that has been replaced is ignored.
        task.progress.connect(lambda event: task is self._task and event.phase == "waiting" and self.meta.setText(event.message))
        task.done.connect(lambda info: task is self._task and self._on_read(info))
        task.failed.connect(lambda error: task is self._task and self._on_unreadable(error))
        self._task = task
        task.start()

    def read_again(self) -> None:
        url, self._url = self._url, ""
        if url:
            self.read(url)

    def _read_whole_playlist(self) -> None:
        address = getattr(self.info, "playlist_url", "")
        if address:
            self.link.setText(address)
            self.read(address)

    def _cancel_reading(self) -> None:
        for task in (self._task, self._sizing):
            if task is not None:
                task.cancel()
        self._task = self._sizing = None
        if self._size_reader is not None:
            self._size_reader.stop()
            self._size_reader = None

    @property
    def is_reading(self) -> bool:
        return self._task is not None

    @property
    def is_busy(self) -> bool:
        """Whether the download engine is still at work for this card."""

        return self._task is not None or self._sizing is not None or self._size_reader is not None and self._size_reader.is_running

    def _clear_link(self) -> None:
        self.link.clear()
        self.erase.hide()
        self.paste.show()

    def reset(self) -> None:
        self._delay.stop()
        self._cancel_reading()
        self._clear_link()
        self._url, self.info, self._post = "", None, None
        for edit in (self.clip_start, self.clip_end):
            edit.clear()
        if self._mode is DownloadMode.QUEUE:
            self._open_batch()
            return
        self._show_mode(self._chosen or DownloadMode.VIDEO)
        self._show("hint")

    def _on_unreadable(self, error: AppError) -> None:
        self._task = None
        if not isinstance(error, CancelledError):
            self._show_error(error)

    def _show_error(self, error: AppError) -> None:
        self.info = None
        self.title.setText(guess(self._url).site if self._url else "")
        self.message.setText(error.message)
        self._repair = error.action
        self.repair.setText(_FIX_LABELS.get(error.action, ""))
        self._show("error")
        self.title.setVisible(bool(self.title.text()))

    def _ask_for_fix(self) -> None:
        if self._repair == ACTION_RETRY:
            self.read_again()
        else:
            self.fix.emit(self._repair)

    def _on_read(self, info: VideoInfo | PlaylistInfo) -> None:
        self._task = None
        self.info = info
        self.title.setText(info.title)
        url = self._url
        pictures.fetch(info.thumbnail_url or "", info.normalized_url, lambda picture: url == self._url and self._on_picture(picture))
        if isinstance(info, PlaylistInfo):
            self._show_list(info)
        else:
            self._show_item(info, self._mode_for(info))

    def _show_list(self, info: PlaylistInfo) -> None:
        self._show_mode(DownloadMode.PLAYLIST)
        count = f"First {len(info.videos)} videos" if info.truncated else _counted(len(info.videos), "video")
        self.meta.setText(" \u00b7 ".join(part for part in (info.site, count) if part))
        self.picture.set_icon("playlist")
        self._read = {video.video_id: video for video in info.videos if video.qualities}
        self._fill_media()
        self._fill_videos(info)
        self._fill_quality()
        self._show("list")
        self._show_sizes()

    def _show_item(self, info: VideoInfo, mode: DownloadMode) -> None:
        self._show_mode(mode)
        self.message.setText(info.note)
        self.grid.show_photos(info.photos, info.normalized_url)
        self._ask_for_sizes(info)
        self._describe_item()
        self.picture.set_badge("" if info.is_live else format_duration(info.duration))
        self._fill_tracks(info)
        for edit in (self.clip_start, self.clip_end):
            edit.clear()
        self.clip_start.setPlaceholderText("0:00")
        self.clip_end.setPlaceholderText(format_duration(info.duration) or "end")
        self._fill_quality()
        self._show("item")

    def _describe_item(self) -> None:
        info = self.info
        if isinstance(info, VideoInfo):
            photos = info.photos if self._mode is DownloadMode.PHOTOS else ()
            what = _counted(len(photos), "photo") if len(photos) > 1 else photos[0].dimensions if photos else ""
            self.meta.setText(" \u00b7 ".join(part for part in (info.site, info.uploader, what, "Live now" if info.is_live else "", "getting the sizes" if self._sizing else "") if part))

    def _ask_for_sizes(self, info: VideoInfo) -> None:
        """The card is shown at once; what takes longer to find out follows."""

        if not self._engine.lacks_sizes(info):
            return
        task = Task(lambda progress, cancelled: self._engine.complete(info, cancel_check=cancelled))
        task.done.connect(lambda better: task is self._sizing and self._on_sizes(better))
        task.failed.connect(lambda _error: task is self._sizing and self._on_sizes(info))
        self._sizing = task
        task.start()

    def _on_sizes(self, info: VideoInfo) -> None:
        """Put the sizes in without touching what was chosen in the meantime."""

        self._sizing = None
        quality, language = self.quality.value, next((track.language_code for track in getattr(self.info, "audio_tracks", ()) if track.format_id == self.track.value), "")
        self.info = info
        self.grid.update_photos(info.photos)
        self._describe_item()
        self._fill_tracks(info, language)
        self._sync_modes()
        if self._state == "item":
            self._fill_quality(quality)

    def _on_picture(self, picture: QImage) -> None:
        self.picture_image = picture
        self.picture.set_picture(picture)
        self._shape_picture()

    def _mode_for(self, info: VideoInfo) -> DownloadMode:
        """What the user chose by hand, when the link has it."""

        possible = {
            DownloadMode.VIDEO: bool(info.qualities), DownloadMode.AUDIO: info.audio_available, DownloadMode.PHOTOS: bool(info.photos),
            DownloadMode.THUMBNAIL: bool(info.thumbnail_url) and not info.only_photos, DownloadMode.SUBTITLES: bool(info.subtitle_tracks),
        }
        if self._chosen is not None and possible[self._chosen]:
            return self._chosen
        first = guess(self._url).mode
        return first if possible.get(first) else info.natural_mode

    # ------------------------------------------------------------------ modes

    def _on_mode_clicked(self, mode: DownloadMode) -> None:
        self._mode = mode
        if mode in SINGLE_MODES:
            self._chosen = mode
        if mode is DownloadMode.QUEUE:
            if self._url and not self.batch.toPlainText().strip():
                self.batch.setPlainText(self._url)
            self._cancel_reading()
            self._clear_link()
            self._url, self.info, self._post = "", None, None
            self._open_batch()
        elif isinstance(self.info, PlaylistInfo) and mode is DownloadMode.PHOTOS:
            # A post with several videos and photos.
            self._cancel_reading()
            self._post, self.info = self.info, self.info.album
            self._show_item(self.info, mode)
        elif self._post is not None and mode is DownloadMode.PLAYLIST:
            self._cancel_reading()
            self.info, self._post = self._post, None
            self._show_list(self.info)
        elif isinstance(self.info, VideoInfo) and mode is DownloadMode.PLAYLIST:
            if self.info.playlist_url:
                self._read_whole_playlist()
                return
            self._show_mode(self._mode_for(self.info))
            self.meta.setText("This link is a single video, not a playlist")
        elif isinstance(self.info, VideoInfo):
            self._describe_item()
            self._fill_quality()
            self._show("item")
        elif self._state in {"batch", "hint"}:
            self._show("hint")
        self.link.setPlaceholderText(_HINTS.get(mode, "Paste a link, or drop one here"))

    def _open_batch(self) -> None:
        self._fill_media()
        self._fill_quality()
        self._show("batch")

    def _fill_media(self) -> None:
        entries = [("Video", DownloadMode.VIDEO), ("Audio", DownloadMode.AUDIO), ("Subtitles", DownloadMode.SUBTITLES)]
        if self._mode is DownloadMode.QUEUE:
            entries += [("Photos", DownloadMode.PHOTOS), ("Thumbnail", DownloadMode.THUMBNAIL)]
        self.media.fill(entries, self.media.value or self._chosen or guess(self._url).mode)

    def _saving(self) -> DownloadMode:
        """The media kind that will be saved, in whichever mode this is."""

        if self._mode in SINGLE_MODES:
            return self._mode
        return self.media.value or DownloadMode.VIDEO

    # ---------------------------------------------------------------- choices

    def _fill_quality(self, chosen: Any = None) -> None:
        """List what can be had, with the last choice, or this one, selected."""

        kind, info = self._saving(), self.info
        entries: list[tuple[str, Any]] = []
        select: Any = None
        if kind is DownloadMode.VIDEO:
            remembered = self._preferences.number(settings.LAST_QUALITY, 1080, 0, 4320)
            if isinstance(info, VideoInfo):
                preference = StreamPreference.SMALLER_FILE if self.smaller.isChecked() else StreamPreference.QUALITY
                for quality in info.qualities:
                    size = quality.size_for_preference(preference)
                    parts = [quality.resolution_label, f"{'' if quality.exact_size else 'about '}{format_size(size)}" if size else "", "needs an HEVC player" if quality.needs_addon else ""]
                    entries.append((" \u00b7 ".join(part for part in parts if part), quality))
                select = nearest_quality(info.qualities, PlaylistQuality(remembered))
                if isinstance(chosen, VideoQuality):
                    select = next((quality for quality in info.qualities if (quality.height, quality.fps) == (chosen.height, chosen.fps)), select)
            else:
                entries = _heights()
                select = PlaylistQuality(remembered)
        elif kind is DownloadMode.AUDIO:
            for bitrate in reversed(AUDIO_BITRATES):
                size = estimate_audio_size_bytes(getattr(info, "duration", None), bitrate)
                entries.append((" \u00b7 ".join(part for part in (f"MP3 {bitrate} kbps", format_size(size) if size else "") if part), bitrate))
            select = self._preferences.number(settings.LAST_BITRATE, 320, 128, 320)
        elif kind is DownloadMode.SUBTITLES:
            if isinstance(info, VideoInfo):
                written, automatic = info.manual_subtitle_tracks, info.automatic_subtitle_tracks
                if len(written) > 1:
                    entries.append((f"All {len(written)} languages", (SubtitleSource.MANUAL, "")))
                entries += [(track.display_name, (SubtitleSource.MANUAL, track.language_code)) for track in written]
                entries += [(f"{track.display_name}, automatic", (SubtitleSource.AUTO, track.language_code)) for track in automatic]
            else:
                entries = [("Written by the author", (SubtitleSource.MANUAL, "")), ("English, automatic", (SubtitleSource.AUTO, "en")), ("Arabic, automatic", (SubtitleSource.AUTO, "ar"))]
        elif kind is DownloadMode.PHOTOS:
            entries = self._photo_formats(self._chosen_photos())
            select = next((choice for choice in PhotoFormat if choice.value == self._preferences.text(settings.PHOTO_FORMAT)), PhotoFormat.ORIGINAL)
        if chosen is not None and any(chosen == value for _, value in entries):
            select = chosen
        self.quality.fill(entries, select)
        self.quality.setVisible(bool(entries))
        self._sync_rows()
        self._count_photos()
        self._show_sizes()

    def _on_quality(self) -> None:
        value = self.quality.value
        if self._saving() is DownloadMode.AUDIO and isinstance(value, int):
            self._preferences.put(settings.LAST_BITRATE, value)
        elif isinstance(value, PhotoFormat):
            self._preferences.put(settings.PHOTO_FORMAT, value.value)
            self._count_photos()
        elif value is not None and hasattr(value, "height") and value.height:
            self._preferences.put(settings.LAST_QUALITY, value.height)
        self._sync_rows()
        self._show_sizes()

    def _fill_tracks(self, info: VideoInfo, language: str = "") -> None:
        entries: list[tuple[str, Any]] = [("Original", "")]
        entries += [(track.display_name, track.format_id) for track in info.audio_tracks if track.language_code]
        select = next((track.format_id for track in info.audio_tracks if language and track.language_code == language), "")
        self.track.fill(entries if len(entries) > 2 else entries[:1], select)

    def _toggle_options(self) -> None:
        self._options.setVisible(not self._options.isVisible())

    def _sync_rows(self) -> None:
        kind, item = self._saving(), isinstance(self.info, VideoInfo) and self._mode in SINGLE_MODES
        quality = self.quality.value
        useful = {
            "clip": item and kind in {DownloadMode.VIDEO, DownloadMode.AUDIO},
            "smaller": kind is DownloadMode.VIDEO and (not item or self.smaller.isChecked() or bool(getattr(quality, "has_smaller_alternative", False))),
            "track": item and kind in {DownloadMode.VIDEO, DownloadMode.AUDIO} and self.track.count() > 1,
            "original": item and kind is DownloadMode.VIDEO and bool(self.track.value),
            "cover": kind is DownloadMode.AUDIO,
            "format": kind is DownloadMode.SUBTITLES,
            "side": kind is DownloadMode.PHOTOS,
            "together": kind is DownloadMode.PHOTOS and (not item or self._photo_count > 1),
        }
        for name, widgets in self._rows.items():
            for widget in widgets:
                widget.setVisible(useful[name])
        self.more.setVisible(any(useful.values()))
        if not any(useful.values()):
            self._options.hide()

    # ----------------------------------------------------------------- photos

    def _chosen_photos(self) -> list[Photo]:
        photos = self.info.photos if isinstance(self.info, VideoInfo) else ()
        ticked = set(self.grid.ticked())
        return [photo for number, photo in enumerate(photos) if number in ticked or len(photos) == 1]

    def _weight(self, photos: list[Photo]) -> int:
        """What these photos take on disk, as long as they are saved as they are."""

        side = self.side.value
        untouched = all(photo.size and (not side or max(photo.width or side + 1, photo.height or side + 1) <= side) for photo in photos)
        return sum(photo.size or 0 for photo in photos) if untouched else 0

    def _photo_formats(self, photos: list[Photo]) -> list[tuple[str, Any]]:
        """The formats to choose from, without those that would change nothing."""

        kinds, side = {photo.extension for photo in photos}, self.side.value
        kind = next(iter(kinds))[1:].upper() if len(kinds) == 1 else ""
        weight = self._weight(photos) if len(photos) == 1 else 0
        # Said here as well, or a choice from last week would go unnoticed.
        limit = f"up to {side} px" if side and (not photos or any(max(photo.width or side + 1, photo.height or side + 1) > side for photo in photos)) else ""
        entries: list[tuple[Any, ...]] = [("Smaller copy" if limit else "Original", kind, limit or (format_size(weight) if weight else ""), PhotoFormat.ORIGINAL)]
        if kinds != {".jpg"}:
            entries.append(("JPG, opens everywhere", limit, PhotoFormat.JPG))
        if kinds != {".png"}:
            entries.append(("PNG, a larger file", limit, PhotoFormat.PNG))
        return [(" \u00b7 ".join(part for part in words if part), choice) for *words, choice in entries]

    def _on_side(self) -> None:
        self._preferences.put(settings.PHOTO_SIDE, self.side.value or 0)
        if self._saving() is DownloadMode.PHOTOS:
            self._fill_quality(self.quality.value)

    def _count_photos(self) -> None:
        if self._mode is DownloadMode.PHOTOS and self._photo_count > 1:
            chosen = self._chosen_photos()
            self._show_count(len(chosen), self._photo_count, "photo")
            weight = self._weight(chosen) if self.quality.value is PhotoFormat.ORIGINAL else 0
            self.total.setText(format_size(weight) if weight else "")
        self._sync_button()

    # ----------------------------------------------------------------- videos

    def _fill_videos(self, info: PlaylistInfo) -> None:
        self.videos.blockSignals(True)
        self.videos.clear()
        rows = []
        for video in info.videos:
            row = QTreeWidgetItem([video.title, format_duration(video.duration) if video.selectable else video.unavailable_reason, ""])
            row.setData(0, Qt.ItemDataRole.UserRole, video.video_id)
            for column in (1, 2):
                row.setTextAlignment(column, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.setToolTip(0, video.title)
            if video.selectable:
                row.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                row.setCheckState(0, Qt.CheckState.Checked)
            else:
                row.setFlags(Qt.ItemFlag.NoItemFlags)
            rows.append(row)
        self.videos.addTopLevelItems(rows)
        header = self.videos.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, header.ResizeMode.Stretch)
        for column in (1, 2):
            header.setSectionResizeMode(column, header.ResizeMode.ResizeToContents)
        self.videos.blockSignals(False)
        self._count_videos()

    def _ticked(self) -> tuple[str, ...]:
        rows = (self.videos.topLevelItem(index) for index in range(self.videos.topLevelItemCount()))
        return tuple(row.data(0, Qt.ItemDataRole.UserRole) for row in rows if row.checkState(0) is Qt.CheckState.Checked and row.flags() & Qt.ItemFlag.ItemIsUserCheckable)

    def _show_count(self, ticked: int, total: int, thing: str) -> None:
        self.every.blockSignals(True)
        self.every.setChecked(ticked == total)
        self.every.blockSignals(False)
        self.every._set_position(1.0 if ticked == total else 0.0)
        self.every_label.setText(f"All {_counted(total, thing)}" if ticked == total else f"{ticked} of {_counted(total, thing)}")

    def _tick_all(self) -> None:
        if self._mode is DownloadMode.PHOTOS:
            self.grid.tick_all(self.every.isChecked())
            return
        state = Qt.CheckState.Checked if self.every.isChecked() else Qt.CheckState.Unchecked
        self.videos.blockSignals(True)
        for index in range(self.videos.topLevelItemCount()):
            row = self.videos.topLevelItem(index)
            if row.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                row.setCheckState(0, state)
        self.videos.blockSignals(False)
        self._count_videos()

    def _count_videos(self) -> None:
        if isinstance(self.info, PlaylistInfo):
            self._show_count(len(self._ticked()), len(self.info.selectable_videos), "video")
            self._show_total()
        self._sync_button()

    # ------------------------------------------------------------------ sizes

    def _length_in_list(self, video: VideoInfo) -> float:
        read = self._read.get(video.video_id)
        return video.duration or read and read.duration or 0.0

    def _size_in_list(self, video: VideoInfo) -> int | None:
        """What one video of the list will weigh, as far as that is known."""

        kind, choice, read = self._saving(), self.quality.value, self._read.get(video.video_id)
        if kind is DownloadMode.AUDIO and isinstance(choice, int):
            return estimate_audio_size_bytes(self._length_in_list(video), choice)
        if kind is DownloadMode.VIDEO and read is not None and isinstance(choice, PlaylistQuality):
            quality = nearest_quality(read.qualities, choice)
            preference = StreamPreference.SMALLER_FILE if self.smaller.isChecked() else StreamPreference.QUALITY
            return quality.size_for_preference(preference) if quality else None
        return None

    def _show_sizes(self) -> None:
        """Write the sizes into the list, and find out those that are missing."""

        if not isinstance(self.info, PlaylistInfo):
            return
        videos = {video.video_id: video for video in self.info.selectable_videos}
        self.videos.blockSignals(True)
        for index in range(self.videos.topLevelItemCount()):
            row = self.videos.topLevelItem(index)
            video = videos.get(row.data(0, Qt.ItemDataRole.UserRole))
            size = self._size_in_list(video) if video else None
            row.setText(2, format_size(size) if size else "")
            read = self._read.get(video.video_id) if video else None
            if read and not video.duration:
                row.setText(1, format_duration(read.duration))
        self.videos.blockSignals(False)
        self._show_total()
        if self._saving() is DownloadMode.VIDEO and self._state == "list":
            if self._size_reader is None:
                self._size_reader = SizeReader(self._engine, self._unread)
                self._size_reader.found.connect(self._on_video_read)
                self._size_reader.ended.connect(self._show_total)
            self._size_reader.go_on()

    def _unread(self) -> list[VideoInfo]:
        """Videos nobody has looked at, the ticked ones first."""

        if not isinstance(self.info, PlaylistInfo) or self._saving() is not DownloadMode.VIDEO:
            return []
        ticked = set(self._ticked())
        return sorted((video for video in self.info.selectable_videos if video.video_id not in self._read), key=lambda video: video.video_id not in ticked)

    def _on_video_read(self, video_id: str, read: VideoInfo) -> None:
        self._read[video_id] = read
        self._show_sizes()

    def _show_total(self) -> None:
        """The size of everything that is ticked.

        While some are still unknown they are taken to be like the others of
        the same length.
        """

        if not isinstance(self.info, PlaylistInfo):
            return
        ticked = set(self._ticked())
        videos = [video for video in self.info.selectable_videos if video.video_id in ticked]
        sizes = {video.video_id: size for video in videos if (size := self._size_in_list(video))}
        total = sum(sizes.values())
        text = format_size(total) if total else ""
        if total and len(sizes) < len(videos):
            lengths = {video.video_id: self._length_in_list(video) for video in videos}
            if all(lengths.values()):
                total *= sum(lengths.values()) / sum(lengths[video_id] for video_id in sizes)
            else:
                total *= len(videos) / len(sizes)
            text = f"about {format_size(total)}" if len(sizes) >= min(3, len(videos)) else f"{text} so far"
        elif self._saving() is DownloadMode.AUDIO and total:
            text = f"about {text}"
        reading = self._saving() is DownloadMode.VIDEO and self._size_reader is not None and self._size_reader.is_running
        self.total.setText(text or ("Getting the sizes" if videos and reading else ""))

    # ----------------------------------------------------------------- folder

    def _starting_folder(self) -> Path:
        stored = self._preferences.text(settings.DESTINATION).strip()
        if stored and Path(stored).is_dir():
            return Path(stored)
        downloads = Path.home() / "Downloads"
        return downloads if downloads.is_dir() else Path.home()

    def choose_folder(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        chosen = QFileDialog.getExistingDirectory(self, "Choose where to save", str(self.folder))
        if chosen:
            self.set_folder(Path(chosen))

    def set_folder(self, folder: Path) -> None:
        self.folder = folder
        self._preferences.put(settings.DESTINATION, str(folder))
        self._sync_folder()

    def _sync_folder(self) -> None:
        self.where.setText("" if self._compact else self.folder.name or str(self.folder))
        self.where.setToolTip(f"Saves to {self.folder}. Click to change.")
        self.where.setAccessibleName(f"Folder: {self.folder}")

    def set_compact(self, compact: bool) -> None:
        """Leave the words off two buttons, and the icons off the modes, when there is little room."""

        self._compact = compact
        for button in self.modes.values():
            button.set_compact(compact)
        self.more.setText("" if compact else "Options")
        self.more.setToolTip("Options" if compact else "")
        self.more.setAccessibleName("Options")
        self._sync_folder()

    # ------------------------------------------------------------------ start

    def _clip(self) -> Trim | None:
        """The part to keep.  Raises ValueError for times that make no sense."""

        texts = [edit.text().strip() for edit in (self.clip_start, self.clip_end)]
        if not any(texts):
            return None
        start, end = (parse_timestamp(text) if text else None for text in texts)
        duration = getattr(self.info, "duration", None)
        if (texts[0] and start is None) or (texts[1] and end is None) or (end is not None and end <= (start or 0)) or (duration and (start or 0) >= duration):
            raise ValueError
        return Trim(start or 0.0, end)

    def _sync_button(self) -> None:
        if not hasattr(self, "download"):
            return
        text, enabled = "Download", True
        if self._state == "batch":
            count = len(find_links(self.batch.toPlainText()))
            text, enabled = (f"Download {_counted(count, 'link')}" if count else "Download"), bool(count)
        elif self._state == "list":
            count = len(self._ticked())
            text, enabled = (f"Download {_counted(count, 'video')}" if count else "Download"), bool(count)
        elif self._mode is DownloadMode.PHOTOS and self._photo_count > 1:
            count = len(self.grid.ticked())
            text, enabled = (f"Download {_counted(count, 'photo')}" if count else "Download"), bool(count)
        elif isinstance(self.info, VideoInfo):
            enabled = not self.info.is_live and (self.quality.value is not None or self._saving() is DownloadMode.THUMBNAIL)
            try:
                self._clip()
                valid = True
            except ValueError:
                valid = enabled = False
            for edit in (self.clip_start, self.clip_end):
                if bool(edit.property("invalid")) == valid:
                    edit.setProperty("invalid", not valid)
                    edit.style().unpolish(edit)
                    edit.style().polish(edit)
        self.download.setText(text)
        self.download.setEnabled(enabled)

    def requests(self) -> list[AnyRequest]:
        """What pressing Download would start."""

        kind, choice = self._saving(), self.quality.value
        source, language = choice if kind is DownloadMode.SUBTITLES and choice else (SubtitleSource.MANUAL, "")
        shared: dict[str, Any] = {
            "output_dir": self.folder, "audio_bitrate": choice if kind is DownloadMode.AUDIO else None,
            "preference": StreamPreference.SMALLER_FILE if self.smaller.isChecked() else StreamPreference.QUALITY,
            "subtitle_format": self.subtitle_format.value, "subtitle_source": source, "embed_cover": self.cover.isChecked(),
        }
        quality = choice if kind is DownloadMode.VIDEO else None
        saved_as: dict[str, Any] = {}
        if kind is DownloadMode.PHOTOS:
            saved_as = {"photo_format": choice or PhotoFormat.ORIGINAL, "photo_side": self.side.value or 0, "photo_folder": self.together.isChecked()}
        if self._state == "batch":
            return [LinkDownloadRequest(url=url, media=kind, quality=quality, subtitle_language=language, **saved_as, **shared) for url in find_links(self.batch.toPlainText())]
        if isinstance(self.info, PlaylistInfo):
            # What was read for the sizes need not be read again.
            info = replace(self.info, videos=tuple(self._read.get(video.video_id, video) for video in self.info.videos))
            return [PlaylistDownloadRequest(url=self.info.normalized_url, info=info, quality=quality, media=PlaylistMedia(kind.value), selected_video_ids=self._ticked(), **shared)]
        if isinstance(self.info, VideoInfo):
            if kind is DownloadMode.PHOTOS and len(self.grid.ticked()) < self._photo_count:
                saved_as["photo_numbers"] = self.grid.ticked()
            return [DownloadRequest(
                url=self.info.normalized_url, mode=kind, info=self.info, quality=quality, subtitle_language=language, audio_track_id=self.track.value or "",
                keep_original_audio=self.original.isChecked(), trim=self._clip() if kind in {DownloadMode.VIDEO, DownloadMode.AUDIO} else None, **saved_as, **shared,
            )]
        return []

    def _start(self) -> None:
        requests = self.requests()
        if not requests:
            return
        self.ready.emit(requests)
        self.batch.clear()
        self.reset()

    def apply_colours(self, colours: Colours) -> None:
        set_role(self.message, "muted")
