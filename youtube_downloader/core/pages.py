"""Finding the video on a page that yt-dlp has no working answer for, or its photos.

yt-dlp knows over a thousand sites by name.  This covers the rest: sites it
never heard of, and sites that changed since its last release.  Publishers describe
their media for search engines and link previews, embed a well-known player, or
hand a file to a player of their own, so those places are searched in that
order.  A few big sites have a route of their own.

yt-dlp only knows videos.  A page or a post without one is searched for photos.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, Iterable, Iterator
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from . import photos
from .models import Photo

# Addresses with this in front are read by the extractor below.
PREFIX = "clipdock-page:"

# These pages never contain their videos, so reading them finds nothing, or
# worse, something else.
_CLOSED_PAGES = ("youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch", "tiktok.com", "x.com", "twitter.com", "twitch.tv", "bilibili.com", "soundcloud.com")
# The same for posts that only hold pictures, which yt-dlp has no eye for.
PHOTO_ROUTES = {
    "_x": r"https?://(?:\w+\.)?(?:twitter|x)\.com/(?:i/(?:web/)?|[^/]+/)status(?:es)?/(?P<id>\d+)",
    "_bluesky": r"https?://(?:www\.)?bsky\.app/profile/(?P<handle>[\w.:%-]+)/post/(?P<id>\w+)",
    "_tiktok": r"https?://(?:www\.)?tiktok\.com/(?P<user>@[\w.-]*)/photo/(?P<id>\d+)",
    "_imgur": r"https?://(?:i\.|m\.)?imgur\.com/(?:(?P<kind>a|gallery|t/[^/]+|r/[^/]+)/)?(?:[^/?#]+-)?(?P<id>[A-Za-z0-9]{5,8})(?=$|[/?#.])",
    "_flickr": r"https?://(?:www\.)?flickr\.com/photos/(?P<user>[^/?#]+)/(?:(?P<set>sets|albums)/)?(?P<id>\d+)",
    "_facebook": r"https?://(?:[\w-]+\.)?facebook\.com/(?:photo|[^/?#]+/(?:photos|posts)/|permalink\.php|story\.php|share/p/|groups/[^/]+/(?:posts|permalink)/)(?P<id>)",
    "_telegram": r"https?://t\.me/(?:s/)?(?P<channel>\w+)/(?P<id>\d+)",
    "_pinterest": r"https?://(?:[\w-]+\.)?pinterest\.[a-z.]+/pin/(?:[^/?#]*--)?(?P<id>\d+)",
    "_artstation": r"https?://(?:[\w-]+\.)?artstation\.com/(?:artwork|projects)/(?P<id>\w+)",
}
# Addresses that yt-dlp knows nothing about, that it asks twice for what one
# answer holds, as with the photos next to the videos on X, or whose site only
# lets it in with an account, as Reddit does.
_OWN_WAY_FIRST = re.compile(
    rf"{PHOTO_ROUTES['_x']}|https?://(?:[\w-]+\.)*(?:tiktok\.com/@[\w.-]*/photo/|facebook\.com/(?:photo|[^/?#]+/photos/)|flickr\.com/photos/[^/]+/(?:(?:sets|albums)/)?\d|"
    r"threads\.(?:net|com)/(?:@[^/]+/post|t)/|reddit\.com/(?:(?:r|user)/[^/]+/)?(?:comments|gallery|s)/|wiki[mp]edia\.org/wiki/File:[^?#]+\.(?i:jpe?g|png|gif|webp|tiff?|svg))".replace("(?P<id>", "(?:")
)
# Sites with a way in of their own, by the name of the method that knows it.
ROUTES = {
    "_threads": r"https?://(?:www\.)?threads\.(?:net|com)/(?:@[^/]+/post|t)/(?P<id>[\w-]+)",
    "_reddit_video": r"https?://v\.redd\.it/(?P<id>\w+)",
    "_reddit": r"https?://(?:[\w-]+\.)?reddit\.com/(?P<id>(?:(?:r|user)/[^/]+/)?(?:comments|gallery|s)/\w+)",
    "_vimeo": r"https?://(?:www\.)?vimeo\.com/(?:(?:channels|groups)/[^/]+/(?:videos/)?)?(?P<id>\d+)(?:/(?P<key>[0-9a-f]{8,}))?",
    "_bloomberg": r"https?://(?:www\.)?bloomberg\.com/news/(?:videos|audio)/[\d-]+/(?P<id>[\w-]+)",
    **PHOTO_ROUTES,
}

# Anything smaller than this is a sound or an animation of the page itself.
SMALLEST_FILE = 200_000
VIDEO_FILES = ("mp4", "m4v", "webm", "mov")
AUDIO_FILES = ("mp3", "m4a", "aac", "ogg", "opus", "wav", "flac")
_MANIFESTS = ("m3u8", "mpd")

_ESCAPES = (("\\u002F", "/"), ("\\u002f", "/"), ("\\/", "/"), ("\\u0026", "&"), ("\\u003d", "="), ("\\u003D", "="), ("\\u003c", "<"), ("\\u003C", "<"), ("\\u003e", ">"), ("\\u003E", ">"), ('\\"', '"'))
_ENTITY = re.compile(r"&(?:amp|quot|apos|lt|gt|#\d+|#x[0-9a-fA-F]+);")
_FILE = re.compile(rf"(?:https?:)?//[^\s\"'<>\\(){{}}]+?\.({'|'.join((*_MANIFESTS, *VIDEO_FILES, *AUDIO_FILES))})(?:[?#][^\s\"'<>\\]*)?(?=[\"'<>\s\\)]|$)", re.IGNORECASE)
# Sounds of the interface, decorations and adverts.
_JUNK = re.compile(r"(?i)rsrc\.php|sprite|placeholder|blank|silen(?:ce|t)|beep|notif|chime|/ads?/|doubleclick|googlesyndication|pre-?roll|thumb|poster|banner|background|hero|[/_-]loop")
# Players that yt-dlp reads by itself once it is given their address.
_PLAYER = re.compile(
    r"""(?:https?:)?//(?:
        (?:www\.)?youtube(?:-nocookie)?\.com/embed/[\w-]{11}
      | player\.vimeo\.com/video/\d+
      | (?:www\.|geo\.)?dailymotion\.com/(?:embed/video/|player)
      | players\.brightcove\.net/\d+/[^\s"'<>\\]+?[?&]videoId=
      | (?:cdn\.jwplayer\.com|content\.jwplatform\.com)/(?:players|manifests|v2/media|previews|videos)/
      | fast\.wistia\.(?:net|com)/embed/(?:iframe|medias)/
      | play\.vidyard\.com/
      | streamable\.com/[eos]/
      | w\.soundcloud\.com/player/\?
      | (?:www\.)?facebook\.com/plugins/video\.php\?
      | rumble\.com/embed/
      | (?:www\.)?loom\.com/embed/
      | (?:player|playlist)\.megaphone\.fm/
      | player\.simplecast\.com/
      | art19\.com/shows/
      | omny\.fm/shows/
      | (?:cdnapi(?:sec)?\.)kaltura\.com/
    )[^\s"'<>\\]*""",
    re.VERBOSE | re.IGNORECASE,
)
# A page that checks for a real browser before it shows anything.
_WALLS = ("awsWafCookieDomainList", "sec-if-cpt-container", "cf-chl-", "<title>Just a moment...", "NG Guard", "captcha-delivery.com", "px-captcha", "<title>Client Challenge", "_Incapsula_Resource")
_WALL_SIZE = 80_000
# Answers that may be different for another browser.
REFUSALS = (401, 403, 406, 429)


