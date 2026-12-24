"""The photos of a post, side by side, to choose from."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from ..core.models import Photo, format_size
from . import icons, pictures
from .themes import Colours, colour
from .widgets import Themed

# How wide one photo is at least, and how many rows are seen without scrolling.
TILE, ROWS = 122, 2
GAP = 8
_SCROLL_BAR = 10
AT_ONCE = 4


def about(photo: Photo) -> str:
    """The size of a photo, such as "1440 \u00d7 1800 \u00b7 226 KB"."""

    return " \u00b7 ".join(part for part in (photo.dimensions, format_size(photo.size) if photo.size else "") if part)


class PhotoGrid(QListWidget, Themed):
    """Every photo can be ticked by a click on it, or with the space bar."""

    ticks_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._colours: Colours | None = None
        self._photos: tuple[Photo, ...] = ()
        self._referer = ""
        # Small pictures by number, and the numbers that were asked for.
        self.pictures: dict[int, QImage] = {}
        self._asked: set[int] = set()
        self._loading = 0
        # Answers for photos that have been replaced are not used.
        self._turn = 0
        self.setAccessibleName("Photos in this post")
        self.setProperty("role", "photos")
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.setItemDelegate(_Tile(self))
        self.itemClicked.connect(self._turn_tick)
        self.verticalScrollBar().valueChanged.connect(lambda _value: self._load())

    # ---------------------------------------------------------------- content

    def show_photos(self, photos: tuple[Photo, ...], referer: str) -> None:
        self._turn += 1
        self._photos, self._referer = photos, referer
        self.pictures, self._asked, self._loading = {}, set(), 0
        self.clear()
        for number, photo in enumerate(photos):
            item = QListWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked)
            self.addItem(item)
            self._describe(number, photo)
        self._arrange()

    def update_photos(self, photos: tuple[Photo, ...]) -> None:
        """The same photos, with what has been found out about them since."""

        if len(photos) == self.count():
            self._photos = photos
            for number, photo in enumerate(photos):
                self._describe(number, photo)

    def _describe(self, number: int, photo: Photo) -> None:
        item = self.item(number)
        words = [f"Photo {number + 1}", about(photo), photo.name]
        item.setText(", ".join(word for word in words if word))
        item.setToolTip("\n".join(word for word in words if word))

    def size_of(self, number: int) -> str:
        return self._photos[number].dimensions

    # ------------------------------------------------------------------ ticks

    def _turn_tick(self, item: QListWidgetItem) -> None:
        item.setCheckState(Qt.CheckState.Unchecked if item.checkState() is Qt.CheckState.Checked else Qt.CheckState.Checked)
        self.ticks_changed.emit()

    def ticked(self) -> tuple[int, ...]:
        return tuple(number for number in range(self.count()) if self.item(number).checkState() is Qt.CheckState.Checked)

    def tick_all(self, on: bool) -> None:
        for number in range(self.count()):
            self.item(number).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        self.ticks_changed.emit()

    def keyPressEvent(self, event: Any) -> None:
        if event.key() in {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter} and self.currentItem() is not None:
            self._turn_tick(self.currentItem())
        else:
            super().keyPressEvent(event)

    # ----------------------------------------------------------------- layout

    def _arrange(self) -> None:
        """Fill the width with whole photos, and show two rows and a bit."""

        for scrolls in (False, True):
            room = self.width() - 2 * self.frameWidth() - (_SCROLL_BAR if scrolls else 0) - 1
            columns = max(3, room // TILE)
            pitch = max(60, room // columns)
            rows = -(-self.count() // columns) or 1
            if rows <= ROWS:
                break
        # Decided here, because Qt would take room for a bar to see whether it needs one.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn if scrolls else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        if self.gridSize().width() != pitch:
            self.setGridSize(QSize(pitch, pitch))
        self.setFixedHeight(int(min(rows, ROWS + 0.3) * pitch) + 2 * self.frameWidth() + GAP)
        self._load()

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._arrange()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._arrange()

    # --------------------------------------------------------------- pictures

    def _load(self) -> None:
        """Fetch the small versions of the photos that can be seen, a few at a time."""

        if not self.isVisible():
            return
        seen = self.viewport().rect().adjusted(0, 0, 0, self.gridSize().height())
        for number, photo in enumerate(self._photos):
            if self._loading >= AT_ONCE:
                return
            if number not in self._asked and self.visualItemRect(self.item(number)).intersects(seen):
                self._asked.add(number)
                self._loading += 1
                turn = self._turn
                pictures.fetch(
                    photo.preview or photo.url, self._referer,
                    lambda picture, number=number, turn=turn: turn == self._turn and self._keep(number, picture),
                    lambda turn=turn: turn == self._turn and self._go_on(),
                )

    def _keep(self, number: int, picture: QImage) -> None:
        self.pictures[number] = picture
        self.viewport().update()

    def _go_on(self) -> None:
        self._loading -= 1
        self._load()

    # ------------------------------------------------------------------ looks

    @property
    def colours(self) -> Colours | None:
        return self._colours

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.viewport().update()


class _Tile(QStyledItemDelegate):
    """One photo with its tick."""

    def __init__(self, grid: PhotoGrid) -> None:
        super().__init__(grid)
        self._grid = grid

    def sizeHint(self, option: Any, index: Any) -> QSize:
        return self._grid.gridSize()

    def editorEvent(self, event: QEvent, model: Any, option: Any, index: Any) -> bool:
        return False  # the whole photo is the tick box, not a corner of it

    def paint(self, painter: QPainter, option: Any, index: Any) -> None:
        colours = self._grid.colours
        if colours is None:
            return
        number = index.row()
        ticked = self._grid.item(number).checkState() is Qt.CheckState.Checked
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        tile = QRectF(option.rect).adjusted(GAP / 2, GAP / 2, -GAP / 2, -GAP / 2)
        shape = QPainterPath()
        shape.addRoundedRect(tile, 8, 8)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillPath(shape, colour(colours.hover))
        painter.setClipPath(shape)
        painter.setOpacity(1.0 if ticked else 0.4)
        self._picture(painter, tile, self._grid.pictures.get(number), colours)
        painter.setOpacity(1.0)
        if hovered:
            painter.fillRect(tile, QColor(255, 255, 255, 26))
            self._words(painter, tile, self._grid.size_of(number))
        painter.setClipping(False)
        self._tick(painter, tile, ticked, colours)
        if option.state & QStyle.StateFlag.State_HasFocus and self._grid.hasFocus():
            painter.setPen(QPen(colour(colours.text), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(tile, 8, 8)
        painter.restore()

    def _picture(self, painter: QPainter, tile: QRectF, picture: QImage | None, colours: Colours) -> None:
        if picture is None:
            size = 24
            painter.drawPixmap(int(tile.center().x() - size / 2), int(tile.center().y() - size / 2), icons.pixmap("thumbnail", colours.muted, size, self._grid.devicePixelRatioF()))
            return
        side = min(picture.width(), picture.height())
        painter.drawImage(tile, picture, QRectF((picture.width() - side) / 2, (picture.height() - side) / 2, side, side))

    @staticmethod
    def _words(painter: QPainter, tile: QRectF, text: str) -> None:
        if not text:
            return
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        box = QRectF(tile.x() + 6, tile.bottom() - 23, painter.fontMetrics().horizontalAdvance(text) + 10, 17)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 185))
        painter.drawRoundedRect(box, 4, 4)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

    def _tick(self, painter: QPainter, tile: QRectF, ticked: bool, colours: Colours) -> None:
        mark = QRectF(tile.right() - 27, tile.y() + 7, 20, 20)
        painter.setPen(QPen(QColor(255, 255, 255, 235), 1.5))
        painter.setBrush(colour(colours.accent) if ticked else QColor(0, 0, 0, 90))
        painter.drawEllipse(mark)
        if ticked:
            painter.drawPixmap(mark.toRect().adjusted(4, 4, -4, -4), icons.pixmap("check", colours.on_accent, 12, 3.0))
