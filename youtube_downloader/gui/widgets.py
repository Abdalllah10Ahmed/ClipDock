"""Small controls the window is built from."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Property, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionButton, QStyleOptionViewItem, QStylePainter, QToolButton,
    QWidget,
)

from . import icons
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


class Button(QPushButton, Themed):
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

    def apply_colours(self, colours: Colours) -> None:
        if self._icon:
            primary = self.property("role") == "primary"
            self.setIcon(icons.icon(self._icon, colours.on_accent if primary else colours.muted, colours.muted, checked=colours.accent if self.isCheckable() else None))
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


class IconButton(QToolButton, Themed):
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

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours
        self.setIcon(icons.icon(self._icon, colours.muted, colours.faint))
        self.setIconSize(QSize(18, 18))


class ModeButton(QToolButton, Themed):
    def __init__(self, icon: str, text: str) -> None:
        super().__init__()
        self._icon, self._name = icon, text
        self.setText(f" {text}")
        self.setCheckable(True)
        self.setProperty("role", "mode")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def apply_colours(self, colours: Colours) -> None:
        self.setIcon(icons.icon(self._icon, colours.muted, colours.faint, checked=colours.accent))
        self.setIconSize(QSize(17, 17))

    def set_compact(self, compact: bool) -> None:
        """Leave the icon out where there is only room for the word."""

        self.setText(self._name if compact else f" {self._name}")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly if compact else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)


class Picker(QComboBox, Themed):
    """A list that ignores the mouse wheel, so scrolling never changes it."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.view().window().setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, False)
        self._colour = "#808080"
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

    def apply_colours(self, colours: Colours) -> None:
        self._colour = colours.muted
        self.update()

    def paintEvent(self, event: Any) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.drawPixmap(self.width() - 26, (self.height() - 16) // 2, icons.pixmap("down", self._colour, 16, self.devicePixelRatioF()))


class Switch(QCheckBox, Themed):
    """An on/off setting."""

    def __init__(self, name: str = "", checked: bool = False) -> None:
        super().__init__()
        self._colours: Colours | None = None
        self._position = 1.0 if checked else 0.0
        self.setChecked(checked)
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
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
        painter.setBrush(QColor("#ffffff"))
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
        fill = colour(self._colours.muted if self._quiet else self._colours.accent)
        if self._percent is None:
            painter.fillRect(QRectF((self._offset - 0.3) * self.width(), 0, 0.3 * self.width(), self.height()), fill)
        else:
            painter.fillRect(QRectF(0, 0, self.width() * self._percent / 100, self.height()), fill)


class TickDelegate(QStyledItemDelegate, Themed):
    """Tick boxes in the theme's own colours."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._colours: Colours | None = None

    def apply_colours(self, colours: Colours) -> None:
        self._colours = colours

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


class Notice(QFrame, Themed):
    """One line across the page with one thing to do about it."""

    dismissed = Signal()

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
        self._run: Callable[[], object] | None = None
        self.action.clicked.connect(lambda: self._run and self._run())
        self.key = ""
        self.hide()

    def present(self, key: str, text: str, action: str = "", run: Callable[[], object] | None = None, *, closable: bool = True) -> None:
        self.key = key
        self.text.setText(text)
        self._run = run
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.close_button.setVisible(closable)
        self.show()

    def clear(self, key: str) -> None:
        if self.key == key:
            self.key = ""
            self.hide()

    def _dismiss(self) -> None:
        self.key = ""
        self.hide()
        self.dismissed.emit()

    def apply_colours(self, colours: Colours) -> None:
        self._icon.setPixmap(icons.pixmap("info", colours.accent, 18, self.devicePixelRatioF()))


def apply_colours(root: QWidget, colours: Colours) -> None:
    """Hand the colours to everything under ``root`` that paints itself."""

    for part in (root, *root.findChildren(QObject)):
        if isinstance(part, Themed):
            part.apply_colours(colours)
