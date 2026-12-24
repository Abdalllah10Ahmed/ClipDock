"""The list of downloads: one card each."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFrame, QHBoxLayout, QMenu, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core import history
from ..core.errors import ACTION_INSTALL_FFMPEG, ACTION_RETRY, ACTION_SIGN_IN, ACTION_UPDATE_ENGINE
from ..core.history import CANCELLED, COMPLETE, FAILED, INTERRUPTED, PARTIAL, PAUSED, QUEUED, RUNNING, Record
from ..core.models import format_duration, format_size
from . import pictures
from .downloads import Downloads, Job
from .style import L, M, S, XS
from .themes import Colours
from .widgets import Button, ElidedLabel, IconButton, ProgressLine, Themed, Thumbnail, apply_colours, label, set_role

PAGE = 40
# Downloads that save several files, one after another.
_SEVERAL = {"playlist", "photos"}
MODE_ICONS = {"video": "video", "audio": "audio", "photos": "photos", "thumbnail": "thumbnail", "subtitles": "subtitles", "playlist": "playlist"}
_FIXES = {
    ACTION_RETRY: "Try again", ACTION_SIGN_IN: "Sign in", ACTION_UPDATE_ENGINE: "Update and try again", ACTION_INSTALL_FFMPEG: "Install FFmpeg",
}

FILTERS: dict[str, tuple[str, frozenset[str]]] = {
    "all": ("All downloads", frozenset()),
    "active": ("In progress", frozenset({QUEUED, RUNNING, PAUSED, INTERRUPTED})),
    "done": ("Finished", frozenset({COMPLETE})),
    "failed": ("Needs attention", frozenset({FAILED, PARTIAL})),
}


def _size_on_disk(paths: list[Path]) -> int:
    total = 0
    for path in paths:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def progress_text(record: Record) -> list[str]:
    """How far a download is, such as "43%" and "120 MB of 280 MB"."""

    percent = f"{record.percent:.0f}%" if record.percent else ""
    size = f" of {'' if record.exact else 'about '}{format_size(record.size)}" if record.size > record.done else ""
    arrived = f"{format_size(record.done)}{size}" if record.done else ""
    if record.mode == "playlist":
        # The bytes are those of one video, the percentage is for all of them.
        return [part for part in (arrived if record.state == RUNNING else percent,) if part]
    if record.mode == "photos" and record.total > 1:
        return [part for part in (percent,) if part]
    return [part for part in (percent, arrived) if part]


def status_text(job: Job) -> str:
    """The second line of a card."""

    record = job.record
    where = [part for part in (record.site, record.detail) if part]
    if job.state == RUNNING:
        again = "started again, this site cannot continue" if job.restarted else ""
        message = "" if job.message == "Downloading" and record.percent else job.message
        return " \u00b7 ".join(part for part in (*where, message, *progress_text(record), job.speed, job.eta, again) if part)
    if job.state == QUEUED:
        return " \u00b7 ".join([*where, "Waiting", *progress_text(record)])
    if job.state in {PAUSED, INTERRUPTED}:
        saved = f"{len(record.files)} of {record.total} saved" if record.mode in _SEVERAL and record.total > 1 else ""
        return " \u00b7 ".join(part for part in (*where, "Paused" if job.state == PAUSED else "Stopped when ClipDock closed", saved, *progress_text(record)) if part)
    if job.state == CANCELLED:
        return " \u00b7 ".join([*where, "Cancelled"])
    if job.state == PARTIAL and record.mode == "photos":
        return record.reason or "Some photos could not be saved."
    if job.state == PARTIAL and record.mode == "playlist":
        return f"{len(record.files)} of {record.total} saved \u00b7 {record.reason or 'open the list to see why'}"
    if job.state in {FAILED, PARTIAL}:
        return record.reason or "It could not be saved."
    size = _size_on_disk(record.files)
    count = f"{len(record.files)} {'photos' if record.mode == 'photos' else 'files'}" if len(record.files) > 1 else ""
    return " \u00b7 ".join(part for part in (*where, count, format_size(size) if size else "The file was moved or deleted") if part)


class JobCard(QFrame, Themed):
    # What was asked for, and the download it is about.
    asked = Signal(str, str)

    def __init__(self, job: Job) -> None:
        super().__init__()
        self.job = job
        self._colours: Colours | None = None
        self.setProperty("role", "card")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda position: self._menu(self.mapToGlobal(position)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(M, M, M, M)
        outer.setSpacing(S)
        row = QHBoxLayout()
        row.setSpacing(M)
        outer.addLayout(row)
        self.picture = Thumbnail(96, 54, MODE_ICONS.get(job.record.mode, "video"))
        row.addWidget(self.picture)
        texts = QVBoxLayout()
        texts.setSpacing(XS)
        texts.addStretch(1)
        self.title = ElidedLabel(role="strong")
        self.status = ElidedLabel(role="muted")
        self.bar = ProgressLine()
        texts.addWidget(self.title)
        texts.addWidget(self.status)
        texts.addWidget(self.bar)
        texts.addStretch(1)
        row.addLayout(texts, 1)

        self.fix = Button("", action=lambda: self._ask("fix"))
        self.details = IconButton("down", "Show the videos", self._toggle_details)
        self.play = IconButton("play", "Open the file", lambda: self._ask("open"))
        self.folder = IconButton("folder", "Show in folder", lambda: self._ask("folder"))
        self.pause = IconButton("pause", "Pause", lambda: self._ask("pause"))
        self.resume = IconButton("play", "Continue", lambda: self._ask("resume"))
        self.stop = IconButton("close", "Cancel", lambda: self._ask("cancel"))
        self.more = IconButton("more", "More", lambda: self._menu(self.more.mapToGlobal(QPoint(0, self.more.height()))))
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        for button in (self.fix, self.details, self.play, self.folder, self.pause, self.resume, self.stop, self.more):
            buttons.addWidget(button)
        row.addLayout(buttons)

        self.items = QTreeWidget()
        self.items.setHeaderHidden(True)
        self.items.setColumnCount(2)
        self.items.setRootIsDecorated(False)
        self.items.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.items.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.items.setMaximumHeight(220)
        self.items.hide()
        outer.addWidget(self.items)
        self.picture.set_picture(pictures.stored(job.record.id))
        self.refresh()

    def _ask(self, verb: str) -> None:
        self.asked.emit(verb, self.job.record.id)

    def set_picture(self, picture: QImage) -> None:
        self.picture.set_picture(picture)

    def refresh(self) -> None:
        job, record, state = self.job, self.job.record, self.job.state
        self.title.setText(record.title)
        self.status.setText(status_text(job))
        set_role(self.status, "danger" if state == FAILED else "muted")
        self.picture.set_icon(MODE_ICONS.get(record.mode, "video"))
        several = record.mode in _SEVERAL and record.total > 1
        self.picture.set_badge(f"{record.total}" if several or record.mode == "playlist" else "" if record.mode == "photos" else format_duration(record.duration))
        paused = state in {PAUSED, INTERRUPTED}
        self.bar.setVisible(state in {RUNNING, QUEUED} or paused and bool(record.percent))
        # The moving bar is for work whose end nobody knows.
        self.bar.set_percent(record.percent or (None if state == RUNNING else 0.0), quiet=paused)
        self.pause.setVisible(state == RUNNING)
        self.stop.setVisible(state in {RUNNING, QUEUED})
        self.resume.setVisible(state in {PAUSED, INTERRUPTED})
        exists = bool(record.files) and state not in {RUNNING, QUEUED}
        self.play.setVisible(exists and record.mode != "playlist" and record.mode != "subtitles")
        self.folder.setVisible(exists)
        fix = _FIXES.get(record.action, "Try again" if state == PARTIAL else "") if state in {FAILED, PARTIAL} else ""
        self.fix.setText(fix)
        self.fix.setVisible(bool(fix))
        self.more.setVisible(state not in {RUNNING, QUEUED})
        self.details.setVisible(record.mode == "playlist" and bool(record.items))
        if self.items.isVisible():
            self._fill_details()

    def _toggle_details(self) -> None:
        show = not self.items.isVisible()
        self.details.set_meaning("down" if not show else "close", "Show the videos" if not show else "Hide the videos")
        self.items.setVisible(show)
        if show:
            self._fill_details()

    def _fill_details(self) -> None:
        items = self.job.record.items
        if self.items.topLevelItemCount() == len(items):
            return
        self.items.clear()
        for item in items:
            saved = item.get("state") == history.SAVED_ITEM
            row = QTreeWidgetItem([str(item.get("title") or ""), "Saved" if saved else str(item.get("reason") or "Not saved")])
            row.setToolTip(1, row.text(1))
            self.items.addTopLevelItem(row)
        self.items.setColumnWidth(0, max(200, self.items.width() // 2))
        self.items.scrollToBottom()

    def _menu(self, position: QPoint) -> None:
        record, state = self.job.record, self.job.state
        menu = QMenu(self)
        if record.files:
            menu.addAction("Open file", lambda: self._ask("open"))
            menu.addAction("Show in folder", lambda: self._ask("folder"))
            menu.addSeparator()
        menu.addAction("Open the web page", lambda: self._ask("page"))
        menu.addAction("Copy link", lambda: self._ask("copy"))
        if not self.job.active:
            menu.addAction("Download again" if state == COMPLETE else "Try again", lambda: self._ask("resume" if state != COMPLETE else "again"))
            menu.addSeparator()
            menu.addAction("Remove from list", lambda: self._ask("remove"))
        menu.exec(position)

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours


class DownloadList(QWidget):
    """Every card, newest first, narrowed by the sidebar's choice."""

    asked = Signal(str, str)

    def __init__(self, downloads: Downloads) -> None:
        super().__init__()
        self._downloads = downloads
        self._filter = "all"
        self._shown = PAGE
        self._beside_card = False
        self._colours: Colours | None = None
        self.cards: dict[str, JobCard] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S)
        head = QHBoxLayout()
        self.heading = label("All downloads", "heading")
        self.clear = Button("Clear finished", "quiet", action=downloads.clear_finished)
        head.addWidget(self.heading)
        head.addStretch(1)
        head.addWidget(self.clear)
        layout.addLayout(head)
        self._column = QVBoxLayout()
        self._column.setSpacing(S)
        layout.addLayout(self._column)
        self.empty = label("", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setContentsMargins(0, L * 2, 0, L * 2)
        layout.addWidget(self.empty)
        self.older = Button("Show older downloads", "quiet", action=self._show_older)
        layout.addWidget(self.older, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        downloads.added.connect(lambda _job: self.rebuild())
        downloads.changed.connect(self._on_changed)
        downloads.removed.connect(self._on_removed)

    def _wanted(self) -> list[Job]:
        states = FILTERS[self._filter][1]
        return [job for job in reversed(self._downloads.jobs.values()) if not states or job.state in states]

    def show_only(self, choice: str) -> None:
        self._filter, self._shown = choice, PAGE
        self.heading.setText(FILTERS[choice][0])
        self.rebuild()

    def _show_older(self) -> None:
        self._shown += PAGE
        self.rebuild()

    def rebuild(self) -> None:
        wanted = self._wanted()
        shown = wanted[: self._shown]
        ids = [job.record.id for job in shown]
        for job_id in [job_id for job_id in self.cards if job_id not in ids]:
            card = self.cards.pop(job_id)
            self._column.removeWidget(card)
            card.hide()
            card.deleteLater()
        for position, job in enumerate(shown):
            card = self.cards.get(job.record.id)
            if card is None:
                card = JobCard(job)
                card.asked.connect(self.asked)
                self.cards[job.record.id] = card
                if self._colours is not None:
                    apply_colours(card, self._colours)
            if self._column.indexOf(card) != position:
                self._column.insertWidget(position, card)
        self.older.setVisible(len(wanted) > len(shown))
        self.empty.setText("Paste a link above to save your first video." if not self._downloads.jobs else "Nothing here.")
        self.clear.setVisible(any(job.state in {COMPLETE, CANCELLED} for job in shown))
        self._sync_empty()

    def _sync_empty(self) -> None:
        """An empty list has nothing to add while a link's card is open."""

        quiet = self._beside_card and self._filter == "all" and not self._downloads.jobs
        self.heading.setVisible(not quiet)
        self.empty.setVisible(not self.cards and not quiet)

    def set_beside_card(self, beside: bool) -> None:
        self._beside_card = beside
        self._sync_empty()

    def _on_changed(self, job: Job) -> None:
        card = self.cards.get(job.record.id)
        states = FILTERS[self._filter][1]
        if (card is None) == (not states or job.state in states) or (card is not None and not job.active):
            self.rebuild()
            card = self.cards.get(job.record.id)
        if card is not None:
            card.refresh()

    def _on_removed(self, job_id: str) -> None:
        pictures.forget(job_id)
        self.rebuild()

    def set_colours(self, colours: Colours) -> None:
        self._colours = colours
