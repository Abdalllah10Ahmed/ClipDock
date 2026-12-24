"""Reading links and saving what they point to, through yt-dlp."""

from __future__ import annotations

import json
import logging
import os
import random
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import zlib
from collections import Counter, OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, replace
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import unquote, urlsplit

from . import clips, formats, links, measure, network, pages, photos, staging, ytdlp
from .binaries import find_quickjs, require_ffmpeg
from .errors import ACTION_NONE, AppError, CancelledError, DownloadFailure, ExtractionError, StorageError, UnsupportedContentError, failure, friendly_error, safe_log_error
from .logging_setup import SafeYtDlpLogger, get_logger
from .models import (
    AUDIO_BITRATES, MAX_SUBTITLE_LANGUAGES, AnyRequest, CancelCheck, DownloadMode, DownloadRequest, DownloadResult, ItemUpdate, LinkDownloadRequest, Photo, PhotoFormat,
    PlaylistDownloadRequest, PlaylistDownloadResult, PlaylistInfo, PlaylistMedia, PlaylistQuality, ProgressCallback, SiteAccess, SubtitleSource, Trim, VideoInfo,
)
from .progress import ALMOST, HelperWatch, Meter, ProgressRelay, step_hook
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
# make sense of is often one made for robots, and Wikipedia tells those that they
# ask too often.
_BLOCKED_CODES = frozenset({"refused", "network_failure", "verification_required", "extractor_changed", "rate_limited"})
_SIGN_IN_CODES = frozenset({"login_required", "age_restricted", "verification_required", "private", "premium"})
# Failures after which the page itself is read, without yt-dlp's own rules for
# the site.  "not_found" is among them because an address yt-dlp worked out can
# be gone while the page is fine; a site that says "removed" is believed.
_PAGE_CODES = frozenset({"unsupported_url", "extractor_changed", "refused", "verification_required", "not_found", "download_failed", "no_media", "format_unavailable", "site_down"})
# Failures of what yt-dlp knows about a site: there is something to play there.
_MEDIA_CODES = frozenset({"extractor_changed", "site_down", "download_failed", "format_unavailable"})
# Failures that say more about the way a site was read than about the link.
_OUT_OF_DATE_CODES = frozenset({"unexpected", "extractor_changed", "download_failed", "unsupported_url", "refused", "verification_required"})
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

# A closer look is taken again after this long.
_KEEP_READ_SECONDS = 1800
# What yt-dlp notes about the streams it would take by itself.  Left in, they
# would mix with the ones that are chosen later.
_CHOSEN = frozenset(
    "requested_formats requested_downloads requested_subtitles format format_id format_note format_index url manifest_url ext protocol container language "
    "filesize filesize_approx tbr vbr abr asr width height resolution fps dynamic_range vcodec acodec audio_channels aspect_ratio stretched_ratio quality has_drm "
    "http_headers cookies fragments fragment_base_url downloader_options source_preference language_preference preference video_ext audio_ext".split()
)
_CLOSED_TITLES = {"[Private video]": "Private video", "[Deleted video]": "Deleted video"}
_CLOSED_AVAILABILITY = {"private": "Private video", "needs_auth": "Needs an account", "premium_only": "For paying subscribers", "subscriber_only": "For channel members"}
_BROWSER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# Every look costs a few kilobytes.  The rest is looked at when it is saved.
MOST_LOOKED_AT = 60
PHOTOS_AT_ONCE = 4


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


# Address, place in a post with several videos, and whether it was a quick look.
_Key = tuple[str, int, bool]


