"""Turning yt-dlp's hooks into one bar that only moves forward."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

from .errors import CancelledError
from .models import CancelCheck, ItemUpdate, PlaylistInfo, ProgressCallback, ProgressEvent, VideoInfo, format_size

# Joining and converting have no byte count, so the last few percent are theirs.
TRANSFER_SHARE = 95.0

_STEPS = {
    "Merger": "Joining video and sound",
    "ExtractAudio": "Converting to MP3",
    "CoverArt": "Adding cover art",
    "SubtitlesConvertor": "Converting subtitles",
}


class ProgressRelay:
    """Rate-limits events and stops the job when a cancel was asked for."""

    def __init__(self, callback: ProgressCallback | None, cancel_check: CancelCheck | None) -> None:
        self._callback = callback
        self._cancel_check = cancel_check
        self._last_emit: float | None = None

    @property
    def cancelled(self) -> bool:
        return bool(self._cancel_check and self._cancel_check())

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise CancelledError()

    def emit(
        self,
        phase: str,
        percent: float | None,
        message: str,
        *,
        speed: str | None = None,
        eta: str | None = None,
        info: VideoInfo | PlaylistInfo | None = None,
        item: ItemUpdate | None = None,
        work: str = "",
        force: bool = False,
    ) -> None:
        self.check_cancelled()
        if self._callback is None:
            return
        now = time.monotonic()
        if not (force or info or item or work) and self._last_emit is not None and now - self._last_emit < 0.1:
            return
        self._last_emit = now
        if percent is not None:
            percent = max(0.0, min(100.0, percent))
        try:
            self._callback(ProgressEvent(phase, percent, message, speed, eta, info, item, work))
        except Exception:
            pass  # drawing progress must never stop a download

    def wait(self, seconds: float) -> None:
        """Sleep, but notice a cancel straight away."""

        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            self.check_cancelled()
            time.sleep(min(0.25, remaining))


def format_speed(speed: Any) -> str | None:
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return None
    return f"{format_size(value)}/s" if value > 0 else None


def format_eta(eta: Any) -> str | None:
    try:
        seconds = int(eta)
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    if seconds < 60:
        return f"{seconds}s left"
    if seconds < 3600:
        return f"{seconds // 60} min left"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min left"


def transfer_hook(relay: ProgressRelay) -> Callable[[dict[str, Any]], None]:
    """One percentage for a download made of several files.

    Video and sound arrive as separate files that each count to 100.  Their
    bytes are added up, and the result never goes down.
    """

    streams: dict[str, tuple[float, float]] = {}
    highest = 0.0

    def hook(data: dict[str, Any]) -> None:
        nonlocal highest
        relay.check_cancelled()
        status = data.get("status")
        if status == "downloading":
            exact = data.get("total_bytes")
            size = float(exact or data.get("total_bytes_estimate") or 0)
            done = float(data.get("downloaded_bytes") or 0)
            key = str(data.get("filename") or data.get("format_id") or "media")
            # The first estimate of a fragmented file is one fragment long, so
            # it claims to be finished straight away.  It is ignored.
            if size > 0 and (exact or done < size or key in streams):
                earlier = streams.get(key, (0.0, 0.0))
                streams[key] = (max(done, earlier[0]), max(size, earlier[1]))
            percent = None
            total = sum(size for _, size in streams.values())
            if total:
                highest = max(highest, sum(min(done, size) for done, size in streams.values()) / total * TRANSFER_SHARE)
                percent = highest
            relay.emit("downloading", percent, "Downloading", speed=format_speed(data.get("speed")), eta=format_eta(data.get("eta")))
        elif status == "finished":
            relay.emit("downloading", highest or None, "Downloading", force=True)
        elif status == "converting":
            relay.emit("processing", TRANSFER_SHARE + 1, "Converting to MP4", force=True)

    return hook


def step_hook(relay: ProgressRelay) -> Callable[[dict[str, Any]], None]:
    def hook(data: dict[str, Any]) -> None:
        relay.check_cancelled()
        step = _STEPS.get(str(data.get("postprocessor")))
        if step and data.get("status") == "started":
            relay.emit("processing", TRANSFER_SHARE + 1, step, force=True)

    return hook


# ----------------------------------------------------------- helper processes

_context = threading.local()


def _track_processes(popen_type: Any) -> None:
    """Let a job know which helper programs (FFmpeg) it started."""

    if getattr(popen_type, "_clipdock_tracked", False):
        return
    original = popen_type.__init__

    def tracked(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **kwargs)
        started = getattr(_context, "processes", None)
        if started is not None:
            started.append(self)

    popen_type.__init__ = tracked
    popen_type._clipdock_tracked = True


class HelperWatch:
    """Stops FFmpeg when the job is cancelled.

    yt-dlp waits for FFmpeg without calling any hook, so without this a cancel
    during a long cut or conversion would do nothing until it finished.
    """

    def __init__(self, relay: ProgressRelay, popen_type: Any, folder: Path, *, report_size: bool = False) -> None:
        self._relay = relay
        self._folder = folder
        self._report_size = report_size
        self._processes: list[Any] = []
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="helper-watch", daemon=True)
        _track_processes(popen_type)

    def __enter__(self) -> "HelperWatch":
        _context.processes = self._processes
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._done.set()
        _context.processes = None
        self._thread.join(timeout=5)

    def _watch(self) -> None:
        from .staging import kept_bytes

        while not self._done.wait(0.25):
            running = [process for process in list(self._processes) if process.poll() is None]
            if self._relay.cancelled:
                for process in running:
                    try:
                        process.kill(timeout=0)
                    except (OSError, TypeError):
                        pass
            elif self._report_size and running:
                size = kept_bytes(self._folder)
                try:
                    self._relay.emit("downloading", None, f"Saving the clip, {format_size(size)}" if size else "Saving the clip")
                except CancelledError:
                    pass
