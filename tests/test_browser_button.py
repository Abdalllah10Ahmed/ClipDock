from __future__ import annotations

import base64
import json
import re
import struct
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from tests.gui_support import application, wait
from youtube_downloader import cli
from youtube_downloader.core import address_bar, browser_button, instance
from youtube_downloader.gui.app import OnlyOne

ROOT = Path(__file__).resolve().parents[1]


class FakeRegistry:
    """Enough of ``winreg`` to keep the real registry out of the tests."""

    HKEY_CURRENT_USER, REG_SZ = "HKCU", 1

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, str]] = {}

    def CreateKey(self, _root: str, path: str) -> "FakeRegistry.Key":
        return FakeRegistry.Key(self.keys.setdefault(path, {}))

    def OpenKey(self, _root: str, path: str) -> "FakeRegistry.Key":
        if path not in self.keys:
            raise OSError
        return FakeRegistry.Key(self.keys[path])

    def SetValueEx(self, key: "FakeRegistry.Key", name: str, _zero: int, _kind: int, value: str) -> None:
        key.values[name] = value

    def QueryValueEx(self, key: "FakeRegistry.Key", name: str) -> tuple[str, int]:
        return key.values[name], 1

    def DeleteKey(self, _root: str, path: str) -> None:
        if self.keys.pop(path, None) is None:
            raise OSError

    class Key:
        def __init__(self, values: dict[str, str]) -> None:
            self.values = values

        def __enter__(self) -> "FakeRegistry.Key":
            return self

        def __exit__(self, *_: object) -> None:
            pass


class LinkTests(unittest.TestCase):
    def test_the_page_address_arrives_unchanged(self) -> None:
        for address in ("https://www.youtube.com/watch?v=abc&list=PL1&t=3", "https://example.com/a%20b?q=\u0641\u064a\u062f\u064a\u0648"):
            self.assertEqual(browser_button.link_from(f"clipdock://add?url={quote(address, safe='')}"), address)

    def test_anything_else_is_ignored(self) -> None:
        for argument in ("", "--check", "https://example.com", "clipdock://add", "clipdock://add?url=", "clipdock://add?url=file:///C:/x", "clipdock://add?url=javascript:alert(1)",
                         "clipdock://add?url=" + "a" * 9000):
            self.assertEqual(browser_button.link_from(argument), "", argument[:40])


class RegistrationTests(unittest.TestCase):
    def test_it_can_be_added_and_removed_for_this_user_only(self) -> None:
        registry = FakeRegistry()
        with mock.patch.dict("sys.modules", winreg=registry):
            self.assertFalse(browser_button.is_registered())
            self.assertTrue(browser_button.register())
            self.assertTrue(browser_button.is_registered())
            command = registry.keys[r"Software\Classes\clipdock\shell\open\command"][""]
            self.assertRegex(command, r'^".+" .*"%1"$')
            self.assertEqual(registry.keys[r"Software\Classes\clipdock\shell\open"]["FriendlyAppName"], "ClipDock")
            browser_button.unregister()
            self.assertEqual(registry.keys, {})

    def test_an_entry_of_an_earlier_version_gets_its_name(self) -> None:
        registry = FakeRegistry()
        with mock.patch.dict("sys.modules", winreg=registry):
            browser_button.refresh()
            self.assertEqual(registry.keys, {}, "nobody asked for the browser button")
            browser_button.register()
            registry.keys.pop(r"Software\Classes\clipdock\shell\open")
            browser_button.refresh()
            self.assertEqual(registry.keys[r"Software\Classes\clipdock\shell\open"]["FriendlyAppName"], "ClipDock")


