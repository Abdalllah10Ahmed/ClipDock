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

_READ_WRITE, _OPEN_EXISTING = 0xC0000000, 3
_BUSY = 231


def channel() -> str:
    """The name both sides know, different for every user of the computer."""

    return "ClipDock-" + hashlib.sha256(getpass.getuser().encode("utf-8")).hexdigest()[:16]


def hand_over(text: str, name: str = "", patience: float = 5.0) -> bool:
    """Pass some text to a running ClipDock.  False when there is none."""

    if sys.platform != "win32":
        return False
    kernel32, user32 = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
    kernel32.CreateFileW.restype = ctypes.c_void_p
    address = rf"\\.\pipe\{name or channel()}"
    for _ in range(20):
        pipe = kernel32.CreateFileW(address, _READ_WRITE, 0, None, _OPEN_EXISTING, 0, None)
        if pipe not in {None, ctypes.c_void_p(-1).value}:
            break
        if ctypes.get_last_error() != _BUSY:
            return False
        time.sleep(0.05)
    else:
        return False
    handle = ctypes.c_void_p(pipe)
    try:
        # This process was started by the click, so it may come to the front.
        # It gives that right to the window that is already there.
        owner = ctypes.c_ulong()
        if kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(owner)):
            user32.AllowSetForegroundWindow(owner)
        message, count = text.encode("utf-8"), ctypes.c_ulong()
        if not kernel32.WriteFile(handle, message, len(message), ctypes.byref(count), None):
            return False
        # Leaving before the other side has read it would lose the link.
        deadline = time.monotonic() + patience
        while time.monotonic() < deadline:
            waiting = ctypes.c_ulong()
            if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(waiting), None) or waiting.value:
                break
            time.sleep(0.01)
        return True
    finally:
        kernel32.CloseHandle(handle)
