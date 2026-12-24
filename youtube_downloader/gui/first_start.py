"""What somebody sees who has just installed ClipDock: FFmpeg, and how it works."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..core.dependencies import FFMPEG_DOWNLOAD_BYTES, arrived_bytes
from ..core.models import ProgressEvent, format_size
from . import icons
from .style import L, M, S, XL
from .themes import Colours, colour
from .upkeep import COMING, MISSING, NEEDED, PAUSED, READY, TROUBLE
from .widgets import Button, ProgressLine, Themed, label

_WHY = "ClipDock uses FFmpeg to join video with sound and to make MP3s. It is free, and it only has to be downloaded once."
_READY_MS = 6000


class Sign(QWidget, Themed):
    """An icon on a round, quiet ground."""

    def __init__(self, icon: str, size: int = 44) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self._icon, self._tone = icon, "mark"
        self._colours: Colours | None = None

    def set_icon(self, icon: str, tone: str = "mark") -> None:
        self._icon, self._tone = icon, tone
        self.update()

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.update()

    def paintEvent(self, event: Any) -> None:
        if self._colours is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour(self._colours.selected))
        painter.drawEllipse(QRectF(self.rect()))
        size = self.width() * 9 // 20
        place = (self.width() - size) // 2
        painter.drawPixmap(place, place, icons.pixmap(self._icon, getattr(self._colours, self._tone), size, self.devicePixelRatioF()))


class SetupCard(QFrame):
    """The one thing ClipDock needs besides itself, from the offer to "ready"."""

    wanted = Signal()
    paused = Signal()

    def __init__(self, *, is_new: bool) -> None:
        super().__init__()
        self._is_new = is_new
        # Whether a download cannot start before FFmpeg is here.
        self._waiting = False
        self.state = ""
        self.setProperty("role", "card")
        row = QHBoxLayout(self)
        row.setContentsMargins(L, L, L, L)
        row.setSpacing(L)
        self.sign = Sign("download")
        row.addWidget(self.sign, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(S)
        self.title, self.text, self.numbers = label("", "strong"), label("", "muted", wrap=True), label("", "muted")
        self.bar = ProgressLine()
        for part in (self.title, self.text, self.bar, self.numbers):
            words.addWidget(part)
        row.addLayout(words, 1)
        self.later = Button("Later", "quiet", action=self.hide)
        self.pause = Button("Pause", action=self.paused.emit)
        self.go = Button("", "primary", action=self.wanted.emit)
        for button in (self.later, self.pause, self.go):
            row.addWidget(button)
        self._farewell = QTimer(self)
        self._farewell.setSingleShot(True)
        self._farewell.setInterval(_READY_MS)
        self._farewell.timeout.connect(self.hide)
        self.hide()

    def set_waiting(self, waiting: bool) -> None:
        """While a download waits, this card is what it waits for, so it stays."""

        if waiting != self._waiting:
            self._waiting = waiting
            self._offer_later()
            if self.state == NEEDED and not waiting:
                self.hide()

    def _offer_later(self) -> None:
        self.later.setVisible(self.state not in {COMING, READY} and not self._waiting)

    def show_state(self, state: str, detail: Any = None) -> None:
        self.state = state
        here = arrived_bytes() if state in {MISSING, NEEDED, PAUSED, TROUBLE} else 0
        whole = f"{FFMPEG_DOWNLOAD_BYTES / 1024**2:.0f} MB"
        titles = {
            MISSING: "One thing before your first download" if self._is_new else "FFmpeg is missing",
            NEEDED: "Your download is waiting for FFmpeg",
            COMING: "Downloading FFmpeg",
            PAUSED: "FFmpeg is paused",
            TROUBLE: "FFmpeg could not be downloaded",
            READY: "ClipDock is ready",
        }
        texts = {COMING: "You can already paste links. What needs FFmpeg starts as soon as it is here.", TROUBLE: detail, READY: "FFmpeg is installed, and what was waiting for it has started." if detail else "FFmpeg is installed. Paste a link to begin."}
        self.title.setText(titles[state])
        self.text.setText(texts.get(state, _WHY))
        percent, numbers = here * 100 / FFMPEG_DOWNLOAD_BYTES, f"{format_size(here)} of {format_size(FFMPEG_DOWNLOAD_BYTES)} are here already" if here else ""
        if state == COMING:
            percent, numbers = self._progress(detail)
        self.bar.set_percent(percent, quiet=state != COMING)
        self.bar.setVisible(bool(here) or state == COMING)
        self.numbers.setText(numbers)
        self.numbers.setVisible(bool(numbers))
        self.sign.set_icon({TROUBLE: "failed", READY: "done"}.get(state, "download"), {TROUBLE: "danger", READY: "success"}.get(state, "mark"))
        self.go.setText("Try again" if state == TROUBLE else "Continue" if here else f"Download {whole}")
        self.go.setVisible(state not in {COMING, READY})
        self._offer_later()
        self.pause.setVisible(state == COMING)
        self.show()
        if state == READY:
            self._farewell.start()
        else:
            self._farewell.stop()

    @staticmethod
    def _progress(event: ProgressEvent) -> tuple[float | None, str]:
        parts = [f"{event.percent:.0f}%" if event.percent is not None else "", f"{format_size(event.done)} of {format_size(event.size)}" if event.size else "", event.speed or "", event.eta or ""]
        said = event.message if event.message != "Downloading FFmpeg" else ""
        return event.percent, " \u00b7 ".join(part for part in (said, *parts) if part)


class FirstSteps(QWidget):
    """How it works, for as long as nothing has been downloaded."""

    set_up_button = Signal()

    STEPS = (
        ("link", "Copy a link", "To a video, a song, a photo post or a whole playlist."),
        ("paste", "Paste it here", "Press Ctrl+V anywhere in this window."),
        ("download", "Press Download", "ClipDock has already picked a good quality. Change it if you like."),
        ("browser", "Even quicker", "A button in your browser sends the page you are on to ClipDock."),
    )

    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(L)
        column.addWidget(label("How it works", "heading"))
        for icon, title, text in self.STEPS:
            row = QHBoxLayout()
            row.setSpacing(M)
            row.addWidget(Sign(icon, 36))
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(label(title, "strong"))
            words.addWidget(label(text, "muted", wrap=True))
            row.addLayout(words, 1)
            if icon == "browser":
                row.addSpacing(XL)
                row.addWidget(Button("Set up", action=self.set_up_button.emit))
            column.addLayout(row)
