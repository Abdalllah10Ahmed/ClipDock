"""Small controls the window is built from."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPropertyAnimation, QRectF, QSize, Qt, QTimer, QVariantAnimation, Property, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionButton, QStyleOptionViewItem, QStylePainter,
    QToolButton, QTreeWidget, QTreeWidgetItem, QWidget,
)

from . import frame, icons
from .themes import Colours, colour


class Themed:
    """Something that paints itself and has to be told the colours."""

    def apply_colours(self, colours: Colours) -> None:
        raise NotImplementedError


def label(text: str = "", role: str = "", *, wrap: bool = False) -> QLabel:
    result = QLabel(text)
    if role:
        result.setProperty("role", role)
    result.setWordWrap(wrap)
    result.setTextFormat(Qt.TextFormat.PlainText)
    return result


def set_role(widget: QWidget, role: str) -> None:
    """Change a widget's look after it has been shown."""

    if widget.property("role") != role:
        widget.setProperty("role", role)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def line() -> QFrame:
    result = QFrame()
    result.setProperty("role", "line")
    return result


class SoftHover:
    """A trace of light under the mouse that fades in, and out again."""

    _lit = 0.0
    _fade: QVariantAnimation | None = None
    _light_ink = ""
    _light_radius = 8

    def _light(self, on: bool) -> None:
        if self._fade is None:
            self._fade = QVariantAnimation(self)  # type: ignore[arg-type]
            self._fade.setDuration(140)
            self._fade.valueChanged.connect(self._set_light)
        self._fade.stop()
        self._fade.setStartValue(self._lit)
        self._fade.setEndValue(1.0 if on else 0.0)
        self._fade.start()

    def _set_light(self, value: float) -> None:
        self._lit = value
        self.update()  # type: ignore[attr-defined]

    def enterEvent(self, event: Any) -> None:
        super().enterEvent(event)  # type: ignore[misc]
        self._light(True)

    def leaveEvent(self, event: Any) -> None:
        super().leaveEvent(event)  # type: ignore[misc]
        self._light(False)

    def hideEvent(self, event: Any) -> None:
        # Something that is taken away does not hear that the mouse has left.
        super().hideEvent(event)  # type: ignore[misc]
        if self._fade is not None:
            self._fade.stop()
        self._lit = 0.0

    def paint_light(self, *, pressed: bool = False) -> None:
        if not self._light_ink or not self.isEnabled() or not (self._lit or pressed):  # type: ignore[attr-defined]
            return
        painter = QPainter(self)  # type: ignore[call-overload]
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = colour(self._light_ink)
        ink.setAlphaF(ink.alphaF() * (1.8 if pressed else self._lit))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        radius = min(self._light_radius, self.height() / 2)  # type: ignore[attr-defined]
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)  # type: ignore[attr-defined]


class Button(SoftHover, QPushButton, Themed):
    def __init__(self, text: str, role: str = "", icon: str = "", action: Callable[[], object] | None = None) -> None:
        super().__init__()
        self._icon = icon
        self.setText(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # The ring is for people using the keyboard; a click should not leave one.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        if role:
            self.setProperty("role", role)
        if action is not None:
            self.clicked.connect(lambda: action())

    def setText(self, text: str) -> None:
        # Qt puts the icon right against the words.
        super().setText(f" {text}" if self._icon and text else text)

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        self.paint_light(pressed=self.isDown())

    def apply_colours(self, colours: Colours) -> None:
        self._light_ink, self._light_radius = colours.hover, colours.radius
        if self._icon:
            primary = self.property("role") == "primary"
            self.setIcon(icons.icon(self._icon, colours.on_accent if primary else colours.muted, colours.muted, checked=colours.mark if self.isCheckable() else None))
            self.setIconSize(QSize(18, 18))


class ElidedButton(Button):
    """A button whose words give way when there is little room."""

    def __init__(self, text: str, role: str = "", icon: str = "", action: Callable[[], object] | None = None) -> None:
        super().__init__(text, role, icon, action)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(min(hint.width(), 200), hint.height())

    def minimumSizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(min(hint.width(), 72), hint.height())

    def paintEvent(self, event: Any) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        missing = super().sizeHint().width() - self.width()
        if missing > 0:
            room = self.fontMetrics().horizontalAdvance(self.text()) - missing
            option.text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideMiddle, room)
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, option)
        self.paint_light(pressed=self.isDown())


