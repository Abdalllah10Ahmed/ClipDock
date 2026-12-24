"""Keeping ClipDock, its download engine and FFmpeg installed and current."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import settings, ytdlp
from ..core.binaries import find_ffmpeg
from ..core.dependencies import clear_cached_ffmpeg, discard_unfinished, forget_discovery, install_ffmpeg, installed_ffmpeg
from ..core.errors import AppError, CancelledError
from ..core.models import ProgressEvent
from ..core.settings import Preferences, default_settings_directory
from ..core.updates import UpdateCheck, check_for_updates, download_update, is_newer, launch_installer
from .downloads import Downloads
from .tasks import Task, Work

START_DELAY_MS = 2500
# How far FFmpeg is: it is missing, a download waits for it, it is on its way,
# it was paused, it could not be fetched, and it is here.
MISSING, NEEDED, COMING, PAUSED, TROUBLE, READY = "missing", "needed", "coming", "paused", "trouble", "ready"
_FFMPEG = "ffmpeg-install"


class Upkeep(QObject):
    # key, text, button text, what the button does
    said = Signal(str, str, str, object)
    cleared = Signal(str)
    changed = Signal()
    # One of the words above, with a ProgressEvent or a sentence where there is one.
    ffmpeg = Signal(str, object)
    # The installer is running and needs ClipDock out of the way.
    leaving = Signal()

    def __init__(self, preferences: Preferences, downloads: Downloads, is_reading: Callable[[], bool]) -> None:
        super().__init__()
        self._preferences = preferences
        self._downloads = downloads
        self._is_reading = is_reading
        self._busy: dict[str, Task] = {}
        self.engine_status = ""
        self.app_status = ""
        self.has_ffmpeg = True
        # What to do once FFmpeg is here.
        self._then: list[Callable[[], object]] = []
        self._start = QTimer(self)
        self._start.setSingleShot(True)
        self._start.setInterval(START_DELAY_MS)
        self._start.timeout.connect(self._first_look)

    def begin(self) -> None:
        self._run("ffmpeg-look", lambda progress, cancelled: self._look_for_ffmpeg(), self._on_ffmpeg_look)
        self._start.start()

    def stop(self) -> None:
        self._start.stop()
        for task in list(self._busy.values()):
            task.cancel()

    def _first_look(self) -> None:
        # Loading yt-dlp takes a moment; better now than on the first link.
        self._run("engine-load", lambda progress, cancelled: ytdlp.load(), lambda _module: self.changed.emit())
        wanted = self._preferences.flag(settings.CHECK_APP_UPDATES, True)
        if wanted:
            self.check_app(asked=False)
        if wanted or self._preferences.flag(settings.AUTO_UPDATE_ENGINE, False):
            self.check_engine(asked=False)

    def _run(self, key: str, work: Work, done: Callable[[Any], object], failed: Callable[[AppError], object] | None = None, progress: Callable[[Any], object] | None = None) -> bool:
        if key in self._busy:
            return False
        task = Task(work)
        self._busy[key] = task

        def at_the_end(follow: Callable[[Any], object] | None) -> Callable[[Any], None]:
            def run(value: Any) -> None:
                if self._busy.get(key) is task:
                    # Freed first, so that what follows may start the same work again.
                    del self._busy[key]
                    if follow is not None:
                        follow(value)

            return run

        task.done.connect(at_the_end(done))
        task.failed.connect(at_the_end(failed))
        if progress is not None:
            task.progress.connect(lambda event: progress(event) if self._busy.get(key) is task else None)
        task.start()
        return True

    def _drop(self, key: str) -> bool:
        """Stop some work and forget it at once, however long it takes to notice."""

        task = self._busy.pop(key, None)
        if task is not None:
            task.cancel()
        return task is not None

    # --------------------------------------------------------------- ClipDock

    def check_app(self, *, asked: bool = True) -> None:
        if asked:
            self.app_status = "Checking"
            self.changed.emit()
        self._run("app-check", lambda progress, cancelled: check_for_updates(), lambda result: self._on_app_check(result, asked))

    def _on_app_check(self, result: UpdateCheck, asked: bool) -> None:
        version = (result.latest or "").lstrip("vV")
        if result.available:
            self.app_status = f"{version} is available"
        else:
            self.app_status = "Up to date" if result.up_to_date else f"Could not check: {result.reason}"
        self.changed.emit()
        if not result.available:
            return
        skipped = self._preferences.text(settings.SKIPPED_APP_VERSION)
        if not asked and skipped and not is_newer(result.latest or "", skipped):
            return
        self.offered = result
        if result.can_install:
            self.said.emit("app", f"ClipDock {version} is ready to install.", "Install", lambda: self.install_app(result))
        else:
            self.said.emit("app", f"ClipDock {version} has been released.", "Open the page", lambda: self._open(result.release_url))

    @staticmethod
    def _open(address: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl(address))

    def skip_app(self) -> None:
        """Do not mention this version again; a newer one will be."""

        offered = getattr(self, "offered", None)
        if offered is not None and offered.latest:
            self._preferences.put(settings.SKIPPED_APP_VERSION, offered.latest)

    def install_app(self, check: UpdateCheck) -> None:
        version = (check.latest or "").lstrip("vV")
        self._run(
            "app-install",
            lambda progress, cancelled: download_update(check, default_settings_directory(), progress=progress, cancel_check=cancelled),
            lambda update: self._hand_over(update.path),
            lambda error: self._trouble("app", error, lambda: self.install_app(check)),
            lambda event: self.said.emit("app", f"Downloading ClipDock {version}" + (f", {event.percent:.0f}%" if event.percent else ""), "", None),
        )

    def _hand_over(self, installer: Any) -> None:
        if launch_installer(installer):
            self.leaving.emit()
        else:
            self.said.emit("app", f"The installer could not be started. It was saved to {installer}.", "", None)

    # ----------------------------------------------------------------- engine

    def check_engine(self, *, asked: bool = True, then: Callable[[str], object] | None = None) -> None:
        """Look for a newer yt-dlp.  ``then`` gets a message, or "" if updated."""

        if asked:
            self.engine_status = "Checking"
            self.changed.emit()

        def done(update: ytdlp.EngineUpdate) -> None:
            if not update.available:
                self.engine_status = "Up to date"
                self.changed.emit()
                if then is not None:
                    then("The download engine is already the newest one, so this site does not work at the moment.")
            elif asked or self._preferences.flag(settings.AUTO_UPDATE_ENGINE, False):
                self.install_engine(update.latest, then)
            else:
                self.engine_status = f"{update.latest} is available"
                self.changed.emit()
                self.said.emit("engine", "A newer download engine is available. It fixes sites that stopped working.", "Update", lambda: self.install_engine(update.latest))

        def failed(error: AppError) -> None:
            self.engine_status = error.message if asked else ""
            self.changed.emit()
            if then is not None:
                then(error.message)

        self._run("engine-check", lambda progress, cancelled: ytdlp.check_for_update(), done, failed)

    def install_engine(self, version: str, then: Callable[[str], object] | None = None) -> None:
        def failed(error: AppError) -> None:
            self.engine_status = error.message
            self.changed.emit()
            if then is not None:
                then(error.message)
            else:
                self._trouble("engine", error, lambda: self.install_engine(version))

        self._run(
            "engine-install",
            lambda progress, cancelled: ytdlp.install(version, lambda percent, message: progress((percent, message)), cancelled),
            lambda _version: self._switch_engine(then),
            failed,
            lambda step: self.said.emit("engine", f"{step[1]}, {step[0]:.0f}%", "", None),
        )

    def _switch_engine(self, then: Callable[[str], object] | None = None) -> None:
        """Use the new engine as soon as nothing depends on the old one."""

        if self._downloads.busy or self._is_reading():
            self.said.emit("engine", "The new download engine takes over when the current downloads are done.", "", None)
            QTimer.singleShot(1500, lambda: self._switch_engine(then))
            return

        def done(module: ytdlp.YtDlp) -> None:
            self.engine_status = "Updated"
            self.cleared.emit("engine")
            self.changed.emit()
            if then is not None:
                then("")

        self._run("engine-load", lambda progress, cancelled: ytdlp.reload(), done)

    def restore_engine(self) -> None:
        if not self._downloads.busy:
            ytdlp.reset()
            self.engine_status = "Using the built-in version"
            self.changed.emit()

    # ----------------------------------------------------------------- FFmpeg

    @staticmethod
    def _look_for_ffmpeg() -> bool:
        found = find_ffmpeg() is not None
        if found:
            discard_unfinished()
        return found

    def _on_ffmpeg_look(self, found: bool) -> None:
        self._note_ffmpeg(found)
        if not found:
            self.ffmpeg.emit(MISSING, None)

    def _note_ffmpeg(self, found: bool) -> None:
        self.has_ffmpeg = found
        self._downloads.hold(not found)
        self.changed.emit()

    @property
    def ffmpeg_is_coming(self) -> bool:
        return _FFMPEG in self._busy

    def ask_for_ffmpeg(self) -> None:
        """A download is waiting for it."""

        if not self.ffmpeg_is_coming:
            self.ffmpeg.emit(NEEDED, None)

    def install_ffmpeg(self, then: Callable[[], object] | None = None) -> None:
        if then is not None:
            self._then.append(then)
        if self._run(_FFMPEG, install_ffmpeg, self._on_ffmpeg_here, lambda error: self.ffmpeg.emit(TROUBLE, error.message), lambda event: self.ffmpeg.emit(COMING, event)):
            self.ffmpeg.emit(COMING, ProgressEvent("downloading", None, "Connecting"))

    def pause_ffmpeg(self) -> None:
        if self._drop(_FFMPEG):
            self.ffmpeg.emit(PAUSED, None)

    def _on_ffmpeg_here(self, _path: Any) -> None:
        # Whatever waited for it starts now.
        something_waited = bool(self._then) or any(job.held for job in self._downloads.active)
        self._note_ffmpeg(True)
        self.ffmpeg.emit(READY, something_waited)
        waiting, self._then = self._then, []
        for run in waiting:
            run()

    def remove_ffmpeg(self) -> bool:
        """Delete only the copy ClipDock installed itself."""

        if self._downloads.busy or installed_ffmpeg() is None:
            return False
        removed = clear_cached_ffmpeg()
        forget_discovery()
        self._note_ffmpeg(find_ffmpeg() is not None)
        return removed

    def _trouble(self, key: str, error: AppError, again: Callable[[], object]) -> None:
        if isinstance(error, CancelledError):
            self.cleared.emit(key)
        else:
            self.said.emit(key, error.message, "Try again", again)
