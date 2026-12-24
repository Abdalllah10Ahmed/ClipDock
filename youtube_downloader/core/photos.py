"""Pictures: finding them, and finding their largest version.

Sites show a picture in several sizes and link to a small one.  The full one is
usually at an address that differs in one place, so that is tried first, and what
the server really sends decides.
"""

from __future__ import annotations

import html
import json
import re
import struct
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any, Callable, Iterable, Iterator
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from .models import Photo

Send = Callable[[str, dict[str, str]], Any]

AT_ONCE = 6
MOST = 200
# The beginning of a file holds its dimensions.  When a camera's notes come
# first, more of it is asked for.
HEAD_BYTES, LONG_HEAD_BYTES = 24 * 1024, 512 * 1024
# WebP is left out on purpose: many servers send a smaller copy to whoever
# accepts it.
ACCEPT = "image/jpeg,image/png,image/gif,image/*;q=0.8,*/*;q=0.1"
# A picture on a page counts from this many pixels on.
SMALLEST_SIDE = 400

# (part of the host, pattern, replacement): where the full version is.
_FULL_SIZE: tuple[tuple[str, str, str], ...] = (
    ("pbs.twimg.com", r"([?&]name=)[\w]+", r"\g<1>orig"),
    ("pbs.twimg.com", r"\.(jpg|png|webp)(?::\w+)?$", r"?format=\1&name=orig"),
    # "At most this large" is the one wish that is not part of the signature.
    ("fbcdn.net", r"([?&])ctp=[^&]*&?", r"\1"),
    ("i.pinimg.com", r"/(?:\d+x\d*(?:_RS)?|\d+x)/", "/originals/"),
    ("preview.redd.it", r"^https://(?:\w+\.)?preview\.redd\.it/(?:[^/?]*-)?(\w+\.\w+)(?:\?.*)?$", r"https://i.redd.it/\1"),
    ("wikimedia.org", r"^https?://\w+\.wikimedia\.org/(.+?)/thumb/(.+)/[^/]+$", r"https://upload.wikimedia.org/\1/\2"),
    ("i.ytimg.com", r"/(?:hq|mq|sd)?default\.jpg", "/maxresdefault.jpg"),
    ("miro.medium.com", r"/v2/(?:[a-z]+:[^/]+/)+", "/v2/"),
    ("miro.medium.com", r"/max/\d+/", "/"),
    ("media-amazon.com", r"\._[^/]*_\.(\w+)$", r".\1"),
    ("etsystatic.com", r"/il_[^./]+\.", "/il_fullxfull."),
    ("ebayimg.com", r"/s-l\d+\.", "/s-l1600."),
    ("alicdn.com", r"(\.(?:jpg|png|webp))_\d+x\d+[^/]*$", r"\1"),
    ("googleusercontent.com", r"=[swh]\d+[^/]*$", "=s0"),
    ("blogspot.com", r"/s\d+(?:-\w+)*/", "/s0/"),
    ("ggpht.com", r"=[swh]\d+[^/]*$", "=s0"),
    ("artstation.com", r"/(?:small|medium|large|smaller_square|\d{14}/(?:small|medium|large))/", "/4k/"),
    ("cdn.shopify.com", r"_(?:\d+x\d*|x\d+|small|medium|large|grande|master)(?=\.\w+(?:\?|$))", ""),
    ("cloudinary.com", r"/upload/(?:[a-z]{1,3}_[^/]+/)+", "/upload/"),
    ("imgur.com", r"/(\w{7})[sbtmlh]\.(\w+)$", r"/\1.\2"),
    ("wixstatic.com", r"(/media/[^/]+)/v1/.*$", r"\1"),
    ("squarespace-cdn.com", r"\?format=\w+", "?format=original"),
    ("static.wikia.nocookie.net", r"/revision/latest(?:/[^?]*)?", "/revision/latest"),
    ("wixmp.com", r"^([^?]+?\.\w{3,4})/v1/.*$", r"\1"),
    ("ichef.bbci.co.uk", r"/news/\d+/(.+\.(?:jpg|png))(?:\.webp)?$", r"/news/1536/\1"),
    # WordPress and its likes: photo-1024x683.jpg.
    ("", r"-(?:\d{2,4})x(?:\d{2,4})(?=\.(?:jpe?g|png|webp|gif)(?:\?|$))", ""),
    ("", r"-scaled(?=\.(?:jpe?g|png|webp)(?:\?|$))", ""),
)
# Services that make smaller copies on request, by what the address asks for.
_RESIZING = frozenset("w h width height size sz resize fit crop quality q auto dpr fm cs ixlib ixid imwidth imheight im impolicy downsize output-format output-quality strip".split())
_RESIZED_HOSTS = ("images.unsplash.com", "images.pexels.com", "imgix.net", "ctfassets.net", "sanity.io", "prismic.io", "wp.com", "akamaized.net", "guim.co.uk", "natgeofe.com", "assets.science.nasa.gov")
_NOT_A_PHOTO = re.compile(
    r"(?i)sprite|logo|icon|avatar|profile[_-]?pic|emoji|badge|button|banner-?ad|/ads?/|doubleclick|pixel|spacer|blank|placeholder|loading|captcha|flag[s_-]|rating|star[s_-]|gravatar|"
    r"favicon|share[_-]|social[_-]|1x1|transparent|\.svg(?:\?|$)|data:"
)
# Pictures of people, and those that stand in for a video.
_NOT_PHOTO_HOSTS = ("gravatar.com", "ytimg.com", "img.youtube.com", "facebook.com", "doubleclick.net", "scorecardresearch.com")
_PICTURE = re.compile(r"(?i)\.(?:jpe?g|png|webp|gif|avif|bmp|tiff?|heic|jxl)(?:$|[?#:_])")
# Pages about one photo, which show others that are like it.
ONE_PHOTO = re.compile(
    r"https?://(?:[\w-]+\.)*(?:unsplash\.com/(?:\w\w/)?photos/|pexels\.com/(?:[\w-]+/)?photo/|pixabay\.com/(?:\w\w/)?(?:photos|illustrations|vectors)/|500px\.com/photo/|"
    r"deviantart\.com/[^/]+/art/|stocksnap\.io/photo/|pxhere\.com/\w\w/photo/|rawpixel\.com/image/|artstation\.com/artwork/)"
)