class _Recent:
    """Pages read a moment ago, so pressing Download does not read them again.

    They are kept small, because the sizes in a long playlist come from reading
    every one of its videos.
    """

    MOST = 400

    def __init__(self) -> None:
        # Good until, whether it is whole, and what the site said.
        self._pages: "OrderedDict[_Key, tuple[float, bool, bytes]]" = OrderedDict()
        self._lock = threading.Lock()

    def put(self, key: _Key, raw: dict[str, Any], *, whole: bool = True) -> None:
        packed = zlib.compress(json.dumps(raw if whole else staging.slim(raw), default=str).encode("utf-8"), 1)
        with self._lock:
            self._pages[key] = (links.good_until(raw) - 60, whole, packed)
            self._pages.move_to_end(key)
            while len(self._pages) > self.MOST:
                self._pages.popitem(last=False)

    def take(self, key: _Key, *, whole: bool = False, however_old: bool = False) -> dict[str, Any] | None:
        """What was read, unless it is old, or lacks the subtitles that are wanted."""

        with self._lock:
            good_until, is_whole, packed = self._pages.get(key, (0.0, False, b""))
        if not packed or time.time() > good_until and not however_old or whole and not is_whole:
            return None
        return json.loads(zlib.decompress(packed))

    def slim(self, key: _Key) -> None:
        if (raw := self.take(key, whole=True, however_old=True)) is not None:
            self.put(key, raw, whole=False)

    def drop(self, key: _Key) -> None:
        with self._lock:
            self._pages.pop(key, None)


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
        # What each site needed before it answered.
        self._ways: dict[str, tuple[str, ...]] = {}
        # Closer looks at a link that are on their way, or were a moment ago.
        self._closer: "OrderedDict[str, tuple[float, Future[VideoInfo]]]" = OrderedDict()
        self._closer_lock = threading.Lock()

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
            # Small bites, because a pause is only noticed between two of them.
            "buffersize": 64 * 1024,
            "noresizebuffer": True,
            "windowsfilenames": True,
            "trim_file_name": 180,
            # Holds YouTube's solved player code, which takes seconds to redo.
            "cachedir": str(default_settings_directory() / "cache"),
            "js_runtimes": {} if "quick" in via else detect_js_runtimes(),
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
        """Read a link and say what it is: one item, or a list of them.

        YouTube needs a few seconds to read properly, but its title and list of
        qualities can be had at once.  Those are returned while the closer look
        is already on its way; ``complete`` waits for that one.
        """

        relay = ProgressRelay(progress, cancel_check)
        relay.emit("reading", None, "Reading the link", force=True)
        try:
            url = normalize_media_url(raw_url)
        except UrlValidationError as error:
            raise ExtractionError(str(error), code="invalid_url", action=ACTION_NONE) from error
        if _is_youtube(url) and links.guess(url).mode is not DownloadMode.PLAYLIST and self._ydl_factory is None:
            self._look_closer(url)
        return self._inspect(url, relay)

    @staticmethod
    def lacks_sizes(info: VideoInfo) -> bool:
        """Whether a closer look would tell more."""

        return (
            info.rough or not info.duration and bool(info.qualities or info.audio_available)
            or any(not (quality.exact_size and quality.estimated_size_bytes) for quality in info.qualities) or any(not photo.extension for photo in info.photos)
        )

    def complete(self, info: VideoInfo, *, cancel_check: CancelCheck | None = None) -> VideoInfo:
        """The same video with what a first quick look leaves out: real sizes."""

        relay = ProgressRelay(None, cancel_check)
        if not info.rough:
            return self._measured(info, relay) if self.lacks_sizes(info) else info
        look = self._look_closer(info.normalized_url)
        while not look.done():
            relay.wait(0.05)
        closer = look.result() if look.exception() is None else None
        if closer is None or info.qualities and (not closer.qualities or closer.qualities[0].height < info.qualities[0].height):
            # The quick look had more to offer, so its streams will have to do.
            return info
        return replace(closer, playlist_url=info.playlist_url)

    def look_at(self, video: VideoInfo, *, cancel_check: CancelCheck | None = None) -> VideoInfo:
        """One video of a list, read the way it will be for saving it."""

        relay = ProgressRelay(None, cancel_check)
        info: VideoInfo | PlaylistInfo = video
        if not video.qualities:
            info, _ = self._continue((), _entry_address(video.normalized_url), relay, video.entry_index)
        if isinstance(info, PlaylistInfo):
            raise UnsupportedContentError("This entry is a playlist itself.")
        relay.check_cancelled()
        info = self.complete(info, cancel_check=cancel_check)
        self._recent.slim((info.normalized_url, info.entry_index, info.rough))
        # Named and counted the way the list does it.
        return replace(info, video_id=video.video_id, title=video.title or info.title)

    def _measured(self, info: VideoInfo, relay: ProgressRelay) -> VideoInfo:
        """Ask the servers for the sizes that the site left out."""

        if self._ydl_factory is not None:
            return info
        if info.photos:
            with self._new_ydl({**self._options(relay, info.via), "socket_timeout": FIRST_TIMEOUT}) as ydl:
                first = photos.look_at_all(info.photos[:MOST_LOOKED_AT], _sender(ytdlp.load(), ydl), info.normalized_url)
            relay.check_cancelled()
            info = replace(info, photos=(*first, *info.photos[MOST_LOOKED_AT:]))
        key = (info.normalized_url, info.entry_index, info.rough)
        raw = self._recent.take(key, however_old=True)
        if raw is None or not (info.qualities or info.audio_available):
            return info
        with self._new_ydl({**self._options(relay, info.via), "socket_timeout": FIRST_TIMEOUT}) as ydl:
            send = _sender(ytdlp.load(), ydl)

            def headers_of(stream: dict[str, Any]) -> dict[str, str]:
                # Also hands over the cookies that some sites tie their files to.
                return dict(ydl._calc_headers({**raw, **stream}, load_cookies=True))

            wanted = [name for quality in info.qualities for name in (quality.format_id, quality.sound_id, quality.smaller_format_id or "") if name]
            wanted += [track.format_id for track in info.audio_tracks]
            found = measure.measure(raw, wanted, send, headers_of)
            relay.check_cancelled()
            if not raw.get("duration"):
                direct = next((stream for stream in reversed(raw.get("formats") or []) if stream.get("url") and str(stream.get("protocol") or "https") in {"http", "https"}), None)
                if direct is not None and (length := self._length_of(str(direct["url"]), headers_of(direct), send, relay)):
                    raw["duration"], found = length, True
        if not found:
            return info
        return replace(self._describe_video(raw, info.normalized_url, info.via, info.entry_index), playlist_url=info.playlist_url, photos=info.photos)

    def _length_of(self, address: str, headers: dict[str, str], send: measure.Send, relay: ProgressRelay) -> float | None:
        try:
            return clips.length_of(str(self._ffmpeg_path or require_ffmpeg()), address, headers, send, lambda: relay.cancelled)
        except (AppError, OSError):
            return None

    def _look_closer(self, url: str) -> "Future[VideoInfo]":
        """Read a video the thorough way in the background, once for everybody who asks."""

        now = time.monotonic()
        with self._closer_lock:
            started, look = self._closer.get(url, (0.0, None))
            age = now - started
            if look is None or age > _KEEP_READ_SECONDS or age > 60 and look.done() and look.exception() is not None:
                look = Future()
                self._closer[url] = (now, look)
                while len(self._closer) > 24:
                    self._closer.popitem(last=False)
                threading.Thread(target=self._fill, args=(look, url), name="closer-look", daemon=True).start()
            return look

    def _fill(self, look: "Future[VideoInfo]", url: str) -> None:
        try:
            info = self._inspect(url, ProgressRelay(None, None), closely=True)
            if not isinstance(info, VideoInfo):
                raise failure("unsupported_url")
            look.set_result(info)
        except BaseException as error:
            look.set_exception(friendly_error(error))

    def _inspect(self, url: str, relay: ProgressRelay, entry: int = 0, *, closely: bool = False) -> VideoInfo | PlaylistInfo:
        if links.is_short(url) and self._ydl_factory is None:
            url = self._where_it_leads(url, relay)
        guess = links.guess(url)
        if guess.blocked:
            raise UnsupportedContentError(guess.blocked, code="not_possible")
        if links.is_picture(url) and (picture := self._picture_at(url, relay)):
            name = Path(unquote(urlsplit(url).path)).stem or "Photo"
            return VideoInfo(video_id=name, title=name, thumbnail_url=url, normalized_url=url, site=guess.site, photos=(picture,))
        address = links.reading_url(url)
        if not (closely and _is_youtube(url)):
            raw, via = self._read(address, relay, entry)
        else:
            try:
                raw, via = self._read(address, relay, entry, closely=True)
                # Without the answer to its challenge there is one small file at most.
                solved = raw.get("entries") is not None or len({formats.height_of(stream) for stream in raw.get("formats") or []}) > 2
            except AppError as error:
                if error.code in _FINAL_CODES | _SIGN_IN_CODES:
                    raise
                solved = False
            if not solved:
                raw, via = self._read(address, relay, entry)
        relay.check_cancelled()
        info = self._describe(raw, url, via, entry)
        if isinstance(info, VideoInfo) and guess.playlist_url:
            info = replace(info, playlist_url=guess.playlist_url)
        return info

    def _where_it_leads(self, url: str, relay: ProgressRelay) -> str:
        """The address behind a short link, so that it is read as what it is."""

        # TikTok sends phones to its app and link previews to the page.
        agent = "facebookexternalhit/1.1" if "tiktok.com" in url else "curl/8.17.0"
        try:
            with self._new_ydl({**self._options(relay), "socket_timeout": FIRST_TIMEOUT}) as ydl:
                answer = ydl.urlopen(ytdlp.load().Request(url, method="HEAD", headers={"User-Agent": agent}))
                answer.close()
            moved = normalize_media_url(answer.url)
        except Exception as error:
            relay.check_cancelled()
            mapped = friendly_error(error)
            if mapped.code == "not_found":
                raise mapped from error
            # The site behind it may answer to a more thorough try.
            self._logger.info("short_link_kept reason=%s", mapped.code)
            return url
        if not links.is_short(moved) and urlsplit(moved).path in {"", "/"}:
            # An old short link leads to the front page.
            raise failure("not_found")
        return moved

    def _picture_at(self, url: str, relay: ProgressRelay) -> Photo | None:
        """The picture an address leads straight to, unless it is a page after all."""

        for via in ((), ("impersonate",)):
            with self._new_ydl({**self._options(relay, via), "socket_timeout": FIRST_TIMEOUT}) as ydl:
                photo = photos.look(Photo(url), _sender(ytdlp.load(), ydl))
            relay.check_cancelled()
            if photo.extension:
                return photo
        return None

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
        if "page" not in via and (code in _PAGE_CODES and pages.worth_reading(url) or code in _PAGE_CODES | {"login_required"} and pages.has_route(url)):
            return (*(item for item in via if item != "impersonate"), "impersonate", "page")
        return None

    def _read(self, url: str, relay: ProgressRelay, entry: int, *, closely: bool = False) -> tuple[dict[str, Any], tuple[str, ...]]:
        # YouTube's challenge takes seconds to solve and is not needed to list
        # the qualities.  What it hides are the plain files, with their sizes.
        page_first = page_read = pages.comes_first(url)
        via: tuple[str, ...] = ("impersonate", "page") if page_first else ("quick",) if _is_youtube(url) and not closely else ()
        first_problem: AppError | None = None
        started = time.monotonic()
        attempt = 0
        while True:
            relay.check_cancelled()
            try:
                options = self._options(relay, via)
                options.update({"extract_flat": "in_playlist", "playlistend": MAX_PLAYLIST_VIDEOS + 1, "logger": SafeYtDlpLogger(self._logger, _page_counter(relay))})
                if _keeps_photos(url, via):
                    # A post without a video is not a failure when it has photos.
                    options["ignore_no_formats_error"] = True
                if _is_youtube(url) and "quick" not in via:
                    # The same pictures as lists of small pieces: no stated size,
                    # and a pause loses the pieces that were on their way.
                    options["extractor_args"] = {"youtube": {"skip": ["hls"]}}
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
                if first_problem is not None and first_problem.code in _MEDIA_CODES and raw.get("photos") and not raw.get("formats") and not pages.has_route(url):
                    # A song that cannot be had is not replaced by its cover.
                    raise first_problem
                return raw, via
            except Exception as error:
                if relay.cancelled:
                    raise CancelledError() from error
                mapped = friendly_error(error)
                attempt += 1
                other = self._another_way(url, mapped.code, via)
                if page_first and mapped.code in _OUT_OF_DATE_CODES:
                    # ClipDock's own way in may be out of date, and yt-dlp's not.
                    page_first, other = False, ()
                elif page_read and other is not None and "page" in other:
                    other = None
                if other is not None and (mapped.code != "site_down" or attempt > 1):
                    self._logger.info("read_another_way reason=%s via=%s", mapped.code, ",".join(other))
                    if "page" in other:
                        first_problem, page_read = mapped, True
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
        entries, pictures = [], [*_photos_in(raw)]
        for item in raw.get("entries") or []:
            if isinstance(item, dict):
                stills = () if item.get("formats") else _photos_in(item)
                pictures += stills
                # The place in the post stays with a video, whatever is around it.
                entries.append(None if stills else item)
        videos_only = [(place, item) for place, item in enumerate(entries, 1) if item is not None]
        if not videos_only and not pictures:
            raise failure("no_media")
        if not videos_only:
            about = next((item for item in raw.get("entries") or [] if isinstance(item, dict)), {})
            return self._describe_video({**about, **{key: raw[key] for key in ("id", "title", "uploader", "channel") if raw.get(key)}, "formats": [], "photos": [photos.to_plain(picture) for picture in pictures]}, url, via, entry)
        if len(videos_only) == 1 and videos_only[0][1].get("formats"):
            # A post that wraps a single video, perhaps between photos.
            place, item = videos_only[0]
            return replace(self._describe_video(item, url, via, entry or place), photos=tuple(pictures))
        title = _one_line(raw.get("title") or raw.get("uploader") or "Playlist")
        videos = [video for position, item in videos_only[:MAX_PLAYLIST_VIDEOS] if (video := self._describe_entry(item, url, via, position, title))]
        # The videos of one post are all called the same.
        same = Counter(video.title for video in videos if video.qualities)
        turn: Counter[str] = Counter()
        for place, video in enumerate(videos):
            if video.qualities and same[video.title] > 1:
                turn[video.title] += 1
                videos[place] = replace(video, title=f"{video.title} ({turn[video.title]})")
        if not any(video.selectable for video in videos):
            raise ExtractionError("Nothing in this playlist can be downloaded.", code="empty_playlist", action=ACTION_NONE)
        return PlaylistInfo(
            playlist_id=str(raw.get("id") or url),
            title=title,
            videos=tuple(videos),
            normalized_url=url,
            site=links.site_name(url),
            thumbnail_url=formats.largest_thumbnail(raw) or next((video.thumbnail_url for video in videos if video.thumbnail_url), None),
            truncated=len(videos_only) > MAX_PLAYLIST_VIDEOS,
            photos=tuple(pictures),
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
        if "quick" in via:
            # YouTube's lists state the highest speed they may need, which is
            # about twice what the file weighs.  No size is better than that.
            qualities = tuple(replace(item, estimated_size_bytes=None, smaller_format_id=None, smaller_size_bytes=None) for item in qualities)
        audio = any(formats.carries_audio(item) for item in streams if isinstance(item, dict) and not formats.is_storyboard(item))
        thumbnail, pictures = formats.largest_thumbnail(raw), _photos_in(raw)
        if not (qualities or audio or pictures or thumbnail and not _keeps_photos(url, via)):
            raise failure("no_media")
        aside = bool(raw.get("photos_aside"))
        about_photos = bool(pictures) and not qualities and not aside
        self._recent.put((url, entry, "quick" in via), {key: value for key, value in raw.items() if key not in _CHOSEN} if raw.get("formats") else raw)
        self._ways[url] = via
        return VideoInfo(
            video_id=str(raw.get("id") or raw.get("display_id") or url),
            title=re.sub(r"^Video by ", "Photo by ", _tidy_title(raw)) if about_photos else _tidy_title(raw),
            duration=duration,
            thumbnail_url=(pictures[0].preview or pictures[0].url) if about_photos else thumbnail,
            photos=pictures,
            photos_aside=aside,
            qualities=qualities,
            audio_available=audio,
            is_live=bool(raw.get("is_live")),
            normalized_url=url,
            subtitle_tracks=formats.subtitle_tracks(raw),
            audio_tracks=formats.audio_tracks(streams),
            site=links.site_name(url),
            uploader=_one_line(raw.get("channel") or raw.get("uploader") or raw.get("artist") or ""),
            entry_index=entry,
            note=str(raw.get("note") or ""),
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
        url = normalize_media_url(request.url)
        info, kept = self._continue(request.pieces, url, relay)
        relay.emit("reading", None, "Starting", info=info)
        if isinstance(info, PlaylistInfo) and request.media is DownloadMode.PHOTOS and info.photos:
            info = info.album
        if isinstance(info, PlaylistInfo):
            try:
                media = PlaylistMedia(request.media.value)
            except ValueError as error:
                raise UnsupportedContentError("This link is a playlist. Paste it on its own to choose from it.") from error
            return self._save_playlist(
                PlaylistDownloadRequest(
                    info.normalized_url, request.output_dir, info, request.quality, media, request.audio_bitrate, preference=request.preference,
                    subtitle_format=request.subtitle_format, subtitle_source=request.subtitle_source, subtitle_language=request.subtitle_language, embed_cover=request.embed_cover,
                    pieces=request.pieces,
                ),
                relay,
            )
        mode = request.media
        if mode is DownloadMode.VIDEO and info.only_photos:
            # A batch is asked for as videos, but a photo post is still wanted.
            mode = DownloadMode.PHOTOS
        return self._save_one(self._resolve(request, info, mode, request.quality), relay, kept)

    def _continue(self, pieces: tuple[str, ...], url: str, relay: ProgressRelay, entry: int | None = None, *, whole: bool = False) -> tuple[VideoInfo | PlaylistInfo, staging.Kept | None]:
        """What a link holds, without asking the site if it was written down before."""

        kept = staging.find(pieces, url, entry)
        recent = None if kept else self._recent.take((url, entry or 0, False), whole=whole)
        for raw, via, place in ((kept.raw, kept.via, kept.entry) if kept else (None, (), 0), (recent, self._ways.get(url, ()), entry or 0)):
            if raw:
                try:
                    return self._describe_video(raw, url, via, place), kept
                except Exception as error:
                    safe_log_error(self._logger, error, operation="continue")
        relay.emit("reading", None, "Reading the link", force=True)
        # The same way as before, or it would offer other files than the pieces are from.
        return self._inspect(url, relay, entry or 0, closely=kept is None or "quick" not in kept.via), kept

    def _with_sizes(self, request: DownloadRequest, relay: ProgressRelay) -> DownloadRequest:
        """The same choice, made from the closer look at a video."""

        relay.emit("reading", None, "Getting ready", force=True)
        info = self.complete(request.info, cancel_check=lambda: relay.cancelled)
        if info.rough:
            return request
        track = next((track for track in request.info.audio_tracks if track.format_id == request.audio_track_id), None)
        same = next((other.format_id for other in info.audio_tracks if track and other.language_code == track.language_code), "")
        quality = request.quality and formats.nearest_quality(info.qualities, PlaylistQuality(request.quality.height, request.quality.fps))
        return replace(request, info=info, quality=quality, audio_track_id=same)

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
            trim=getattr(request, "trim", None), photo_numbers=getattr(request, "photo_numbers", None), photo_format=getattr(request, "photo_format", PhotoFormat.ORIGINAL),
            photo_side=getattr(request, "photo_side", 0), photo_folder=getattr(request, "photo_folder", True), saved_photos=getattr(request, "saved_photos", ()),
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
            # A clip that starts at the beginning is not encoded again.
            lean = request.trim is not None and request.trim.start > 0
            options: dict[str, Any] = {
                "format": formats.video_selector(request.quality, request.preference, audio_track=track, keep_original=request.keep_original_audio, lean=lean),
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
                "format": formats.sound_selector(request.audio_track_id, next((quality.sound_id for quality in info.qualities if quality.sound_id), "")),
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
            if request.mode is DownloadMode.VIDEO:
                # Only heard if yt-dlp ever stops asking ClipDock for the clip.
                plan.options["force_keyframes_at_cuts"] = True
                if info.audio_available:
                    plan.steps = ((lambda ydl: _sound_check(module, ydl), "post_process"), *plan.steps)
        return plan

    def _save_one(self, request: DownloadRequest, relay: ProgressRelay, kept: staging.Kept | None = None) -> DownloadResult:
        output_dir = _usable_folder(request.output_dir)
        if request.mode is DownloadMode.THUMBNAIL:
            return self._save_image(request, output_dir, relay)
        if request.mode is DownloadMode.PHOTOS:
            return self._save_photos(request, output_dir, relay)
        if request.info.rough and request.mode is not DownloadMode.SUBTITLES and kept is None:
            request = self._with_sizes(request, relay)
        info, plan = request.info, self._plan(request)
        if plan.needs_ffmpeg and self._ffmpeg_path is None:
            require_ffmpeg()
        work = kept.folder if kept else staging.work_folder(output_dir, info.site, info.video_id, info.entry_index, *plan.identity)
        if kept and kept.format and "format" in plan.options:
            # What the pieces were made with, even if this version would choose otherwise.
            plan.options["format"] = kept.format
        with _working_in(work, relay):
            finished = False
            try:
                if staging.has_older_pieces(work):
                    staging.adopt_older_pieces(work, self._file_name(info))
                self._logger.info("download_started mode=%s continued=%s", request.mode.value, _has_pieces(work))
                result = self._run(request, plan, work, output_dir, relay)
                finished = True
                return result
            finally:
                if finished or not _has_pieces(work):
                    staging.discard(work)

    def _file_name(self, info: VideoInfo) -> str:
        """The title as a file name, which yt-dlp knows every Windows rule for."""

        ydl = self._new_ydl({"quiet": True, "logger": SafeYtDlpLogger(self._logger), "windowsfilenames": True, "trim_file_name": 180, "outtmpl": {"default": "%(title).150B.%(ext)s"}})
        prepared = ydl.prepare_filename({"id": info.video_id, "title": info.title[:180], "ext": "x"})
        # Windows drops dots at the end of a name, and many titles end in "...".
        return Path(prepared).name.removesuffix(".x").rstrip(" .") or "Download"

    def _claim_name(self, request: DownloadRequest, extension: str, languages: list[str], output_dir: Path) -> tuple[Path, ...]:
        """Free names for the finished files, reserved until they are there."""

        info = request.info
        suffix = f" ({request.trim.label})" if request.trim and not languages else ""
        base, safe_id = self._file_name(info), re.sub(r"[^\w-]", "_", info.video_id)[:40]
        for name in (base, f"{base} [{safe_id}]", *(f"{base} [{safe_id}] ({number})" for number in range(2, 200))):
            stem = f"{name}{suffix}"
            targets = tuple(output_dir / f"{stem}.{language}{extension}" for language in languages) or (output_dir / f"{stem}{extension}",)
            if staging.names.claim(*targets):
                return targets
        raise StorageError("There are already too many files with this name in the folder.")

    def _saving_options(self, request: DownloadRequest, plan: _Plan, work: Path, relay: ProgressRelay, meter: Meter) -> dict[str, Any]:
        options = {**self._options(relay, request.info.via), "progress_hooks": [meter.hook], "postprocessor_hooks": [step_hook(relay)], **plan.options}
        options["paths"], options["outtmpl"] = {"home": str(work)}, {"default": f"{staging.MEDIA}.%(ext)s"}
        try:
            options["ffmpeg_location"] = str(self._ffmpeg_path or require_ffmpeg())
        except AppError:
            pass  # asked for already, if this download needs it
        return options

    def _run(self, request: DownloadRequest, plan: _Plan, work: Path, output_dir: Path, relay: ProgressRelay) -> DownloadResult:
        info, trim = request.info, request.trim if request.mode is not DownloadMode.SUBTITLES else None
        waits = list(MEDIA_RATE_LIMIT_WAITS if plan.waits is None else plan.waits)
        extra: dict[str, Any] = {}
        # Whether the page was read just for this try, or its links may be old.
        read_again = False
        problem: AppError | None = None
        result: Any = None
        while True:
            key = (info.normalized_url or request.url, info.entry_index, info.rough)
            meter = Meter(relay)
            staging.loosen_ends(work)
            meter.continue_from(work)
            try:
                raw = self._recent.take(key, whole=bool(plan.languages))
                if raw is None:
                    relay.emit("reading", None, "Reading the link again" if read_again else "Reading the link", force=True)
                    fresh = self._inspect(key[0], relay, info.entry_index, closely=not info.rough)
                    if not isinstance(fresh, VideoInfo):
                        raise failure("unsupported_url")
                    info, read_again = replace(info, via=fresh.via), True
                    key = (*key[:2], info.rough)
                    raw = self._recent.take(key, however_old=True) or {}
                staging.keep(work, url=key[0], entry=info.entry_index, format=str(plan.options.get("format") or ""), via=info.via, raw=None if "sign_in" in info.via else raw)
                options = {**self._saving_options(replace(request, info=info), plan, work, relay, meter), **extra}
                result = self._transfer(raw, plan, options, relay, meter, trim, sound_only=request.mode is DownloadMode.AUDIO, labels=self._labels(request))
                relay.check_cancelled()
                problem = None
                break
            except Exception as error:
                if relay.cancelled:
                    raise CancelledError() from error
                problem = friendly_error(error)
                if trim is not None and (problem.code == "not_cuttable" or read_again and problem.code in {"ffmpeg_failed", "refused", "download_failed", "unexpected"}):
                    relay.emit("waiting", None, "Getting the whole file first, the clip is cut afterwards", force=True)
                    plan, trim = self._whole_first(request, relay), None
                    continue
                if not read_again and problem.code not in {"disk_full", "storage_error", "missing_dependency", "rate_limited"}:
                    # The page was read earlier and its links may have expired.
                    self._recent.drop(key)
                    read_again = True
                    continue
                if problem.code in {"refused", "network_failure"} and self._ydl_factory is None and "impersonate" not in extra:
                    # Some sites show the page to anyone and the video to browsers.
                    extra["impersonate"] = ytdlp.load().ImpersonateTarget("chrome")
                    continue
                if problem.code == "rate_limited" and waits:
                    wait = waits.pop(0)
                    relay.emit("waiting", None, f"The site asked to slow down, waiting {int(wait)} seconds", force=True)
                    relay.wait(wait)
                    extra["concurrent_fragment_downloads"] = 1
                    if plan.languages:
                        extra["sleep_interval_subtitles"] = 2.0
                    continue
                safe_log_error(self._logger, error, operation=request.mode.value)
                problem.__cause__ = problem.__cause__ or (error if error is not problem else None)
                arrived = [language for language in plan.languages if any(f".{language}." in piece.name for piece in work.glob("*"))]
                if arrived and extra.get("subtitleslangs") != arrived and len(arrived) < len(plan.languages):
                    # Finish the languages that did arrive; nothing new is asked for.
                    extra["subtitleslangs"] = arrived
                    continue
                break
        saved = self._put_away(request, plan, work, output_dir, result)
        if not saved:
            if problem is not None:
                raise problem
            raise DownloadFailure("The site did not send the file. Try again, or choose another quality.", code="missing_output")
        expected = max(1, len(plan.languages))
        warning = f"{len(saved)} of {expected} subtitle files were saved before the site stopped answering." if len(saved) < expected else ""
        relay.emit("completed", 100.0, "Saved", force=True)
        self._logger.info("download_completed mode=%s files=%d", request.mode.value, len(saved))
        return DownloadResult(saved[0], request.mode, saved, warning)

    def _put_away(self, request: DownloadRequest, plan: _Plan, work: Path, output_dir: Path, result: Any) -> tuple[Path, ...]:
        """Give what was made its real name, in the folder the user chose."""

        if plan.languages:
            made = {language: work / f"{staging.MEDIA}.{language}{plan.extension}" for language in plan.languages}
            made = {language: path for language, path in made.items() if _has_content(path)}
        else:
            entries = [result, *(result.get("entries") or [])] if isinstance(result, dict) else []
            reported = [Path(str(item.get("filepath") or "")) for entry in entries if isinstance(entry, dict) for item in entry.get("requested_downloads") or []]
            made = {"": path for path in (*reported, work / f"{staging.MEDIA}{plan.extension}") if path.suffix.lower() == plan.extension and _has_content(path)}
        if not made:
            return ()
        targets = self._claim_name(request, plan.extension, [language for language in made if language], output_dir)
        try:
            for path, target in zip(made.values(), targets):
                _move(path, target)
        finally:
            staging.names.release(*targets)
        return targets

    def _whole_first(self, request: DownloadRequest, relay: ProgressRelay) -> _Plan:
        """The plan for a clip of something that can only be fetched as a whole."""

        plan, trim, module = self._plan(replace(request, trim=None)), request.trim, ytdlp.load()
        ffmpeg = str(self._ffmpeg_path or require_ffmpeg())
        plan.steps = ((lambda ydl: _cut(module, ydl, trim, ffmpeg, relay, request.info.duration), "post_process"), *plan.steps)
        return plan

    @staticmethod
    def _labels(request: DownloadRequest) -> list[str]:
        """Names for the sound tracks of a clip; whole files get theirs when they are joined."""

        if request.mode is not DownloadMode.VIDEO or not request.audio_track_id or not request.merge_audio_track or request.quality is None or request.quality.has_audio:
            return []
        return _track_labels(request.info, request.audio_track_id, 1 if request.keep_original_audio else 0)

    def _transfer(self, raw: dict[str, Any], plan: _Plan, options: dict[str, Any], relay: ProgressRelay, meter: Meter, trim: Trim | None, *, sound_only: bool, labels: list[str]) -> Any:
        ydl = self._new_ydl(options)
        if self._ydl_factory is not None:
            with ydl:
                return ydl.process_ie_result(raw, download=True)
        module = ytdlp.load()
        # yt-dlp's clip downloader looks for FFmpeg here, not in its options.
        module.FFmpegPostProcessor._ffmpeg_location.set(options.get("ffmpeg_location"))
        for factory, stage in ((lambda ydl: _size_note(module, ydl, meter), "before_dl"), *plan.steps):
            ydl.add_post_processor(factory(ydl), when=stage)
        if trim is not None:
            ydl.dl = _clip_downloader(module, ydl, trim, options, relay, meter, sound_only, labels)
        with HelperWatch(relay, module.Popen), ydl:
            return ydl.process_ie_result(raw, download=True)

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
                subtitles = media is PlaylistMedia.SUBTITLES
                info, kept = (video, None) if video.qualities and not subtitles else self._continue(request.pieces, _entry_address(video.normalized_url), relay, video.entry_index, whole=subtitles)
                if isinstance(info, PlaylistInfo):
                    raise UnsupportedContentError("This entry is a playlist itself. Paste it on its own.")
                if links.is_file(video.normalized_url):
                    # A podcast's files are called things like "default.mp3".
                    info = replace(info, title=video.title, thumbnail_url=info.thumbnail_url or video.thumbnail_url)
                item = self._resolve(request, info, media.mode, request.quality)
                if item.quality and request.quality and item.quality.height < request.quality.height:
                    lower += 1
                result = self._save_one(item, _ItemRelay(relay, position, total, place), kept)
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

    # ----------------------------------------------------------------- photos

    def _save_photos(self, request: DownloadRequest, output_dir: Path, relay: ProgressRelay) -> DownloadResult:
        """Save the chosen pictures of a post, at the largest size there is."""

        info = request.info
        wanted = [number for number in (range(len(info.photos)) if request.photo_numbers is None else request.photo_numbers) if 0 <= number < len(info.photos)]
        if not wanted:
            raise UnsupportedContentError("There are no photos here.", code="no_media")
        work = staging.work_folder(output_dir, info.site, info.video_id, "photos", wanted)
        with _working_in(work, relay):
            try:
                return self._save_album(request, wanted, output_dir, work, relay)
            finally:
                staging.discard(work)

    def _save_album(self, request: DownloadRequest, wanted: list[int], output_dir: Path, work: Path, relay: ProgressRelay) -> DownloadResult:
        info, name = request.info, self._file_name(request.info)
        saved = {number: Path(path) for number, path in request.saved_photos if number in wanted and Path(path).is_file()}
        folder = output_dir
        if len(wanted) > 1 and request.photo_folder:
            folder = next(iter(saved.values())).parent if saved else _own_folder(output_dir, name, info.video_id)
        failures: list[AppError] = []
        try:
            album = _Album(relay, len(wanted), saved)
            for photos_now, via in self._photos_twice(info, relay):
                failures = []
                missing = [number for number in wanted if number not in saved]
                for number, file, error in self._fetch_photos(photos_now, missing, via, request, work, album):
                    if error is not None or file is None:
                        mapped = friendly_error(error or RuntimeError())
                        if mapped.code in {"disk_full", "storage_error", "missing_dependency"}:
                            raise mapped from error
                        safe_log_error(self._logger, mapped, operation="photo")
                        failures.append(mapped)
                        continue
                    place = wanted.index(number) + 1
                    target = _free_name(folder, f"{name} {place:0{len(str(len(wanted)))}d}" if len(wanted) > 1 else name, info.video_id, file.suffix)
                    try:
                        _move(file, target)
                    finally:
                        staging.names.release(target)
                    saved[number] = target
                    album.note(number, ItemUpdate(str(number), target.stem, "saved", target))
                if not failures:
                    break
        finally:
            if folder != output_dir and not saved:
                staging.remove_if_empty(folder)
        if not saved:
            raise failures[0]
        relay.emit("completed", 100.0, "Saved", force=True)
        self._logger.info("download_completed mode=photos files=%d", len(saved))
        paths = tuple(saved[number] for number in wanted if number in saved)
        warning = f"{len(paths)} of {len(wanted)} photos were saved. {failures[0].message}" if failures else ""
        return DownloadResult(paths[0], DownloadMode.PHOTOS, paths, warning)

    def _fetch_photos(self, found: tuple[Photo, ...], numbers: list[int], via: tuple[str, ...], request: DownloadRequest, work: Path, album: "_Album") -> Iterator[tuple[int, Path | None, Exception | None]]:
        """Download photos side by side, and hand each over as it arrives.

        They are small, so most of the time goes into asking for them.
        """

        here, opened = threading.local(), []

        def fetch(number: int) -> Path:
            if not hasattr(here, "send"):
                opened.append(self._new_ydl(self._options(album.relay, via)))
                here.send = _sender(ytdlp.load(), opened[-1])
            part = _PhotoRelay(album, number)
            return self._convert_photo(self._fetch_photo(found[number], request.info.normalized_url, here.send, work / f"photo-{number}", part), request, part)

        try:
            with ThreadPoolExecutor(max(1, min(PHOTOS_AT_ONCE, len(numbers)))) as pool:
                jobs = {pool.submit(fetch, number): number for number in numbers}
                try:
                    for job in as_completed(jobs):
                        album.relay.check_cancelled()
                        error = job.exception()
                        if isinstance(error, CancelledError):
                            raise error
                        yield jobs[job], None if error else job.result(), error  # type: ignore[misc]
                finally:
                    # Whatever ended this, the others need not go on.
                    album.stopped = not all(job.done() for job in jobs)
                    for job in jobs:
                        job.cancel()
        finally:
            for ydl in opened:
                ydl.close()

    def _photos_twice(self, info: VideoInfo, relay: ProgressRelay) -> Iterator[tuple[tuple[Photo, ...], tuple[str, ...]]]:
        """The photos as they were read, and once more: many addresses only work for some hours."""

        yield info.photos, info.via
        if len(info.photos) == 1 and info.photos[0].url == info.normalized_url:
            return
        self._recent.drop((info.normalized_url, info.entry_index, info.rough))
        try:
            fresh = self._inspect(info.normalized_url, relay)
        except CancelledError:
            raise
        except AppError:
            return
        if len(fresh.photos) == len(info.photos):
            yield fresh.photos, fresh.via if isinstance(fresh, VideoInfo) else info.via

    def _fetch_photo(self, photo: Photo, referer: str, send: photos.Send, target: Path, relay: ProgressRelay) -> Path:
        """Download one picture, trying its other addresses when one fails."""

        if not photo.extension:
            photo = photos.look(photo, send, referer)
        problem: Exception | None = None
        waits = list(SMALL_RATE_LIMIT_WAITS)
        for address in (photo.url, *photo.others):
            for attempt in range(READ_ATTEMPTS):
                relay.check_cancelled()
                try:
                    return _download_picture(send(address, {"Accept": photos.ACCEPT, "Referer": referer}), target, relay)
                except (CancelledError, StorageError):
                    raise
                except Exception as error:
                    problem, code = error, friendly_error(error).code
                    if code == "rate_limited" and waits:
                        relay.emit("waiting", None, "The site asked to slow down, waiting", force=True)
                        relay.wait(waits.pop(0))
                    elif code in {"network_failure", "site_down"}:
                        relay.wait(_backoff(attempt))
                    else:
                        break
        raise problem or DownloadFailure("The photo could not be downloaded.")

    def _convert_photo(self, file: Path, request: DownloadRequest, relay: ProgressRelay) -> Path:
        """Turn a picture into the format and size that was asked for."""

        wanted = file.suffix if request.photo_format is PhotoFormat.ORIGINAL else f".{request.photo_format.value}"
        with file.open("rb") as stream:
            size = photos.dimensions_of(stream.read(1024 * 1024))
        too_large = bool(request.photo_side and (size is None or max(size) > request.photo_side))
        if wanted == file.suffix and not too_large:
            return file
        if wanted not in {".jpg", ".png", ".webp"}:
            wanted = ".jpg"
        relay.emit("processing", None, f"Converting to {wanted[1:].upper()}", force=True)
        target = file.with_name(f"{file.stem}-converted{wanted}")
        clips.convert_picture(str(self._ffmpeg_path or require_ffmpeg()), file, target, request.photo_side if too_large else 0, relay)
        return target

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


@contextmanager
def _working_in(work: Path, relay: ProgressRelay) -> Iterator[None]:
    """Have a work folder to oneself, also right after a pause."""

    while not staging.names.claim(work, may_exist=True, leaving=lambda: relay.cancelled):
        if not staging.names.is_leaving(work):
            raise DownloadFailure("This is already downloading to that folder.", code="duplicate", action=ACTION_NONE)
        relay.wait(0.05)  # it was paused a moment ago and is letting go
    try:
        try:
            staging.prepare(work)
        except OSError as error:
            raise StorageError("The download folder cannot be written to.") from error
        relay.emit("starting", None, "Starting", work=str(work))
        yield
    finally:
        staging.names.release(work)


class _Album:
    """The bar of several photos that arrive at the same time."""

    def __init__(self, relay: ProgressRelay, total: int, saved: dict[int, Path]) -> None:
        self.relay, self._total, self._saved = relay, total, saved
        self._shares = dict.fromkeys(saved, 100.0)
        self._lock = threading.Lock()
        # Set when the ones that are still on their way are no longer wanted.
        self.stopped = False

    def report(self, number: int, percent: float | None, message: str, done: float, size: float, force: bool) -> None:
        with self._lock:
            self._shares[number] = max(self._shares.get(number, 0.0), percent or 0.0)
            if self._total > 1:
                counted = f"{len(self._saved)} of {self._total}"
                message = counted if message == "Downloading" else f"{counted}, {message[:1].lower()}{message[1:]}"
            self.relay.emit("downloading", min(ALMOST, sum(self._shares.values()) / self._total), message, done=done, size=size, force=force)

    def note(self, number: int, item: ItemUpdate) -> None:
        with self._lock:
            self._shares[number] = 100.0
            words = f"{len(self._saved)} of {self._total}" if self._total > 1 else "Downloading"
            self.relay.emit("downloading", min(ALMOST, sum(self._shares.values()) / self._total), words, item=item, force=True)


class _PhotoRelay(ProgressRelay):
    """One photo of an album."""

    def __init__(self, album: _Album, number: int) -> None:
        super().__init__(None, None)
        self._album, self._number = album, number

    @property
    def cancelled(self) -> bool:
        return self._album.stopped or self._album.relay.cancelled

    def emit(self, phase: str, percent: float | None, message: str, *, done: float = 0, size: float = 0, force: bool = False, **_: Any) -> None:
        self.check_cancelled()
        self._album.report(self._number, percent, message, done, size, force)


class _ItemRelay(ProgressRelay):
    """One playlist video's progress, as its share of the whole job."""

    def __init__(self, parent: ProgressRelay, position: int, total: int, place: str) -> None:
        super().__init__(None, None)
        self._parent, self._position, self._total, self._place = parent, position, total, place
        self._highest = 0.0

    @property
    def cancelled(self) -> bool:
        return self._parent.cancelled

    def emit(
        self, phase: str, percent: float | None, message: str, *, speed: str | None = None, eta: str | None = None, work: str = "",
        done: float = 0, size: float = 0, exact: bool = True, force: bool = False, **_: Any,
    ) -> None:
        self._highest = max(self._highest, percent or 0.0)
        overall = (self._position + self._highest / 100) / self._total * 100
        message = self._place if message == "Downloading" else f"{self._place}, {message[:1].lower()}{message[1:]}"
        self._parent.emit("playlist", overall, message, speed=speed, eta=eta, work=work, done=done, size=size, exact=exact, force=force)


# --------------------------------------------------------------------- helpers


def _address(url: str, via: tuple[str, ...]) -> str:
    return f"{pages.PREFIX}{url}" if "page" in via else url


def _is_youtube(url: str) -> bool:
    return links.site_name(url).startswith("YouTube")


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

    leftovers = {".jpg", ".jpeg", ".png", ".webp", ".srt", ".vtt", ".ytdl", ".json", ".map"}
    try:
        return any(piece.is_file() and piece.suffix.lower() not in leftovers and piece.stat().st_size > 0 for piece in folder.rglob("*"))
    except OSError:
        return True


def _has_content(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _move(path: Path, target: Path) -> None:
    """Virus scanners hold on to new files for a moment, so one try is not enough."""

    for wait in (0.1, 0.3, 0.8, 2.0, None):
        try:
            os.replace(path, target)
            return
        except PermissionError as error:
            if wait is None:
                raise StorageError("The finished file could not be moved to the folder. Check that the folder can be written to.") from error
            time.sleep(wait)
        except OSError as error:
            raise friendly_error(error) from error


def _usable_folder(folder: Path) -> Path:
    try:
        folder = folder.expanduser().resolve()
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise StorageError("The download folder could not be opened. Choose another one.") from error
    return folder


def _photos_in(raw: dict[str, Any]) -> tuple[Photo, ...]:
    """The pictures of a post, next to a video or without one."""

    if raw.get("photos"):
        return tuple(photo for item in raw["photos"] if isinstance(item, dict) and (photo := photos.from_plain(item)))
    if f".{raw.get('ext')}" in links.IMAGE_FILES and str(raw.get("url") or "").startswith("http"):
        # Some of yt-dlp's sites hand out pictures as if they were videos.
        return (Photo(str(raw["url"]), raw.get("width"), raw.get("height"), raw.get("filesize")),)
    if str(raw.get("extractor_key") or raw.get("ie_key") or "").startswith("Instagram") and not raw.get("formats") and raw.get("thumbnails"):
        # yt-dlp reads these posts, but only has a place for their videos.
        photo = photos.from_versions(raw["thumbnails"])
        return (photo,) if photo else ()
    return ()


def _keeps_photos(url: str, via: tuple[str, ...]) -> bool:
    """Whether a reading of this kind reports a post without a video as such."""

    return "page" in via or links.site_name(url) == "Instagram"


def _own_folder(parent: Path, name: str, video_id: str) -> Path:
    safe_id = re.sub(r"[^\w-]", "_", video_id)[:40]
    for folder in (parent / name, parent / f"{name} [{safe_id}]", *(parent / f"{name} [{safe_id}] ({number})" for number in range(2, 200))):
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
        except OSError as error:
            raise friendly_error(error) from error
    raise StorageError("There are already too many folders with this name.")


def _free_name(folder: Path, stem: str, video_id: str, extension: str) -> Path:
    """A file name nobody has, reserved until the file is there."""

    safe_id = re.sub(r"[^\w-]", "_", video_id)[:40]
    for name in (stem, f"{stem} [{safe_id}]", *(f"{stem} [{safe_id}] ({number})" for number in range(2, 1000))):
        target = folder / f"{name}{extension}"
        if staging.names.claim(target):
            return target
    raise StorageError("There are already too many files with this name in the folder.")


def _download_picture(answer: Any, target: Path, relay: ProgressRelay) -> Path:
    """Write a picture to disk, refusing anything that is not one."""

    try:
        length = str(answer.headers.get("Content-Length") or "")
        size, done, kind = int(length) if length.isdigit() else 0, 0, ""
        with target.open("wb") as stream:
            while piece := answer.read(64 * 1024):
                relay.check_cancelled()
                if not done:
                    kind = photos.kind_of(piece)
                    if not kind:
                        raise DownloadFailure("The site did not send a picture.", code="photo_invalid")
                stream.write(piece)
                done += len(piece)
                relay.emit("downloading", done / size * 100 if size else None, "Downloading", done=done, size=size)
        if not done or size and done < size:
            raise ConnectionResetError("connection broken: the picture ended early")
        return target.replace(target.with_suffix(kind))
    except OSError as error:
        if isinstance(error, ConnectionError):
            raise
        raise friendly_error(error) from error
    finally:
        answer.close()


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


def _size_note(module: ytdlp.YtDlp, ydl: Any, meter: Meter) -> Any:
    """Tells the meter what is coming, once yt-dlp has chosen the streams."""

    class SizeNotePP(module.FFmpegPostProcessor):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            if not (info.get("section_start") or info.get("section_end")):
                meter.expect(info.get("requested_formats") or [info], formats.number(info.get("duration")))
            return [], info

    return SizeNotePP(ydl)


def _sender(module: ytdlp.YtDlp, ydl: Any, streams: list[dict[str, Any]] | None = None) -> Callable[[str, dict[str, str]], Any]:
    """Asks for addresses the way yt-dlp does, as the browser a stream calls for."""

    asked = next((stream.get("impersonate") for stream in streams or [] if stream.get("impersonate") is not None), None)
    browser = ydl._parse_impersonate_targets(asked)[0] if asked is not None and hasattr(ydl, "_parse_impersonate_targets") else None

    def send(address: str, headers: dict[str, str]) -> Any:
        return ydl.urlopen(module.Request(address, headers={"Accept-Encoding": "identity", **headers}, extensions={"impersonate": browser} if browser else {}))

    return send


def _clip_downloader(module: ytdlp.YtDlp, ydl: Any, trim: Trim, options: dict[str, Any], relay: ProgressRelay, meter: Meter, sound_only: bool, labels: list[str]) -> Callable[..., Any]:
    """What yt-dlp calls to fetch a file, with clips made by ClipDock itself."""

    usual = ydl.dl

    def fetch(name: str, info: dict[str, Any], *rest: Any, **more: Any) -> Any:
        if not (info.get("section_start") or info.get("section_end")):
            return usual(name, info, *rest, **more)
        streams = info.get("requested_formats") or [info]
        clips.save(
            streams, Path(name), trim, ffmpeg=str(options["ffmpeg_location"]), send=_sender(module, ydl, streams), relay=relay, meter=meter,
            duration=formats.number(info.get("duration")), sound_only=sound_only, labels=labels,
        )
        return True, True

    return fetch


def _cut(module: ytdlp.YtDlp, ydl: Any, trim: Trim, ffmpeg: str, relay: ProgressRelay, duration: float | None) -> Any:
    """Keep one part of a file that had to be downloaded whole."""

    class CutPP(module.FFmpegPostProcessor):  # type: ignore[name-defined, misc]
        def run(self, info: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
            source = Path(str(info["filepath"]))
            sound = source.suffix.lower() == ".mp3"
            target = source.with_name(f"{source.stem}.cut{'.mp3' if sound else '.mp4'}")
            end = trim.end if trim.end is not None else duration

            def tick(written: float) -> None:
                share = f" {min(99, int(written / (end - trim.start) * 100))}%" if end and end > trim.start else ""
                relay.emit("processing", ALMOST, f"Cutting the clip{share}")

            clips.cut(ffmpeg, [str(source)], target, trim, relay=relay, tick=tick, sound_only=sound)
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
