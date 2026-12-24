"""The window: a sidebar, and beside it the downloads or the settings."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QButtonGroup, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ..core import history, settings
from ..core.engine import Engine
from ..core.errors import ACTION_INSTALL_FFMPEG, ACTION_UPDATE_ENGINE
from ..core.history import History
from ..core.links import find_links
from ..core.settings import Preferences
from . import frame, pictures
from .composer import Composer
from .download_list import FILTERS, DownloadList
from .downloads import Downloads, Job
from .first_start import SetupCard
from .settings_page import SettingsPage
from .style import L, M, S, XL, stylesheet
from .support_page import SupportPage
from .themes import colour, resolve, stored_choice
from .upkeep import Upkeep
from .widgets import Button, Notice, apply_colours, label

APP_NAME = "ClipDock"
SIDEBAR_WIDTH, NARROW_SIDEBAR = 208, 64
# Below this width the sidebar shows only its icons.
NARROW = 1000
PAGE_WIDTH = 860
# What is not about downloads: a name, and the page it opens.
_OTHER_PAGES = {"support": ("Support", 1), "settings": ("Settings", 2)}


class MainWindow(frame.FramedWindow):
    def __init__(self, engine: Engine | None = None, preferences: Preferences | None = None, store: History | None = None) -> None:
        super().__init__()
        self.setObjectName("window")
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.setMinimumSize(780, 560)
        self.preferences = preferences or Preferences()
        self.engine = engine or Engine()
        store = store or History()
        self.downloads = Downloads(self.engine, store, self.preferences.number(settings.PARALLEL, 3, 1, 6))
        self.composer = Composer(self.engine, self.preferences)
        self.upkeep = Upkeep(self.preferences, self.downloads, lambda: self.composer.is_busy)
        self.list = DownloadList(self.downloads)
        self.setup = SetupCard(is_new=not self.downloads.jobs)
        self.support_page = SupportPage()
        self.settings_page = SettingsPage(self.preferences, self.upkeep)
        self._leaving = False
        self._narrow = False
        # The painted ground, and what it was painted for.
        self._wall: tuple[tuple[Any, ...], QPixmap] | None = None
        self._build()
        self._connect()
        self._restore_place()
        self.apply_theme()
        self.list.rebuild()
        self._count()
        pictures.tidy(set(self.downloads.jobs))
        self._offer_to_continue()
        self.composer.link.setFocus()

    # ----------------------------------------------------------------- layout

    def _build(self) -> None:
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        side = self.side = QWidget()
        side.setFixedWidth(SIDEBAR_WIDTH)
        column = QVBoxLayout(side)
        column.setContentsMargins(M, L, M, L)
        column.setSpacing(2)
        name = self._name = label(APP_NAME, "title")
        name.setContentsMargins(M, 0, 0, L)
        name.setFixedHeight(46)
        name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        column.addWidget(name)
        group = QButtonGroup(self)
        self.nav: dict[str, Button] = {}
        for key, icon in (("all", "all"), ("active", "active"), ("done", "done"), ("failed", "failed"), ("support", "heart"), ("settings", "settings")):
            if key == "support":
                column.addStretch(1)
            button = Button(self._name_of(key), "nav", icon, lambda key=key: self.go(key))
            button.setCheckable(True)
            group.addButton(button)
            self.nav[key] = button
            column.addWidget(button)
        self.nav["all"].setChecked(True)
        row.addWidget(side)

        right = QVBoxLayout()
        right.setContentsMargins(0, self.title_inset, 0, 0)
        right.setSpacing(0)
        self.notice = Notice()
        holder = QHBoxLayout()
        holder.setContentsMargins(XL, S, XL, 0)
        holder.addWidget(self.notice)
        right.addLayout(holder)
        self.pages = QStackedWidget()
        for parts in ((self.setup, self.composer, self.list), (self.support_page,), (self.settings_page,)):
            self.pages.addWidget(self._page(*parts))
        right.addWidget(self.pages, 1)
        row.addLayout(right, 1)

    @staticmethod
    def _name_of(key: str) -> str:
        return (_OTHER_PAGES.get(key) or FILTERS[key])[0]

    @staticmethod
    def _page(*parts: QWidget) -> QScrollArea:
        """A scrolling page whose content stays a comfortable width."""

        content = QWidget()
        content.setMaximumWidth(PAGE_WIDTH)
        column = QVBoxLayout(content)
        column.setContentsMargins(XL, L, XL, XL)
        column.setSpacing(XL)
        for part in parts:
            column.addWidget(part)
        column.addStretch(1)
        middle = QWidget()
        centred = QHBoxLayout(middle)
        centred.setContentsMargins(0, 0, 0, 0)
        centred.addStretch(1)
        centred.addWidget(content, 1000)
        centred.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(middle)
        area.viewport().setAutoFillBackground(False)
        return area

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        narrow = self.width() < NARROW
        if narrow != self._narrow:
            self._narrow = narrow
            self.side.setFixedWidth(NARROW_SIDEBAR if narrow else SIDEBAR_WIDTH)
            self._name.setText("" if narrow else APP_NAME)
            self.composer.set_compact(narrow)
            self._count()

    def _connect(self) -> None:
        self.composer.ready.connect(self._start)
        self.composer.state_changed.connect(self._on_composer_changed)
        self.composer.fix.connect(lambda action: self._repair(action, self.composer.read_again))
        self.list.asked.connect(self._on_asked)
        self.downloads.counts_changed.connect(self._count)
        self.downloads.changed.connect(self._on_download_changed)
        self.settings_page.theme_chosen.connect(self._on_theme)
        self.settings_page.at_once_chosen.connect(self.downloads.set_at_once)
        self.settings_page.change_folder.connect(self._change_folder)
        self.settings_page.show_folder(self.composer.folder)
        self.upkeep.said.connect(self._say)
        self.upkeep.cleared.connect(self.notice.clear)
        self.upkeep.leaving.connect(self._hand_over)
        self.upkeep.ffmpeg.connect(self.setup.show_state)
        self.setup.wanted.connect(self.upkeep.install_ffmpeg)
        self.setup.paused.connect(self.upkeep.pause_ffmpeg)
        self.downloads.held.connect(self._on_held)
        self.list.steps.set_up_button.connect(self.settings_page.set_up_button)
        self.notice.dismissed.connect(self._on_notice_closed)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _scheme: self.apply_theme())
        for keys, action in (("Ctrl+L", self.focus_link), ("Ctrl+,", lambda: self.go("settings")), (QKeySequence.StandardKey.Paste, self._paste)):
            QShortcut(QKeySequence(keys), self, activated=action)

    # ------------------------------------------------------------------ looks

    def _on_theme(self, choice: str) -> None:
        self.preferences.put(settings.THEME, choice)
        self.apply_theme()

    def apply_theme(self) -> None:
        self.theme = resolve(stored_choice(self.preferences.text(settings.THEME)), glass_available=frame.supports_glass())
        colours = self.theme.colours
        self.setStyleSheet(stylesheet(self.theme))
        self.set_surface(colour(colours.base), colour(colours.text), colour(colours.hover), dark=self.theme.dark, backdrop=self.theme.backdrop)
        self.list.set_colours(colours)
        apply_colours(self, colours)
        self.update()

    def paintEvent(self, event: Any) -> None:
        painter = QPainter(self)
        if self.theme.plain:
            self._paint_ground(painter)
        else:
            # Lights and grain take a moment, so they are drawn once for each size.
            ratio = self.devicePixelRatioF()
            look = (self.theme.id, self.width(), self.height(), self.side.width(), ratio)
            if self._wall is None or self._wall[0] != look:
                wall = QPixmap(QSize(round(self.width() * ratio), round(self.height() * ratio)))
                wall.setDevicePixelRatio(ratio)
                brush = QPainter(wall)
                self._paint_ground(brush)
                brush.end()
                self._wall = look, wall
            painter.drawPixmap(0, 0, self._wall[1])
        self.paint_buttons(painter)

    def _paint_ground(self, painter: QPainter) -> None:
        """The sidebar's ground, and the page as a sheet on top of it."""

        theme, area = self.theme, QRectF(0, 0, self.width(), self.height())
        # Glass has to replace what was there, not be laid over it.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source if theme.plain else QPainter.CompositionMode.CompositionMode_SourceOver)
        theme.paint(painter, area)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = theme.line_width
        sheet = QPainterPath()
        sheet.addRoundedRect(QRectF(self.side.width() + edge / 2, self.title_inset + edge / 2, self.width() + 20, self.height() + 20), 12, 12)
        painter.fillPath(sheet, colour(theme.colours.panel))
        painter.setPen(QPen(colour(theme.colours.line), edge))
        painter.drawPath(sheet)
        theme.paint_grain(painter, area)

    def go(self, page: str) -> None:
        # Hiding the field it is in would pass the focus to some button.
        focused = QApplication.focusWidget()
        if focused is not None:
            focused.clearFocus()
        self.nav[page].setChecked(True)
        if page in _OTHER_PAGES:
            self.settings_page.refresh()
            self.pages.setCurrentIndex(_OTHER_PAGES[page][1])
            return
        self.pages.setCurrentIndex(0)
        self.composer.setVisible(page == "all")
        self.list.show_only(page)

    def focus_link(self) -> None:
        self.go("all")
        self.composer.link.setFocus()
        self.composer.link.selectAll()

    # ------------------------------------------------------------------ links

    def _on_composer_changed(self, state: str) -> None:
        self.list.set_beside_card(state != "hint")
        if state == "reading":
            # An answer about the link before is of no use any more.
            self.notice.clear("answer")

    def _paste(self) -> None:
        """Ctrl+V anywhere reads the link, unless a field wants the text."""

        focused = QApplication.focusWidget()
        if isinstance(focused, (QLineEdit, QPlainTextEdit)) and focused is not self.composer.link:
            focused.paste()
        elif find_links(QGuiApplication.clipboard().text()):
            self.go("all")
            self.composer.paste_from_clipboard()
        elif isinstance(focused, QLineEdit):
            focused.paste()

    def receive(self, link: str, unread: bool = False) -> None:
        """A link from the browser button, or from starting ClipDock twice.

        It is only read.  Saving still takes a press of Download, because any
        web page could open such a link.
        """

        self.come_forward()
        if link:
            self.go("all")
            self.composer.take(link)
        elif unread:
            self.go("all")
            self._say("answer", "The address of that page could not be read. Copy it in the browser, then press Ctrl+V here.", "", None)

    @staticmethod
    def _dropped_text(data: Any) -> str:
        parts = [url.toString() for url in data.urls()] if data.hasUrls() else []
        return "\n".join([*parts, data.text() if data.hasText() and not parts else ""])

    def dragEnterEvent(self, event: Any) -> None:
        if find_links(self._dropped_text(event.mimeData())):
            event.acceptProposedAction()

    def dropEvent(self, event: Any) -> None:
        self.go("all")
        if self.composer.take(self._dropped_text(event.mimeData())):
            event.acceptProposedAction()

    # -------------------------------------------------------------- downloads

    def _start(self, requests: list[Any]) -> None:
        picture = self.composer.picture_image if len(requests) == 1 else None
        for request in requests:
            job = self.downloads.add(request)
            if picture is not None:
                self._give_picture(job, picture)

    def _give_picture(self, job: Job, picture: Any) -> None:
        pictures.keep(job.record.id, picture)
        card = self.list.cards.get(job.record.id)
        if card is not None:
            card.set_picture(picture)

    def _on_download_changed(self, job: Job) -> None:
        """Fetch the picture once a link from a batch has been read."""

        address = job.record.thumbnail
        card = self.list.cards.get(job.record.id)
        if address and card is not None and not card.picture.has_picture and job.record.id not in self._pictures_asked:
            self._pictures_asked.add(job.record.id)
            pictures.fetch(address, job.record.url, lambda picture: self._give_picture(job, picture))

    _pictures_asked: set[str] = set()

    def _count(self) -> None:
        for key, button in self.nav.items():
            text = self._name_of(key)
            count = len(self.downloads.in_state(*FILTERS[key][1])) if key in {"active", "failed"} else 0
            text = f"{text}  {count}" if count else text
            button.setText("" if self._narrow else text)
            button.setToolTip(text if self._narrow else "")
            button.setAccessibleName(text)
        self.setup.set_waiting(any(job.held for job in self.downloads.active))

    def _on_held(self) -> None:
        self.setup.set_waiting(True)
        self.upkeep.ask_for_ffmpeg()

    def _on_asked(self, verb: str, job_id: str) -> None:
        job = self.downloads.jobs.get(job_id)
        if job is None:
            return
        record = job.record
        if verb in {"pause", "resume", "cancel", "remove"}:
            getattr(self.downloads, verb)(job_id)
        elif verb == "again":
            self.downloads.add(history.request_from(record, everything=True))
        elif verb == "open" and record.files:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(record.files[0])))
        elif verb == "folder":
            self._show_in_folder(record.files, Path(record.folder))
        elif verb == "page" and record.url.startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(record.url))
        elif verb == "copy":
            QGuiApplication.clipboard().setText(record.url)
        elif verb == "fix":
            self._repair(record.action, lambda: self.downloads.resume(job_id))

    @staticmethod
    def _show_in_folder(files: list[Path], folder: Path) -> None:
        existing = next((path for path in files if path.exists()), None)
        if existing is not None:
            subprocess.Popen(f'explorer /select,"{existing}"')
        elif folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _repair(self, action: str, again: Any) -> None:
        """Do what a failure asked for, then try the same thing again."""

        if action == ACTION_UPDATE_ENGINE:
            self._say("answer", "Looking for a newer download engine", "", None)
            self.upkeep.check_engine(then=lambda problem: self._on_engine_checked(problem, again))
        elif action == ACTION_INSTALL_FFMPEG:
            self.upkeep.install_ffmpeg(again)
        else:
            again()

    def _on_engine_checked(self, problem: str, again: Any) -> None:
        if problem:
            self._say("answer", problem, "", None)
        else:
            self.notice.clear("answer")
            again()

    def _offer_to_continue(self) -> None:
        stopped = self.downloads.in_state(history.INTERRUPTED)
        if stopped:
            count = f"{len(stopped)} downloads were" if len(stopped) > 1 else "A download was"
            self._say("continue", f"{count} not finished last time.", "Continue", lambda: self._continue(stopped))

    def _continue(self, jobs: list[Job]) -> None:
        self.notice.clear("continue")
        for job in jobs:
            self.downloads.resume(job.record.id)

    # ----------------------------------------------------------------- notice

    def _say(self, key: str, text: str, action: str, run: Any) -> None:
        self.notice.present(key, text, action, run)

    def _on_notice_closed(self, key: str) -> None:
        if key == "app" and self.upkeep.app_status.endswith("is available"):
            self.upkeep.skip_app()

    def _change_folder(self) -> None:
        self.composer.choose_folder()
        self.settings_page.show_folder(self.composer.folder)

    # ------------------------------------------------------------------ place

    def _restore_place(self) -> None:
        """Reopen where the window was, if that place is still on a screen."""

        self.resize(1060, 740)
        try:
            x, y, width, height, maximized = (int(part) for part in self.preferences.text(settings.WINDOW).split(","))
        except ValueError:
            return
        screen = QGuiApplication.screenAt(QPoint(x + 40, y + 20))
        if screen is None:
            return
        room = screen.availableGeometry()
        width, height = min(max(width, self.minimumWidth()), room.width()), min(max(height, self.minimumHeight()), room.height())
        self.resize(width, height)
        self.move(max(room.left(), min(x, room.right() - width)), max(room.top(), min(y, room.bottom() - height)))
        if maximized == 1:
            self.setWindowState(Qt.WindowState.WindowMaximized)

    # Qt adds the title bar it believes in to the height it is asked for.
    _grown = 0

    def showEvent(self, event: Any) -> None:
        asked = self.height()
        super().showEvent(event)
        if self._native and not self._grown and not self.isMaximized():
            QTimer.singleShot(0, lambda: setattr(self, "_grown", max(0, min(60, self.height() - asked))))

    def _remember_place(self) -> None:
        place = self.normalGeometry()
        if place.width() > 0:
            self.preferences.put(settings.WINDOW, f"{place.x()},{place.y()},{place.width()},{place.height() - self._grown},{int(self.isMaximized())}")

    def begin(self) -> None:
        """Start the background checks.  Separate, so tests can leave them out."""

        self.upkeep.begin()

    def _hand_over(self) -> None:
        self._leaving = True
        # Not from inside the signal that says the installer was started.
        QTimer.singleShot(0, self.close)

    def closeEvent(self, event: Any) -> None:
        active = len(self.downloads.active)
        if active and not self._leaving:
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(f"{active} downloads are not finished." if active > 1 else "A download is not finished.")
            box.setInformativeText("They stop now and can continue the next time you open ClipDock.")
            leave = box.addButton("Close ClipDock", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Keep downloading", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is not leave:
                event.ignore()
                return
        self.upkeep.stop()
        self.composer._cancel_reading()
        self.downloads.shut_down()
        self._remember_place()
        event.accept()

    def event(self, event: Any) -> bool:
        if event.type() == QEvent.Type.WindowActivate and self.composer.link.isVisible() and not self.composer.link.text():
            self.composer.link.setFocus()
        return super().event(event)