# ------------------------------------------------------------ the picture file


def kind_of(payload: bytes) -> str:
    """The type of a picture, from its first bytes.  "" when it is not one."""

    if payload.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return ".webp"
    if payload.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if payload[4:8] == b"ftyp":
        brands = payload[8:40]
        if b"avif" in brands or b"avis" in brands:
            return ".avif"
        if any(brand in brands for brand in (b"heic", b"heix", b"mif1", b"heim")):
            return ".heic"
    if payload.startswith((b"II*\x00", b"MM\x00*")):
        return ".tif"
    if payload.startswith(b"BM"):
        return ".bmp"
    return ""


def dimensions_of(payload: bytes) -> tuple[int, int] | None:
    """Width and height, from the beginning of the file."""

    kind = kind_of(payload)
    try:
        if kind == ".png":
            return struct.unpack(">II", payload[16:24])  # type: ignore[return-value]
        if kind == ".gif":
            return struct.unpack("<HH", payload[6:10])  # type: ignore[return-value]
        if kind == ".bmp":
            width, height = struct.unpack("<ii", payload[18:26])
            return width, abs(height)
        if kind == ".webp":
            return _webp_dimensions(payload)
        if kind in {".avif", ".heic"}:
            sizes = [struct.unpack(">II", payload[place + 8 : place + 16]) for place in (match.start() for match in re.finditer(b"ispe", payload)) if len(payload) >= place + 16]
            return max(sizes, key=lambda size: size[0] * size[1], default=None)  # type: ignore[return-value]
        if kind == ".jpg":
            return _jpeg_dimensions(payload)
    except (struct.error, IndexError):
        pass
    return None