class IconButton(SoftHover, QToolButton, Themed):
    """A picture-only button.  Its name is the tooltip and is read aloud."""

    def __init__(self, icon: str, name: str, action: Callable[[], object] | None = None) -> None:
        super().__init__()
        self._icon = icon
        self._colours: Colours | None = None
        self.setProperty("role", "icon")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_meaning(icon, name)
        if action is not None:
            self.clicked.connect(lambda: action())

    def set_meaning(self, icon: str, name: str) -> None:
        self.setToolTip(name)
        self.setAccessibleName(name)
        if icon != self._icon:
            self._icon = icon
            if self._colours is not None:
                self.apply_colours(self._colours)

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        self.paint_light(pressed=self.isDown())

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self._light_ink, self._light_radius = colours.hover, min(colours.radius, 16)
        self.setIcon(icons.icon(self._icon, colours.muted, colours.faint))
        self.setIconSize(QSize(18, 18))


class ModeButton(SoftHover, QToolButton, Themed):
    def __init__(self, icon: str, text: str) -> None:
        super().__init__()
        self._icon, self._name = icon, text
        self.setText(f" {text}")
        self.setCheckable(True)
        self.setProperty("role", "mode")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        self.paint_light(pressed=self.isDown())

    def apply_colours(self, colours: Colours) -> None:
        self._light_ink, self._light_radius = colours.hover, colours.radius
        self.setIcon(icons.icon(self._icon, colours.muted, colours.faint, checked=colours.mark))
        self.setIconSize(QSize(17, 17))

    def set_compact(self, compact: bool) -> None:
        """Leave the icon out where there is only room for the word."""

        self.setText(self._name if compact else f" {self._name}")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly if compact else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)


class _Option(QStyledItemDelegate):
    """One line of an open list: words, and a tick at the one that is chosen."""

    def __init__(self, picker: "Picker") -> None:
        super().__init__(picker)
        self._picker = picker

    def sizeHint(self, option: Any, index: Any) -> QSize:
        return QSize(option.fontMetrics.horizontalAdvance(str(index.data() or "")) + 44, 34)

    def paint(self, painter: QPainter, option: Any, index: Any) -> None:
        colours = self._picker.colours
        if colours is None:
            return
        line = QRectF(option.rect).adjusted(0, 1, 0, -1)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour(colours.hover))
            painter.drawRoundedRect(line, 6, 6)
        chosen = index.row() == self._picker.currentIndex()
        painter.setPen(colour(colours.text))
        painter.setFont(self._picker.font())
        words = option.fontMetrics.elidedText(str(index.data() or ""), Qt.TextElideMode.ElideRight, int(line.width()) - 40)
        painter.drawText(line.adjusted(10, 0, -30, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), words)
        if chosen:
            painter.drawPixmap(int(line.right()) - 25, int(line.center().y()) - 8, icons.pixmap("check", colours.text, 16, self._picker.devicePixelRatioF()))
        painter.restore()