class HandOverTests(unittest.TestCase):
    def test_a_second_start_passes_its_link_to_the_first(self) -> None:
        application()
        first, received = OnlyOne("ClipDock-test"), []
        self.assertFalse(instance.hand_over("show", "ClipDock-test"), "nothing is running yet")
        first.called.connect(lambda link, unread: received.append((link, unread)))
        first.listen()

        # A process of its own, because that is what a second start is.
        code = "import sys; from youtube_downloader.core.instance import hand_over; done = hand_over(sys.argv[1], 'ClipDock-test'); sys.exit(not done or 'PySide6' in sys.modules)"
        for text, expected in ((browser_button.link_to("https://youtu.be/abc?t=3"), ("https://youtu.be/abc?t=3", False)), ("run something", ("", False)), (browser_button.UNREAD, ("", True))):
            second = subprocess.Popen([sys.executable, "-c", code, text], cwd=ROOT)
            self.assertTrue(wait(lambda: second.poll() is not None, 20))
            self.assertEqual((second.returncode, received.pop()), (0, expected))

    def test_a_window_that_does_not_react_is_not_waited_for_forever(self) -> None:
        application()
        first = OnlyOne("ClipDock-test-frozen")
        first.listen()
        begun = time.monotonic()
        # Nobody runs the event loop of the first one meanwhile.
        self.assertFalse(instance.hand_over("show", "ClipDock-test-frozen", patience=0.5))
        self.assertLess(time.monotonic() - begun, 3)

    def test_a_window_that_was_busy_still_gets_the_link_once(self) -> None:
        application()
        first, received, answers = OnlyOne("ClipDock-test-busy"), [], []
        first.called.connect(lambda link, unread: received.append(link))
        first.listen()
        with mock.patch.object(instance, "_KNOCK", 0.3):
            second = threading.Thread(target=lambda: answers.append(instance.hand_over(browser_button.link_to("https://youtu.be/abc"), "ClipDock-test-busy")))
            second.start()
            time.sleep(0.8)  # long enough for several knocks
            self.assertTrue(wait(lambda: answers, 10))
        second.join()
        wait(lambda: False, 0.1)
        self.assertEqual((answers, received), ([True], ["https://youtu.be/abc"]))

    def test_the_second_start_does_not_load_the_window(self) -> None:
        with mock.patch("youtube_downloader.core.instance.hand_over", return_value=True) as handed, mock.patch("youtube_downloader.gui.app.run", side_effect=AssertionError("opened")):
            self.assertEqual(cli.main([browser_button.link_to("https://youtu.be/abc")]), 0)
        self.assertEqual(browser_button.link_from(handed.call_args.args[0]), "https://youtu.be/abc")


class AddressBarTests(unittest.TestCase):
    def handed(self, page: str) -> str:
        with mock.patch("youtube_downloader.core.instance.hand_over", return_value=True) as handed, mock.patch("youtube_downloader.core.address_bar.page_in_front", return_value=page):
            self.assertEqual(cli.main([browser_button.THIS_PAGE]), 0)
        return handed.call_args.args[0]

    def test_the_button_with_the_logo_sends_the_page_in_front(self) -> None:
        self.assertEqual(browser_button.link_from(self.handed("https://youtu.be/abc")), "https://youtu.be/abc")

    def test_an_address_that_cannot_be_read_is_said(self) -> None:
        self.assertEqual(self.handed(""), browser_button.UNREAD)

    def test_an_address_bar_leaves_the_beginning_out(self) -> None:
        for shown, address in (
            ("youtube.com/watch?v=abc&t=3", "https://youtube.com/watch?v=abc&t=3"), ("https://www.example.com/a", "https://www.example.com/a"), ("http://example.com", "http://example.com/"),
            ("funny cat videos", ""), ("cats", ""), ("chrome://settings", ""), ("about:blank", ""), ("", ""),
        ):
            self.assertEqual(address_bar.page_address(shown), address, shown)

    def test_looking_for_a_browser_never_fails(self) -> None:
        # Without looking at the windows of whoever runs the tests.
        with mock.patch.object(address_bar, "_windows", return_value=[]):
            self.assertEqual(address_bar.page_in_front(0.0), "")


def picture_in_the_icon(size: int) -> bytes:
    """One of the pictures inside assets/app.ico, which every copy of the project has."""

    icon = (ROOT / "assets/app.ico").read_bytes()
    count, = struct.unpack_from("<H", icon, 4)
    for place in range(6, 6 + 16 * count, 16):
        width, *_, length, start = struct.unpack_from("<BBBBHHII", icon, place)
        if width == size:
            return icon[start : start + length]
    raise AssertionError(f"the icon has no picture of {size} pixels")


class PageTests(unittest.TestCase):
    def test_both_buttons_use_the_address_clipdock_listens_for(self) -> None:
        for name in ("browser/index.html", "browser/extension/background.js"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertRegex(text, re.escape(f"{browser_button.SCHEME}://add?url="))

    def test_the_button_to_import_has_the_logo(self) -> None:
        text = (ROOT / "browser/ClipDock button.html").read_text(encoding="utf-8")
        self.assertIn(f'HREF="{browser_button.THIS_PAGE}"', text)
        self.assertEqual(base64.b64decode(re.search(r"base64,([^\"]+)", text)[1]), picture_in_the_icon(16))

    def test_the_extension_asks_for_no_access_to_pages(self) -> None:
        manifest = json.loads((ROOT / "browser/extension/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(set(manifest["permissions"]), {"activeTab", "contextMenus"})
        self.assertNotIn("host_permissions", manifest)


if __name__ == "__main__":
    unittest.main()