def _on(address: str, sites: tuple[str, ...]) -> bool:
    host = (urlsplit(address).hostname or "").lower()
    return any(host == site or host.endswith(f".{site}") for site in sites)


def worth_reading(address: str) -> bool:
    return not _on(address, _CLOSED_PAGES)


def has_route(address: str) -> bool:
    return any(re.match(pattern, address) for pattern in ROUTES.values())


def comes_first(address: str) -> bool:
    """Whether to go ClipDock's own way at once instead of after yt-dlp."""

    return _OWN_WAY_FIRST.match(address) is not None or photos.ONE_PHOTO.match(address) is not None


# ------------------------------------------------------- reading the markup


def plain(text: str) -> str:
    """Undo the escaping of addresses inside scripts and attributes."""

    for escaped, character in _ESCAPES:
        text = text.replace(escaped, character)
    return _ENTITY.sub(lambda match: html.unescape(match.group()), text)


def meta(page: str, *names: str) -> str:
    """The content of the first of these meta tags that has any."""

    tags = re.findall(r"<meta\b[^>]*>", page, re.IGNORECASE)
    for name in names:
        for tag in tags:
            if re.search(rf"(?:property|name|itemprop)\s*=\s*[\"']?{re.escape(name)}(?=[\"'\s/>])", tag, re.IGNORECASE):
                content = re.search(r"content\s*=\s*([\"'])(.*?)\1", tag, re.DOTALL)
                if content and content.group(2).strip():
                    return html.unescape(content.group(2)).strip()
    return ""


def title_of(page: str) -> str:
    title = meta(page, "og:title", "twitter:title")
    if not title:
        found = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
        title = html.unescape(re.sub(r"\s+", " ", found.group(1))).strip() if found else ""
    site = meta(page, "og:site_name")
    return re.sub(rf"\s*[|\u2013\u2014-]\s*{re.escape(site)}\s*$", "", title, flags=re.IGNORECASE) or title if site else title


def declared(page: str) -> Iterator[dict[str, Any]]:
    """The videos and recordings a page describes to search engines."""

    def walk(node: Any) -> Iterator[dict[str, Any]]:
        if isinstance(node, list):
            for item in node:
                yield from walk(item)
        elif isinstance(node, dict):
            kind = node.get("@type")
            if {"VideoObject", "AudioObject"} & set([kind] if isinstance(kind, str) else kind or ()):
                yield node
            else:
                yield from walk([value for value in node.values() if isinstance(value, (dict, list))])

    for block in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.DOTALL | re.IGNORECASE):
        try:
            yield from walk(json.loads(block, strict=False))
        except ValueError:
            continue


def files(page: str) -> dict[str, list[str]]:
    """Media files named anywhere in a page, by kind, in page order."""

    found: dict[str, list[str]] = {"stream": [], "video": [], "audio": []}
    for match in _FILE.finditer(plain(page)):
        address, extension = match.group(0), match.group(1).lower()
        if address.startswith("//"):
            address = f"https:{address}"
        kind = "stream" if extension in _MANIFESTS else "video" if extension in VIDEO_FILES else "audio"
        if not _JUNK.search(address) and address not in found[kind]:
            found[kind].append(address)
    return found


def same_video(addresses: list[str]) -> list[str]:
    """The first file and its other sizes, which differ only in numbers."""

    def shape(address: str) -> str:
        return re.sub(r"\d+", "#", address.split("?", 1)[0])

    return [address for address in addresses if shape(address) == shape(addresses[0])] if addresses else []


