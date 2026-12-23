"""Two habits that browsers have and Python does not.

Big sites have several addresses.  Python tries them one after another and waits
the full timeout for each, so a single dead route means a 20 second pause.
Browsers start on the next one after a quarter of a second; so does this.

Browsers also ask for ``http://`` addresses over ``https://`` first.  That keeps
them private, and some providers hold up plain requests for many seconds.
"""

from __future__ import annotations

import errno
import selectors
import socket
import threading
import time
from typing import Any, Callable
from urllib.parse import urlsplit

HEAD_START = 0.25
GIVE_UP_AFTER = 4.0
REMEMBER_SECONDS = 600.0

_resolve = socket.getaddrinfo
_answering: dict[tuple[str, int], tuple[float, Any]] = {}
_lock = threading.Lock()
_secure: dict[str, bool] = {}


def fastest(records: list[tuple[Any, ...]]) -> tuple[Any, ...] | None:
    """The first of these addresses to accept a connection."""

    waiting = list(records)
    deadline = time.monotonic() + GIVE_UP_AFTER
    with selectors.DefaultSelector() as selector:
        try:
            while (waiting or selector.get_map()) and time.monotonic() < deadline:
                if waiting:
                    record = waiting.pop(0)
                    attempt = socket.socket(record[0], socket.SOCK_STREAM)
                    attempt.setblocking(False)
                    if attempt.connect_ex(record[4]) in {0, errno.EINPROGRESS, errno.EWOULDBLOCK}:  # connected, or on its way
                        selector.register(attempt, selectors.EVENT_WRITE, record)
                    else:
                        attempt.close()
                        continue
                for key, _ in selector.select(HEAD_START if waiting else max(0.0, deadline - time.monotonic())):
                    if key.fileobj.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:  # type: ignore[union-attr]
                        return key.data
                    selector.unregister(key.fileobj)
                    key.fileobj.close()  # type: ignore[union-attr]
        except OSError:
            return None
        finally:
            for key in list((selector.get_map() or {}).values()):
                key.fileobj.close()  # type: ignore[union-attr]
    return None


def _addresses(host: Any, port: Any, family: int = 0, type: int = 0, proto: int = 0, flags: int = 0) -> list[tuple[Any, ...]]:
    records = _resolve(host, port, family, type, proto, flags)
    if len({record[4] for record in records}) < 2 or port not in (80, 443, "80", "443") or type not in (0, socket.SOCK_STREAM):
        return records
    key = (str(host), int(port))
    with _lock:
        tested_at, best = _answering.get(key, (0.0, None))
    if best is None or time.monotonic() - tested_at > REMEMBER_SECONDS or best not in [record[4] for record in records]:
        winner = fastest(list({record[4]: record for record in records}.values()))
        if winner is None:
            return records
        best = winner[4]
        with _lock:
            _answering[key] = (time.monotonic(), best)
    return sorted(records, key=lambda record: record[4] != best)


def prefer_answering_addresses() -> None:
    """Use this for every connection the program makes from now on."""

    socket.getaddrinfo = _addresses  # type: ignore[assignment]


# ------------------------------------------------------------------- https


def _plain_host(url: str) -> str:
    """The site of an address that could be asked for more securely, or ""."""

    parts = urlsplit(url)
    return parts.netloc.lower() if parts.scheme == "http" and not parts.port else ""


def secured(url: str) -> str:
    """The https:// form of an address, if its site is known to answer there."""

    return f"https{url[4:]}" if _secure.get(_plain_host(url)) else url


def open_securely(request: Any, send: Callable[[Any], Any]) -> Any:
    """Send a yt-dlp request over https:// first, and remember which way works."""

    host = _plain_host(request.url)
    if not host or _secure.get(host) is False:
        return send(request)
    secure = request.copy()
    secure.url = f"https{request.url[4:]}"
    try:
        answer = send(secure)
    except Exception as error:
        # "Not found" from a site with a valid certificate is a real answer;
        # these others mean it is not set up for secure requests.
        status = getattr(error, "status", None)
        if _secure.get(host) or status is not None and status not in {400, 421} and status < 500:
            _secure[host] = True
            raise
        answer = send(request)
        _secure[host] = False
        return answer
    _secure[host] = True
    return answer
