"""One ClipDock at a time: handing a link to the one that is already open.

A click in the browser starts ClipDock a second time.  That one only passes the
link on and ends, and it does so before Qt is loaded, because every moment
counts: Windows lets a window come to the front only while the click is fresh.

The open ClipDock listens on a thread of its own, so it answers at once even
while its window is busy.  Qt has something for this too, but it crashes when a
visitor leaves at the wrong moment.
"""

from __future__ import annotations

import ctypes
import getpass
import hashlib
import sys
import threading
import time
from typing import Any, Callable

_READ_WRITE, _OPEN_EXISTING = 0xC0000000, 3
_BOTH_WAYS, _MUST_BE_FIRST, _THIS_COMPUTER_ONLY = 0x00000003, 0x00080000, 0x00000008
# What Windows says when the other side talks to somebody else, has hung up, or came early.
_BUSY, _HUNG_UP, _ALREADY_HERE = 231, 233, 535
_NOTHING = {None, ctypes.c_void_p(-1).value}
_ROOM = 16 * 1024
# Seconds for a visitor to say something, and until a taken name is tried again.
_VISIT, _RETRY = 2.0, 2.0


def channel() -> str:
    """The name both sides know, different for every user of the computer."""

    return "ClipDock-" + hashlib.sha256(getpass.getuser().encode("utf-8")).hexdigest()[:16]


def _windows() -> Any:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = kernel32.CreateNamedPipeW.restype = ctypes.c_void_p
    return kernel32


def _address(name: str) -> str:
    return rf"\\.\pipe\{name or channel()}"


def _waiting_bytes(kernel32: Any, pipe: ctypes.c_void_p) -> int | None:
    """How much the other side has said that was not read yet.  None once it is gone."""

    waiting = ctypes.c_ulong()
    return waiting.value if kernel32.PeekNamedPipe(pipe, None, 0, None, ctypes.byref(waiting), None) else None


def hand_over(text: str, name: str = "", patience: float = 5.0) -> bool:
    """Pass some text to a running ClipDock.  False when there is none, or it does not react."""

    if sys.platform != "win32":
        return False
    kernel32, user32 = _windows(), ctypes.WinDLL("user32")
    message, count = text.encode("utf-8")[:_ROOM], ctypes.c_ulong()
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        opened = kernel32.CreateFileW(_address(name), _READ_WRITE, 0, None, _OPEN_EXISTING, 0, None)
        if opened in _NOTHING:
            if ctypes.get_last_error() != _BUSY:
                return False
            time.sleep(0.02)
            continue
        pipe = ctypes.c_void_p(opened)
        try:
            # This process was started by the click, so it may come to the front.
            # It gives that right to the window that is already there.
            owner = ctypes.c_ulong()
            if kernel32.GetNamedPipeServerProcessId(pipe, ctypes.byref(owner)):
                user32.AllowSetForegroundWindow(owner)
            sent = kernel32.WriteFile(pipe, message, len(message), ctypes.byref(count), None)
            # Leaving before the other side has read it would lose the link.
            while sent and time.monotonic() < deadline:
                if _waiting_bytes(kernel32, pipe) is None:
                    if ctypes.get_last_error() == _HUNG_UP:
                        return True
                    break  # it is closing and did not take the link
                time.sleep(0.005)
        finally:
            kernel32.CloseHandle(pipe)
    return False


class Listener:
    """Waits for second starts.  ``heard`` is called on the listener's own thread."""

    def __init__(self, heard: Callable[[str], object], name: str = "") -> None:
        self._heard, self._name = heard, name
        self._closing = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if sys.platform == "win32" and self._thread is None:
            # Opened right here, so that nobody who starts from now on goes unheard.
            self._thread = threading.Thread(target=self._listen, args=(self._open(),), name="second-starts", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._closing.set()
        deadline = time.monotonic() + 3
        while self._thread is not None and self._thread.is_alive() and time.monotonic() < deadline:
            # It is waiting for a visitor, so it gets one.
            hand_over("", self._name, patience=0.1)
            self._thread.join(0.1)
        self._thread = None

    def _open(self) -> ctypes.c_void_p | None:
        opened = _windows().CreateNamedPipeW(_address(self._name), _BOTH_WAYS | _MUST_BE_FIRST, _THIS_COMPUTER_ONLY, 1, _ROOM, _ROOM, 0, None)
        return None if opened in _NOTHING else ctypes.c_void_p(opened)

    def _listen(self, pipe: ctypes.c_void_p | None) -> None:
        kernel32 = _windows()
        while pipe is None:
            # Two were started at the same moment.  This one takes over when the other ends.
            if self._closing.wait(_RETRY):
                return
            pipe = self._open()
        while True:
            visited = kernel32.ConnectNamedPipe(pipe, None) or ctypes.get_last_error() == _ALREADY_HERE
            text = self._take(kernel32, pipe) if visited else ""
            if self._closing.is_set():
                break
            # Hanging up tells the visitor that its message has arrived.
            kernel32.DisconnectNamedPipe(pipe)
            if text:
                self._heard(text)
            elif not visited:
                time.sleep(0.02)  # gone again before it was let in
        # Going away without hanging up tells it to open a window of its own.
        kernel32.CloseHandle(pipe)

    def _take(self, kernel32: Any, pipe: ctypes.c_void_p) -> str:
        """What the visitor says, unless it stays silent."""

        deadline = time.monotonic() + _VISIT
        while (waiting := _waiting_bytes(kernel32, pipe)) == 0 and time.monotonic() < deadline and not self._closing.is_set():
            time.sleep(0.005)
        if not waiting:
            return ""
        said, count = ctypes.create_string_buffer(waiting), ctypes.c_ulong()
        if not kernel32.ReadFile(pipe, said, waiting, ctypes.byref(count), None):
            return ""
        return said.raw[: count.value].decode("utf-8", "replace")
