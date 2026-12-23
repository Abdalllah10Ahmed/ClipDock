"""The sizes in a playlist.

A list only names its videos.  What each of them weighs is on its own page, so
those are read in the background, a few at a time and the ticked ones first.  The
readings are kept, and used again when the videos are saved.
"""

from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from ..core.engine import Engine
from ..core.errors import AppError
from ..core.models import VideoInfo
from .tasks import Task

AT_ONCE = 3
# Sites stop answering visitors who ask for hundreds of videos in a row.
MOST = 120
# After this many failures in a row there is no point in going on.
PATIENCE = 4


class SizeReader(QObject):
    # A video's id, and what its page said.
    found = Signal(str, object)
    ended = Signal()

    def __init__(self, engine: Engine, videos: Callable[[], Iterable[VideoInfo]]) -> None:
        """``videos`` says what is still wanted, the most urgent first."""

        super().__init__()
        self._engine = engine
        self._videos = videos
        self._tasks: set[Task] = set()
        self._asked: set[str] = set()
        self._failures = 0
        self._stopped = False

    @property
    def is_running(self) -> bool:
        return bool(self._tasks)

    def go_on(self) -> None:
        """Start as many readings as there is room for."""

        while not self._stopped and len(self._tasks) < AT_ONCE and len(self._asked) < MOST and self._failures < PATIENCE:
            video = next((video for video in self._videos() if video.video_id not in self._asked), None)
            if video is None:
                break
            self._start(video)
        if not self._tasks:
            self.ended.emit()

    def _start(self, video: VideoInfo) -> None:
        self._asked.add(video.video_id)
        task = Task(lambda progress, cancelled: self._engine.look_at(video, cancel_check=cancelled))
        self._tasks.add(task)
        task.done.connect(lambda info: self._on_read(task, video, info))
        task.failed.connect(lambda error: self._on_failed(task, error))
        task.start()

    def _on_read(self, task: Task, video: VideoInfo, info: VideoInfo) -> None:
        self._tasks.discard(task)
        if self._stopped:
            return
        self._failures = 0
        self.found.emit(video.video_id, info)
        self.go_on()

    def _on_failed(self, task: Task, error: AppError) -> None:
        self._tasks.discard(task)
        if self._stopped:
            return
        # One private video says nothing about the next one.
        self._failures += error.code in {"rate_limited", "verification_required", "network_failure", "site_down"}
        self.go_on()

    def stop(self) -> None:
        self._stopped = True
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()