def _webp_dimensions(payload: bytes) -> tuple[int, int] | None:
    form = payload[12:16]
    if form == b"VP8X":
        return 1 + int.from_bytes(payload[24:27], "little"), 1 + int.from_bytes(payload[27:30], "little")
    if form == b"VP8L":
        bits = int.from_bytes(payload[21:25], "little")
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if form == b"VP8 ":
        width, height = struct.unpack("<HH", payload[26:30])
        return width & 0x3FFF, height & 0x3FFF
    return None


def _jpeg_dimensions(payload: bytes) -> tuple[int, int] | None:
    """Walk the marks of a JPEG up to the one that says how large it is.

    A photo that was taken with the phone on its side says so in another mark;
    then width and height change places, as they do on the screen.
    """

    place, turned = 2, False
    while place + 9 < len(payload):
        if payload[place] != 0xFF:
            return None
        mark = payload[place + 1]
        if mark == 0xFF:
            place += 1
            continue
        length = int.from_bytes(payload[place + 2 : place + 4], "big")
        if mark == 0xE1 and payload[place + 4 : place + 10] == b"Exif\x00\x00":
            turned = _exif_orientation(payload[place + 10 : place + 2 + length]) in {5, 6, 7, 8}
        if mark in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            height, width = struct.unpack(">HH", payload[place + 5 : place + 9])
            return (height, width) if turned else (width, height)
        place += 2 + length
    return None


def _exif_orientation(notes: bytes) -> int:
    try:
        order = {b"II": "<", b"MM": ">"}[notes[:2]]
        start = struct.unpack(f"{order}I", notes[4:8])[0]
        count = struct.unpack(f"{order}H", notes[start : start + 2])[0]
        for number in range(min(count, 64)):
            entry = notes[start + 2 + number * 12 : start + 14 + number * 12]
            if struct.unpack(f"{order}H", entry[:2])[0] == 0x0112:
                return int(struct.unpack(f"{order}H", entry[8:10])[0])
    except (KeyError, struct.error):
        pass
    return 1


# ---------------------------------------------------------- the largest version


def _on(host: str, site: str) -> bool:
    return host == site or host.endswith(f".{site}")


def full_versions(address: str) -> list[str]:
    """Where the full version of a picture may be, the best guess first."""

    host, found = (urlsplit(address).hostname or "").lower(), []
    for site, pattern, replacement in _FULL_SIZE:
        if not site or _on(host, site):
            larger = re.sub(pattern, replacement, address, count=1)
            if larger != address and larger not in found:
                found.append(larger)
    parts = urlsplit(address)
    asked = parse_qsl(parts.query, keep_blank_values=True)
    # Without the wish for a smaller copy the service hands out what it was
    # given.  A signed address would only break.
    if asked and any(_on(host, name) for name in _RESIZED_HOSTS) and not any(name.lower() in {"s", "sig", "signature", "token", "hash"} for name, _ in asked):
        kept = [(name, value) for name, value in asked if name.lower() not in _RESIZING]
        plain = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))
        if plain != address and plain not in found:
            found.append(plain)
    return found


def look(photo: Photo, send: Send, referer: str = "") -> Photo:
    """Ask the server for the best version, and what it really is."""

    headers = {"Accept": ACCEPT, **({"Referer": referer} if referer else {})}
    addresses = list(dict.fromkeys([*full_versions(photo.url), photo.url, *photo.others]))
    best: Photo | None = None
    for address in addresses:
        found = _ask(address, send, headers)
        if found is not None and (best is None or _weight(found) > _weight(best)):
            best = found
        # They are in order, so the first that works is nearly always the
        # largest.  A guess is compared with the address the page had, and that
        # one with the others when it is smaller than the page said.
        if best is not None and ((best.width or 0) >= photo.width if photo.width else address == photo.url):
            break
    if best is None:
        return photo
    return replace(
        photo, url=best.url, width=best.width or photo.width, height=best.height or photo.height, size=best.size, extension=best.extension,
        others=tuple(address for address in addresses if address != best.url),
    )


