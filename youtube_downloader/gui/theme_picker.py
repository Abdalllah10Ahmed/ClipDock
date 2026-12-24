"""The themes as small pictures of the window, so that nobody has to guess from a name."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QGridLayout, QSizePolicy, QWidget

from .style import M
from .themes import CHOICES, GLASS, SYSTEM, Colours, Theme, colour, every_theme, windows_is_dark
from .widgets import Themed

WIDEST, NARROWEST = 6, 3
_PICTURE, _NAME = 80, 24
# What shines through the glass in its picture.
_BEHIND_GLASS = ("#ff9a5a", "#e0569b", "#6a5cf0", "#2fb4e6")


def _sketch(painter: QPainter, area: QRectF, theme: Theme) -> None:
    """The window in a few strokes: sidebar, page, a card and its button."""

    c = theme.colours
    theme.paint(painter, area)
    painter.setPen(Qt.PenStyle.NoPen)
    side = area.width() * 0.27
    painter.setBrush(colour(c.selected))
    painter.drawRoundedRect(QRectF(area.x() + 5, area.y() + 17, side - 9, 9), min(4.5, c.radius / 2), min(4.5, c.radius / 2))
    for number, ink in enumerate((c.text, c.muted, c.muted)):
        painter.setBrush(colour(ink))
        painter.drawRoundedRect(QRectF(area.x() + 9, area.y() + 20 + number * 12, side - 19, 2.5), 1, 1)

    painter.setPen(QPen(colour(c.line), theme.line_width))
    painter.setBrush(colour(c.panel))
    painter.drawRoundedRect(QRectF(area.x() + side, area.y() + 9, area.width(), area.height() + 20), 6, 6)
    card = QRectF(area.x() + side + 9, area.y() + 19, area.width() - side - 18, area.height() - 30)
    corner = min(9.0, theme.card_radius / 2)
    painter.setBrush(colour(c.card))
    painter.drawRoundedRect(card, corner, corner)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(colour(c.field))
    painter.drawRoundedRect(QRectF(card.x() + 7, card.y() + 7, 20, 14), 3, 3)
    for number, (ink, share) in enumerate(((c.text, 1.0), (c.muted, 0.6))):
        painter.setBrush(colour(ink))
        painter.drawRoundedRect(QRectF(card.x() + 32, card.y() + 9 + number * 6, (card.width() - 40) * share, 2.5), 1, 1)
    button = QRectF(card.right() - 33, card.bottom() - 17, 26, 10)
    if c.accent_to:
        ramp = QLinearGradient(button.topLeft(), button.topRight())
        ramp.setColorAt(0, colour(c.accent))
        ramp.setColorAt(1, colour(c.accent_to))
        painter.setBrush(ramp)
    else:
        painter.setBrush(colour(c.accent))
    if theme.line_width > 1:
        painter.setPen(QPen(colour(c.line), 1))
    painter.drawRoundedRect(button, min(5, c.radius / 2), min(5, c.radius / 2))


class ThemeTile(QAbstractButton, Themed):
    """One theme: its picture and its name."""

    def __init__(self, choice: str, name: str) -> None:
        super().__init__()
        self.choice = choice
        self._colours: Colours | None = None
        self.setText(name)
        self.setAccessibleName(f"{name} theme")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(_PICTURE + _NAME)

    def sizeHint(self) -> QSize:
        return QSize(120, _PICTURE + _NAME)

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.update()

    def enterEvent(self, event: Any) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event: Any) -> None:
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event: Any) -> None:
        if self._colours is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(3, 3, self.width() - 6, _PICTURE - 6)
        shape = QPainterPath()
        shape.addRoundedRect(area, 9, 9)
        painter.save()
        painter.setClipPath(shape)
        self._picture(painter, area)
        painter.restore()

        chosen = self.isChecked()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ink = colour(self._colours.text if chosen or self.hasFocus() else self._colours.muted if self.underMouse() else self._colours.line)
        painter.setPen(QPen(ink, 2 if chosen or self.hasFocus() else 1))
        around = area.adjusted(-2, -2, 2, 2) if chosen or self.hasFocus() else area
        painter.drawRoundedRect(around, 11 if chosen else 9, 11 if chosen else 9)

        font = painter.font()
        font.setBold(chosen)
        painter.setFont(font)
        painter.setPen(colour(self._colours.text if chosen else self._colours.muted))
        painter.drawText(QRectF(0, _PICTURE, self.width(), _NAME), int(Qt.AlignmentFlag.AlignCenter), self.text())

    def _picture(self, painter: QPainter, area: QRectF) -> None:
        looks = {theme.id: theme for theme in every_theme()}
        if self.choice == SYSTEM:
            _sketch(painter, area, looks["light"])
            half = QPainterPath()
            half.addPolygon(QPolygonF([area.topRight(), area.bottomRight(), area.bottomLeft() + QPointF(area.width() * 0.3, 0), area.topLeft() + QPointF(area.width() * 0.7, 0)]))
            painter.setClipPath(half, Qt.ClipOperation.IntersectClip)
            _sketch(painter, area, looks["dark"])
        elif self.choice == GLASS:
            ramp = QLinearGradient(area.topLeft(), area.bottomRight())
            for position, stop in enumerate(_BEHIND_GLASS):
                ramp.setColorAt(position / (len(_BEHIND_GLASS) - 1), colour(stop))
            painter.fillRect(area, ramp)
            _sketch(painter, area, looks["glass-dark" if windows_is_dark() else "glass-light"])
        else:
            _sketch(painter, area, looks[self.choice])


class ThemePicker(QWidget):
    chosen = Signal(str)

    def __init__(self, choice: str) -> None:
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(M)
        self._columns = 0
        group = QButtonGroup(self)
        self.tiles: dict[str, ThemeTile] = {}
        for name, text in CHOICES:
            tile = ThemeTile(name, text)
            tile.setChecked(name == choice)
            tile.clicked.connect(lambda _checked=False, name=name: self.chosen.emit(name))
            group.addButton(tile)
            self.tiles[name] = tile
        self._arrange(WIDEST)

    @property
    def value(self) -> str:
        return next((name for name, tile in self.tiles.items() if tile.isChecked()), SYSTEM)

    def _arrange(self, columns: int) -> None:
        if columns == self._columns:
            return
        for column in range(self._columns):
            self._grid.setColumnStretch(column, 0)
        self._columns = columns
        for place, tile in enumerate(self.tiles.values()):
            self._grid.addWidget(tile, place // columns, place % columns)
        for column in range(columns):
            self._grid.setColumnStretch(column, 1)

    def minimumSizeHint(self) -> QSize:
        return QSize(NARROWEST * 100, super().minimumSizeHint().height())

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        # Rows without a gap at the end: twelve themes go into 6, 4 or 3 columns.
        self._arrange(next((columns for columns in (6, 4, 3) if self.width() / columns >= 118), NARROWEST))
