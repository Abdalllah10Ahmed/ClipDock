"""The address of the page that is open in the browser.

The browser button with the logo cannot carry it: browsers only give a picture
to bookmarks that are not scripts, and only a script knows its page.  So ClipDock
reads it from the address bar, through the interface Windows offers to screen
readers.  That happens when the button is clicked, for the window in front, and
at no other time.
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Any, Iterator

from .urls import UrlValidationError, normalize_media_url

# Window kinds, and the name of the address bar in each: by its class in the
# family of Chrome, by its identifier in Firefox.
_BROWSERS = {"Chrome_WidgetWin_1": (30012, ("OmniboxViewViews", "BraveOmniboxViewViews")), "MozillaWindowClass": (30011, ("urlbar-input",))}
_VALUE = 30045
_DESCENDANTS = 4
_TEXT = 8


def page_address(text: str) -> str:
    """What an address bar shows, as a link.  Browsers leave "https://" out."""

    text = text.strip()
    if not text or " " in text or "." not in text.split("/", 1)[0].split("://")[-1] and "://" not in text:
        return ""
    try:
        return normalize_media_url(text)
    except UrlValidationError:
        return ""


def page_in_front(patience: float = 3.0) -> str:
    """The page in the browser window nearest to the front, or ""."""

    if sys.platform != "win32":
        return ""
    try:
        reader = _Reader()
    except (OSError, AttributeError):
        return ""
    deadline = time.monotonic() + patience
    while True:
        # The browser's own question is still closing when this starts.
        for window, kind in _windows():
            try:
                if address := page_address(reader.address_bar(window, kind)):
                    return address
            except OSError:
                continue
        if time.monotonic() > deadline:
            return ""
        time.sleep(0.1)


def _windows() -> Iterator[tuple[int, str]]:
    """Browser windows, the frontmost first."""

    user32 = ctypes.WinDLL("user32")
    user32.GetTopWindow.restype = user32.GetWindow.restype = ctypes.c_void_p
    user32.GetWindow.argtypes = (ctypes.c_void_p, wintypes.UINT)
    window, found = user32.GetTopWindow(None), 0
    while window and found < 6:
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(ctypes.c_void_p(window), name, 64)
        if name.value in _BROWSERS and user32.IsWindowVisible(ctypes.c_void_p(window)):
            found += 1
            yield window, name.value
        window = user32.GetWindow(window, 2)


class _Variant(ctypes.Structure):
    class _Value(ctypes.Union):
        _fields_ = [("text", ctypes.c_void_p), ("room", ctypes.c_longlong * 2)]

    _fields_ = [("kind", wintypes.USHORT), ("reserved", wintypes.USHORT * 3), ("value", _Value)]


class _Reader:
    """The few calls to UI Automation that this needs."""

    def __init__(self) -> None:
        self._ole, self._strings = ctypes.OleDLL("ole32"), ctypes.WinDLL("oleaut32")
        self._strings.SysAllocString.restype = ctypes.c_void_p
        self._ole.CoInitializeEx(None, 0)
        self._automation = ctypes.c_void_p()
        self._ole.CoCreateInstance(self._guid("{ff48dba4-60ef-4201-aa87-54103eef594e}"), None, 1, self._guid("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"), ctypes.byref(self._automation))

    def _guid(self, text: str) -> Any:
        made = (ctypes.c_ubyte * 16)()
        self._ole.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(made))
        return ctypes.byref(made)

    @staticmethod
    def _call(thing: ctypes.c_void_p, place: int, *arguments: Any, types: tuple[Any, ...]) -> None:
        """A method of a COM object, by its place in the object's table."""

        table = ctypes.cast(ctypes.cast(thing, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[place])(thing, *arguments)

    def _named(self, what: int, names: tuple[str, ...]) -> ctypes.c_void_p:
        """A search for something with one of these names."""

        either: ctypes.c_void_p | None = None
        for name in names:
            value, search = _Variant(), ctypes.c_void_p()
            value.kind, value.value.text = _TEXT, self._strings.SysAllocString(ctypes.c_wchar_p(name))
            self._call(self._automation, 23, what, value, ctypes.byref(search), types=(ctypes.c_int, _Variant, ctypes.c_void_p))
            if either is not None:
                both = ctypes.c_void_p()
                self._call(self._automation, 28, either, search, ctypes.byref(both), types=(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p))
                search = both
            either = search
        assert either is not None
        return either

    def address_bar(self, window: int, kind: str) -> str:
        top, bar, value = ctypes.c_void_p(), ctypes.c_void_p(), _Variant()
        self._call(self._automation, 6, ctypes.c_void_p(window), ctypes.byref(top), types=(ctypes.c_void_p, ctypes.c_void_p))
        self._call(top, 5, _DESCENDANTS, self._named(*_BROWSERS[kind]), ctypes.byref(bar), types=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p))
        if not bar.value:
            return ""
        self._call(bar, 10, _VALUE, ctypes.byref(value), types=(ctypes.c_int, ctypes.c_void_p))
        return ctypes.wstring_at(value.value.text) if value.kind == _TEXT and value.value.text else ""
