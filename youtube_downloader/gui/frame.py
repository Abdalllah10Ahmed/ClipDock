"""A window whose content reaches the top edge, solid or glass.

Windows still owns the frame: shadow, rounded corners, snapping and resizing
are its own.  Only the title bar's strip is handed to the content, and the
three buttons are drawn there with Windows' icon font.  Before Windows 11 22H2
the ordinary title bar is used instead.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

TITLE_HEIGHT = 40
_BUTTON_WIDTH, _BUTTON_HEIGHT = 46, 32

SOLID, ACRYLIC = 1, 3

_WM_NCCALCSIZE, _WM_NCHITTEST, _WM_NCACTIVATE, _WM_NCMOUSEMOVE = 0x0083, 0x0084, 0x0086, 0x00A0
_WM_NCLBUTTONDOWN, _WM_NCLBUTTONUP, _WM_NCLBUTTONDBLCLK = 0x00A1, 0x00A2, 0x00A3
_HTCLIENT, _HTCAPTION, _HTTOP, _HTTOPLEFT, _HTTOPRIGHT = 1, 2, 12, 13, 14
_HTMINBUTTON, _HTMAXBUTTON, _HTCLOSE = 8, 9, 20
_BUTTONS = (_HTMINBUTTON, _HTMAXBUTTON, _HTCLOSE)
_DARK_MODE, _CORNERS, _BORDER_COLOUR, _BACKDROP = 20, 33, 34, 38
_FRAME_CHANGED = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020
_TOPMOST, _NOT_TOPMOST = -1, -2
_ONLY_ORDER = 0x0001 | 0x0002 | 0x0010 | 0x0040


def supports_glass() -> bool:
    """Windows 11 22H2 and later can blur what is behind a window."""

    return sys.platform == "win32" and sys.getwindowsversion().build >= 22621 and QGuiApplication.platformName() == "windows"


def _api() -> Any:
    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT)
    dwm.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    dwm.DwmExtendFrameIntoClientArea.argtypes = (wintypes.HWND, ctypes.c_void_p)
    return user32, dwm


def rounds_popups() -> bool:
    """Windows 11 gives any window round corners on request."""

    return sys.platform == "win32" and sys.getwindowsversion().build >= 22000 and QGuiApplication.platformName() == "windows"


def dress_popup(popup: QWidget, colours: Any) -> None:
    """Round corners and one thin line around a menu or an open list."""

    if not rounds_popups():
        return
    from .themes import colour

    # The line is often see-through, and Windows only knows solid ones.
    line, below = colour(colours.line), colour(colours.popup)
    share = line.alphaF()
    red, green, blue = (round(255 * (top * share + under * (1 - share))) for top, under in zip((line.redF(), line.greenF(), line.blueF()), (below.redF(), below.greenF(), below.blueF())))
    window = wintypes.HWND(int(popup.winId()))
    for number, value in ((_CORNERS, 2), (_BORDER_COLOUR, red | green << 8 | blue << 16)):
        data = ctypes.c_int(value)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(window, wintypes.DWORD(number), ctypes.byref(data), 4)


class FramedWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._native = supports_glass()
        self._background = QColor("#ffffff")
        self._ink, self._hover = QColor("#000000"), QColor("#e0e0e0")
        self._dark = False
        self._backdrop = SOLID
        self._under_mouse = self._pressed = 0
        self._watch = QTimer(self)
        self._watch.setInterval(80)
        self._watch.timeout.connect(self._check_mouse)
        if self._native:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self._user32, self._dwm = _api()

    @property
    def title_inset(self) -> int:
        """Room to leave at the top: none when Windows draws a title bar."""

        return TITLE_HEIGHT if self._native else 0

    def set_surface(self, background: QColor, ink: QColor, hover: QColor, *, dark: bool, backdrop: int = SOLID) -> None:
        self._background, self._ink, self._hover, self._dark = background, ink, hover, dark
        self._backdrop = backdrop if self._native else SOLID
        self._apply()
        self.update()

    def _apply(self) -> None:
        if not self._native or not self.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            return
        window = wintypes.HWND(int(self.winId()))
        # Extending from the left covers the whole window with glass.  With no
        # extension at the top, Windows does not draw its buttons there.
        self._dwm.DwmExtendFrameIntoClientArea(window, ctypes.byref((ctypes.c_int * 4)(16384, 0, 0, 0)))
        for number, value in ((_DARK_MODE, int(self._dark)), (_BACKDROP, self._backdrop)):
            data = ctypes.c_int(value)
            self._dwm.DwmSetWindowAttribute(window, number, ctypes.byref(data), 4)
        if self._backdrop != SOLID:
            self._user32.DefWindowProcW(window, _WM_NCACTIVATE, 1, 0)

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if self._native:
            self._apply()
            self._user32.SetWindowPos(wintypes.HWND(int(self.winId())), None, 0, 0, 0, 0, _FRAME_CHANGED)

    def come_forward(self) -> None:
        """Show the window in front of all others, whatever it was doing."""

        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()
        if QGuiApplication.platformName() == "windows":
            QTimer.singleShot(80, self._insist)

    def _insist(self) -> None:
        """Windows keeps a program back that it thinks nobody asked for.

        It then only blinks in the taskbar.  Placing a window above the others
        is always allowed, so the window is at least there to be seen.
        """

        user32, window = ctypes.windll.user32, wintypes.HWND(int(self.winId()))
        user32.GetForegroundWindow.restype = wintypes.HWND
        if user32.GetForegroundWindow() == window.value or not self.isVisible():
            return
        user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT)
        for place in (_TOPMOST, _NOT_TOPMOST):
            user32.SetWindowPos(window, wintypes.HWND(place), 0, 0, 0, 0, _ONLY_ORDER)
        user32.SetForegroundWindow(window)

    # ---------------------------------------------------------------- buttons

    def _button_area(self, button: int) -> QRect:
        place = 3 - _BUTTONS.index(button)
        return QRect(self.width() - place * _BUTTON_WIDTH, 0, _BUTTON_WIDTH, _BUTTON_HEIGHT)

    def _button_at(self, position: QPoint) -> int:
        return next((button for button in _BUTTONS if self._button_area(button).contains(position)), 0)

    def paint_buttons(self, painter: QPainter) -> None:
        if not self._native:
            return
        font = QFont("Segoe Fluent Icons")
        font.setPixelSize(10)
        painter.setFont(font)
        glyphs = {_HTMINBUTTON: "\ue921", _HTMAXBUTTON: "\ue923" if self.isMaximized() else "\ue922", _HTCLOSE: "\ue8bb"}
        for button, glyph in glyphs.items():
            area, ink = self._button_area(button), QColor(self._ink)
            if button == self._under_mouse:
                if button == _HTCLOSE:
                    ink = QColor("#ffffff")
                painter.fillRect(area, QColor("#c42b1c") if button == _HTCLOSE else self._hover)
            elif not self.isActiveWindow():
                ink.setAlphaF(0.5)
            painter.setPen(ink)
            painter.drawText(area, int(Qt.AlignmentFlag.AlignCenter), glyph)

    def _hover_over(self, button: int) -> None:
        if button != self._under_mouse:
            self._under_mouse = button
            self.update(0, 0, self.width(), TITLE_HEIGHT)
        if button:
            self._watch.start()
        else:
            self._watch.stop()

    def _check_mouse(self) -> None:
        self._hover_over(self._button_at(self.mapFromGlobal(QCursor.pos())))

    def _press(self, button: int) -> None:
        self._hover_over(0)
        if button == _HTCLOSE:
            self.close()
        elif button == _HTMINBUTTON:
            self.showMinimized()
        elif self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    # --------------------------------------------------------------- messages

    def nativeEvent(self, event_type: Any, message: Any) -> Any:
        if self._native and event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_NCCALCSIZE and msg.wParam:
                return True, self._calculate_client(msg)
            if msg.message == _WM_NCHITTEST:
                return True, self._hit_test(msg)
            if msg.message == _WM_NCACTIVATE and self._backdrop != SOLID:
                # Windows turns the blur off for inactive windows.  Drawing the
                # frame as active keeps the glass while another app is in front.
                return True, self._user32.DefWindowProcW(msg.hWnd, msg.message, 1, msg.lParam)
            if msg.message == _WM_NCMOUSEMOVE:
                self._hover_over(msg.wParam if msg.wParam in _BUTTONS else 0)
            elif msg.wParam in _BUTTONS and msg.message in {_WM_NCLBUTTONDOWN, _WM_NCLBUTTONDBLCLK}:
                self._pressed = msg.wParam
                return True, 0
            elif msg.wParam in _BUTTONS and msg.message == _WM_NCLBUTTONUP:
                pressed, self._pressed = self._pressed, 0
                if pressed == msg.wParam:
                    self._press(pressed)
                return True, 0
        return super().nativeEvent(event_type, message)

    def _calculate_client(self, msg: Any) -> int:
        """Keep the side and bottom borders, and give the title bar away."""

        rectangle = ctypes.cast(ctypes.c_void_p(msg.lParam), ctypes.POINTER(wintypes.RECT)).contents
        top = rectangle.top
        self._user32.DefWindowProcW(msg.hWnd, msg.message, msg.wParam, msg.lParam)
        if self._user32.IsZoomed(wintypes.HWND(msg.hWnd)):
            # A maximized window hangs over the screen's edge by its border.
            dpi = self._user32.GetDpiForWindow(wintypes.HWND(msg.hWnd))
            top += self._user32.GetSystemMetricsForDpi(33, dpi) + self._user32.GetSystemMetricsForDpi(92, dpi)
        rectangle.top = top
        return 0

    def _hit_test(self, msg: Any) -> int:
        point = wintypes.POINT(ctypes.c_short(msg.lParam & 0xFFFF).value, ctypes.c_short(msg.lParam >> 16 & 0xFFFF).value)
        self._user32.ScreenToClient(wintypes.HWND(msg.hWnd), ctypes.byref(point))
        ratio = self.devicePixelRatioF() or 1.0
        position = QPoint(int(point.x / ratio), int(point.y / ratio))
        maximized = self.isMaximized()
        if maximized and 0 <= point.y < 8 * ratio:
            # The very corner of the screen belongs to the close button.
            position.setX(min(position.x(), self.width() - 1))
        area = self._user32.DefWindowProcW(msg.hWnd, msg.message, msg.wParam, msg.lParam)
        if area != _HTCLIENT and not maximized:
            return area
        if position.y() < 5 and not maximized:
            return _HTTOPLEFT if position.x() < 8 else _HTTOPRIGHT if position.x() >= self.width() - 8 else _HTTOP
        button = self._button_at(position)
        if button:
            return button
        return _HTCAPTION if self._is_title_bar(position) else area

    def _is_title_bar(self, position: QPoint) -> bool:
        if not 0 <= position.y() < TITLE_HEIGHT:
            return False
        child = self.childAt(position)
        return child is None or not child.isEnabled() or child.focusPolicy() == Qt.FocusPolicy.NoFocus
