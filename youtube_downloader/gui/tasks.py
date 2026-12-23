"""Work done off the window's thread."""

from __future__ import annotations

import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from ..core.errors import friendly_error
from ..core.logging_setup import get_logger

Work = Callable[[Callable[[object], None], Callable[[], bool]], Any]


class Task(QObject):
    """One piece of background work.

    ``work`` receives a function to report progress and one that says whether
    to stop.  The signals arrive on the thread the task was created on, and
    exactly one of ``done`` and ``failed`` is sent.
    """

    progress = Signal(object)
    done = Signal(object)
    failed = Signal(object)
    finished = Signal()

    _alive: set["Task"] = set()

    def __init__(self, work: Work) -> None:
        super().__init__()
        self._work = work
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="clipdock-task", daemon=True)

    def start(self) -> "Task":
        # Kept until it ends: Qt would otherwise delete it under the thread.
        Task._alive.add(self)
        self.finished.connect(lambda: Task._alive.discard(self))
        self._thread.start()
        return self

    def cancel(self) -> None:
        self._stop.set()

    def wait(self, seconds: float) -> bool:
        self._thread.join(seconds)
        return not self._thread.is_alive()

    def _send(self, signal: Any, *values: object) -> None:
        try:
            signal.emit(*values)
        except RuntimeError:
            pass  # the window is already gone

    def _run(self) -> None:
        try:
            result = self._work(lambda event: self._send(self.progress, event), self._stop.is_set)
        except BaseException as error:
            mapped = friendly_error(error)
            get_logger().info("task_ended category=%s exception=%s", mapped.code, type(error).__name__)
            self._send(self.failed, mapped)
        else:
            self._send(self.done, result)
        self._send(self.finished)
