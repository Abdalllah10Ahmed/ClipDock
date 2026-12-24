"""Turning failures into one sentence a person can act on.

Every known cause is one row in ``CAUSES``.  The same row gives the log its
token, the window its sentence, and the failed card its button, so the three
cannot disagree.
"""

from __future__ import annotations

import errno
import re
from dataclasses import dataclass
from typing import Any

# What the button on a failed download offers to do.
ACTION_RETRY = "retry"
ACTION_SIGN_IN = "sign_in"
ACTION_UPDATE_ENGINE = "update_engine"
ACTION_INSTALL_FFMPEG = "install_ffmpeg"
ACTION_NONE = ""


class AppError(Exception):
    """A failure that already has a sentence for the user."""

    default_code = "application_error"
    default_action = ACTION_RETRY

    def __init__(self, message: str, *, code: str = "", action: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.action = self.default_action if action is None else action


class CancelledError(AppError):
    default_code = "cancelled"

    def __init__(self) -> None:
        super().__init__("The operation was cancelled.")


class DependencyError(AppError):
    default_code = "missing_dependency"


class ExtractionError(AppError):
    default_code = "extraction_failed"


class UnsupportedContentError(AppError):
    default_code = "unsupported_content"
    default_action = ACTION_NONE


class DownloadFailure(AppError):
    default_code = "download_failed"


class StorageError(AppError):
    default_code = "storage_error"


@dataclass(frozen=True)
class Cause:
    code: str
    tokens: tuple[str, ...]
    message: str
    action: str = ACTION_NONE
    error: type[AppError] = UnsupportedContentError


# Order matters: the first row with a matching token wins, so specific causes
# come before the general wrappers yt-dlp puts around them.
CAUSES: tuple[Cause, ...] = (
    Cause(
        "rate_limited",
        ("too many requests", "http error 429", "429 client error", "http 429", "rate limit", "rate-limit"),
        "The site is limiting how fast it can be asked (HTTP 429). Your connection is fine. "
        "Wait a few minutes and try again.",
        ACTION_RETRY,
        DownloadFailure,
    ),
    Cause("disk_full", ("no space left", "disk full", "not enough space"), "The drive is full. Free some space and try again.", ACTION_RETRY, StorageError),
    Cause(
        "missing_dependency",
        ("ffmpeg not found", "ffmpeg is not installed", "ffmpeg could not be found", "ffprobe and ffmpeg not found", "unable to locate ffmpeg"),
        "This download needs FFmpeg, which is not installed yet.",
        ACTION_INSTALL_FFMPEG,
        DependencyError,
    ),
    Cause("drm_protected", ("drm protect", "drm-protect", "use drm", "widevine", "fairplay"), "This is copy-protected (DRM), so it cannot be downloaded."),
    Cause("password", ("protected by a password", "password protected", "password-protected", "--video-password"), "This is protected with a password, so ClipDock cannot open it."),
    Cause("private", ("private video", "video is private", "members-only", "members only", "join this channel"), "This is private or for members only."),
    Cause(
        "age_restricted",
        ("age-restricted", "age restricted", "confirm your age", "inappropriate for some users"),
        "This is for adults (18+). The site only shows it to people who are logged in.",
        ACTION_SIGN_IN,
    ),
    Cause(
        "region_locked",
        ("not available in your country", "not available from your location", "geo restricted", "geo-restricted", "georestricted", "geo restriction", "in your region", "not made this video available"),
        "The site does not offer this in your country.",
    ),
    Cause(
        "verification_required",
        ("confirm you are not a bot", "confirm you're not a bot", "confirm you\u2019re not a bot", "anti-bot challenge", "attention required! | cloudflare", "captcha"),
        "The site wants to check that you are not a robot. Waiting a while, or using your login, can help.",
        ACTION_SIGN_IN,
        DownloadFailure,
    ),
    Cause("premium", ("premium subscription", "premium members", "premium only", "subscribers only", "paid content", "requires a subscription", "requires payment"), "This is only for paying subscribers of the site."),
    Cause(
        "login_required",
        (
            "login required", "log in to", "sign in required", "sign in to", "only available for registered users", "requires authentication",
            "authentication is required", "account cookies", "use --cookies", "cookies are needed", "cookies (not necessarily logged in)", "cookies from browser",
            "registered users", "you need to log in", "empty media response",
        ),
        "The site only shows this to people who are logged in.",
        ACTION_SIGN_IN,
    ),
    Cause(
        "js_runtime",
        ("js challenge", "javascript challenge", "challenge solver", "challengeprovider", "yt-dlp-ejs", "yt_dlp_ejs", "remote component", "no supported javascript runtime"),
        "The site changed its video protection. Updating the download engine usually fixes this.",
        ACTION_UPDATE_ENGINE,
        DependencyError,
    ),
    Cause("live_event", ("live event will begin", "premieres in", "is a premiere", "live stream recording is not available", "live event has ended"), "This live stream has not started, or its recording is not available."),
    Cause("copyright", ("copyright", "dmca"), "This was taken down after a copyright claim."),
    Cause("format_unavailable", ("requested format is not available", "no formats found"), "The chosen quality is no longer offered. Paste the link again and pick another.", ACTION_RETRY, DownloadFailure),
    Cause(
        "unavailable",
        (
            "video unavailable", "video is unavailable", "has been removed", "has been deleted", "been terminated", "no longer available", "does not exist", "isn't available", "is not available",
            "video not found", "account has been suspended", "community guidelines",
        ),
        "This was removed, or the link is wrong.",
    ),
    Cause("not_found", ("http error 404", "http error 410", "page not found"), "There is nothing at this address. It was removed, or the link is wrong."),
    Cause("no_media", ("no video could be found", "there is no video", "no media found", "no video formats found", "does not have a video", "no downloadable"), "There is no video, sound or photo in this post."),
    Cause(
        "unsupported_url",
        ("unsupported url", "no suitable extractor", "is not a valid url"),
        "ClipDock could not find a video or photo on this page.",
        ACTION_UPDATE_ENGINE,
        ExtractionError,
    ),
    Cause(
        "site_down",
        ("service unavailable", "bad gateway", "gateway timeout", "http error 5"),
        "The site is having problems right now. Try again in a few minutes.",
        ACTION_RETRY,
        DownloadFailure,
    ),
    Cause(
        "network_failure",
        (
            "timed out", "timeout", "connection reset", "connection was reset", "connection refused", "connection aborted", "forcibly closed", "remote end closed", "recv failure", "send failure", "empty reply",
            "failed to perform, curl", "incompleteread", "connection broken", "eof occurred",
            "failed to connect", "temporary failure in name resolution", "getaddrinfo", "failed to resolve", "could not resolve", "network is unreachable", "unreachable network", "ssl:", "ssl connect error",
            "certificate verify failed",
        ),
        "The connection to the site was interrupted. Check your internet connection and try again.",
        ACTION_RETRY,
        DownloadFailure,
    ),
    Cause(
        "refused",
        ("http error 403", "403: forbidden", "http error 401", "http error 406", "unable to download video data"),
        "The site refused the request. Try again, or update the download engine if it keeps happening.",
        ACTION_UPDATE_ENGINE,
        DownloadFailure,
    ),
    Cause(
        "extractor_changed",
        ("unable to extract", "unable to download webpage", "unable to download json", "failed to parse", "please report this issue on", "opening play-av tag not found", "json object must be str", "nonetype"),
        "The site changed and the download engine no longer understands it. Updating the engine usually fixes this.",
        ACTION_UPDATE_ENGINE,
        ExtractionError,
    ),
    Cause("ffmpeg_failed", ("postprocessing:", "conversion failed", "ffmpeg exited", "error opening output"), "The file was downloaded but could not be converted.", ACTION_RETRY, DownloadFailure),
)

_NETWORK_ERRNOS = {
    errno.ECONNRESET, errno.ECONNREFUSED, errno.ECONNABORTED, errno.ETIMEDOUT, errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EPIPE,
}
_BY_CODE = {cause.code: cause for cause in CAUSES}


def _find_cause(text: str) -> Cause | None:
    lowered = " ".join(text.lower().split())
    # yt-dlp appends bug-report advice to unexpected errors.  It names cookies,
    # updates and issues, which would otherwise match the wrong row.
    head = lowered.split("; please report this issue on", 1)[0]
    for candidate in (head, lowered):
        for cause in CAUSES:
            if any(token in candidate for token in cause.tokens):
                return cause
    return None


def classify_yt_dlp_message(message: str) -> str:
    """One token from a closed set, safe to log.

    yt-dlp's text contains links, titles and paths, so it is never logged.
    """

    cause = _find_cause(message)
    return cause.code if cause else "unrecognised"


def failure(code: str) -> AppError:
    """The error for a known cause, by its code."""

    cause = _BY_CODE[code]
    return cause.error(cause.message, code=cause.code, action=cause.action)


def _from_site_code(error: BaseException) -> bool:
    """Whether yt-dlp's code for a site crashed, instead of saying what is wrong.

    That happens when a site answers with something nobody expected.
    """

    frame = error.__traceback__
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    return frame is not None and str(frame.tb_frame.f_globals.get("__name__") or "").startswith("yt_dlp.extractor")


def friendly_error(error: BaseException) -> AppError:
    if isinstance(error, AppError):
        return error
    if isinstance(error, (KeyboardInterrupt, SystemExit)):
        return CancelledError()
    text = f"{error} {type(error).__name__}"
    if re.search(r"\bcancell?ed\b", text.lower()):
        return CancelledError()
    if isinstance(error, OSError):
        if error.errno == errno.ENOSPC:
            return failure("disk_full")
        if error.errno in _NETWORK_ERRNOS or isinstance(error, TimeoutError):
            return failure("network_failure")
    cause = _find_cause(text)
    if cause is not None:
        return failure(cause.code)
    if isinstance(error, OSError):
        return StorageError("The file could not be written. Check the folder and its free space.")
    if _from_site_code(error):
        return failure("extractor_changed")
    if type(error).__name__ in {"DownloadError", "ExtractorError", "YoutubeDLError"}:
        return DownloadFailure("The site returned an error. Try again in a moment.")
    return DownloadFailure("Something unexpected went wrong. Try again; the log has the details.", code="unexpected")


def safe_log_error(logger: Any, error: BaseException, *, operation: str) -> None:
    mapped = friendly_error(error)
    logger.error(
        "operation_failed operation=%s category=%s reason=%s exception=%s",
        operation, mapped.code, classify_yt_dlp_message(str(error)), type(error).__name__,
    )
