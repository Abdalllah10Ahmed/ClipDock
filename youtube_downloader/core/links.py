"""Working out what a link is before anything is downloaded.

Two steps.  ``guess`` runs as the text is pasted and only looks at the address,
so the window can react at once.  The engine then reads the page, and what it
really finds replaces the guess.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit, urlunsplit

from .models import DownloadMode
from .urls import UrlValidationError, normalize_media_url

_URL_IN_TEXT = re.compile(r"(?:https?://|www\.)[^\s<>\"'`]+", re.IGNORECASE)
_BARE_HOST = re.compile(r"^[\w-]+(?:\.[\w-]+)+(?:/\S*)?$")
_TRAILING = ".,;:!?)]}>\u060c\u061b"

AUDIO_FILES = (".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma")
VIDEO_FILES = (".mp4", ".m4v", ".webm", ".mov", ".mkv")
IMAGE_FILES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif")

# Streaming services that encrypt everything.  Said straight away, because
# reading the page first would only delay the same answer.
DRM_SITES = {
    "netflix.com": "Netflix", "disneyplus.com": "Disney+", "primevideo.com": "Prime Video", "hulu.com": "Hulu", "max.com": "Max", "hbomax.com": "Max",
    "peacocktv.com": "Peacock", "paramountplus.com": "Paramount+", "tv.apple.com": "Apple TV+", "music.apple.com": "Apple Music", "open.spotify.com": "Spotify",
    "spotify.com": "Spotify", "tidal.com": "Tidal", "deezer.com": "Deezer", "crunchyroll.com": "Crunchyroll", "shahid.mbc.net": "Shahid", "osnplus.com": "OSN+",
}

AUDIO_SITES = (
    "soundcloud.com", "bandcamp.com", "mixcloud.com", "audiomack.com", "audioboom.com", "podcasts.apple.com", "tunein.com", "iheart.com", "anghami.com",
    "podbean.com", "spreaker.com", "acast.com", "simplecast.com", "libsyn.com", "megaphone.fm", "music.youtube.com", "jiosaavn.com", "hearthis.at",
)

# (site, pattern on the path and query) for pages that hold many videos.
_COLLECTIONS: tuple[tuple[str, str], ...] = (
    ("youtube.com", r"^/(?:playlist\?|@[^/?]+(?:/(?:videos|shorts|streams|playlists|featured))?/?(?:\?|$)|(?:channel|c|user)/)"),
    ("music.youtube.com", r"^/(?:playlist\?|browse/|channel/)"),
    ("tiktok.com", r"^/@[^/?]+/?(?:\?|$)"),
    ("soundcloud.com", r"^/[^/?]+(?:/(?:tracks|albums|sets|reposts|likes|popular-tracks))?/?(?:\?|$)|/sets/"),
    ("bandcamp.com", r"^/(?:album/|music/?$|$|\?)"),
    ("vimeo.com", r"^/(?:showcase|album|channels/[^/]+/?$|groups/[^/]+/?$|user\d+/?$)"),
    ("dailymotion.com", r"^/(?:playlist|user)/"),
    ("twitch.tv", r"^/[^/?]+/(?:videos|clips)/?(?:\?|$)|^/collections/"),
    ("rumble.com", r"^/(?:c|user|playlists)/"),
    ("odysee.com", r"^/@[^/]+/?(?:\?|$)|^/\$/playlist/"),
    ("bilibili.com", r"^/(?:medialist|list|bangumi/media)/"),
    ("space.bilibili.com", r"^/\d+"),
    ("podcasts.apple.com", r"/podcast/(?!.*[?&]i=\d)"),
    ("mixcloud.com", r"^/[^/?]+/?(?:\?|$)|/playlists/"),
    ("ted.com", r"^/(?:playlists|series)/"),
    ("rutube.ru", r"^/(?:channel|plst|metainfo)/"),
    ("nicovideo.jp", r"^/(?:mylist|series|user)/"),
)

# Pages that show photos, by host and path.
_PHOTO_POSTS = re.compile(
    r"(?:(?:twitter|x)\.com/[^/]+/status/\d+/photo/|tiktok\.com/@[\w.-]*/photo/|facebook\.com/(?:photo(?:\.php)?(?:/|$)|[^/]+/photos/)|flickr\.com/photos/|reddit\.com/gallery/|"
    r"unsplash\.com/photos/|pexels\.com/photo/|pixabay\.com/(?:[a-z]{2}/)?photos/|500px\.com/photo/|deviantart\.com/[^/]+/art/|artstation\.com/artwork/|behance\.net/gallery/|imgur\.com/(?:a|gallery)/|"
    r"commons\.wikimedia\.org/wiki/file:.+\.(?:jpe?g|png|webp|gif|tiff?)$)"
)

# What the "share" button of a phone gives, and other links that only lead on.
_SHORT_LINKS = re.compile(
    r"https?://(?:www\.)?(?:v[mt]\.tiktok\.com|tiktok\.com/t|pin\.it|redd\.it|t\.co|instagram\.com/share|on\.soundcloud\.com|lnkd\.in|bit\.ly|tinyurl\.com|goo\.gl|is\.gd|ow\.ly|buff\.ly|"
    r"cutt\.ly|rb\.gy|t\.ly|shorturl\.at|spotify\.link)/[^/?#]"
)

SITE_NAMES = {
    "youtube.com": "YouTube", "youtu.be": "YouTube", "music.youtube.com": "YouTube Music", "tiktok.com": "TikTok", "instagram.com": "Instagram", "facebook.com": "Facebook",
    "fb.watch": "Facebook", "x.com": "X", "twitter.com": "X", "reddit.com": "Reddit", "redd.it": "Reddit", "vimeo.com": "Vimeo", "dailymotion.com": "Dailymotion", "twitch.tv": "Twitch",
    "kick.com": "Kick", "rumble.com": "Rumble", "odysee.com": "Odysee", "bilibili.com": "Bilibili", "soundcloud.com": "SoundCloud", "bandcamp.com": "Bandcamp", "mixcloud.com": "Mixcloud",
    "pinterest.com": "Pinterest", "pin.it": "Pinterest", "linkedin.com": "LinkedIn", "threads.net": "Threads", "threads.com": "Threads", "snapchat.com": "Snapchat", "t.me": "Telegram",
    "flickr.com": "Flickr", "tumblr.com": "Tumblr", "unsplash.com": "Unsplash", "pexels.com": "Pexels", "pixabay.com": "Pixabay", "deviantart.com": "DeviantArt", "artstation.com": "ArtStation",
    "behance.net": "Behance", "500px.com": "500px", "commons.wikimedia.org": "Wikimedia Commons", "wikipedia.org": "Wikipedia",
    "ted.com": "TED", "archive.org": "Internet Archive", "vk.com": "VK", "ok.ru": "OK.ru", "streamable.com": "Streamable", "bsky.app": "Bluesky", "imgur.com": "Imgur", "9gag.com": "9GAG",
}


@dataclass(frozen=True)
class LinkGuess:
    url: str
    mode: DownloadMode
    site: str
    # Set when the link can never work, with the sentence that says why.
    blocked: str = ""
    # The playlist named by a link that opens one video of it.
    playlist_url: str = ""


def _on(host: str, site: str) -> bool:
    return host == site or host.endswith(f".{site}")


def site_name(url: str) -> str:
    """The name people use for the site, or its bare address."""

    host = (urlsplit(url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
    matches = [site for site in SITE_NAMES if _on(host, site)]
    return SITE_NAMES[max(matches, key=len)] if matches else host


def find_links(text: str) -> list[str]:
    """Every usable link in a piece of text, in order, without repeats.

    Accepts a list of links, a chat message with links in it, or one bare
    address such as ``youtu.be/abc``.
    """

    found: list[str] = []
    for line in (text or "").splitlines():
        candidates = _URL_IN_TEXT.findall(line)
        if not candidates and _BARE_HOST.match(line.strip()):
            candidates = [line.strip()]
        for candidate in candidates:
            try:
                url = normalize_media_url(candidate.rstrip(_TRAILING))
            except UrlValidationError:
                continue
            if "." in (urlsplit(url).hostname or "") and url not in found:
                found.append(url)
    return found


def is_short(url: str) -> bool:
    """Whether an address only leads to another one."""

    return _SHORT_LINKS.match(url) is not None


def is_file(url: str) -> bool:
    """Whether an address leads straight to a file, without a page around it."""

    return urlsplit(url).path.lower().endswith((*AUDIO_FILES, *VIDEO_FILES))


def is_picture(url: str) -> bool:
    """Whether an address leads straight to a picture."""

    parts = urlsplit(url)
    host, path = (parts.hostname or "").lower(), parts.path.lower()
    # These hosts serve nothing else, and often leave the ending out.
    return path.endswith(IMAGE_FILES) and "wiki/" not in path or host in {"pbs.twimg.com", "i.pinimg.com", "images.unsplash.com", "live.staticflickr.com"} and "/profile" not in path


def guess(url: str) -> LinkGuess:
    """What kind of page an address looks like, without opening it."""

    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path = parts.path.lower()
    target = f"{path}?{parts.query}" if parts.query else path
    site = site_name(url)

    for blocked_host, name in DRM_SITES.items():
        if _on(host, blocked_host) and not _on(host, "podcasts.apple.com"):
            return LinkGuess(url, DownloadMode.VIDEO, name, blocked=f"{name} copy-protects its videos and music (DRM), so nothing can download them.")

    if _on(host, "instagram.com") and re.match(r"^/(?!p/|reels?/|tv/|stories/|share/|explore/)[\w.]+/?$", path):
        return LinkGuess(url, DownloadMode.VIDEO, site, blocked="Instagram does not let programs list a profile. Open a post or reel and paste its link.")

    if path.endswith(AUDIO_FILES):
        return LinkGuess(url, DownloadMode.AUDIO, site)
    if is_picture(url) or _PHOTO_POSTS.search(f"{host}{path}"):
        return LinkGuess(url, DownloadMode.PHOTOS, site)

    listed = parse_qs(parts.query).get("list", [""])[0]
    if site.startswith("YouTube") and listed and ("v=" in parts.query or host == "youtu.be"):
        # One video, opened from a playlist.  People nearly always want the
        # video they are looking at, so the playlist is offered, not assumed.
        # Mixes ("RD...") are endless and made per viewer, so they are not.
        playlist = "" if listed.startswith(("RD", "UL", "WL", "LL")) else f"https://www.youtube.com/playlist?list={listed}"
        mode = DownloadMode.AUDIO if site == "YouTube Music" else DownloadMode.VIDEO
        return LinkGuess(url, mode, site, playlist_url=playlist)

    for collection_host, pattern in _COLLECTIONS:
        if _on(host, collection_host) and re.search(pattern, target):
            return LinkGuess(url, DownloadMode.PLAYLIST, site)
    if any(_on(host, audio_host) for audio_host in AUDIO_SITES):
        return LinkGuess(url, DownloadMode.AUDIO, site)
    return LinkGuess(url, DownloadMode.VIDEO, site)


def expires_at(address: str) -> float | None:
    """When a file's address stops working, if the address itself says so."""

    parts = urlsplit(address)
    limits = [float(moment) for moment in re.findall(r"/expire/(\d{10})/", parts.path)]  # YouTube's lists
    for name, value in parse_qsl(parts.query):
        name, digits = name.lower(), re.search(r"(?:^|~|=)(\d{10})(?:\D|$)", value)
        if name in {"expire", "expires", "x-expires", "exp", "e", "hdnts", "hdnea", "token", "validto", "end"} and digits:
            limits.append(float(digits.group(1)))
        elif name == "oe" and re.fullmatch(r"[0-9a-fA-F]{8}", value):  # Instagram and Facebook
            limits.append(float(int(value, 16)))
    now = time.time()
    # Other ten digit numbers exist, so only a date in the coming year counts.
    return min((limit for limit in limits if limit < now + 366 * 86400), default=None)


def good_until(raw: dict[str, Any], otherwise: float = 1800.0) -> float:
    """When the links in what a site said stop working.

    Those that do not say so are trusted for a while.
    """

    now = time.time()
    limits = [expires_at(str(stream.get("url") or "")) for stream in raw.get("formats") or [raw] if isinstance(stream, dict)]
    # A date that has passed when the link is brand new means something else.
    return min((limit for limit in limits if limit and limit > now), default=now + otherwise)


def reading_url(url: str) -> str:
    """The address to actually read for a link.

    A YouTube channel's front page lists its tabs rather than its videos, and
    a video opened from a playlist should be read as that one video.
    """

    parts = urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host == "youtube.com" and re.fullmatch(r"/(?:@[^/]+|(?:channel|c|user)/[^/]+)(?:/featured)?/?", parts.path):
        path = parts.path.rstrip("/").removesuffix("/featured")
        return urlunsplit((parts.scheme, parts.netloc, f"{path}/videos", "", ""))
    return url