def _weight(photo: Photo) -> tuple[int, int]:
    return (photo.width or 0) * (photo.height or 0), photo.size or 0


def _ask(address: str, send: Send, headers: dict[str, str]) -> Photo | None:
    found = _read_head(address, send, headers, HEAD_BYTES)
    if found is not None and not found.width and (found.size or 0) > HEAD_BYTES:
        return _read_head(address, send, headers, LONG_HEAD_BYTES) or found
    return found


def _read_head(address: str, send: Send, headers: dict[str, str], length: int) -> Photo | None:
    try:
        answer = send(address, {**headers, "Range": f"bytes=0-{length - 1}"})
    except Exception:
        return None
    try:
        payload = b""
        while len(payload) < length and (piece := answer.read(length - len(payload))):
            payload += piece
        kind = kind_of(payload)
        if not kind:
            return None
        whole = re.search(r"/(\d+)\s*$", answer.headers.get("Content-Range") or "")
        stated = str(answer.headers.get("Content-Length") or "")
        size = int(whole[1]) if whole else int(stated) if stated.isdigit() else len(payload) if len(payload) < length else None
        width, height = dimensions_of(payload) or (None, None)
        return Photo(address, width, height, size, kind)
    except Exception:
        return None
    finally:
        answer.close()


def look_at_all(photos: Iterable[Photo], send: Send, referer: str = "") -> tuple[Photo, ...]:
    with ThreadPoolExecutor(AT_ONCE) as pool:
        return tuple(pool.map(lambda photo: photo if photo.extension else look(photo, send, referer), photos))


# ------------------------------------------------------------ pictures in data


def from_versions(versions: Iterable[dict[str, Any]], name: str = "") -> Photo | None:
    """One picture out of the list of its sizes that a site gives, the best first
    where it does not say how large they are."""

    known = []
    for place, version in enumerate(versions):
        address = version.get("url") or version.get("src") or version.get("uri")
        if isinstance(address, str) and address.startswith("http"):
            width, height = (_whole(version.get(key) or version.get(f"config_{key}")) for key in ("width", "height"))
            whole, limit = allowed_by(address)
            known.append((whole, max(width or 0, height or 0) or limit, -place, address, width, height))
    if not known:
        return None
    known.sort(reverse=True)
    _, _, _, address, width, height = known[0]
    # A preview needs a few hundred pixels, not the whole photo.
    small = next((item[3] for item in reversed(known) if item[1] >= 300 and item[0] == known[0][0]), address)
    return Photo(address, width, height, others=tuple(dict.fromkeys(item[3] for item in known[1:4] if item[3] != address)), preview=small, name=name)


def allowed_by(address: str) -> tuple[bool, int]:
    """Whether an Instagram or Facebook address shows the whole photo, and how many
    pixels a side at most.  It says so itself: "stp=c0.180.1440.1440a_dst-jpg_s640x640"."""

    wish = dict(parse_qsl(urlsplit(address).query)).get("stp", "")
    limit = re.search(r"(?:^|_)[ps](\d+)x(\d+)", wish)
    return re.search(r"(?:^|_)c\d+(?:\.\d+){3}", wish) is None, max(int(limit[1]), int(limit[2])) if limit else 100_000


def to_plain(photo: Photo) -> dict[str, Any]:
    return {"url": photo.url, "width": photo.width, "height": photo.height, "size": photo.size, "extension": photo.extension, "others": list(photo.others), "preview": photo.preview, "name": photo.name}


def from_plain(item: dict[str, Any]) -> Photo | None:
    if not str(item.get("url") or "").startswith("http"):
        return None
    return Photo(
        str(item["url"]), _whole(item.get("width")), _whole(item.get("height")), _whole(item.get("size")), str(item.get("extension") or ""),
        tuple(map(str, item.get("others") or ())), str(item.get("preview") or ""), str(item.get("name") or ""),
    )


