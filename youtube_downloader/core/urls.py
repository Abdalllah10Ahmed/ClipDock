from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


class UrlValidationError(ValueError):
    """The text is not a link that can be opened."""


def normalize_media_url(raw_url: str) -> str:
    """Tidy a pasted link, or say what is wrong with it."""

    value = (raw_url or "").strip()
    if not value:
        raise UrlValidationError("Paste a link first.")
    if any(ord(character) < 32 or character.isspace() for character in value):
        raise UrlValidationError("The link contains spaces or invisible characters.")
    if "://" not in value:
        value = f"https://{value}"
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError as error:
        raise UrlValidationError("That is not a valid link.") from error
    if parsed.scheme.lower() not in {"http", "https"}:
        raise UrlValidationError("Only http:// and https:// links work.")
    if parsed.username or parsed.password:
        raise UrlValidationError("The link must not contain a username or password.")
    if not host:
        raise UrlValidationError("The link has no website address.")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