def unwrapped(address: str) -> str:
    """The video a Facebook player address stands for; yt-dlp cuts it wrongly."""

    parts = urlsplit(address)
    if parts.path == "/plugins/video.php" and (parts.hostname or "").endswith("facebook.com"):
        return parse_qs(parts.query).get("href", [address])[0]
    return address


def players(page: str) -> list[str]:
    """Addresses of well-known players, wherever in the page they are."""

    page = plain(page)
    found = [match.group(0) for match in _PLAYER.finditer(page)]
    if not found:
        # Brightcove needs only two numbers, and many sites put just those in.
        account = re.search(r"(?:brightcove\w*?_?|data-)account(?:_?id)?[\"'\s:=]{1,6}(\d{9,})", page, re.IGNORECASE)
        video = re.search(r"video[-_]?id[\"'\s:=]{1,6}(\d{10,})", page, re.IGNORECASE)
        if account and video:
            found = [f"https://players.brightcove.net/{account.group(1)}/default_default/index.html?videoId={video.group(1)}"]
    return list(dict.fromkeys(unwrapped(f"https:{address}" if address.startswith("//") else address) for address in found))


_VIDEO_ADDRESS = re.compile(r"(?i)/(?:videos?|watch|clips?|episodes?|podcasts?|live|tv|shorts|reels?|media-?player|audio|listen)(?:/|$|-)|[-/]video[-_]")


def is_about_media(page: str, address: str) -> bool:
    """Whether a page is there to play something, even if nobody can say what."""

    return bool(
        _VIDEO_ADDRESS.search(urlsplit(address).path) or meta(page, "og:type").startswith(("video", "music")) or meta(page, "twitter:card") == "player"
        or next(declared(page), None) or re.search(r"<(?:video|audio)\b", page)
    )


def feeds(page: str, address: str) -> list[str]:
    links = [tag for tag in re.findall(r"<link\b[^>]*>", page, re.IGNORECASE) if "application/rss+xml" in tag]
    found = (re.search(r"href\s*=\s*[\"']([^\"']+)", tag) for tag in links)
    return [urljoin(address, html.unescape(match.group(1))) for match in found if match]


def threads_post(page: str, code: str) -> dict[str, Any] | None:
    """The post itself, out of the data Threads sends along with its page."""

    def walk(node: Any) -> dict[str, Any] | None:
        if isinstance(node, dict):
            if node.get("code") == code and ("video_versions" in node or "carousel_media" in node or "image_versions2" in node):
                return node
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)) and (post := walk(item)):
                    return post
        return None

    for block in re.findall(r"<script[^>]+application/json[^>]*>(.*?)</script>", page, re.DOTALL):
        if f'"{code}"' in block and ("video_versions" in block or "image_versions2" in block):
            try:
                post = walk(json.loads(block))
            except (ValueError, RecursionError):
                continue
            if post:
                return post
    return None


def facebook_post(page: str, address: str) -> dict[str, Any]:
    """The photos and videos of the post, or the photo, that a Facebook page is about.

    Such a page also holds other posts of the same author and of other people,
    so only what belongs to this one is taken.
    """

    number = re.search(r"(\d{6,})/?$", meta(page, "og:url"))
    wanted = {value for name, values in parse_qs(urlsplit(address).query).items() if name in {"fbid", "story_fbid", "v", "id"} for value in values} | ({number.group(1)} if number else set())
    # The page's own post, posts with its number, and the photo that is open.
    own: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []

    def find(node: Any) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("node_v2"), dict):
                own.append(node["node_v2"])
                return
            if node.get("post_id") in wanted and node.get("attachments") or node.get("id") in wanted and (isinstance(node.get("image"), dict) or isinstance(node.get("message"), dict)):
                others.append(node)
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    find(item)

    for block in re.findall(r"<script[^>]+application/json[^>]*>(.*?)</script>", page, re.DOTALL):
        if '"node_v2"' in block or '"Photo"' in block:
            try:
                find(json.loads(block))
            except (ValueError, RecursionError):
                continue

    pictures: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    videos: list[str] = []
    about = {"author": "", "text": ""}

    def gather(node: Any, attached: bool = False) -> None:
        if isinstance(node, dict):
            kind, name = node.get("__typename"), str(node.get("id") or "")
            if kind == "Video" and attached and name and name not in videos:
                videos.append(name)
            if kind == "Photo" and name:
                sizes = [node[key] for key in ("viewer_image", "image", "photo_image", "full_image") if isinstance(node.get(key), dict) and node[key].get("uri")]
                pictures.setdefault(name, []).extend(sizes)
                names[name] = names.get(name) or str(node.get("accessibility_caption") or "").removeprefix("No photo description available.")
            words = node.get("message")
            if isinstance(words, dict) and words.get("text") and not about["text"]:
                about["text"] = str(words["text"])
            for actor in node.get("actors") or [node.get("owner")]:
                if isinstance(actor, dict) and actor.get("name") and not about["author"]:
                    about["author"] = str(actor["name"])
            for key, value in node.items():
                # Comments have pictures too.
                if key not in {"feedback", "comments", "actors", "owner"} and isinstance(value, (dict, list)):
                    gather(value, attached or key == "attachments")
        elif isinstance(node, list):
            for item in node:
                gather(item, attached)

    for story in own or others:
        gather(story)
    return {**about, "photos": [(versions, names[name]) for name, versions in pictures.items() if versions], "videos": videos}


