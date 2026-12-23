"""Starting the application, once."""

from __future__ import annotations

import getpass
import hashlib
import sys
from urllib.parse import quote

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from ..core.binaries import find_ffmpeg, find_icon, find_quickjs
from ..core.browser_button import link_from
from ..core.logging_setup import configure_logging
from ..core.network import prefer_answering_addresses
from .main_window import APP_NAME, MainWindow

_HELLO_LIMIT = 8192


def _channel() -> str:
    return "ClipDock-" + hashlib.sha256(getpass.getuser().encode("utf-8")).hexdigest()[:16]


class OnlyOne(QObject):
    """Lets a second start hand its link to the window that is already open."""

    called = Signal(str)

    def __init__(self, channel: str) -> None:
        super().__init__()
        self._channel = channel
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._answer)

    def hand_over(self, link: str) -> bool:
        """Pass a link to a running ClipDock.  False when there is none."""

        socket = QLocalSocket()
        socket.connectToServer(self._channel)
        if not socket.waitForConnected(400):
            return False
        socket.write((link or "show").encode("utf-8"))
        socket.waitForBytesWritten(1000)
        # Leaving before the other side has read it would lose the link.
        socket.waitForReadyRead(5000)
        socket.disconnectFromServer()
        return True

    def listen(self) -> None:
        QLocalServer.removeServer(self._channel)
        self._server.listen(self._channel)

    def _answer(self) -> None:
        while (socket := self._server.nextPendingConnection()) is not None:
            socket.readyRead.connect(lambda socket=socket: self._read(socket))
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                self._read(socket)

    def _read(self, socket: QLocalSocket) -> None:
        text = bytes(socket.read(_HELLO_LIMIT).data()).decode("utf-8", "replace")
        if text:
            socket.write(b"ok")
            socket.flush()
            # Checked again: another program could connect here as well.
            self.called.emit(link_from(text))


def _application() -> QApplication:
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    if sys.platform == "win32":
        import ctypes

        # Gives source runs their own taskbar button and icon.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClipDock.ClipDock")
    icon = find_icon()
    if icon is not None:
        app.setWindowIcon(QIcon(str(icon)))
    return app


def run(link: str = "") -> int:
    app = _application()
    only = OnlyOne(_channel())
    if only.hand_over(f"clipdock://add?url={quote(link, safe='')}" if link else ""):
        return 0
    only.listen()
    prefer_answering_addresses()
    log = configure_logging()
    log.logger.info("application_started")
    try:
        window = MainWindow()
        only.called.connect(window.receive)
        window.show()
        window.begin()
        if link:
            window.receive(link)
        return app.exec()
    finally:
        log.logger.info("application_stopped")
        log.close()


def self_check(allow_missing_ffmpeg: bool = False) -> int:
    """Whether a packaged build can start and has its pieces."""

    from ..core import ytdlp

    app = _application()
    log = configure_logging()
    problems = []
    try:
        if find_ffmpeg() is None and not allow_missing_ffmpeg:
            problems.append("ffmpeg")
        if find_quickjs() is None:
            problems.append("quickjs")
        if find_icon() is None:
            problems.append("icon")
        if len(ytdlp.load().extractors()) < 500:
            problems.append("yt-dlp")
        window = MainWindow()
        window.show()
        app.processEvents()
        window.close()
        log.logger.info("self_check problems=%s", ",".join(problems) or "none")
    finally:
        log.close()
    return 1 if problems else 0