class Picker(SoftHover, QComboBox, Themed):
    """A list that ignores the mouse wheel, so scrolling never changes it."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Reached with the Tab key.  A click opens it and leaves nothing behind.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.setMaxVisibleItems(12)
        self.setItemDelegate(_Option(self))
        self.view().window().setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, False)
        self.colours: Colours | None = None
        # Kept here because Qt would turn enums and tuples into plain text.
        self._values: list[Any] = []

    def fill(self, entries: list[tuple[str, Any]], select: Any = None) -> None:
        self.blockSignals(True)
        self.clear()
        self._values = [value for _, value in entries]
        self.addItems([text for text, _ in entries])
        self.setCurrentIndex(self._values.index(select) if select in self._values else 0 if entries else -1)
        self.blockSignals(False)

    def minimumSizeHint(self) -> QSize:
        # Qt never works its own answer out again when the entries change.
        return self.sizeHint()

    @property
    def value(self) -> Any:
        index = self.currentIndex()
        return self._values[index] if 0 <= index < len(self._values) else None

    def wheelEvent(self, event: Any) -> None:
        event.ignore()

    def showPopup(self) -> None:
        super().showPopup()
        if self.colours is not None:
            frame.dress_popup(self.view().window(), self.colours)

    def apply_colours(self, colours: Colours) -> None:
        self.colours = colours
        self._light_ink, self._light_radius = colours.hover, colours.radius
        self.update()

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        self.paint_light()
        if self.colours is not None:
            painter = QPainter(self)
            painter.drawPixmap(self.width() - 26, (self.height() - 16) // 2, icons.pixmap("down", self.colours.muted, 16, self.devicePixelRatioF()))


class Menu(QMenu):
    """A menu with the corners Windows gives its own."""

    def __init__(self, parent: QWidget, colours: Colours | None) -> None:
        super().__init__(parent)
        self._colours = colours

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if self._colours is not None:
            frame.dress_popup(self, self._colours)


class Switch(QCheckBox, Themed):
    """An on/off setting."""

    def __init__(self, name: str = "", checked: bool = False) -> None:
        super().__init__()
        self._colours: Colours | None = None
        self._position = 1.0 if checked else 0.0
        self.setChecked(checked)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(38, 22)
        self._slide = QPropertyAnimation(self, b"position", self)
        self._slide.setDuration(120)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on: bool) -> None:
        self._slide.stop()
        if not self.isVisible():
            self._set_position(1.0 if on else 0.0)
            return
        self._slide.setEndValue(1.0 if on else 0.0)
        self._slide.start()

    def _get_position(self) -> float:
        return self._position

    def _set_position(self, value: float) -> None:
        self._position = value
        self.update()

    position = Property(float, _get_position, _set_position)

    def hitButton(self, position: Any) -> bool:
        return self.rect().contains(position)

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.update()

    def paintEvent(self, event: Any) -> None:
        if self._colours is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, self.width() - 2, self.height() - 2)
        painter.setPen(Qt.PenStyle.NoPen)
        muted = QColor(colour(self._colours.muted))
        muted.setAlphaF(0.45)
        painter.setBrush(colour(self._colours.accent) if self.isChecked() else muted)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        if self.hasFocus():
            painter.setPen(colour(self._colours.text))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
            painter.setPen(Qt.PenStyle.NoPen)
        size = track.height() - 6
        # White on white would be no knob at all.
        painter.setBrush(colour(self._colours.on_accent) if self.isChecked() else QColor("#ffffff"))
        painter.drawEllipse(QRectF(track.x() + 3 + self._position * (track.width() - size - 6), track.y() + 3, size, size))


class ElidedLabel(QLabel):
    """One line that ends in "..." instead of widening the window."""

    def __init__(self, text: str = "", role: str = "") -> None:
        super().__init__(text)
        if role:
            self.setProperty("role", role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:
        if text != self.text():
            super().setText(text)
            self.setToolTip(text if len(text) > 40 else "")

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        shown = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), shown)


class Thumbnail(QWidget, Themed):
    """A rounded picture, or a quiet icon until there is one."""

    def __init__(self, width: int, height: int, icon: str = "video") -> None:
        super().__init__()
        self.setFixedSize(width, height)
        self._icon = icon
        self._badge = ""
        self._picture: QImage | None = None
        self._colours: Colours | None = None

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self.update()

    def set_badge(self, text: str) -> None:
        self._badge = text
        self.update()

    def set_picture(self, picture: QImage | None) -> None:
        self._picture = picture
        self.update()

    @property
    def has_picture(self) -> bool:
        return self._picture is not None

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.update()

    def paintEvent(self, event: Any) -> None:
        if self._colours is None:
            return
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), colour(self._colours.field))
        if self._picture is not None:
            source = QRectF(self._picture.rect())
            wanted = self.width() / self.height()
            if source.width() / source.height() > wanted:
                spare = source.width() - source.height() * wanted
                source.adjust(spare / 2, 0, -spare / 2, 0)
            else:
                spare = source.height() - source.width() / wanted
                source.adjust(0, spare / 2, 0, -spare / 2)
            painter.drawImage(QRectF(self.rect()), self._picture, source)
        else:
            size = min(28, self.height() // 2)
            painter.drawPixmap((self.width() - size) // 2, (self.height() - size) // 2, icons.pixmap(self._icon, self._colours.muted, size, self.devicePixelRatioF()))
        if self._badge:
            font = painter.font()
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            width = painter.fontMetrics().horizontalAdvance(self._badge) + 10
            box = QRectF(self.width() - width - 5, self.height() - 22, width, 17)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 185))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), self._badge)


class ProgressLine(QWidget, Themed):
    """A thin bar.  Without a number it shows that work is going on."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(4)
        self.setAccessibleName("Progress")
        self._percent: float | None = 0.0
        self._offset = 0.0
        self._quiet = False
        self._colours: Colours | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._move)

    @property
    def percent(self) -> float | None:
        return self._percent

    def set_percent(self, percent: float | None, *, quiet: bool = False) -> None:
        self._percent, self._quiet = percent, quiet
        self._sync()
        self.update()

    def _sync(self) -> None:
        if self._percent is None and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def _move(self) -> None:
        self._offset = (self._offset + 0.012) % 1.3
        self.update()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event: Any) -> None:
        super().hideEvent(event)
        self._timer.stop()

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.update()

    def paintEvent(self, event: Any) -> None:
        if self._colours is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 2, 2)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), colour(self._colours.hover))
        fill: Any = colour(self._colours.muted if self._quiet else self._colours.accent)
        if self._colours.accent_to and not self._quiet:
            fill = QLinearGradient(0, 0, self.width(), 0)
            fill.setColorAt(0, colour(self._colours.accent))
            fill.setColorAt(1, colour(self._colours.accent_to))
        if self._percent is None:
            painter.fillRect(QRectF((self._offset - 0.3) * self.width(), 0, 0.3 * self.width(), self.height()), fill)
        else:
            painter.fillRect(QRectF(0, 0, self.width() * self._percent / 100, self.height()), fill)