def _whole(value: Any) -> int | None:
    try:
        return int(float(value)) or None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------ pictures in pages


def on_page(page: str, address: str) -> tuple[list[Photo], list[Photo]]:
    """The photos of a page without its logos, buttons and adverts, and those that
    may be photos but whose size nobody states."""

    # The page of one file on Wikipedia and sites like it links to the original.
    file = re.search(r"class=\"fullImageLink\"[^>]*>\s*<a[^>]+href=\"([^\"]+)\"(?:[^>]*>\s*<img\b([^>]*)>)?", page)
    if file and _PICTURE.search(file.group(1)):
        original, shown = _plain_address(file.group(1), address), _attribute(file.group(2) or "", "src")
        return [Photo(original.split("?", 1)[0], preview=_plain_address(shown, address) if shown else "")], []

    found: dict[str, tuple[tuple[int, bool], Photo]] = {}
    unsure: dict[str, Photo] = {}
    # What the page itself shows, in its own order.
    shown_here: list[str] = []

    def add(url: str, width: int = 0, height: Any = None, name: str = "", preview: str = "", *, original: bool = False, in_text: bool = True) -> None:
        url = _plain_address(url, address)
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or _NOT_A_PHOTO.search(unquote(parts.path)) or any(_on(parts.hostname or "", host) for host in _NOT_PHOTO_HOSTS):
            return
        key = _same_picture(url)
        photo = Photo(url, width or None, _whole(height), preview=_plain_address(preview, address) if preview else "", name=" ".join(html.unescape(name).split())[:120])
        if in_text and not original and width < SMALLEST_SIDE:
            if not width:
                unsure.setdefault(key, photo)
            return
        # An original beats every size of it, and a JPEG the same thing as WebP.
        rank = (100_000 if original else width, not re.search(r"(?i)webp|avif", url))
        best, earlier = found.get(key, ((-1, False), photo))
        better, other = (photo, earlier) if rank > best else (earlier, photo)
        found[key] = max(rank, best), replace(
            better, name=better.name or other.name, preview=better.preview or other.preview or (other.url if other.width else ""),
            others=tuple(dict.fromkeys(item for item in (*better.others, other.url, *other.others) if item != better.url))[:3],
        )
        if in_text and key not in shown_here:
            shown_here.append(key)

    for item in _described(page):
        content = item.get("contentUrl") or item.get("url")
        if isinstance(content, str):
            add(content, _whole(item.get("width")) or 0, item.get("height"), str(item.get("name") or item.get("caption") or ""), in_text=False)
    for tag in re.findall(r"<meta\b[^>]*>", page, re.IGNORECASE):
        if re.search(r"(?:property|name)\s*=\s*[\"'](?:og:image(?::secure_url|:url)?|twitter:image(?::src)?)[\"']", tag, re.IGNORECASE):
            add(_attribute(tag, "content"), in_text=False)
    # Everything after the page's own text is about other things.
    body = re.split(r"(?i)<footer\b|id=[\"'](?:comments|related|recommended|footer)[\"']", page, maxsplit=1)[0]
    # The picture that a click on the one inside would open.
    link = ""
    for match in re.finditer(r"<(/?a|img|source)\b[^>]*>", body, re.IGNORECASE):
        tag, kind = match.group(), match.group(1).lower()
        if kind in {"a", "/a"}:
            leads_to = _attribute(tag, "href")
            link = leads_to if _PICTURE.search(leads_to) and "/wiki/" not in leads_to else ""
            continue
        source = next((value for name in ("data-original", "data-full", "data-full-url", "data-large-file", "data-orig-file", "data-src", "data-lazy-src", "src") if (value := _attribute(tag, name)) and not value.startswith("data:")), "")
        if link:
            if kind == "img":
                add(link, 0, None, _attribute(tag, "alt"), source, original=True)
            continue
        if kind == "source" and not _attribute(tag, "srcset") and not _attribute(tag, "data-srcset"):
            continue  # of a video or a sound
        stated = _whole(_attribute(tag, "width")) or 0
        width, best = max([*_sizes(_attribute(tag, "srcset") or _attribute(tag, "data-srcset"), stated), (stated, source)], key=lambda size: size[0])
        if best:
            add(best, width, None, _attribute(tag, "alt"), source)
    # The page's own preview picture is often one of its photos in another cut.
    keys = list(found)[:1] if ONE_PHOTO.match(address) else shown_here if len(shown_here) >= 2 else list(found)
    return [found[key][1] for key in keys][:MOST], [photo for key, photo in unsure.items() if key not in found][:30]


