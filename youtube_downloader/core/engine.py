"""Reading links and saving what they point to, through yt-dlp."""

from __future__ import annotations

import copy
import logging
import os
import random
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from io import StringIO
from pathlib import Path
from typing import Any, Callable

from . import formats, links, network, pages, staging, ytdlp
from .binaries import find_quickjs, require_ffmpeg
from .errors import ACTION_NONE, AppError, CancelledError, DownloadFailure, ExtractionError, StorageError, UnsupportedContentError, failure, friendly_error, safe_log_error
from .logging_setup import SafeYtDlpLogger, get_logger
from .models import (
    AUDIO_BITRATES, MAX_SUBTITLE_LANGUAGES, AnyRequest, CancelCheck, DownloadMode, DownloadRequest, DownloadResult, ItemUpdate, LinkDownloadRequest,
    PlaylistDownloadRequest, PlaylistDownloadResult, PlaylistInfo, PlaylistMedia, PlaylistQuality, ProgressCallback, SiteAccess, SubtitleSource, Trim, VideoInfo,
)
from .progress import HelperWatch, ProgressRelay, step_hook, transfer_hook
from .settings import default_settings_directory
from .urls import UrlValidationError, normalize_media_url

# Longer lists are cut here; reading a channel of 20,000 videos takes minutes.
MAX_PLAYLIST_VIDEOS = 1000
READ_ATTEMPTS = 3
# Some sites leave a visitor that is not a browser waiting instead of refusing
# it, so the first try does not wait long.
FIRST_TIMEOUT, TIMEOUT = 8, 20
# After this many seconds of failing, trying yet again only wastes time.
READ_BUDGET = 45.0
_RETRY_CODES = frozenset({"network_failure", "site_down", "rate_limited", "download_failed"})
# Failures that can mean "you do not look like a browser".  A page yt-dlp cannot
# make sense of is often one made for robots.
_BLOCKED_CODES = frozenset({"refused", "network_failure", "verification_required", "extractor_changed"})
_SIGN_IN_CODES = frozenset({"login_required", "age_restricted", "verification_required", "private", "premium"})
# Failures after which the page itself is read, without yt-dlp's own rules for
# the site.  "not_found" is among them because an address yt-dlp worked out can
# be gone while the page is fine; a site that says "removed" is believed.
_PAGE_CODES = frozenset({"unsupported_url", "extractor_changed", "refused", "verification_required", "not_found", "download_failed", "no_media", "format_unavailable", "site_down"})
# Answers that solving YouTube's challenge would not change.
_FINAL_CODES = frozenset({"private", "age_restricted", "region_locked", "premium", "live_event", "copyright", "unavailable", "not_found", "rate_limited", "network_failure"})
# When these hit several videos in a row the site has stopped answering, and
# asking for the next two hundred would only make it worse.
_STOP_CODES = frozenset({"rate_limited", "verification_required", "network_failure", "site_down"})
_STOP_AFTER = 3

# yt-dlp gives up on HTTP 429 at once, so the waiting has to happen here.
MEDIA_RATE_LIMIT_WAITS = (60.0, 120.0)
SMALL_RATE_LIMIT_WAITS = (10.0, 30.0)
CAPTION_INTERVAL = 0.6

_KEEP_READ_SECONDS = 600
_CLOSED_TITLES = {"[Private video]": "Private video", "[Deleted video]": "Deleted video"}
_CLOSED_AVAILABILITY = {"private": "Private video", "needs_auth": "Needs an account", "premium_only": "For paying subscribers", "subscriber_only": "For channel members"}
_BROWSER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
MAX_IMAGE_BYTES = 20 * 1024 * 1024


def detect_js_runtimes() -> dict[str, dict[str, str]]:
    """JavaScript runtimes for YouTube's challenge.

    A Deno or Node that is already installed is quicker, so it is offered too;
    the small QuickJS that ships with ClipDock is always there as well.
    """

    found: dict[str, dict[str, str]] = {name: {} for name in ("deno", "node") if shutil.which(name)}
    quickjs = find_quickjs()
    if quickjs is not None:
        found["quickjs"] = {"path": str(quickjs)}
    return found or {"deno": {}}


def _backoff(n: int) -> float:
    """Seconds before retry number ``n``; yt-dlp passes it by that name."""

    return min(2.0**n, 30.0) + random.uniform(0.0, 0.75)


@dataclass
class _Plan:
    """What one mode asks of yt-dlp."""

    extension: str
    identity: tuple[object, ...]
    options: dict[str, Any]
    languages: tuple[str, ...] = ()
    # (postprocessor factory, stage)
    steps: tuple[tuple[Callable[[Any], Any], str], ...] = ()
    waits: tuple[float, ...] | None = None
    needs_ffmpeg: bool = True


