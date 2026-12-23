"""Running the real window without a screen."""

from __future__ import annotations

import os
import time
from typing import Any, Callable
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Without real fonts every text has another width than on a real screen.
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts"))

from PySide6.QtWidgets import QApplication, QMessageBox

from tests.support import SiteTestCase
from youtube_downloader.core.history import History
from youtube_downloader.core.settings import Preferences
from youtube_downloader.gui import pictures
from youtube_downloader.gui.main_window import MainWindow


def application() -> QApplication:
    return QApplication.instance() or QApplication([])


def wait(condition: Callable[[], Any], seconds: float = 20.0) -> bool:
    """Run the event loop until something is true.

    Not QTest.qWait: it keeps Python's lock, so background work would not run.
    """

    end = time.monotonic() + seconds
    while time.monotonic() < end:
        application().processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return bool(condition())


class WindowTestCase(SiteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.app = application()
        no_pictures = mock.patch.object(pictures, "fetch", lambda *_: None)
        no_pictures.start()
        self.addCleanup(no_pictures.stop)
        self.open()

    def open(self) -> MainWindow:
        """A new window over the same settings and history, like a restart."""

        self.window = MainWindow(engine=self.engine, preferences=Preferences(), store=History())
        self.window.composer.set_folder(self.folder)
        self.window.show()
        self.composer, self.downloads = self.window.composer, self.window.downloads
        self.addCleanup(self.close)
        return self.window

    def close(self) -> None:
        self.window._leaving = True
        self.window.close()
        self.app.processEvents()

    def paste(self, text: str) -> None:
        self.assertTrue(self.composer.take(text))
        self.assertTrue(wait(lambda: not self.composer.is_reading), "the link was never read")

    def save(self, *names: str) -> list[Any]:
        for name in names:
            self.paste(f"https://site.test/{name}")
            self.composer.download.click()
        return list(self.downloads.jobs.values())[-len(names):]

    def finish(self) -> None:
        self.assertTrue(wait(lambda: not self.downloads.active and not self.downloads.running), "the downloads never ended")

    @staticmethod
    def answer(text: str) -> Any:
        """Press the message box button that has this text."""

        def execute(box: QMessageBox) -> int:
            asked.append(box.text())
            button = next(button for button in box.buttons() if button.text() == text)
            mock.patch.object(box, "clickedButton", lambda: button, create=True).start()
            box.clickedButton = lambda: button  # type: ignore[method-assign]
            return 0

        asked: list[str] = []
        patcher = mock.patch.object(QMessageBox, "exec", execute)
        patcher.asked = asked  # type: ignore[attr-defined]
        return patcher