def large_ones(photos: Iterable[Photo], send: Send, referer: str = "") -> list[Photo]:
    """Those that turn out to be photos, and not buttons, once looked at."""

    return [photo for photo in look_at_all(photos, send, referer) if min(photo.width or 0, photo.height or 0) >= SMALLEST_SIDE // 2 and max(photo.width or 0, photo.height or 0) >= SMALLEST_SIDE]


def _plain_address(url: str, page: str) -> str:
    return urljoin(page, html.unescape(url.strip()))


def _sizes(srcset: str, width: int) -> list[tuple[int, str]]:
    """The sizes an <img> comes in.  Addresses may hold commas of their own."""

    return [
        (int(float(amount)) if unit == "w" else int((width or 500) * float(amount)), url.lstrip(","))
        for url, amount, unit in re.findall(r"(\S+)\s+(\d+(?:\.\d+)?)([wx])(?=\s*(?:,|$))", srcset)
    ]


def _attribute(tag: str, name: str) -> str:
    match = re.search(rf"(?<![\w-]){name}\s*=\s*([\"'])(.*?)\1", tag, re.IGNORECASE | re.DOTALL)
    return html.unescape(match.group(2)) if match else ""


def _described(page: str) -> Iterator[dict[str, Any]]:
    """Pictures a page describes to search engines."""

    def walk(node: Any) -> Iterator[dict[str, Any]]:
        if isinstance(node, list):
            for item in node:
                yield from walk(item)
        elif isinstance(node, dict):
            kind = node.get("@type")
            if "ImageObject" in ([kind] if isinstance(kind, str) else kind or ()):
                yield node
            else:
                yield from walk([value for key, value in node.items() if key not in {"logo", "publisher", "author", "thumbnail"} and isinstance(value, (dict, list))])

    for block in re.findall(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", page, re.DOTALL | re.IGNORECASE):
        try:
            yield from walk(json.loads(block, strict=False))
        except ValueError:
            continue


_WIDTHS = "150|200|240|250|300|320|350|400|480|500|512|600|640|700|720|750|768|800|828|900|960|1000|1024|1080|1200|1280|1366|1400|1440|1500|1536|1600|1800|1920|2000|2048|2400|2500|2560|3000|3200|3840|4000|4096"
_SIZE_IN_NAME = re.compile(rf"(?i)[-_](?:\d{{2,4}}x\d{{2,4}}|(?:{_WIDTHS})(?:w|px)?|\d{{2,4}}(?:w|px)|small|medium|large|scaled|fullview|full|pre|preview|thumb(?:nail)?|orig(?:inal)?)$")


def _same_picture(address: str) -> str:
    """The same for all sizes of one picture."""

    parts = urlsplit((full_versions(address) or [address])[-1])
    folder, _, name = unquote(parts.path).rpartition("/")
    stem = re.sub(r"\.\w{2,5}$", "", name)
    shorter = _SIZE_IN_NAME.sub("", stem)
    # A camera calls its photos IMG_0800 and IMG_1024; those are two photos.
    stem = shorter if len(shorter) >= 6 or not re.search(r"[-_]\d+$", stem) else stem
    # A long name is not given twice, so the folder does not matter then.
    return stem.lower() if len(stem) >= 12 else f"{parts.hostname}{folder}/{stem}".lower()
