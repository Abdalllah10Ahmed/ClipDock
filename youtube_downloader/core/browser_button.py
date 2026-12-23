"""The browser button: receiving a page's address through ``clipdock://``.

A website could open such a link too, so receiving one only fills in the link
field.  Nothing is saved until the person presses Download.
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from .urls import UrlValidationError, normalize_media_url

SCHEME = "clipdock"
# What the button with the logo opens; it does not know which page it is on.
THIS_PAGE = f"{SCHEME}://this-page"
# Handed to the open window when the browser's address bar could not be read.
UNREAD = f"{SCHEME}://unread"
_KEY = rf"Software\Classes\{SCHEME}"
_MAX_LENGTH = 4096


def link_from(argument: str) -> str:
    """The page address inside a ``clipdock://`` link, or "" if it is not one."""

    if len(argument) > _MAX_LENGTH or not argument.lower().startswith(f"{SCHEME}:"):
        return ""
    try:
        address = parse_qs(urlsplit(argument).query).get("url", [""])[0]
        # A pasted link may leave out "https://"; a browser never does.
        return normalize_media_url(address) if address.lower().startswith(("http://", "https://")) else ""
    except (UrlValidationError, ValueError):
        return ""


def link_to(address: str) -> str:
    """The ``clipdock://`` link for a page, as the browser button makes it."""

    return f"{SCHEME}://add?url={quote(address, safe='')}"


def _command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" "%1"'
    windowed = Path(sys.executable).with_name("pythonw.exe")
    app = Path(__file__).resolve().parents[2] / "app.py"
    return f'"{windowed if windowed.exists() else sys.executable}" "{app}" "%1"'


def is_registered() -> bool:
    """Whether Windows opens ``clipdock://`` links with this copy."""

    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{_KEY}\shell\open\command") as key:
            return winreg.QueryValueEx(key, "")[0] == _command()
    except OSError:
        return False


def register() -> bool:
    """Tell Windows, for this user only, to open ``clipdock://`` with ClipDock."""

    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:ClipDock")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_KEY}\shell\open") as key:
            # What browsers ask to open.  Without it Windows uses the program's
            # description, and keeps an old one even after an update.
            winreg.SetValueEx(key, "FriendlyAppName", 0, winreg.REG_SZ, "ClipDock")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_KEY}\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _command())
        return True
    except OSError:
        return False


def refresh() -> None:
    """Bring an entry that an earlier version made up to date."""

    if is_registered():
        register()


def unregister() -> None:
    import winreg

    for key in (rf"{_KEY}\shell\open\command", rf"{_KEY}\shell\open", rf"{_KEY}\shell", _KEY):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
