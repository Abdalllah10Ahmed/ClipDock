"""Running several downloads at once, each with its own pause and retry."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import history, staging
from ..core.engine import Engine
from ..core.errors import AppError, CancelledError
from ..core.history import CANCELLED, COMPLETE, FAILED, INTERRUPTED, PARTIAL, PAUSED, QUEUED, RUNNING, History, Record
from ..core.models import AnyRequest, DownloadMode, DownloadResult, PlaylistDownloadResult, PlaylistInfo, ProgressEvent, VideoInfo
from .tasks import Task

MOST_AT_ONCE = 6
# Text and pictures are saved the way they come; the rest passes through FFmpeg.
_WITHOUT_FFMPEG = {DownloadMode.SUBTITLES.value, DownloadMode.PHOTOS.value}


@dataclass
class Job:
    """A record, plus what is only true while it runs."""

    record: Record
    request: AnyRequest | None = None
    message: str = ""
    speed: str = ""
    eta: str = ""
    # The site could not go on where an earlier try stopped.
    restarted: bool = False
    # It cannot start before FFmpeg is installed.
    held: bool = False
    task: Task | None = None

    @property
    def state(self) -> str:
        return self.record.state

    @property
    def active(self) -> bool:
        return self.record.state in history.ACTIVE_STATES


class Downloads(QObject):
    added = Signal(object)
    changed = Signal(object)
    removed = Signal(str)
    counts_changed = Signal()
    # A download has to wait for FFmpeg.
    held = Signal()
    # Nothing is running or waiting any more.
    idle = Signal()

    def __init__(self, engine: Engine, store: History, at_once: int = 3) -> None:
        super().__init__()
        self._engine = engine
        self._store = store
        self._at_once = at_once
        self._holding = False
        self.jobs: dict[str, Job] = {record.id: Job(record) for record in store.records}
        self._closing = False
        # Tasks that were told to stop.  Their cards say so at once; the work
        # itself needs a moment more to let go of its files.
        self._leaving: dict[Task, Job] = {}
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.save)

    # --------------------------------------------------------------- questions

    def in_state(self, *states: str) -> list[Job]:
        return [job for job in self.jobs.values() if job.state in states]

    @property
    def running(self) -> list[Job]:
        return [job for job in self.jobs.values() if job.task is not None]

    @property
    def busy(self) -> bool:
        """Whether any work is still going on, also of downloads that were just paused."""

        return bool(self.running or self._leaving)

    @property
    def active(self) -> list[Job]:
        return [job for job in self.jobs.values() if job.active]

    def twin_of(self, request: AnyRequest) -> Job | None:
        """An unfinished download of the same thing to the same folder."""

        wanted = history.record_for(request)
        for job in self.active:
            record = job.record
            if (record.url, record.mode, record.folder, record.request) == (wanted.url, wanted.mode, wanted.folder, wanted.request):
                return job
        return None

    # ----------------------------------------------------------------- orders

    def set_at_once(self, count: int) -> None:
        self._at_once = max(1, min(MOST_AT_ONCE, count))
        self._start_waiting()

    def hold(self, holding: bool) -> None:
        """While FFmpeg is missing, what needs it waits instead of failing."""

        self._holding = holding
        self._start_waiting()

    def add(self, request: AnyRequest) -> Job:
        twin = self.twin_of(request)
        if twin is not None:
            return twin
        job = Job(history.record_for(request), request, message="Waiting")
        self.jobs[job.record.id] = job
        self._store.records.append(job.record)
        self.added.emit(job)
        self._changed(job)
        self._start_waiting()
        return job

    def pause(self, job_id: str) -> None:
        self._stop(job_id, PAUSED)

    def cancel(self, job_id: str) -> None:
        self._stop(job_id, CANCELLED)

    def resume(self, job_id: str) -> None:
        """Continue or repeat a download with the choices it was made with."""

        job = self.jobs.get(job_id)
        if job is None or job.task is not None or job.active:
            return
        record = job.record
        job.request = history.request_from(record)
        record.reason = record.action = record.finished = ""
        job.held = False
        record.items = [item for item in record.items if item.get("state") == history.SAVED_ITEM and item.get("path") and Path(item["path"]).exists()]
        if not any(Path(folder).is_dir() for folder in record.pieces) and not record.files:
            record.percent, record.done, record.size = 0.0, 0, 0
        job.message, record.state = "Waiting", QUEUED
        self._changed(job)
        self._start_waiting()

    def remove(self, job_id: str) -> None:
        """Take a download off the list.  Finished files are never touched."""

        job = self.jobs.get(job_id)
        if job is None or job.active or job.task is not None:
            return
        del self.jobs[job_id]
        self._discard_pieces(job)
        self._store.records = [record for record in self._store.records if record.id != job_id]
        self.removed.emit(job_id)
        self.counts_changed.emit()
        self._save_timer.start()

    def clear_finished(self) -> None:
        for job in self.in_state(COMPLETE, CANCELLED):
            self.remove(job.record.id)

    def shut_down(self, seconds: float = 8.0) -> bool:
        """Stop everything so that it can be continued next time."""

        self._closing = True
        for job in self.active:
            self._stop(job.record.id, INTERRUPTED)
        deadline = time.monotonic() + seconds
        stopped = all([task.wait(max(0.0, deadline - time.monotonic())) for task in list(self._leaving)])
        for job in self.active:
            job.record.state, job.record.reason = INTERRUPTED, "ClipDock closed before it finished"
        self.save()
        return stopped

    def save(self) -> None:
        self._save_timer.stop()
        self._store.save()

    # ---------------------------------------------------------------- running

    def _changed(self, job: Job, *, save: bool = True) -> None:
        self.changed.emit(job)
        if save:
            self.counts_changed.emit()
            self._save_timer.start()

    def _start_waiting(self) -> None:
        if self._closing:
            return
        waiting = [job for job in self.jobs.values() if job.state == QUEUED and job.task is None]
        changed = [job for job in waiting if job.held != self._must_wait(job)]
        for job in changed:
            job.held = not job.held
            self._changed(job, save=False)
        ready = [job for job in waiting if not job.held]
        for job in ready[: max(0, self._at_once - len(self.running))]:
            self._start(job)
        if any(job.held for job in changed):
            self.held.emit()

    def _must_wait(self, job: Job) -> bool:
        return self._holding and job.record.request.get("media", job.record.mode) not in _WITHOUT_FFMPEG

    def _start(self, job: Job) -> None:
        request = job.request or history.request_from(job.record)
        job.record.state, job.record.started, job.message, job.restarted = RUNNING, history.now(), "Starting", False
        task = job.task = Task(lambda progress, cancelled: self._engine.download(request, progress=progress, cancel_check=cancelled))
        # Once a card has let go of its task, what that task still says is not
        # about the card any more.
        task.progress.connect(lambda event: self._on_progress(job, event) if job.task is task else self._note_pieces(job, event))
        task.done.connect(lambda result: self._on_done(job, task, result))
        task.failed.connect(lambda error: job.task is task and self._on_failed(job, error))
        task.finished.connect(lambda: self._on_finished(job, task))
        self._changed(job)
        task.start()

    def _stop(self, job_id: str, state: str) -> None:
        job = self.jobs.get(job_id)
        if job is None:
            return
        if job.task is not None:
            self._let_go(job)
            job.record.reason = "ClipDock closed before it finished" if state == INTERRUPTED else ""
        elif not (job.state == QUEUED or (state == CANCELLED and job.state in {PAUSED, INTERRUPTED, FAILED})):
            return
        job.record.state = state
        if state == CANCELLED:
            self._discard_pieces(job)
        self._changed(job)
        self._start_waiting()

    def _let_go(self, job: Job) -> None:
        """Tell a task to stop, without waiting for it."""

        if job.task is not None:
            job.task.cancel()
            self._leaving[job.task] = job
        job.task, job.request = None, None
        job.message = job.speed = job.eta = ""
        job.record.finished = history.now()

    @staticmethod
    def _note_pieces(job: Job, event: ProgressEvent) -> None:
        if event.work and event.work not in job.record.pieces:
            job.record.pieces.append(event.work)

    def _on_progress(self, job: Job, event: ProgressEvent) -> None:
        record = job.record
        if event.info is not None:
            # A link from a batch has been read, so it has a name now.
            info = event.info
            record.title, record.site, record.thumbnail = info.title, info.site or record.site, info.thumbnail_url or ""
            record.duration = getattr(info, "duration", None)
            if isinstance(info, PlaylistInfo) and record.mode != DownloadMode.PHOTOS.value:
                record.total = len(info.selectable_videos)
            elif record.mode == DownloadMode.PHOTOS.value or isinstance(info, VideoInfo) and info.only_photos and record.mode == DownloadMode.VIDEO.value:
                # A batch does not know which of its links are photos.
                record.mode, record.total = DownloadMode.PHOTOS.value, len(record.request.get("photo_numbers") or info.photos)
                record.detail = history.detail_of(DownloadMode.PHOTOS, record.request)
        self._note_pieces(job, event)
        if event.item is not None and event.item.state != "running":
            item = event.item
            record.note_item(item.video_id, item.title, item.state, item.path, item.reason)
            self._save_timer.start()
        if event.phase == "restarted":
            record.percent, record.done = 0.0, 0
            job.restarted = True
        elif event.percent is not None:
            record.percent = max(record.percent, event.percent)
        if event.done:
            record.done, record.size, record.exact = event.done, event.size, event.exact
        job.message, job.speed, job.eta = event.message, event.speed or "", event.eta or ""
        self._changed(job, save=False)

    def _on_done(self, job: Job, task: Task, result: DownloadResult | PlaylistDownloadResult) -> None:
        if job.task is not task:
            # Stopped a moment too late: the file is there, so that is what counts.
            self._let_go(job)
        record = job.record
        if isinstance(result, PlaylistDownloadResult):
            record.state = PARTIAL if record.failures else COMPLETE
            record.reason = result.failures[0].reason if len(result.failures) == 1 else ""
        else:
            # The photos of a post were noted one by one as they came in.
            for path in [path for path in result.all_paths if path not in record.files]:
                record.note_item("", record.title, history.SAVED_ITEM, path)
            record.state = PARTIAL if result.warning else COMPLETE
            record.reason = result.warning
        record.percent = 100.0

    def _on_failed(self, job: Job, error: AppError) -> None:
        record = job.record
        if isinstance(error, CancelledError):
            record.state = PAUSED
            return
        record.state = PARTIAL if record.files else FAILED
        record.reason, record.action = error.message, error.action

    def _on_finished(self, job: Job, task: Task) -> None:
        self._leaving.pop(task, None)
        if job.task is task:
            job.task, job.request = None, None
            job.message = job.speed = job.eta = ""
            job.record.finished = history.now()
        known = job.record.id in self.jobs
        if job.task is None and (job.state in {CANCELLED, COMPLETE} or not known):
            self._discard_pieces(job)
        if known:
            self._changed(job)
        if self._closing:
            return
        self._start_waiting()
        if not self.active and not self.busy:
            self.save()
            self.idle.emit()

    def _discard_pieces(self, job: Job) -> None:
        """Delete what arrived of a download that will not go on."""

        if job in self._leaving.values():
            return  # once it has let go of the files
        in_use = {folder for other in self.jobs.values() if other is not job and other.state != COMPLETE for folder in other.record.pieces}
        for folder in job.record.pieces:
            if folder not in in_use:
                staging.discard(Path(folder))
        job.record.pieces = []
