"""Finding out how large a file is before it is downloaded.

Many sites leave it out, but their servers know.  Asking for the first byte of a
file is enough to be told how many there are.  A stream that is cut into hundreds
of pieces has no size of its own, so a few pieces are asked and the rest is worked
out from them.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable
from urllib.parse import urljoin

from .formats import carries_video, is_storyboard, number

# Asks a server for an address with these headers, and returns its answer.
Send = Callable[[str, dict[str, str]], Any]

AT_ONCE = 6
SAMPLES = 5
# Each of these costs a request, and only the first few are worth it.
MOST_FILES = 16


def size_of_file(send: Send, address: str, headers: dict[str, str]) -> int | None:
    """The bytes of one file, or None when the server does not say."""

    try:
        answer = send(address, {"Accept-Encoding": "identity", **headers, "Range": "bytes=0-0"})
    except Exception:
        return None
    try:
        whole = re.search(r"/(\d+)\s*$", answer.headers.get("Content-Range") or "")
        if whole:
            return int(whole[1]) or None
        length = str(answer.headers.get("Content-Length") or "")
        kind = str(answer.headers.get("Content-Type") or "")
        # An error page is not a video, however large it is.
        return int(length) if length.isdigit() and int(length) > 1 and not kind.startswith(("text/", "application/json")) else None
    finally:
        answer.close()


def size_of_list(send: Send, address: str, headers: dict[str, str]) -> tuple[float, float] | None:
    """Bytes and seconds of a stream made of many pieces, from a few of them."""

    try:
        answer = send(address, headers)
        text, base = answer.read().decode("utf-8", "ignore"), answer.url
        answer.close()
    except Exception:
        return None
    lengths = [float(length) for length in re.findall(r"^#EXTINF:\s*([\d.]+)", text, re.MULTILINE)]
    pieces = [urljoin(base, line.strip()) for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if not lengths or len(pieces) != len(lengths) or "#EXT-X-ENDLIST" not in text:
        return None
    ranges = [int(size) for size in re.findall(r"^#EXT-X-BYTERANGE:\s*(\d+)", text, re.MULTILINE)]
    if len(ranges) == len(pieces):
        return float(sum(ranges)), sum(lengths)
    places = sorted({round(position * (len(pieces) - 1) / max(1, SAMPLES - 1)) for position in range(SAMPLES)})
    with ThreadPoolExecutor(AT_ONCE) as pool:
        sizes = list(pool.map(lambda place: size_of_file(send, pieces[place], headers), places))
    known = [(size, lengths[place]) for size, place in zip(sizes, places) if size]
    if not known or not sum(length for _, length in known):
        return None
    return sum(size for size, _ in known) / sum(length for _, length in known) * sum(lengths), sum(lengths)


def measure(raw: dict[str, Any], wanted: list[str], send: Send, headers_of: Callable[[dict[str, Any]], dict[str, str]]) -> bool:
    """Write the missing sizes into what a site said.  True if any was found."""

    streams = {str(stream.get("format_id")): stream for stream in raw.get("formats") or [] if isinstance(stream, dict)}
    asked = [streams[name] for name in dict.fromkeys(wanted) if name in streams and not number(streams[name].get("filesize")) and not is_storyboard(streams[name])]
    files = [stream for stream in asked if str(stream.get("protocol") or "https") in {"http", "https"} and stream.get("url")][:MOST_FILES]
    found = False
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for stream, size in zip(files, pool.map(lambda stream: size_of_file(send, str(stream["url"]), headers_of(stream)), files)):
            if size:
                stream["filesize"], found = size, True

    lists = [stream for stream in asked if str(stream.get("protocol") or "").startswith("m3u8") and stream.get("url")]
    pictures = [stream for stream in lists if carries_video(stream)]
    for group in (pictures, [stream for stream in lists if stream not in pictures]):
        if not group:
            continue
        # The best one is measured.  The others keep to their stated speeds in
        # the same proportion.
        best = max(group, key=lambda stream: number(stream.get("tbr")) or 0)
        answer = size_of_list(send, str(best["url"]), headers_of(best))
        if answer is None:
            continue
        size, seconds = answer
        raw["duration"] = raw.get("duration") or round(seconds, 1)
        speed = number(best.get("tbr"))
        for stream in group:
            own = number(stream.get("tbr"))
            if stream is best or own and speed:
                stream["filesize_approx"] = int(size * (own / speed if stream is not best and own and speed else 1))
                found = True
    return found