def reddit_post(page: str) -> dict[str, Any]:
    """What a post contains, from the version Reddit lets other sites show."""

    page = plain(page)
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    video = re.search(r"https?://(?:\w+\.)?v\.redd\.it/(\w+)/", page)
    picture = re.search(r"https://(?:\w+\.)?(?:external-)?preview\.redd\.it/[^\s\"'<>]+", page)
    # One entry for each picture of a gallery, whichever sizes are mentioned.
    gallery: dict[str, str] = {}
    for address in re.findall(r"https://(?:\w+\.)?(?:preview|i)\.redd\.it/[^\s\"'<>,]+", page):
        name = re.search(r"/(?:[^/?]*-)?(\w+\.(?:jpe?g|png|webp|gif))", address)
        if name:
            gallery.setdefault(name.group(1), address)
    own = ("reddit.com", "redd.it", "redditstatic.com", "redditinc.com", "apple.com", "google.com")
    return {
        "title": " ".join(re.sub(r"<[^>]+>", " ", heading.group(1)).split()) if heading else "Reddit post",
        "video": video.group(1) if video else "",
        "picture": picture.group(0) if picture else None,
        "gallery": list(gallery.values()),
        "links": [link for link in re.findall(r"href=\"(https?://[^\"]+)\"", page) if not _on(link, own)],
    }


# ------------------------------------------------------------- the extractor


