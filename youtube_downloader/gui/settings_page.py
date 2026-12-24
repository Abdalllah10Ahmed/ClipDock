"""Settings, grouped by the question they answer."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .. import __version__
from ..core import browser_button, settings, ytdlp
from ..core.binaries import find_browser_page
from ..core.dependencies import installed_ffmpeg
from ..core.logging_setup import default_log_directory
from ..core.settings import Preferences
from ..core.updates import RELEASES_URL, REPOSITORY
from .downloads import MOST_AT_ONCE
from .frame import supports_glass
from .style import L, M, S, XL
from .theme_picker import ThemePicker
from .themes import stored_choice
from .upkeep import Upkeep
from .widgets import Button, Picker, Switch, label, line


class SettingsPage(QWidget):
    theme_chosen = Signal(str)
    at_once_chosen = Signal(int)
    change_folder = Signal()

    def __init__(self, preferences: Preferences, upkeep: Upkeep) -> None:
        super().__init__()
        self._preferences = preferences
        self._upkeep = upkeep
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S)
        layout.addWidget(label("Settings", "title"))

        self.folder_text = label("", "muted", wrap=True)
        self.at_once = Picker("Downloads at once")
        self.at_once.fill([(str(count), count) for count in range(1, MOST_AT_ONCE + 1)], preferences.number(settings.PARALLEL, 3, 1, MOST_AT_ONCE))
        self.at_once.currentIndexChanged.connect(lambda _index: self._on_at_once())
        self._section(layout, "Saving", (
            ("Folder", self.folder_text, Button("Change", action=self.change_folder.emit)),
            ("Downloads at once", label("More is not always faster; some sites slow you down.", "muted", wrap=True), self.at_once),
        ))

        self.theme = ThemePicker(stored_choice(preferences.text(settings.THEME)))
        self.theme.chosen.connect(self.theme_chosen)
        self._card(layout, "Theme", self.theme, *([] if supports_glass() else [label("Glass needs Windows 11. Here it looks like Light or Dark.", "muted", wrap=True)]))

        self.sign_in = Picker("Your login")
        self.sign_in_text = label("", "muted", wrap=True)
        self.sign_in.currentIndexChanged.connect(lambda _index: self._on_sign_in())
        self._fill_sign_in()
        self._section(layout, "Videos that need an account", (("Your login", self.sign_in_text, self.sign_in),))

        self.button_text = label("", "muted", wrap=True)
        self.button_set_up = Button("Set up", action=self._set_up_button)
        self._section(layout, "Browser button", (("Send pages to ClipDock", self.button_text, self.button_set_up),))

        self.app_text, self.engine_text, self.ffmpeg_text = (label("", "muted", wrap=True) for _ in range(3))
        self.engine_back = Button("Use built-in", "quiet", action=upkeep.restore_engine)
        self.ffmpeg_button = Button("", action=self._on_ffmpeg)
        self.auto_app = Switch("Tell me about new versions of ClipDock", preferences.flag(settings.CHECK_APP_UPDATES, True))
        self.auto_app.toggled.connect(lambda on: preferences.put(settings.CHECK_APP_UPDATES, on))
        self.auto_engine = Switch("Update the download engine by itself", preferences.flag(settings.AUTO_UPDATE_ENGINE, False))
        self.auto_engine.toggled.connect(lambda on: preferences.put(settings.AUTO_UPDATE_ENGINE, on))
        self._section(layout, "Updates", (
            ("ClipDock", self.app_text, Button("Check", action=upkeep.check_app)),
            ("Download engine", self.engine_text, self.engine_back, Button("Update", action=upkeep.check_engine)),
            ("FFmpeg", self.ffmpeg_text, self.ffmpeg_button),
            ("Tell me about new versions", label("Asks GitHub once each time ClipDock starts.", "muted", wrap=True), self.auto_app),
            ("Update the engine by itself", label("Downloads yt-dlp from PyPI and checks it before using it.", "muted", wrap=True), self.auto_engine),
        ))

        links = QHBoxLayout()
        links.setSpacing(S)
        for text, address in (("Project page", f"https://github.com/{REPOSITORY}"), ("What changed", RELEASES_URL)):
            links.addWidget(Button(text, "quiet", action=lambda address=address: QDesktopServices.openUrl(QUrl(address))))
        links.addWidget(Button("Open the log folder", "quiet", action=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(default_log_directory())))))
        links.addStretch(1)
        layout.addLayout(links)
        layout.addWidget(label("MIT licensed. Only save what you have the right to save.", "muted", wrap=True))
        layout.addStretch(1)
        upkeep.changed.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _card(layout: QVBoxLayout, title: str, *parts: QWidget) -> None:
        layout.addSpacing(M)
        layout.addWidget(label(title, "heading"))
        card = QFrame()
        card.setProperty("role", "card")
        column = QVBoxLayout(card)
        column.setContentsMargins(L, L, L, M)
        column.setSpacing(S)
        for part in parts:
            column.addWidget(part)
        layout.addWidget(card)

    def _section(self, layout: QVBoxLayout, title: str, rows: tuple[tuple, ...]) -> None:
        layout.addSpacing(M)
        layout.addWidget(label(title, "heading"))
        card = QFrame()
        card.setProperty("role", "card")
        column = QVBoxLayout(card)
        column.setContentsMargins(L, S, L, S)
        column.setSpacing(0)
        for position, (name, text, *controls) in enumerate(rows):
            if position:
                column.addWidget(line())
            row = QHBoxLayout()
            row.setContentsMargins(0, M, 0, M)
            row.setSpacing(S)
            words = QVBoxLayout()
            words.setSpacing(2)
            words.addWidget(label(name, "strong"))
            words.addWidget(text)
            row.addLayout(words, 1)
            row.addSpacing(XL)
            for control in controls:
                row.addWidget(control)
            column.addLayout(row)
        layout.addWidget(card)

    # ----------------------------------------------------------------- facts

    def show_folder(self, folder: Path) -> None:
        self.folder_text.setText(str(folder))

    def refresh(self) -> None:
        version, built_in = ytdlp.current_version(), ytdlp.bundled_version()
        status = f". {self._upkeep.app_status}" if self._upkeep.app_status else ""
        self.app_text.setText(f"Version {__version__}{status}")
        status = f". {self._upkeep.engine_status}" if self._upkeep.engine_status else ""
        self.engine_text.setText(f"yt-dlp {version}{status}")
        self.engine_back.setVisible(ytdlp.version_key(version) > ytdlp.version_key(built_in) > ())
        ours = installed_ffmpeg() is not None
        self.ffmpeg_text.setText("Installed by ClipDock" if ours else "Found on this computer" if self._upkeep.has_ffmpeg else "Missing. Needed to join video and sound, and for MP3.")
        self.ffmpeg_button.setText("Remove" if ours else "Install")
        self.ffmpeg_button.setVisible(ours or not self._upkeep.has_ffmpeg)
        ready = browser_button.is_registered()
        self.button_text.setText("Ready. The page opened again shows how to use it." if ready else "Adds a button to your browser that opens the current page here.")
        self.button_set_up.setText("Show how" if ready else "Set up")

    # --------------------------------------------------------------- choices

    def _on_at_once(self) -> None:
        self._preferences.put(settings.PARALLEL, self.at_once.value)
        self.at_once_chosen.emit(self.at_once.value)

    def _fill_sign_in(self) -> None:
        file, browser = self._preferences.text(settings.SIGN_IN_FILE), self._preferences.text(settings.SIGN_IN_BROWSER)
        entries = [("Not used", ""), ("From Firefox", "firefox"), (f"From {Path(file).name}" if file else "From a cookies file\u2026", "file")]
        self.sign_in.fill(entries, "file" if file else browser)
        explained = {
            "": "Some videos only open when you are logged in, such as private or 18+ ones. Most do not need this. If you use Firefox, ClipDock can borrow your login from there. Chrome and Edge do not allow it.",
            "firefox": "ClipDock uses the login you have in Firefox, and only when a site asks for one. YouTube may limit accounts that are used this way.",
            "file": f"ClipDock uses the login saved in {file}, and only when a site asks for one. Keep this file to yourself.",
        }
        self.sign_in_text.setText(explained["file" if file else browser if browser in explained else ""])

    def _on_sign_in(self) -> None:
        choice, file = self.sign_in.value, ""
        if choice == "file":
            file, _ = QFileDialog.getOpenFileName(self, "Choose a cookies.txt file", str(Path.home()), "Cookies (*.txt)")
        self._preferences.put(settings.SIGN_IN_FILE, file)
        self._preferences.put(settings.SIGN_IN_BROWSER, choice if choice == "firefox" else "")
        self._fill_sign_in()

    def _set_up_button(self) -> None:
        browser_button.register()
        page = find_browser_page()
        if page is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(page)))
        self.refresh()

    def _on_ffmpeg(self) -> None:
        if installed_ffmpeg() is not None:
            self._upkeep.remove_ffmpeg()
        else:
            self._upkeep.install_ffmpeg()
