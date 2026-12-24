"""Handing a link to the ClipDock that is already open.

A click in the browser starts ClipDock a second time.  That one only passes the
link on and ends, and it does so before Qt is loaded, because every moment
counts: Windows lets a window come to the front only while the click is fresh.
"""

from __future__ import annotations

import ctypes
import getpass
import hashlib
import sys
import time

_READ_WRITE, _OPEN_EXISTING, _OVERLAPPED = 0xC0000000, 3, 0x40000000
_BUSY, _PENDING = 231, 997
# After this many seconds without a reaction it knocks again.
_KNOCK = 1.5


class _Overlapped(ctypes.Structure):
    _fields_ = [("internal", ctypes.c_void_p), ("internal_high", ctypes.c_void_p), ("offset", ctypes.c_ulong), ("offset_high", ctypes.c_ulong), ("event", ctypes.c_void_p)]


def channel() -> str:
    """The name both sides know, different for every user of the computer."""

    return "ClipDock-" + hashlib.sha256(getpass.getuser().encode("utf-8")).hexdigest()[:16]


def hand_over(text: str, name: str = "", patience: float = 6.0) -> bool:
    """Pass some text to a running ClipDock.  False when there is none, or it does not react."""

    if sys.platform != "win32":
        return False
    address = rf"\\.\pipe\{name or channel()}"
    deadline = time.monotonic() + patience
    while (left := deadline - time.monotonic()) > 0:
        taken = _offer(text.encode("utf-8"), address, min(_KNOCK, left))
        if taken is not None:
            return taken
    return False


def _offer(message: bytes, address: str, patience: float) -> bool | None:
    """True once the other side has read it, False when nobody is there, None when nobody reacts."""

    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
    kernel32.CreateFileW.restype = kernel32.CreateEventW.restype = ctypes.c_void_p
    deadline = time.monotonic() + patience
    pipe = kernel32.CreateFileW(address, _READ_WRITE, 0, None, _OPEN_EXISTING, _OVERLAPPED, None)
    if pipe in {None, ctypes.c_void_p(-1).value}:
        if ctypes.get_last_error() != _BUSY:
            return False
        time.sleep(0.05)
        return None
    handle, count = ctypes.c_void_p(pipe), ctypes.c_ulong()
    writing = _Overlapped(event=kernel32.CreateEventW(None, True, False, None))
    try:
        # This process was started by the click, so it may come to the front.
        # It gives that right to the window that is already there.
        owner = ctypes.c_ulong()
        if kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(owner)):
            user32.AllowSetForegroundWindow(owner)
        if not kernel32.WriteFile(handle, message, len(message), None, ctypes.byref(writing)):
            if ctypes.get_last_error() != _PENDING:
                return None
            # It is only written once the other side reads it.
            if kernel32.WaitForSingleObject(ctypes.c_void_p(writing.event), int(patience * 1000)):
                kernel32.CancelIo(handle)
                kernel32.GetOverlappedResult(handle, ctypes.byref(writing), ctypes.byref(count), True)
                return True if count.value else None
        # Leaving before the other side has dealt with it would lose the link.
        while time.monotonic() < deadline:
            waiting = ctypes.c_ulong()
            if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(waiting), None) or waiting.value:
                break
            time.sleep(0.01)
        return True
    finally:
        kernel32.CloseHandle(handle)
        kernel32.CloseHandle(ctypes.c_void_p(writing.event))
