"""Starting the application, once."""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ..core.binaries import find_ffmpeg, find_icon, find_quickjs
from ..core import browser_button, instance
from ..core.browser_button import link_from
from ..core.logging_setup import configure_logging
from ..core.network import prefer_answering_addresses
from .main_window import APP_NAME, MainWindow


class OnlyOne(QObject):
    """Receives what a second start hands over to the window that is open."""

    # A link, and whether there should have been one.
    called = Signal(str, bool)
    # The same as it was said, on its way from the listener's thread to this one.
    _said = Signal(str)

    def __init__(self, channel: str) -> None:
        super().__init__()
        self._said.connect(self._on_said, Qt.ConnectionType.QueuedConnection)
        self._listener = instance.Listener(self._said.emit, channel)

    def listen(self) -> None:
        self._listener.start()

    def close(self) -> None:
        self._listener.close()

    def _on_said(self, text: str) -> None:
        # Checked again: another program could connect here as well.
        self.called.emit(link_from(text), text == browser_button.UNREAD)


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


def run(link: str = "", *, unread: bool = False) -> int:
    app = _application()
    only = OnlyOne(instance.channel())
    only.listen()
    browser_button.refresh()
    prefer_answering_addresses()
    log = configure_logging()
    log.logger.info("application_started")
    try:
        window = MainWindow()
        only.called.connect(window.receive)
        window.show()
        window.begin()
        if link or unread:
            # Started by the browser button, so it should end in front of the browser.
            window.receive(link, unread)
        return app.exec()
    finally:
        only.close()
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