@dataclass
class _Recent:
    """Pages read a moment ago, so pressing Download does not read them again."""

    pages: "OrderedDict[tuple[str, int], tuple[float, dict[str, Any]]]" = field(default_factory=OrderedDict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def put(self, key: tuple[str, int], raw: dict[str, Any]) -> None:
        with self.lock:
            self.pages[key] = (time.monotonic(), raw)
            while len(self.pages) > 24:
                self.pages.popitem(last=False)

    def take(self, key: tuple[str, int]) -> dict[str, Any] | None:
        with self.lock:
            read_at, raw = self.pages.get(key, (0.0, None))
            if raw is None or time.monotonic() - read_at > _KEEP_READ_SECONDS:
                return None
            return copy.deepcopy(raw)

    def drop(self, key: tuple[str, int]) -> None:
        with self.lock:
            self.pages.pop(key, None)


class Engine:
    def __init__(
        self,
        *,
        ffmpeg_path: Path | None = None,
        logger: logging.Logger | None = None,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        access: Callable[[], SiteAccess] = SiteAccess,
    ) -> None:
        self._ffmpeg_path = ffmpeg_path
        self._logger = logger or get_logger()
        self._ydl_factory = ydl_factory
        self._access = access
        self._recent = _Recent()

    # ---------------------------------------------------------------- options

    def _new_ydl(self, options: dict[str, Any]) -> Any:
        return self._ydl_factory(options) if self._ydl_factory else ytdlp.load().YoutubeDL(options)

    def _options(self, relay: ProgressRelay, via: tuple[str, ...] = ()) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "noprogress": True,
            "noplaylist": True,
            "logger": SafeYtDlpLogger(self._logger),
            "socket_timeout": TIMEOUT,
            "retries": 5,
            "fragment_retries": 8,
            "file_access_retries": 3,
            "retry_sleep_functions": {"http": _backoff, "fragment": _backoff, "extractor": _backoff, "file_access": lambda n: 0.5},
            "continuedl": True,
            "overwrites": False,
            "concurrent_fragment_downloads": 4,
            "windowsfilenames": True,
            "trim_file_name": 180,
            # Holds YouTube's solved player code, which takes seconds to redo.
            "cachedir": str(default_settings_directory() / "cache"),
            "js_runtimes": {} if "quick" in via else detect_js_runtimes(),
            "progress_hooks": [transfer_hook(relay)],
            "postprocessor_hooks": [step_hook(relay)],
        }
        if "impersonate" in via:
            options["impersonate"] = ytdlp.load().ImpersonateTarget("chrome")
        if "sign_in" in via:
            access = self._access()
            if access.browser:
                options["cookiesfrombrowser"] = (access.browser,)
            if access.cookie_file:
                try:
                    # Given as text because yt-dlp writes back to a file it is
                    # handed, and this one belongs to the user.
                    options["cookiefile"] = StringIO(Path(access.cookie_file).read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError) as error:
                    raise StorageError("The cookies file chosen in Settings could not be read.") from error
        return options

    # ---------------------------------------------------------------- reading

    def inspect(self, raw_url: str, *, progress: ProgressCallback | None = None, cancel_check: CancelCheck | None = None) -> VideoInfo | PlaylistInfo:
        """Read a link and say what it is: one item, or a list of them."""

        relay = ProgressRelay(progress, cancel_check)
        relay.emit("reading", None, "Reading the link", force=True)
        try:
            url = normalize_media_url(raw_url)
        except UrlValidationError as error:
            raise ExtractionError(str(error), code="invalid_url", action=ACTION_NONE) from error
        return self._inspect(url, relay)

    def _inspect(self, url: str, relay: ProgressRelay, entry: int = 0) -> VideoInfo | PlaylistInfo:
        guess = links.guess(url)
        if guess.blocked:
            raise UnsupportedContentError(guess.blocked, code="not_possible")
        if guess.mode is DownloadMode.THUMBNAIL:
            name = Path(url.split("?", 1)[0]).stem or "Image"
            return VideoInfo(video_id=name, title=name, thumbnail_url=url, normalized_url=url, site=guess.site)
        raw, via = self._read(links.reading_url(url), relay, entry)
        relay.check_cancelled()
        info = self._describe(raw, url, via, entry)
        if isinstance(info, VideoInfo) and guess.playlist_url:
            info = replace(info, playlist_url=guess.playlist_url)
        return info

    def _another_way(self, url: str, code: str, via: tuple[str, ...]) -> tuple[str, ...] | None:
        """A different approach for a site that refused the last one."""

        if "quick" in via and code not in _FINAL_CODES:
            return tuple(item for item in via if item != "quick")
        if code in _SIGN_IN_CODES and "sign_in" not in via and self._access().configured:
            return (*via, "sign_in")
        if code in _BLOCKED_CODES and "impersonate" not in via:
            return (*via, "impersonate")
        # A page that asks for an account shows visitors a teaser at best, so it
        # is only read where there is a known way to the real thing.
        if "page" not in via and (code in _PAGE_CODES and pages.worth_reading(url) or code == "login_required" and pages.has_route(url)):
            return (*(item for item in via if item != "impersonate"), "impersonate", "page")
        return None

    def _read(self, url: str, relay: ProgressRelay, entry: int) -> tuple[dict[str, Any], tuple[str, ...]]:
        # YouTube's challenge takes seconds to solve and is not needed to list
        # the qualities.  Saving tries without it as well, and solves it then
        # if the site insists.
        via: tuple[str, ...] = ("quick",) if links.site_name(url).startswith("YouTube") else ("impersonate", "page") if pages.comes_first(url) else ()
        first_problem: AppError | None = None
        started = time.monotonic()
        attempt = 0
        while True:
            relay.check_cancelled()
            try:
                options = self._options(relay, via)
                options.update({"extract_flat": "in_playlist", "playlistend": MAX_PLAYLIST_VIDEOS + 1, "logger": SafeYtDlpLogger(self._logger, _page_counter(relay))})
                if attempt == 0 and "impersonate" not in via:
                    options["socket_timeout"] = FIRST_TIMEOUT
                if entry:
                    options["playlist_items"] = str(entry)
                with self._new_ydl(options) as ydl:
                    raw = ydl.extract_info(_address(url, via), download=False)
                    tidy = getattr(ydl, "sanitize_info", None)
                    raw = tidy(raw) if tidy else raw
                if not isinstance(raw, dict) or raw.get("entries") is not None and not any(raw["entries"]):
                    raise failure("no_media")
                if "quick" in via and not raw.get("entries") and len({formats.height_of(item) for item in raw.get("formats") or []}) < 3:
                    via = tuple(item for item in via if item != "quick")
                    continue
                return raw, tuple(item for item in via if item != "quick")
            except Exception as error:
                if relay.cancelled:
                    raise CancelledError() from error
                mapped = friendly_error(error)
                attempt += 1
                other = self._another_way(url, mapped.code, via)
                if other is not None and (mapped.code != "site_down" or attempt > 1):
                    self._logger.info("read_another_way reason=%s via=%s", mapped.code, ",".join(other))
                    if "page" in other:
                        first_problem = mapped
                    via, attempt = other, 0
                    continue
                if mapped.code not in _RETRY_CODES or attempt >= READ_ATTEMPTS or time.monotonic() - started > READ_BUDGET:
                    safe_log_error(self._logger, error, operation="read")
                    # What yt-dlp said about the site explains more than that
                    # nothing was found on the page either.
                    if first_problem is not None and mapped.code in {"unsupported_url", "refused"}:
                        raise first_problem from error
                    raise mapped from error
                relay.emit("waiting", None, "The site did not answer, trying again", force=True)
                relay.wait(_backoff(attempt))

    def _describe(self, raw: dict[str, Any], url: str, via: tuple[str, ...], entry: int = 0) -> VideoInfo | PlaylistInfo:
        if raw.get("_type") not in {"playlist", "multi_video"} and raw.get("entries") is None:
            return self._describe_video(raw, url, via, entry)
        entries = [item for item in raw.get("entries") or [] if isinstance(item, dict)]
        if not entries:
            raise failure("no_media")
        if len(entries) == 1 and entries[0].get("formats"):
            # A post that wraps a single video.
            return self._describe_video(entries[0], url, via, entry or 1)
        title = _one_line(raw.get("title") or raw.get("uploader") or "Playlist")
        videos = [video for position, item in enumerate(entries[:MAX_PLAYLIST_VIDEOS], 1) if (video := self._describe_entry(item, url, via, position, title))]
        if not any(video.selectable for video in videos):
            raise ExtractionError("Nothing in this playlist can be downloaded.", code="empty_playlist", action=ACTION_NONE)
        return PlaylistInfo(
            playlist_id=str(raw.get("id") or url),
            title=title,
            videos=tuple(videos),
            normalized_url=url,
            site=links.site_name(url),
            thumbnail_url=formats.largest_thumbnail(raw) or next((video.thumbnail_url for video in videos if video.thumbnail_url), None),
            truncated=len(entries) > MAX_PLAYLIST_VIDEOS,
        )

    def _describe_entry(self, item: dict[str, Any], page: str, via: tuple[str, ...], position: int, listed_in: str) -> VideoInfo | None:
        if item.get("formats"):
            return self._describe_video(item, page, via, position)
        address = str(item.get("url") or item.get("webpage_url") or "")
        if not address:
            return None
        title = _one_line(item.get("title")) or f"{listed_in} ({position})"
        reason = _CLOSED_TITLES.get(title) or _CLOSED_AVAILABILITY.get(str(item.get("availability") or ""), "")
        if not reason and item.get("live_status") == "is_upcoming":
            reason = "Not started yet"
        return VideoInfo(
            video_id=str(item.get("id") or address),
            title=title,
            duration=formats.number(item.get("duration")),
            thumbnail_url=formats.largest_thumbnail(item),
            audio_available=True,
            normalized_url=address,
            selectable=not reason,
            unavailable_reason=reason,
            site=links.site_name(address),
            uploader=_one_line(item.get("channel") or item.get("uploader") or ""),
        )

    def _describe_video(self, raw: dict[str, Any], url: str, via: tuple[str, ...], entry: int = 0) -> VideoInfo:
        streams = raw.get("formats") or ([raw] if raw.get("url") else [])
        for stream in streams:
            # FFmpeg makes its own connections, so it needs the better address.
            stream.update({key: network.secured(str(stream[key])) for key in ("url", "manifest_url") if stream.get(key)})
        duration = formats.number(raw.get("duration"))
        qualities = tuple(formats.build_qualities(streams, duration))
        audio = any(formats.carries_audio(item) for item in streams if isinstance(item, dict) and not formats.is_storyboard(item))
        thumbnail = formats.largest_thumbnail(raw)
        if not (qualities or audio or thumbnail):
            raise failure("no_media")
        self._recent.put((url, entry), raw)
        return VideoInfo(
            video_id=str(raw.get("id") or raw.get("display_id") or url),
            title=_tidy_title(raw),
            duration=duration,
            thumbnail_url=thumbnail,
            qualities=qualities,
            audio_available=audio,
            is_live=bool(raw.get("is_live")),
            normalized_url=url,
            subtitle_tracks=formats.subtitle_tracks(raw),
            audio_tracks=formats.audio_tracks(streams),
            site=links.site_name(url),
            uploader=_one_line(raw.get("channel") or raw.get("uploader") or raw.get("artist") or ""),
            entry_index=entry,
            via=via,
        )

    # ----------------------------------------------------------------- saving

    def download(self, request: AnyRequest, *, progress: ProgressCallback | None = None, cancel_check: CancelCheck | None = None) -> DownloadResult | PlaylistDownloadResult:
        relay = ProgressRelay(progress, cancel_check)
        try:
            if isinstance(request, LinkDownloadRequest):
                return self._save_link(request, relay)
            if isinstance(request, PlaylistDownloadRequest):
                return self._save_playlist(request, relay)
            return self._save_one(request, relay)
        except AppError:
            raise
        except Exception as error:
            if relay.cancelled:
                raise CancelledError() from error
            safe_log_error(self._logger, error, operation="download")
            raise friendly_error(error) from error

    def _save_link(self, request: LinkDownloadRequest, relay: ProgressRelay) -> DownloadResult | PlaylistDownloadResult:
        relay.emit("reading", None, "Reading the link", force=True)
        info = self._inspect(normalize_media_url(request.url), relay)
        relay.emit("reading", None, "Starting", info=info)
        if isinstance(info, PlaylistInfo):
            try:
                media = PlaylistMedia(request.media.value)
            except ValueError as error:
                raise UnsupportedContentError("This link is a playlist. Paste it on its own to choose from it.") from error
            return self._save_playlist(
                PlaylistDownloadRequest(
                    info.normalized_url, request.output_dir, info, request.quality, media, request.audio_bitrate, preference=request.preference,
                    subtitle_format=request.subtitle_format, subtitle_source=request.subtitle_source, subtitle_language=request.subtitle_language, embed_cover=request.embed_cover,
                ),
                relay,
            )
        return self._save_one(self._resolve(request, info, request.media, request.quality), relay)

    @staticmethod
    def _resolve(request: Any, info: VideoInfo, mode: DownloadMode, target: PlaylistQuality | None) -> DownloadRequest:
        """A complete request, now that the item's real formats are known."""

        quality = None
        if mode is DownloadMode.VIDEO:
            quality = formats.nearest_quality(info.qualities, target or PlaylistQuality(4320))
            if quality is None:
                raise UnsupportedContentError("There is sound here but no video. Choose Audio instead." if info.audio_available else "There is no video here.")
        return DownloadRequest(
            url=info.normalized_url, output_dir=request.output_dir, mode=mode, info=info, quality=quality, audio_bitrate=request.audio_bitrate,
            audio_track_id=getattr(request, "audio_track_id", ""), merge_audio_track=getattr(request, "merge_audio_track", True),
            keep_original_audio=getattr(request, "keep_original_audio", True), preference=request.preference, subtitle_format=request.subtitle_format,
            subtitle_source=request.subtitle_source, subtitle_language=getattr(request, "subtitle_language", ""), embed_cover=request.embed_cover,
            trim=getattr(request, "trim", None),
        )

    def _plan(self, request: DownloadRequest) -> _Plan:
        info, module = request.info, None if self._ydl_factory else ytdlp.load()
        if info.is_live:
            raise UnsupportedContentError("This is live right now. It can be saved once the stream has ended.", code="live_event")
        trimmed = request.trim.label if request.trim else ""
        if request.mode is DownloadMode.VIDEO:
            if request.quality is None:
                raise DownloadFailure("Choose a video quality first.", code="quality_missing")
            track = request.audio_track_id if request.merge_audio_track else ""
            both = bool(track and request.keep_original_audio and not request.quality.has_audio)
            options: dict[str, Any] = {
                "format": formats.video_selector(request.quality, request.preference, audio_track=track, keep_original=request.keep_original_audio, clip=bool(request.trim)),
                "merge_output_format": "mp4",
                "audio_multistreams": both,
            }
            if track:
                options["postprocessor_args"] = {"merger": _track_labels(info, track, 1 if both else 0)}
            steps = ((lambda ydl: _to_mp4(module, ydl), "post_process"),) if module else ()
            plan = _Plan(".mp4", ("video", options["format"], trimmed), options, steps=steps)
        elif request.mode is DownloadMode.AUDIO:
            if request.audio_bitrate not in AUDIO_BITRATES:
                raise DownloadFailure("Choose an MP3 quality first.", code="bitrate_missing")
            if not info.audio_available:
                raise UnsupportedContentError("There is no sound in this one.")
            options = {
                "format": f"{request.audio_track_id}/ba[ext=m4a]/ba/b" if request.audio_track_id else "ba[ext=m4a]/ba/b",
                "postprocessors": [
                    {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(request.audio_bitrate)},
                    {"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False, "add_infojson": False},
                ],
            }
            steps = ()
            if request.embed_cover:
                options["writethumbnail"] = True
                steps = ((lambda ydl: _cover_picture(module, ydl), "before_dl"), (lambda ydl: _cover_art(module, ydl), "post_process")) if module else ()
            plan = _Plan(".mp3", ("audio", request.audio_track_id, request.audio_bitrate, trimmed), options, steps=steps)
        elif request.mode is DownloadMode.SUBTITLES:
            automatic = request.subtitle_source is SubtitleSource.AUTO
            tracks = info.automatic_subtitle_tracks if automatic else info.manual_subtitle_tracks
            offered = sorted({track.language_code for track in tracks})
            languages = tuple(code for code in offered if code == request.subtitle_language) if request.subtitle_language else tuple(offered[:MAX_SUBTITLE_LANGUAGES])
            if not languages:
                raise UnsupportedContentError("This video has no automatic subtitles in that language." if automatic else "The author did not add these subtitles to the video.", code="subtitles_missing")
            wanted = request.subtitle_format.value
            options = {
                "skip_download": True,
                "writesubtitles": not automatic,
                "writeautomaticsub": automatic,
                "subtitlesformat": f"{wanted}/vtt/srt/best",
                "subtitleslangs": list(languages),
                "sleep_interval_subtitles": CAPTION_INTERVAL if len(languages) > 2 else 0,
                # Only runs when the site had no file in the wanted format.
                "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": wanted, "when": "before_dl"}],
            }
            plan = _Plan(f".{wanted}", ("subtitles", automatic, *languages), options, languages, waits=SMALL_RATE_LIMIT_WAITS, needs_ffmpeg=False)
        else:
            raise DownloadFailure("That kind of download is not supported.", code="mode_invalid")
        if request.trim and request.mode is not DownloadMode.SUBTITLES:
            if module is None or request.trim.end is not None and request.trim.end <= request.trim.start:
                raise DownloadFailure("The end of the clip has to come after its start.", code="trim_invalid", action=ACTION_NONE)
            end = request.trim.end if request.trim.end is not None else float("inf")
            plan.options["download_ranges"] = module.download_range_func(None, [(request.trim.start, end)])
            # Microseconds.  Left alone, FFmpeg waits for a stalled site forever.
            plan.options["external_downloader_args"] = {"ffmpeg_i": ["-rw_timeout", str(TIMEOUT * 1_000_000)]}
            if request.mode is DownloadMode.VIDEO:
                # Without this a cut starts at the nearest keyframe, which can
                # be several seconds away from the time that was typed.
                plan.options["force_keyframes_at_cuts"] = True
                if info.audio_available:
                    plan.steps = ((lambda ydl: _sound_check(module, ydl), "post_process"), *plan.steps)
                if not request.quality.has_audio or request.quality.extension in {"mp4", "m4v"}:
                    # Anything else, such as WebM, cannot hold these codecs.
                    plan.options["external_downloader_args"]["ffmpeg_o"] = ["-c:v", "libx264", "-crf", "19", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k"]
        return plan

    def _save_one(self, request: DownloadRequest, relay: ProgressRelay) -> DownloadResult:
        output_dir = _usable_folder(request.output_dir)
        if request.mode is DownloadMode.THUMBNAIL:
            return self._save_image(request, output_dir, relay)
        plan = self._plan(request)
        options = {**self._options(relay, request.info.via), **plan.options}
        try:
            options["ffmpeg_location"] = str(self._ffmpeg_path or require_ffmpeg())
        except AppError:
            if plan.needs_ffmpeg:
                raise
        work = staging.work_folder(output_dir, request.info.site, request.info.video_id, request.info.entry_index, *plan.identity)
        if not staging.names.claim(work, may_exist=True):
            raise DownloadFailure("This is already downloading to that folder.", code="duplicate", action=ACTION_NONE)
        targets: tuple[Path, ...] = ()
        try:
            try:
                staging.prepare(work)
            except OSError as error:
                raise StorageError("The download folder cannot be written to.") from error
            options["paths"] = {"home": str(output_dir), "temp": str(work)}
            options["outtmpl"] = {"default": "%(title).150B.%(ext)s"}
            relay.emit("starting", 0.0, "Starting", work=str(work))
            stem, targets = self._claim_name(request, plan, options, output_dir)
            staging.adopt_older_pieces(work, stem)
            options["outtmpl"] = {"default": f"{stem.replace('%', '%%')}.%(ext)s"}
            self._logger.info("download_started mode=%s", request.mode.value)
            return self._run(request, plan, options, work, targets, relay)
        finally:
            staging.names.release(work, *targets)
            if not _has_pieces(work):
                staging.discard(work)

    def _claim_name(self, request: DownloadRequest, plan: _Plan, options: dict[str, Any], output_dir: Path) -> tuple[str, tuple[Path, ...]]:
        """Pick a free filename once, so a retry keeps using the same one."""

        info = request.info
        suffix = f" ({request.trim.label})" if request.trim and not plan.languages else ""
        # yt-dlp cleans the title, because it knows every Windows rule for it.
        ydl = self._new_ydl(dict(options))
        prepared = ydl.prepare_filename({"id": info.video_id, "title": f"{info.title[:180]}", "ext": "x"})
        # Windows drops dots at the end of a name, and many titles end in "...".
        base = Path(prepared).name.removesuffix(".x").rstrip(" .") or "Download"
        safe_id = re.sub(r"[^\w-]", "_", info.video_id)[:40]
        for name in (base, f"{base} [{safe_id}]", *(f"{base} [{safe_id}] ({number})" for number in range(2, 200))):
            stem = f"{name}{suffix}"
            targets = tuple(output_dir / f"{stem}.{language}{plan.extension}" for language in plan.languages) or (output_dir / f"{stem}{plan.extension}",)
            if staging.names.claim(*targets):
                return stem, targets
        raise StorageError("There are already too many files with this name in the folder.")

    def _run(self, request: DownloadRequest, plan: _Plan, options: dict[str, Any], work: Path, targets: tuple[Path, ...], relay: ProgressRelay) -> DownloadResult:
        key = (request.info.normalized_url or request.url, request.info.entry_index)
        waits = list(MEDIA_RATE_LIMIT_WAITS if plan.waits is None else plan.waits)
        popen = None if self._ydl_factory else ytdlp.load().Popen
        problem: AppError | None = None
        while True:
            raw = self._recent.take(key)
            try:
                if popen is None:
                    result = self._transfer(key, raw, plan, options, request.info.via)
                else:
                    with HelperWatch(relay, popen, work, report_size=bool(request.trim)):
                        result = self._transfer(key, raw, plan, options, request.info.via)
                relay.check_cancelled()
                if not plan.languages:
                    _settle_name(result, targets[0])
                problem = None
                break
            except Exception as error:
                if relay.cancelled:
                    raise CancelledError() from error
                problem = friendly_error(error)
                if "download_ranges" in options and problem.code in {"ffmpeg_failed", "refused", "download_failed"} and (raw is None or "no sound" in str(error)):
                    # Some sites turn FFmpeg away, and only it can fetch a part.
                    relay.emit("waiting", None, "Getting the whole file first, the clip is cut afterwards", force=True)
                    for name in ("download_ranges", "force_keyframes_at_cuts", "external_downloader_args"):
                        options.pop(name, None)
                    plan = self._plan(replace(request, trim=None))
                    module, trim = ytdlp.load(), request.trim
                    plan.steps = ((lambda ydl: _cut(module, ydl, trim), "post_process"), *plan.steps)
                    options["format"] = plan.options["format"]
                    continue
                if raw is not None and problem.code not in {"disk_full", "storage_error", "missing_dependency", "rate_limited"}:
                    # The page was read earlier and its links may have expired.
                    self._recent.drop(key)
                    continue
                if problem.code in {"refused", "network_failure"} and popen is not None and "impersonate" not in options:
                    # Some sites show the page to anyone and the video to browsers.
                    options["impersonate"] = ytdlp.load().ImpersonateTarget("chrome")
                    continue
                if problem.code == "rate_limited" and waits:
                    wait = waits.pop(0)
                    relay.emit("waiting", None, f"The site asked to slow down, waiting {int(wait)} seconds", force=True)
                    relay.wait(wait)
                    options["concurrent_fragment_downloads"] = 1
                    if plan.languages:
                        options["sleep_interval_subtitles"] = 2.0
                    continue
                safe_log_error(self._logger, error, operation=request.mode.value)
                problem.__cause__ = problem.__cause__ or (error if error is not problem else None)
                arrived = [language for language in plan.languages if any(f".{language}." in piece.name for piece in work.glob("*"))]
                if arrived and options["subtitleslangs"] != arrived:
                    # Finish the languages that did arrive; nothing new is asked for.
                    options["subtitleslangs"] = arrived
                    continue
                break
        saved = tuple(path for path in targets if _has_content(path))
        if not saved:
            if problem is not None:
                raise problem
            raise DownloadFailure("The site did not send the file. Try again, or choose another quality.", code="missing_output")
        warning = f"{len(saved)} of {len(targets)} subtitle files were saved before the site stopped answering." if len(saved) < len(targets) else ""
        relay.emit("completed", 100.0, "Saved", force=True)
        self._logger.info("download_completed mode=%s files=%d", request.mode.value, len(saved))
        return DownloadResult(saved[0], request.mode, saved, warning)

    def _transfer(self, key: tuple[str, int], raw: dict[str, Any] | None, plan: _Plan, options: dict[str, Any], via: tuple[str, ...]) -> Any:
        address, entry = key
        run_options = dict(options)
        if entry and raw is None:
            run_options["playlist_items"] = str(entry)
        ydl = self._new_ydl(run_options)
        if not self._ydl_factory:
            # yt-dlp's clip downloader looks for FFmpeg here, not in its options.
            ytdlp.load().FFmpegPostProcessor._ffmpeg_location.set(options.get("ffmpeg_location"))
        for factory, stage in plan.steps:
            ydl.add_post_processor(factory(ydl), when=stage)
        with ydl:
            if raw is not None:
                return ydl.process_ie_result(raw, download=True)
            return ydl.extract_info(_address(address, via), download=True)

    # --------------------------------------------------------------- playlist

    def _save_playlist(self, request: PlaylistDownloadRequest, relay: ProgressRelay) -> PlaylistDownloadResult:
        media = request.media
        if media is PlaylistMedia.AUDIO and request.audio_bitrate not in AUDIO_BITRATES:
            raise DownloadFailure("Choose an MP3 quality first.", code="bitrate_missing")
        wanted = None if request.selected_video_ids is None else set(request.selected_video_ids)
        videos = [video for video in request.info.selectable_videos if wanted is None or video.video_id in wanted]
        if not videos:
            raise DownloadFailure("Choose at least one video.", code="no_selection", action=ACTION_NONE)
        done = set(request.completed_video_ids)
        output_dir = _usable_folder(request.output_dir)
        total = len(videos)
        paths: list[Path] = []
        failures: list[ItemUpdate] = []
        lower = streak = 0
        for position, video in enumerate(videos):
            if video.video_id in done or video.normalized_url in done:
                continue
            place = f"{position + 1} of {total}"
            relay.emit("playlist", position / total * 100, f"{place}, reading", item=ItemUpdate(video.video_id, video.title, "running"))
            try:
                info = video if video.qualities or video.entry_index else self._inspect(_entry_address(video.normalized_url), relay)
                if isinstance(info, PlaylistInfo):
                    raise UnsupportedContentError("This entry is a playlist itself. Paste it on its own.")
                if links.is_file(video.normalized_url):
                    # A podcast's files are called things like "default.mp3".
                    info = replace(info, title=video.title, thumbnail_url=info.thumbnail_url or video.thumbnail_url)
                item = self._resolve(request, info, media.mode, request.quality)
                if item.quality and request.quality and item.quality.height < request.quality.height:
                    lower += 1
                result = self._save_one(item, _ItemRelay(relay, position, total, place))
            except CancelledError:
                raise
            except Exception as error:
                if relay.cancelled:
                    raise CancelledError() from error
                mapped = friendly_error(error)
                if mapped.code in {"disk_full", "storage_error", "missing_dependency"}:
                    raise mapped from error
                streak = streak + 1 if mapped.code in _STOP_CODES else 0
                failures.append(ItemUpdate(video.video_id, video.title, "failed", reason=mapped.message))
                self._logger.error("playlist_item_failed index=%d category=%s", position + 1, mapped.code)
                relay.emit("playlist", (position + 1) / total * 100, f"{place}, skipped", item=failures[-1])
                if streak >= _STOP_AFTER:
                    raise DownloadFailure(f"Stopped at {place}. {mapped.message}", code=mapped.code, action=mapped.action) from error
                continue
            streak = 0
            paths.extend(result.all_paths)
            relay.emit("playlist", (position + 1) / total * 100, f"{place}, saved", item=ItemUpdate(video.video_id, video.title, "saved", result.path, result.warning))
        if len(failures) == total:
            raise DownloadFailure(f"None of the {total} videos could be saved. {failures[0].reason}", code="playlist_failed")
        relay.emit("completed", 100.0, "Saved", force=True)
        return PlaylistDownloadResult(tuple(paths), total, tuple(failures), lower, media)

    # ----------------------------------------------------------------- images

    def _save_image(self, request: DownloadRequest, output_dir: Path, relay: ProgressRelay) -> DownloadResult:
        address = request.info.thumbnail_url
        if not address:
            raise UnsupportedContentError("This page has no thumbnail.", code="thumbnail_missing")
        relay.emit("downloading", None, "Downloading", force=True)
        waits = list(SMALL_RATE_LIMIT_WAITS)
        while True:
            try:
                payload = fetch_image(address, referer=request.info.normalized_url)
                break
            except Exception as error:
                relay.check_cancelled()
                mapped = friendly_error(error)
                if mapped.code != "rate_limited" or not waits:
                    raise mapped from error
                relay.emit("waiting", None, "The site asked to slow down, waiting", force=True)
                relay.wait(waits.pop(0))
        relay.check_cancelled()
        stem, extension = _safe_stem(request.info.title), image_extension(payload)
        for name in (stem, *(f"{stem} ({number})" for number in range(2, 1000))):
            target = output_dir / f"{name}{extension}"
            if staging.names.claim(target):
                break
        else:
            raise StorageError("There are already too many files with this name in the folder.")
        partial = target.with_name(f".{target.name}.part")
        try:
            partial.write_bytes(payload)
            os.replace(partial, target)
        except OSError as error:
            raise friendly_error(error) from error
        finally:
            partial.unlink(missing_ok=True)
            staging.names.release(target)
        relay.emit("completed", 100.0, "Saved", force=True)
        return DownloadResult(target, DownloadMode.THUMBNAIL, (target,))


class _ItemRelay(ProgressRelay):
    """One playlist video's progress, as its share of the whole job."""

    def __init__(self, parent: ProgressRelay, position: int, total: int, place: str) -> None:
        super().__init__(None, None)
        self._parent, self._position, self._total, self._place = parent, position, total, place
        self._highest = 0.0

    @property
    def cancelled(self) -> bool:
        return self._parent.cancelled

    def emit(self, phase: str, percent: float | None, message: str, *, speed: str | None = None, eta: str | None = None, work: str = "", force: bool = False, **_: Any) -> None:
        self._highest = max(self._highest, percent or 0.0)
        overall = (self._position + self._highest / 100) / self._total * 100
        self._parent.emit("playlist", overall, f"{self._place}, {message[:1].lower()}{message[1:]}", speed=speed, eta=eta, work=work, force=force)


# --------------------------------------------------------------------- helpers


def _address(url: str, via: tuple[str, ...]) -> str:
    return f"{pages.PREFIX}{url}" if "page" in via else url


def _page_counter(relay: ProgressRelay) -> Callable[[str], None]:
    """Shows that a long list is coming in; yt-dlp only mentions it in its log."""

    def heard(message: str) -> None:
        page = re.search(r"\bpage (\d+)\b", message)
        if page and int(page.group(1)) > 1:
            relay.emit("waiting", None, f"Reading a long list, page {page.group(1)}")

    return heard


def _entry_address(address: str) -> str:
    """Checked like a pasted link, but with the note yt-dlp keeps after the "#"."""

    page, mark, note = address.partition("#__youtubedl_smuggle=")
    return normalize_media_url(page) + mark + note


def _one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def _tidy_title(raw: dict[str, Any]) -> str:
    """Without Facebook's view counter, and the "(1)" yt-dlp adds on unknown sites."""

    title = re.sub(r"^[\d.,KMB]+ views(?: \u00b7 [\d.,KMB]+ reactions)? \| ", "", _one_line(raw.get("title") or raw.get("fulltitle")))
    if str(raw.get("extractor") or "") in {"generic", "html5", "clipdock:page"}:
        title = title.removesuffix(" (1)")
    return title or "Untitled"


def _has_pieces(folder: Path) -> bool:
    """Whether there is anything worth continuing from."""

    leftovers = {".jpg", ".jpeg", ".png", ".webp", ".srt", ".vtt", ".ytdl"}
    try:
        return any(piece.is_file() and piece.suffix.lower() not in leftovers and piece.stat().st_size > 0 for piece in folder.rglob("*"))
    except OSError:
        return True


def _has_content(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _settle_name(result: Any, target: Path) -> None:
    """Give the finished file the claimed name if yt-dlp chose another one."""

    if _has_content(target) or not isinstance(result, dict):
        return
    entries = [result, *(item for item in result.get("entries") or [] if isinstance(item, dict))]
    for download in (item for entry in entries for item in entry.get("requested_downloads") or []):
        produced = Path(str(download.get("filepath") or ""))
        if produced.suffix.lower() == target.suffix and _has_content(produced):
            produced.replace(target)
            return


def _usable_folder(folder: Path) -> Path:
    try:
        folder = folder.expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise StorageError("The download folder could not be opened. Choose another one.") from error
    return folder


def _safe_stem(title: str) -> str:
    stem = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", title).strip(" .")[:150].rstrip(" .") or "Image"
    return f"_{stem}" if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", stem) else stem


def _track_labels(info: VideoInfo, track_id: str, position: int) -> list[str]:
    """Name the chosen sound track, so players list a language."""

    track = next((item for item in info.audio_tracks if item.format_id == track_id), None)
    if track is None:
        return []
    stream = f"-metadata:s:a:{position}"
    labels = [stream, f"title={track.language_name}", stream, f"handler_name={track.language_name}"]
    return [*labels, stream, f"language={track.language_code}"] if track.language_code else labels


def _to_mp4(module: ytdlp.YtDlp, ydl: Any) -> Any:
    """Put any video into an MP4, re-encoding only what MP4 cannot hold."""

    encoders = (["-c:v", "libx264", "-crf", "20", "-preset", "veryfast"], ["-c:v", "libopenh264", "-b:v", "5M"], ["-c:v", "h264_mf", "-b:v", "5M"])

    class ToMp4PP(module.FFmpegPostProcessor):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            source = str(info["filepath"])
            if source.lower().endswith((".mp4", ".m4v")):
                return [], info
            target = str(Path(source).with_suffix(".mp4"))
            sound = "copy" if self.get_audio_codec(source) in {"aac", "mp3", "ac3", None} else "aac"
            common = ["-map", "0:v:0", "-map", "0:a?", "-c:a", sound, *(["-b:a", "192k"] if sound == "aac" else []), "-movflags", "+faststart"]
            for position, video in enumerate((["-c:v", "copy"], *encoders)):
                for hook in ydl.params.get("progress_hooks") or []:
                    hook({"status": "converting"})  # raises if cancelled
                try:
                    self.run_ffmpeg(source, target, [*common, *video])
                    break
                except module.PostProcessingError:
                    if position == len(encoders):
                        raise
            info["filepath"], info["ext"] = target, "mp4"
            return [source], info

    return ToMp4PP(ydl)


def _sound_check(module: ytdlp.YtDlp, ydl: Any) -> Any:
    """Refuses a clip that lost its sound on the way."""

    class SoundCheckPP(module.FFmpegPostProcessor):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            if self.get_audio_codec(str(info["filepath"])) is None:
                Path(str(info["filepath"])).unlink(missing_ok=True)
                raise module.PostProcessingError("conversion failed, the clip has no sound")
            return [], info

    return SoundCheckPP(ydl)


def _cut(module: ytdlp.YtDlp, ydl: Any, trim: Trim) -> Any:
    """Keep one part of a file that had to be downloaded whole."""

    class CutPP(module.FFmpegPostProcessor):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            source = Path(str(info["filepath"]))
            sound = source.suffix.lower() == ".mp3"
            target = source.with_name(f"{source.stem}.cut{'.mp3' if sound else '.mp4'}")
            place = ["-ss", str(trim.start), *(["-t", str(trim.end - trim.start)] if trim.end is not None else [])]
            encode = ["-c", "copy"] if sound else ["-c:v", "libx264", "-crf", "19", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
            self.real_run_ffmpeg([(str(source), place)], [(str(target), encode)])
            source.unlink()
            finished = source.with_suffix(target.suffix)
            target.replace(finished)
            info["filepath"], info["ext"] = str(finished), finished.suffix[1:]
            return [], info

    return CutPP(ydl)


def _without_pictures(info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    """Forget the cover, so that a bad picture never costs the song."""

    images = [item.pop("filepath") for item in info.get("thumbnails") or [] if item.get("filepath")]
    for image in images:
        info.get("__files_to_move", {}).pop(image, None)
    return [image for image in images if os.path.exists(image)], info


def _cover_picture(module: ytdlp.YtDlp, ydl: Any) -> Any:
    """Makes a JPEG of the cover before the song is downloaded."""

    class CoverPicturePP(module.FFmpegThumbnailsConvertorPP):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
            moves = info.setdefault("__files_to_move", {})
            for item in info.get("thumbnails") or []:
                picture = Path(str(item.get("filepath") or ""))
                if not picture.is_file():
                    continue
                with picture.open("rb") as stream:
                    real = image_extension(stream.read(32), strict=True)
                if real and real != picture.suffix.lower():
                    # FFmpeg goes by the name, and many sites get it wrong.
                    named = picture.replace(picture.with_suffix(real))
                    moves[str(named)] = str(Path(moves.pop(str(picture), named)).with_suffix(real))
                    item["filepath"] = str(named)
            try:
                return super().run(info)
            except module.PostProcessingError as error:
                self.report_warning(f"the cover was skipped: {error}")
                return _without_pictures(info)

    return CoverPicturePP(ydl, format="jpg")


def _cover_art(module: ytdlp.YtDlp, ydl: Any) -> Any:
    """Puts the cover into the finished MP3."""

    class CoverArtPP(module.EmbedThumbnailPP):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[Any], dict[str, Any]]:
            try:
                return super().run(info)
            except module.PostProcessingError as error:
                self.report_warning(f"the cover was skipped: {error}")
                Path(str(info["filepath"])).with_suffix(".temp.mp3").unlink(missing_ok=True)
                return _without_pictures(info)

    return CoverArtPP(ydl)


def fetch_image(address: str, *, referer: str = "", limit: int = MAX_IMAGE_BYTES) -> bytes:
    """Download a picture, refusing anything that is not one."""

    # AVIF is left out, because neither Qt nor older Windows can show it.
    headers = {"Accept": "image/webp,image/png,image/jpeg,image/*;q=0.8", **({"Referer": referer} if referer else {})}
    try:
        with urllib.request.urlopen(urllib.request.Request(address, headers={"User-Agent": _BROWSER_AGENT, **headers}), timeout=30) as response:
            payload = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        if error.code not in {401, 403, 406}:
            raise
        payload = _fetch_as_browser(address, headers) or b""
        if not payload:
            raise
    if len(payload) > limit or not image_extension(payload, strict=True):
        raise DownloadFailure("The site did not send a picture.", code="thumbnail_invalid")
    return payload


def _fetch_as_browser(address: str, headers: dict[str, str]) -> bytes | None:
    try:
        from curl_cffi import requests

        answer = requests.get(address, headers=headers, impersonate="chrome", timeout=30)
    except Exception:
        return None
    return answer.content if answer.ok else None


def image_extension(payload: bytes, *, strict: bool = False) -> str:
    """The right extension, taken from the picture itself."""

    if payload.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return ".webp"
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if payload[4:12] in {b"ftypavif", b"ftypavis"}:
        return ".avif"
    if payload.startswith(b"BM"):
        return ".bmp"
    return "" if strict else ".jpg"