class RowList(QTreeWidget, Themed):
    """Rows that light up as a whole under the mouse, and tick wherever they are clicked."""

    def __init__(self, columns: int) -> None:
        super().__init__()
        self.colours: Colours | None = None
        self._under_mouse = -1
        self.setColumnCount(columns)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setMouseTracking(True)
        self.setItemDelegateForColumn(0, _Tick(self))
        for column in range(1, columns):
            self.setItemDelegateForColumn(column, _Aside(self))
        self.itemClicked.connect(self._turn_tick)

    @staticmethod
    def _turn_tick(item: QTreeWidgetItem, _column: int = 0) -> None:
        if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            item.setCheckState(0, Qt.CheckState.Unchecked if item.checkState(0) is Qt.CheckState.Checked else Qt.CheckState.Checked)

    def _light(self, row: int) -> None:
        if row != self._under_mouse:
            self._under_mouse = row
            self.viewport().update()

    def mouseMoveEvent(self, event: Any) -> None:
        super().mouseMoveEvent(event)
        item = self.itemAt(event.position().toPoint())
        self._light(self.indexOfTopLevelItem(item) if item is not None else -1)

    def leaveEvent(self, event: Any) -> None:
        super().leaveEvent(event)
        self._light(-1)

    def keyPressEvent(self, event: Any) -> None:
        if event.key() == Qt.Key.Key_Space and self.currentItem() is not None:
            self._turn_tick(self.currentItem())
        else:
            super().keyPressEvent(event)

    def drawRow(self, painter: QPainter, option: Any, index: Any) -> None:
        focused = self.hasFocus() and index.row() == self.currentIndex().row()
        if self.colours is not None and (index.row() == self._under_mouse and index.flags() & Qt.ItemFlag.ItemIsEnabled or focused):
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(colour(self.colours.text), 1) if focused else Qt.PenStyle.NoPen)
            painter.setBrush(colour(self.colours.hover))
            painter.drawRoundedRect(QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
            painter.restore()
        super().drawRow(painter, option, index)

    def apply_colours(self, colours: Colours) -> None:
        self.colours = colours
        self.viewport().update()


class _Aside(QStyledItemDelegate):
    """The columns after the first: quieter, and with some air between them."""

    def __init__(self, rows: RowList) -> None:
        super().__init__(rows)
        self._rows = rows

    def sizeHint(self, option: Any, index: Any) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + 20 if index.data() else hint.width(), hint.height())

    def initStyleOption(self, option: Any, index: Any) -> None:
        super().initStyleOption(option, index)
        if self._rows.colours is not None:
            option.palette.setColor(QPalette.ColorRole.Text, colour(self._rows.colours.muted))