def make_extractor() -> type:
    """Built on whichever yt-dlp is loaded, since that can be replaced."""

    from yt_dlp.extractor import gen_extractor_classes
    from yt_dlp.extractor.common import InfoExtractor
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import HTTPError
    from yt_dlp.utils import ExtractorError, UnsupportedError, int_or_none, parse_duration, smuggle_url

    class ClipDockPageIE(InfoExtractor):
        IE_NAME = "clipdock:page"
        IE_DESC = False
        _VALID_URL = rf"{PREFIX}(?P<id>https?://\S+)"

        def _real_extract(self, url: str) -> dict[str, Any]:
            address = self._match_id(url)
            # Whether something that may have been the video could not be reached.
            self._missed = False
            return self._own_way(address) or self._any_page(address)

        def _own_way(self, address: str) -> dict[str, Any] | None:
            for method, pattern in ROUTES.items():
                match = re.match(pattern, address)
                if match:
                    return getattr(self, method)(address, match)
            return None

        # --------------------------------------------------------- any page

        def _open(self, address: str, name: str, *, referer: str = "") -> tuple[str, str, Any]:
            """The page, its final address, and yt-dlp's response object."""

            jar = self._downloader.cookiejar
            kept = {(cookie.domain, cookie.path, cookie.name) for cookie in jar}
            problem: Exception | None = None
            for browser in (None, "firefox", "safari"):
                page, response = self._download_webpage_handle(address, name, impersonate=browser, expected_status=REFUSALS, headers={"Referer": referer} if referer else {})
                if len(page) < _WALL_SIZE and any(mark in page for mark in _WALLS):
                    problem = ExtractorError("anti-bot challenge", expected=True)
                elif response.status in REFUSALS:
                    problem = problem or ExtractorError(f"HTTP Error {response.status}: the page was refused", expected=True)
                else:
                    return page, response.url, response
                # A refusal comes with a cookie that gets the next try refused too.
                for cookie in [item for item in jar if (item.domain, item.path, item.name) not in kept]:
                    jar.clear(cookie.domain, cookie.path, cookie.name)
            raise problem or UnsupportedError(address)

        def _any_page(self, address: str, *, inner: bool = False) -> dict[str, Any]:
            name = self._generic_id(address)[:80]
            page, final, response = self._open(address, name)
            if final != address and not inner and (moved := self._own_way(final)):
                return moved
            about = {
                "id": name,
                # Wikipedia calls the page of a picture "File:Pyramids.jpg".
                "title": re.sub(r"^File:(.+)\.\w{3,4}(?: [\u2013-] .*)?$", r"\1", title_of(page)) or name,
                "thumbnail": meta(page, "og:image", "twitter:image") or None,
                "duration": int_or_none(meta(page, "og:video:duration", "video:duration")),
            }
            found = self._described(page, final, name) or self._embedded(page, final, response, about) or self._loose(page, final, name)
            if not found and not inner:
                found = self._own_player(page, final)
            if not found and self._missed and not inner:
                raise ExtractorError("The connection timed out while looking at the video", expected=True)
            pictures, unsure = ([], []) if inner else photos.on_page(page, final)
            if not found:
                pictures = pictures or photos.large_ones(unsure, self._send, final)
                playing = not comes_first(final) and is_about_media(page, final)
                # One picture on the page of a video is what the video is
                # announced with.  Nobody asked for that.
                if len(pictures) < (2 if playing else 1):
                    raise UnsupportedError(address)
                return self._album(pictures, note="The video on this page could not be read. These are its photos." if playing else None, **about)
            # A page with a video or a recording offers its photos on the side.
            if len(pictures) > 1:
                about.update({"photos": [photos.to_plain(picture) for picture in pictures], "photos_aside": True})
            if len(found) == 1:
                return {**about, **{key: value for key, value in found[0].items() if value is not None}}
            return self.playlist_result([{**about, **entry} if entry.get("formats") else entry for entry in found], name, about["title"])

        def _streams(self, address: str, page: str, name: str, *, smallest: int = 0) -> dict[str, Any] | None:
            """What an address plays, or None when it is not media."""

            headers = {"Referer": page}
            extension = urlsplit(address).path.lower().rsplit(".", 1)[-1]
            size = kind = None
            if extension not in _MANIFESTS:
                try:
                    response = self._request_webpage(address, name, note="Checking a file", headers={**headers, "Range": "bytes=0-0"})
                except ExtractorError as error:
                    self._missed = self._missed or not isinstance(error.cause, HTTPError)
                    return None
                kind = str(response.headers.get("Content-Type") or "").lower().split(";")[0]
                size = int_or_none((response.headers.get("Content-Range") or "").rpartition("/")[2] or response.headers.get("Content-Length"))
                response.close()
                if "mpegurl" in kind:
                    extension = "m3u8"
                elif "dash+xml" in kind:
                    extension = "mpd"
                elif not kind.startswith(("video/", "audio/")) and kind not in {"application/octet-stream", "binary/octet-stream", "application/mp4"}:
                    return None
            subtitles: dict[str, Any] = {}
            live = False
            if extension == "m3u8":
                formats, subtitles = self._extract_m3u8_formats_and_subtitles(address, name, "mp4", m3u8_id="hls", fatal=False, headers=headers)
                parts = formats and self._download_webpage(formats[0]["url"], name, note="Checking for a live stream", errnote=False, fatal=False, headers=headers)
                live = bool(parts) and "#EXTINF" in parts and not re.search(r"#EXT-X-(?:ENDLIST|PLAYLIST-TYPE:VOD)", parts)
            elif extension == "mpd":
                formats, subtitles = self._extract_mpd_formats_and_subtitles(address, name, mpd_id="dash", fatal=False, headers=headers)
            else:
                if size and size < smallest:
                    return None
                height = re.search(r"(?<!\d)(\d{3,4})p(?![a-z0-9])", address.lower())
                file: dict[str, Any] = {"url": address, "filesize": size, "height": int(height.group(1)) if height else None}
                if kind.startswith("audio/") or extension in AUDIO_FILES:
                    file.update({"vcodec": "none", "ext": extension if extension in AUDIO_FILES else "m4a" if "mp4" in kind else "mp3"})
                else:
                    file["ext"] = extension if extension in VIDEO_FILES else "webm" if "webm" in kind else "mp4"
                formats = [file]
            if not formats:
                return None
            for item in formats:
                item.setdefault("http_headers", headers)
            return {"formats": formats, "subtitles": subtitles, "is_live": live}

        def _player(self, address: str, page: str) -> dict[str, Any] | None:
            """A link to a player that yt-dlp has an extractor for."""

            address = unwrapped(address)
            if any(extractor.suitable(address) for extractor in gen_extractor_classes() if extractor.working() and extractor.ie_key() != "Generic"):
                return self.url_result(smuggle_url(address, {"referer": page, "referrer": page}), url_transparent=True)
            return None

        def _described(self, page: str, address: str, name: str) -> list[dict[str, Any]]:
            """What the page says about its own media."""

            preview = meta(page, "og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream", "og:audio:secure_url", "og:audio")
            if preview and "html" not in meta(page, "og:video:type"):
                preview = urljoin(address, preview)
                found = self._player(preview, address) or self._streams(preview, address, name)
                if found:
                    return [found]
            entries = []
            described = list(declared(page))
            # News sites describe their next videos as well as this one.
            here = urlsplit(address).path.rstrip("/")
            own = [item for item in described if here and urlsplit(str(item.get("url") or item.get("@id") or "")).path.rstrip("/") == here]
            for item in (own or described)[:25]:
                content, player = (urljoin(address, plain(str(item.get(key) or ""))) if item.get(key) else "" for key in ("contentUrl", "embedUrl"))
                found = content and self._streams(content, address, name) or player and self._player(player, address)
                if found:
                    pictures = item.get("thumbnailUrl")
                    about = {
                        "title": html.unescape(str(item.get("name") or "")) or None,
                        "duration": parse_duration(str(item.get("duration") or "")),
                        "thumbnail": pictures[0] if isinstance(pictures, list) and pictures else pictures if isinstance(pictures, str) else None,
                    }
                    entries.append({**found, "id": name, **{key: value for key, value in about.items() if value}})
            return entries

        def _embedded(self, page: str, address: str, response: Any, about: dict[str, Any]) -> list[dict[str, Any]]:
            """yt-dlp's own search for players, then ones hidden in scripts."""

            generic = self._downloader.get_info_extractor("Generic")
            for text in (page, plain(page)):
                try:
                    found = list(generic._extract_embeds(address, text, urlh=response, info_dict=dict(about)))
                except (ExtractorError, AttributeError, TypeError):
                    found = []
                # An extractor that sends us back to this page is the one that failed.
                found = [item for item in found if urlsplit(str(item.get("url") or "")).path != urlsplit(address).path or urlsplit(address).path in {"", "/"}]
                found = [self.url_result(inner) if (inner := unwrapped(str(item.get("url") or ""))) != str(item.get("url") or "") else item for item in found]
                if found := found or self._parse_html5_media_entries(address, text, about["id"], m3u8_id="hls", mpd_id="dash"):
                    return found
            known = (self._player(player, address) for player in players(page)[:12])
            return [player for player in known if player]

        def _loose(self, page: str, address: str, name: str) -> list[dict[str, Any]]:
            """Files that the page's scripts mention."""

            found = files(page)
            for stream in found["stream"][:3]:
                if media := self._streams(stream, address, name):
                    return [media]
            sizes = [media for video in same_video(found["video"])[:8] if (media := self._streams(video, address, name, smallest=SMALLEST_FILE))]
            if sizes:
                return [{"formats": [item for media in sizes for item in media["formats"]]}]
            if len({sound.split("?", 1)[0] for sound in found["audio"]}) > 1:
                for feed in feeds(page, address)[:2]:
                    document = self._download_webpage(feed, name, note="Reading the feed", fatal=False)
                    if document and "<enclosure" in document:
                        return [self.url_result(feed, "Generic")]
            for sound in found["audio"][:3]:
                if media := self._streams(sound, address, name, smallest=SMALLEST_FILE):
                    return [media]
            return []

        def _own_player(self, page: str, address: str) -> list[dict[str, Any]]:
            """The site's own player, when it lives on a page of its own."""

            frames = [player for item in declared(page) if (player := str(item.get("embedUrl") or ""))]
            frames += [player for player in (meta(page, "og:video:secure_url", "og:video:url", "og:video"), meta(page, "twitter:player")) if player]
            frames += [frame for frame in re.findall(r"<iframe[^>]+src\s*=\s*[\"']([^\"']+)", page) if re.search(r"embed|player|video", frame)]
            home = ".".join((urlsplit(address).hostname or "").split(".")[-2:])
            for frame in list(dict.fromkeys(urljoin(address, plain(frame)) for frame in frames))[:3]:
                if (urlsplit(frame).hostname or "").endswith(home) and frame.split("?", 1)[0] != address.split("?", 1)[0]:
                    try:
                        inner = self._any_page(frame, inner=True)
                    except ExtractorError:
                        continue
                    return [{key: value for key, value in inner.items() if key not in {"id", "title"}}] if inner.get("_type") != "playlist" else list(inner["entries"])
            return []

        # ---------------------------------------------------------- photos

        def _send(self, address: str, headers: dict[str, str]) -> Any:
            return self._downloader.urlopen(Request(address, headers=headers))

        def _album(self, pictures: Iterable[Photo | None], **about: Any) -> dict[str, Any]:
            """A post without a video.  The formats are empty and the photos are not."""

            known = [photos.to_plain(picture) for picture in pictures if picture is not None]
            if not known:
                raise ExtractorError("There is no video in this post", expected=True)
            return {"formats": [], "photos": known, "thumbnail": known[0]["preview"] or known[0]["url"], **{key: value for key, value in about.items() if value is not None}}

        def _x(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            site = self._downloader.get_info_extractor("Twitter")
            status = site._extract_status(match["id"])
            everything = [item for post in (status, status.get("quoted_status") or {}) for item in ((post.get("extended_entities") or {}).get("media") or [])]
            media = [item for item in (status.get("extended_entities") or status.get("entities") or {}).get("media") or [] if item.get("type") == "photo"]
            author = str((status.get("user") or {}).get("name") or (status.get("user") or {}).get("screen_name") or "X")
            text = re.sub(r"\s*https?://t\.co/\w+", "", " ".join(str(status.get("full_text") or status.get("text") or "").split()))
            pictures = []
            for item in media:
                size = item.get("original_info") or {}
                file = str(item.get("media_url_https") or item.get("media_url") or "")
                if file:
                    name, _, kind = file.rpartition(".")
                    pictures.append(Photo(f"{name}?format={kind}&name=orig", size.get("width"), size.get("height"), others=(f"{name}?format={kind}&name=4096x4096", file), preview=f"{name}?format={kind}&name=small", name=str(item.get("ext_alt_text") or "")))
            if pictures and all(item.get("type") == "photo" for item in everything):
                return self._album(pictures, id=match["id"], title=f"{author} - {text}"[:110].rstrip(" -") or None, uploader=author)
            # Videos are yt-dlp's business.  It is told what the site said, so
            # that it does not ask for the same post again.
            site._extract_status = lambda _id: status
            try:
                found = site.extract(re.sub(r"/photo/\d+", "", address))
            finally:
                del site._extract_status
            return {**found, "photos": [photos.to_plain(picture) for picture in pictures]}

        def _bluesky(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            handle, post_id = match["handle"], match["id"]
            site = self._downloader.get_info_extractor("Bluesky")
            post = site._extract_post(handle, post_id)
            embed = post.get("embed") or {}
            images = embed.get("images") or (embed.get("media") or {}).get("images") or []
            author = post.get("author") or {}
            record = post.get("record") or {}
            source = (record.get("embed") or {}).get("images") or ((record.get("embed") or {}).get("media") or {}).get("images") or []
            home = site._get_service_endpoint(author["did"], post_id) if images and author.get("did") else ""
            pictures = []
            for place, image in enumerate(images):
                size, shown = image.get("aspectRatio") or {}, str(image.get("fullsize") or "")
                file = ((source[place].get("image") or {}).get("ref") or {}).get("$link") if place < len(source) else None
                # What the author uploaded; the site itself shows a new copy of it.
                original = f"{home}/xrpc/com.atproto.sync.getBlob?did={quote(author['did'])}&cid={file}" if home and file else ""
                pictures.append(Photo(original or shown, size.get("width"), size.get("height"), others=(shown,) if original else (), preview=str(image.get("thumb") or shown), name=str(image.get("alt") or "")))
            who = str(author.get("displayName") or author.get("handle") or "Bluesky")
            return self._album(pictures, id=post_id, title=f"{who} - {' '.join(str(record.get('text') or '').split())}"[:110].rstrip(" -"), uploader=who)

        def _tiktok(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            site = self._downloader.get_info_extractor("TikTok")
            post, _ = site._extract_web_data_and_status(f"https://www.tiktok.com/{match['user']}/video/{match['id']}", match["id"])
            pictures = []
            for image in (post.get("imagePost") or {}).get("images") or []:
                files = [item for item in ((image.get("imageURL") or {}).get("urlList") or []) if item]
                if files:
                    pictures.append(Photo(files[0], image.get("imageWidth"), image.get("imageHeight"), others=tuple(files[1:]), preview=files[-1]))
            author = str((post.get("author") or {}).get("nickname") or match["user"].lstrip("@") or "TikTok")
            sound = str((post.get("music") or {}).get("playUrl") or "")
            text = " ".join(str((post.get("imagePost") or {}).get("title") or post.get("desc") or "").split())
            album = self._album(pictures, id=match["id"], title=(text or f"Photos by {author}")[:110], uploader=author)
            if sound:
                # The music under a slideshow.
                album["formats"] = [{"url": sound, "format_id": "sound", "ext": "mp3", "vcodec": "none", "http_headers": {"Referer": "https://www.tiktok.com/"}}]
            return album

        def _imgur(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            site = self._downloader.get_info_extractor("Imgur")
            post = None
            for kind in ("albums", "media") if match["kind"] else ("media", "albums"):
                post = site._call_api(kind, match["id"], fatal=False, expected_status=404, headers={"Accept": "*/*"})
                if post and post.get("media"):
                    break
            pictures = [Photo(str(item["url"]), item.get("width"), item.get("height"), item.get("size"), f".{str(item.get('ext') or 'jpg').lower().replace('jpeg', 'jpg')}", preview=re.sub(r"(\w)\.\w+$", r"\1m.jpg", str(item["url"])), name=str((item.get("metadata") or {}).get("title") or ""))
                        for item in (post or {}).get("media") or [] if item.get("type") == "image" and item.get("url")]
            title = str((post or {}).get("title") or ((post or {}).get("media") or [{}])[0].get("name") or "").strip()
            return self._album(pictures, id=match["id"], title=title or f"Imgur {match['id']}")

        def _flickr(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            page, _, _ = self._open(address, match["id"])
            text = plain(page)
            if not match["set"] and re.search(r'"isVideo":\s*true|"mediaType":\s*"video"', text):
                raise ExtractorError("Unable to extract the photo: this one is a video")
            sizes: dict[str, list[dict[str, Any]]] = {}
            for file in re.finditer(r'"(?:displayUrl|url|src)":\s*"((?:https?:)?//[^"/]*flickr\.com/(?:\d+/)+(\d+)_[^"]+)",\s*"width":\s*"?(\d+)"?,\s*"height":\s*"?(\d+)', text):
                sizes.setdefault(file.group(2), []).append({"url": urljoin("https:", file.group(1)), "width": int(file.group(3)), "height": int(file.group(4))})
            wanted = [match["id"]] if not match["set"] else [name for name in sizes]
            return self._album([photos.from_versions(sizes.get(name, [])) for name in wanted], id=match["id"], title=title_of(page) or f"Flickr {match['id']}", uploader=meta(page, "og:site_name") and None)

        def _facebook(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            for _ in range(3):
                # Now and then the page comes without anything in it.
                page, final, _ = self._open(address, "facebook post")
                post = facebook_post(page, final)
                if post["photos"] or post["videos"]:
                    break
            else:
                self.raise_login_required("This content is only available for registered users")
            if post["videos"] and not post["photos"]:
                # A post that shares somebody's video.
                return self.url_result(f"https://www.facebook.com/watch/?v={post['videos'][0]}", "Facebook")
            pictures = [photos.from_versions(versions, name) for versions, name in post["photos"]]
            heading = title_of(page).removesuffix(" | Facebook")
            author = post["author"] or ("" if heading == "Facebook" else heading)
            title = " - ".join(part for part in (author, " ".join((post["text"] or meta(page, "og:description")).split())) if part)[:110].rstrip(" -")
            number = next(iter(re.findall(r"\d{6,}", urlsplit(final).query + meta(page, "og:url"))), "") or re.sub(r"\W+", "", urlsplit(final).path)[-24:]
            return self._album(pictures, id=number or "facebook", title=title or "Facebook photo", uploader=author or None)

        def _telegram(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            place = f"{match['channel']}/{match['id']}"
            page, _, _ = self._open(f"https://t.me/{place}?embed=1&single", place)
            files = re.findall(r"tgme_widget_message_photo_wrap[^>]*background-image:\s*url\('([^']+)'\)", page)
            text = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', page, re.DOTALL)
            words = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text.group(1))).split()) if text else ""
            return self._album([Photo(file) for file in files], id=place.replace("/", "-"), title=words[:110] or f"{match['channel']} {match['id']}", uploader=match["channel"])

        def _pinterest(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            site = self._downloader.get_info_extractor("Pinterest")
            pin = site._call_api("Pin", match["id"], {"field_set_key": "unauth_react_main_pin", "id": match["id"]})["data"]
            pages_of = [block for part in ((pin.get("story_pin_data") or {}).get("pages") or []) for block in part.get("blocks") or [] if block.get("image")]
            slots = [block["image"].get("images") or {} for block in pages_of] or [slot.get("images") or {} for slot in ((pin.get("carousel_data") or {}).get("carousel_slots") or [])] or [pin.get("images") or {}]
            pictures = [photos.from_versions([version for version in slot.values() if isinstance(version, dict)]) for slot in slots]
            title = " ".join(str(pin.get("title") or pin.get("grid_title") or pin.get("seo_title") or "").split())
            return self._album(pictures, id=match["id"], title=title or f"Pin {match['id']}", uploader=(pin.get("pinner") or {}).get("full_name"))

        def _artstation(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            project = json.loads(self._open(f"https://www.artstation.com/projects/{match['id']}.json", match["id"])[0])
            pictures = [Photo(str(item["image_url"]), item.get("width"), item.get("height"), preview=re.sub(r"/large/", "/small/", str(item["image_url"])), name=str(item.get("title") or ""))
                        for item in project.get("assets") or [] if item.get("has_image") and item.get("image_url")]
            return self._album(pictures, id=match["id"], title=str(project.get("title") or "ArtStation"), uploader=(project.get("user") or {}).get("full_name"))

        # ------------------------------------------------------- big sites

        def _threads(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            code = match["id"]
            page, _, _ = self._open(address, code)
            post = threads_post(page, code)
            if post is None:
                raise ExtractorError("There is no video in this post", expected=True)
            author = str((post.get("user") or {}).get("username") or "Threads")
            text = " ".join(str((post.get("caption") or {}).get("text") or "").split())
            title = text[:120] or f"{author} on Threads"
            entries, stills = [], []
            for number, media in enumerate(post.get("carousel_media") or [post], 1):
                addresses = dict.fromkeys(item["url"] for item in media.get("video_versions") or [] if item.get("url"))
                pictures = (media.get("image_versions2") or {}).get("candidates") or []
                if not addresses:
                    stills.append(photos.from_versions(pictures, str(media.get("accessibility_caption") or "")))
                    continue
                size = {"width": int_or_none(media.get("original_width")), "height": int_or_none(media.get("original_height"))}
                entries.append({
                    "id": f"{code}-{number}" if post.get("carousel_media") else code,
                    "title": title,
                    "uploader": author,
                    # Several addresses of one file: the first is the best.
                    "formats": [{"url": item, "ext": "mp4", "format_id": str(place), "quality": -place, **size} for place, item in enumerate(addresses)],
                    "thumbnails": [{"url": picture["url"], "width": picture.get("width"), "height": picture.get("height")} for picture in pictures if picture.get("url")],
                })
            if not entries:
                return self._album(stills, id=code, title=title, uploader=author)
            more = {"photos": [photos.to_plain(still) for still in stills if still]}
            return {**(entries[0] if len(entries) == 1 else self.playlist_result(entries, code, title)), **more}

        def _reddit(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            """Reddit asks visitors to sign in, but not for posts shown on other sites."""

            place = match["id"]
            if not re.match(r"(?:r|user)/[^/]+/comments/", place):
                # A share link, or one without the community, only leads there.
                # Reddit tells the way to whoever has been to one of its pages.
                if "/s/" not in place:
                    self._request_webpage(f"https://embed.reddit.com/r/all/comments/{place.rsplit('/', 1)[-1]}/", place, expected_status=lambda _: True).close()
                response = self._request_webpage(address, place, expected_status=lambda _: True)
                moved = re.match(r"https?://[^/]+/((?:r|user)/[^/]+/comments/\w+)", response.url)
                response.close()
                place = moved.group(1) if moved else place
            page, _, _ = self._open(f"https://embed.reddit.com/{place}/", place)
            post = reddit_post(page)
            if post["video"]:
                return {**self._reddit_streams(post["video"]), "id": place.rsplit("/", 1)[-1], "title": post["title"], "thumbnail": post["picture"]}
            for link in post["links"][:10]:
                if found := self._player(link, address):
                    return {**found, "title": post["title"]}
            return self._album([Photo(picture, preview=picture) for picture in post["gallery"]], id=place.rsplit("/", 1)[-1], title=post["title"])

        def _reddit_video(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            return {**self._reddit_streams(match["id"]), "id": match["id"], "title": f"Reddit video {match['id']}"}

        def _reddit_streams(self, code: str) -> dict[str, Any]:
            formats, subtitles = self._extract_m3u8_formats_and_subtitles(f"https://v.redd.it/{code}/HLSPlaylist.m3u8", code, "mp4", m3u8_id="hls", fatal=False)
            formats += self._extract_mpd_formats(f"https://v.redd.it/{code}/DASHPlaylist.mpd", code, mpd_id="dash", fatal=False)
            return {"formats": formats, "subtitles": subtitles}

        def _vimeo(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            """The player used on other sites, which does not ask to sign in."""

            player = f"https://player.vimeo.com/video/{match['id']}" + (f"?h={match['key']}" if match["key"] else "")
            page, _, _ = self._open(player, match["id"], referer="https://vimeo.com/")
            config = self._search_json(r"\b(?:playerC|c)onfig\s*=", page, "player", match["id"])
            if config.get("view") == 4:
                raise ExtractorError("This video is protected by a password", expected=True)
            return self._downloader.get_info_extractor("Vimeo")._parse_config(config, match["id"])

        def _bloomberg(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            name = match["id"]
            page, _, _ = self._open(address, name)
            media = re.search(r"\"(?:videoId|bmmrId|id)\"\s*:\s*\"([0-9a-f]{8}-[0-9a-f-]{27})\"", plain(page))
            if not media:
                return self._any_page(address)
            player = self._download_json(f"https://www.bloomberg.com/multimedia/api/embed?id={media.group(1)}", name)
            formats: list[dict[str, Any]] = []
            for stream in player.get("streams") or []:
                found = self._streams(str(stream.get("url") or ""), address, name)
                formats += found["formats"] if found else []
            return {
                "id": name,
                "title": title_of(page).removeprefix("Watch ").removesuffix(" - Bloomberg"),
                "thumbnail": meta(page, "og:image") or None,
                "duration": int_or_none(player.get("duration"), scale=1000),
                "formats": formats,
            }

    return ClipDockPageIE
