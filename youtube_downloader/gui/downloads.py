"""Running several downloads at once, each with its own pause and retry."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..core import history, staging
from ..core.engine import Engine
from ..core.errors import AppError, CancelledError
from ..core.history import CANCELLED, COMPLETE, FAILED, INTERRUPTED, PARTIAL, PAUSED, QUEUED, RUNNING, History, Record
from ..core.models import AnyRequest, DownloadResult, PlaylistDownloadResult, PlaylistInfo, ProgressEvent
from .tasks import Task

MOST_AT_ONCE = 6


@dataclass
class Job:
    """A record, plus what is only true while it runs."""

    record: Record
    request: AnyRequest | None = None
    percent: float | None = 0.0
    message: str = ""
    speed: str = ""
    eta: str = ""
    task: Task | None = None
    # What a stop that has been asked for should turn into.
    stopping: str = ""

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
    # Nothing is running or waiting any more.
    idle = Signal()

    def __init__(self, engine: Engine, store: History, at_once: int = 3) -> None:
        super().__init__()
        self._engine = engine
        self._store = store
        self._at_once = at_once
        self.jobs: dict[str, Job] = {record.id: Job(record) for record in store.records}
        self._closing = False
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
        job.request = history.request_from(job.record)
        job.record.reason = job.record.action = job.record.finished = ""
        job.record.items = [item for item in job.record.items if item.get("state") == history.SAVED_ITEM and item.get("path") and Path(item["path"]).exists()]
        job.percent, job.message, job.record.state = 0.0, "Waiting", QUEUED
        self._changed(job)
        self._start_waiting()

    def remove(self, job_id: str) -> None:
        """Take a download off the list.  Finished files are never touched."""

        job = self.jobs.get(job_id)
        if job is None or job.active or job.task is not None:
            return
        self._discard_pieces(job)
        del self.jobs[job_id]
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
        stopped = all([job.task.wait(seconds) for job in self.running if job.task])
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
        for job in waiting[: max(0, self._at_once - len(self.running))]:
            self._start(job)

    def _start(self, job: Job) -> None:
        request = job.request or history.request_from(job.record)
        job.record.state, job.record.started, job.message, job.percent, job.stopping = RUNNING, history.now(), "Starting", None, ""
        job.task = Task(lambda progress, cancelled: self._engine.download(request, progress=progress, cancel_check=cancelled))
        job.task.progress.connect(lambda event, job=job: self._on_progress(job, event))
        job.task.done.connect(lambda result, job=job: self._on_done(job, result))
        job.task.failed.connect(lambda error, job=job: self._on_failed(job, error))
        job.task.finished.connect(lambda job=job: self._on_finished(job))
        self._changed(job)
        job.task.start()

    def _stop(self, job_id: str, state: str) -> None:
        job = self.jobs.get(job_id)
        if job is None:
            return
        if job.task is not None:
            job.stopping = state
            job.message = "Pausing" if state == PAUSED else "Stopping"
            job.task.cancel()
            self._changed(job, save=False)
        elif job.state == QUEUED or (state == CANCELLED and job.state in {PAUSED, INTERRUPTED, FAILED}):
            job.record.state = state
            if state == CANCELLED:
                self._discard_pieces(job)
            self._changed(job)

    def _on_progress(self, job: Job, event: ProgressEvent) -> None:
        if job.stopping:
            return
        record = job.record
        if event.info is not None:
            # A link from a batch has been read, so it has a name now.
            info = event.info
            record.title, record.site, record.thumbnail = info.title, info.site or record.site, info.thumbnail_url or ""
            record.duration = getattr(info, "duration", None)
            if isinstance(info, PlaylistInfo):
                record.total = len(info.selectable_videos)
        if event.work and event.work not in record.pieces:
            record.pieces.append(event.work)
        if event.item is not None and event.item.state != "running":
            item = event.item
            record.note_item(item.video_id, item.title, item.state, item.path, item.reason)
            self._save_timer.start()
        if event.percent is not None and event.percent >= (job.percent or 0):
            job.percent = event.percent
        elif event.phase in {"waiting", "reading"}:
            job.percent = job.percent or None
        job.message, job.speed, job.eta = event.message, event.speed or "", event.eta or ""
        self._changed(job, save=False)

    def _on_done(self, job: Job, result: DownloadResult | PlaylistDownloadResult) -> None:
        record = job.record
        if isinstance(result, PlaylistDownloadResult):
            record.state = PARTIAL if record.failures else COMPLETE
            record.reason = result.failures[0].reason if len(result.failures) == 1 else ""
        else:
            for path in result.all_paths:
                record.note_item("", record.title, history.SAVED_ITEM, path)
            record.state = PARTIAL if result.warning else COMPLETE
            record.reason = result.warning
        job.percent = 100.0

    def _on_failed(self, job: Job, error: AppError) -> None:
        record = job.record
        if isinstance(error, CancelledError):
            record.state = job.stopping or PAUSED
            record.reason = "ClipDock closed before it finished" if record.state == INTERRUPTED else ""
            return
        record.state = PARTIAL if record.files else FAILED
        record.reason, record.action = error.message, error.action

    def _on_finished(self, job: Job) -> None:
        job.task, job.request = None, None
        job.message = job.speed = job.eta = job.stopping = ""
        job.record.finished = history.now()
        if job.state == CANCELLED:
            self._discard_pieces(job)
        self._changed(job)
        if self._closing:
            return
        self._start_waiting()
        if not self.active:
            self.save()
            self.idle.emit()

    def _discard_pieces(self, job: Job) -> None:
        """Delete what arrived of a download that will not go on."""

        in_use = {folder for other in self.jobs.values() if other is not job and other.state != COMPLETE for folder in other.record.pieces}
        for folder in job.record.pieces:
            if folder not in in_use:
                staging.discard(Path(folder))
        job.record.pieces = []
