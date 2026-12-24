"""Count the downloads of every release and draw the number for the README.

    python tools/count_downloads.py build/downloads.svg

shields.io can draw this number as well, but it asks GitHub on behalf of thousands of
projects at once. When GitHub turns it down, the badge says "invalid", and caches keep that
on the page for up to an hour. So .github/workflows/downloads.yml runs this every hour.
It needs nothing but Python.
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path

RELEASES = "https://api.github.com/repos/Abdalllah10Ahmed/ClipDock/releases"
PER_PAGE = 100  # the most GitHub hands out at once
RETRY_WAITS = (5, 30)  # seconds


def ask_github(address: str) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ClipDock/count-downloads"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(address, headers=headers)
    for wait in (*RETRY_WAITS, None):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except OSError:
            if wait is None:
                raise
            time.sleep(wait)
    raise AssertionError("unreachable")


def all_releases() -> list[dict]:
    releases: list[dict] = []
    while True:
        page = ask_github(f"{RELEASES}?per_page={PER_PAGE}&page={len(releases) // PER_PAGE + 1}")
        releases += page
        if len(page) < PER_PAGE:
            return releases


def count(releases: list[dict]) -> int:
    return sum(file["download_count"] for release in releases for file in release["assets"])


def _words(text: str, middle: int, length: int) -> str:
    """White letters with a soft shadow, drawn ten times too large and scaled down."""

    return (
        '<g transform="scale(.1)">'
        '<g aria-hidden="true" fill="#010101">'
        f'<text x="{middle}" y="150" fill-opacity=".8" filter="url(#blur)" textLength="{length}">{text}</text>'
        f'<text x="{middle}" y="150" fill-opacity=".3" textLength="{length}">{text}</text>'
        "</g>"
        f'<text x="{middle}" y="140" textLength="{length}">{text}</text>'
        "</g>"
    )


def draw(downloads: int) -> str:
    """The number as a badge that matches the flat ones of shields.io (CC0) next to it."""

    number = f"{downloads:,}"
    text = sum(4 if sign == "," else 7 for sign in number)  # Verdana, 11 pixels high
    green = text + 10
    width = 69 + green
    return f"""\
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" aria-label="downloads: {number}">
<title>downloads: {number}</title>
<filter id="blur"><feGaussianBlur stdDeviation="16"/></filter>
<linearGradient id="shine" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>
<clipPath id="corners"><rect width="{width}" height="20" rx="3"/></clipPath>
<g clip-path="url(#corners)">
<rect width="69" height="20" fill="#555"/>
<rect x="69" width="{green}" height="20" fill="#67ac09"/>
<rect width="{width}" height="20" fill="url(#shine)"/>
</g>
<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" text-rendering="geometricPrecision" font-size="110">
{_words("downloads", 355, 590)}
{_words(number, 730 + text * 5, text * 10)}
</g>
</svg>
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("picture", type=Path, help="the SVG file to write")
    options = parser.parse_args(argv)

    releases = all_releases()
    if not releases:
        raise SystemExit("GitHub lists no releases, which cannot be right. Nothing was written.")
    downloads = count(releases)
    options.picture.parent.mkdir(parents=True, exist_ok=True)
    options.picture.write_text(draw(downloads), encoding="utf-8", newline="\n")
    print(f"{downloads:,} downloads")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