class _Tick(QStyledItemDelegate):
    """Tick boxes in the theme's own colours."""

    def __init__(self, rows: RowList) -> None:
        super().__init__(rows)
        self._rows = rows

    def editorEvent(self, event: QEvent, model: Any, option: Any, index: Any) -> bool:
        return False  # the whole row does it

    @property
    def _colours(self) -> Colours | None:
        return self._rows.colours

    def paint(self, painter: QPainter, option: Any, index: Any) -> None:
        super().paint(painter, option, index)
        shown = QStyleOptionViewItem(option)
        self.initStyleOption(shown, index)
        if self._colours is None or not shown.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator:
            return
        box = QRectF(shown.widget.style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, shown, shown.widget)).adjusted(0.5, 0.5, -0.5, -0.5)
        ticked = shown.checkState == Qt.CheckState.Checked
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(colour(self._colours.accent if ticked else self._colours.muted))
        painter.setBrush(colour(self._colours.accent) if ticked else Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(box, 4, 4)
        if ticked:
            painter.drawPixmap(box.toRect().adjusted(1, 1, -1, -1), icons.pixmap("check", self._colours.on_accent, 14, 3.0))
        painter.restore()


# Of several things on offer, the weightier one is shown first.
_WEIGHT = {"app": 3, "engine": 2, "continue": 1}


class Notice(QFrame, Themed):
    """One line across the page with one thing to do about it.

    There may be several at a time.  The others wait below and get their turn
    when the one that is shown has been dealt with.
    """

    # Which one was closed.
    dismissed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("role", "notice")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 6, 6)
        row.setSpacing(8)
        self._icon = QLabel()
        self.text = label(wrap=True)
        self.action = Button("")
        self.close_button = IconButton("close", "Dismiss", self._dismiss)
        row.addWidget(self._icon)
        row.addWidget(self.text, 1)
        row.addWidget(self.action)
        row.addWidget(self.close_button)
        # By key: the text, the word on the button and what the button does.
        self._notes: dict[str, tuple[str, str, Callable[[], object] | None]] = {}
        self.action.clicked.connect(self._act)
        self.key = ""
        self.hide()

    def present(self, key: str, text: str, action: str = "", run: Callable[[], object] | None = None) -> None:
        self._notes.pop(key, None)
        self._notes[key] = text, action, run
        self._show_first()

    def clear(self, key: str) -> None:
        if self._notes.pop(key, None) is not None:
            self._show_first()

    def _show_first(self) -> None:
        # What was just said answers something, so it goes before any offer.
        said = [key for key, (_, action, _) in self._notes.items() if not action]
        self.key = said[-1] if said else max(self._notes, key=lambda key: _WEIGHT.get(key, 0), default="")
        if self.key:
            text, action, _ = self._notes[self.key]
            self.text.setText(text)
            self.action.setText(action)
            self.action.setVisible(bool(action))
        self.setVisible(bool(self.key))

    def _act(self) -> None:
        _, _, run = self._notes.get(self.key, ("", "", None))
        if run is not None:
            run()

    def _dismiss(self) -> None:
        closed = self.key
        self.clear(closed)
        self.dismissed.emit(closed)

    def apply_colours(self, colours: Colours) -> None:
        self._icon.setPixmap(icons.pixmap("info", colours.mark, 18, self.devicePixelRatioF()))


def apply_colours(root: QWidget, colours: Colours) -> None:
    """Hand the colours to everything under ``root`` that paints itself."""

    for part in (root, *root.findChildren(QObject)):
        if isinstance(part, Themed):
            part.apply_colours(colours)
