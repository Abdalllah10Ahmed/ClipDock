"""Finding the video on a page that yt-dlp has no working answer for.

yt-dlp knows over a thousand sites by name.  This covers the rest: sites it
never heard of, and sites that changed since its last release.  Publishers describe
their media for search engines and link previews, embed a well-known player, or
hand a file to a player of their own, so those places are searched in that
order.  A few big sites have a route of their own.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any, Iterator
from urllib.parse import parse_qs, urljoin, urlsplit

# Addresses with this in front are read by the extractor below.
PREFIX = "clipdock-page:"

# These pages never contain their videos, so reading them finds nothing, or
# worse, something else.
_CLOSED_PAGES = ("youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch", "tiktok.com", "x.com", "twitter.com", "twitch.tv", "bilibili.com", "soundcloud.com")
# Sites with a way in of their own, by the name of the method that knows it.
ROUTES = {
    "_threads": r"https?://(?:www\.)?threads\.(?:net|com)/(?:@[^/]+/post|t)/(?P<id>[\w-]+)",
    "_reddit_video": r"https?://v\.redd\.it/(?P<id>\w+)",
    "_reddit": r"https?://(?:[\w-]+\.)?reddit\.com/(?P<kind>r|user)/(?P<id>[^/]+/(?:comments|s)/\w+)",
    "_vimeo": r"https?://(?:www\.)?vimeo\.com/(?:(?:channels|groups)/[^/]+/(?:videos/)?)?(?P<id>\d+)(?:/(?P<key>[0-9a-f]{8,}))?",
    "_bloomberg": r"https?://(?:www\.)?bloomberg\.com/news/(?:videos|audio)/[\d-]+/(?P<id>[\w-]+)",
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
    """Whether yt-dlp has nothing for this site, so asking it only costs time."""

    return re.match(ROUTES["_threads"], address) is not None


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


def feeds(page: str, address: str) -> list[str]:
    links = [tag for tag in re.findall(r"<link\b[^>]*>", page, re.IGNORECASE) if "application/rss+xml" in tag]
    found = (re.search(r"href\s*=\s*[\"']([^\"']+)", tag) for tag in links)
    return [urljoin(address, html.unescape(match.group(1))) for match in found if match]


def threads_post(page: str, code: str) -> dict[str, Any] | None:
    """The post itself, out of the data Threads sends along with its page."""

    def walk(node: Any) -> dict[str, Any] | None:
        if isinstance(node, dict):
            if node.get("code") == code and ("video_versions" in node or "carousel_media" in node):
                return node
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)) and (post := walk(item)):
                    return post
        return None

    for block in re.findall(r"<script[^>]+application/json[^>]*>(.*?)</script>", page, re.DOTALL):
        if f'"{code}"' in block and "video_versions" in block:
            try:
                post = walk(json.loads(block))
            except (ValueError, RecursionError):
                continue
            if post:
                return post
    return None


def reddit_post(page: str) -> dict[str, Any]:
    """What a post contains, from the version Reddit lets other sites show."""

    page = plain(page)
    heading = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL)
    video = re.search(r"https?://(?:cf\.)?v\.redd\.it/(\w+)/", page)
    picture = re.search(r"https://(?:external-)?preview\.redd\.it/[^\s\"'<>]+", page)
    own = ("reddit.com", "redd.it", "redditstatic.com", "redditinc.com", "apple.com", "google.com")
    return {
        "title": " ".join(re.sub(r"<[^>]+>", " ", heading.group(1)).split()) if heading else "Reddit post",
        "video": video.group(1) if video else "",
        "picture": picture.group(0) if picture else None,
        "links": [link for link in re.findall(r"href=\"(https?://[^\"]+)\"", page) if not _on(link, own)],
    }


# ------------------------------------------------------------- the extractor


def make_extractor() -> type:
    """Built on whichever yt-dlp is loaded, since that can be replaced."""

    from yt_dlp.extractor import gen_extractor_classes
    from yt_dlp.extractor.common import InfoExtractor
    from yt_dlp.utils import ExtractorError, UnsupportedError, int_or_none, parse_duration, smuggle_url

    class ClipDockPageIE(InfoExtractor):
        IE_NAME = "clipdock:page"
        IE_DESC = False
        _VALID_URL = rf"{PREFIX}(?P<id>https?://\S+)"

        def _real_extract(self, url: str) -> dict[str, Any]:
            address = self._match_id(url)
            for method, pattern in ROUTES.items():
                match = re.match(pattern, address)
                if match:
                    return getattr(self, method)(address, match)
            return self._any_page(address)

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
            about = {
                "id": name,
                "title": title_of(page) or name,
                "thumbnail": meta(page, "og:image", "twitter:image") or None,
                "duration": int_or_none(meta(page, "og:video:duration", "video:duration")),
            }
            found = self._described(page, final, name) or self._embedded(page, final, response, about) or self._loose(page, final, name)
            if not found and not inner:
                found = self._own_player(page, final)
            if not found:
                raise UnsupportedError(address)
            if len(found) == 1:
                return {**about, **{key: value for key, value in found[0].items() if value is not None}}
            return self.playlist_result([{**about, **entry} if entry.get("formats") else entry for entry in found], name, about["title"])

        def _streams(self, address: str, page: str, name: str, *, smallest: int = 0) -> dict[str, Any] | None:
            """What an address plays, or None when it is not media."""

            headers = {"Referer": page}
            extension = urlsplit(address).path.lower().rsplit(".", 1)[-1]
            size = kind = None
            if extension not in _MANIFESTS:
                response = self._request_webpage(address, name, note="Checking a file", errnote=False, fatal=False, headers={**headers, "Range": "bytes=0-0"})
                if not response:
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
            entries = []
            for number, media in enumerate(post.get("carousel_media") or [post], 1):
                addresses = dict.fromkeys(item["url"] for item in media.get("video_versions") or [] if item.get("url"))
                if not addresses:
                    continue
                pictures = (media.get("image_versions2") or {}).get("candidates") or []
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
                raise ExtractorError("There is no video in this post", expected=True)
            return entries[0] if len(entries) == 1 else self.playlist_result(entries, code, title)

        def _reddit(self, address: str, match: re.Match[str]) -> dict[str, Any]:
            """Reddit asks visitors to sign in, but not for posts shown on other sites."""

            place = match["id"]
            if "/s/" in place:
                # A share link only says where the post is.
                response = self._request_webpage(address, place, expected_status=lambda _: True)
                moved = re.match(r"https?://[^/]+/(?:r|user)/([^/]+/comments/\w+)", response.url)
                place = moved.group(1) if moved else place
            page, _, _ = self._open(f"https://embed.reddit.com/{match['kind']}/{place}/", place)
            post = reddit_post(page)
            if post["video"]:
                return {**self._reddit_streams(post["video"]), "id": place.rsplit("/", 1)[-1], "title": post["title"], "thumbnail": post["picture"]}
            for link in post["links"][:10]:
                if found := self._player(link, address):
                    return {**found, "title": post["title"]}
            raise ExtractorError("There is no video in this post", expected=True)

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
