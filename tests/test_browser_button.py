from __future__ import annotations

import base64
import json
import os
import re
import struct
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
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
    def setUp(self) -> None:
        application()
        self.name = f"ClipDock-test-{os.getpid()}-{self._testMethodName}"

    def open_one(self) -> tuple[OnlyOne, list[tuple[str, bool]]]:
        """An open ClipDock, and what it gets to hear."""

        one, heard = OnlyOne(self.name), []
        self.addCleanup(one.close)
        one.called.connect(lambda link, unread: heard.append((link, unread)))
        one.listen()
        return one, heard

    def test_a_second_start_passes_its_link_to_the_first(self) -> None:
        self.assertFalse(instance.hand_over("show", self.name), "nothing is running yet")
        _, heard = self.open_one()

        # A process of its own, because that is what a second start is.
        code = "import sys; from youtube_downloader.core.instance import hand_over; done = hand_over(*sys.argv[1:]); sys.exit(not done or 'PySide6' in sys.modules)"
        for text, expected in ((browser_button.link_to("https://youtu.be/abc?t=3"), ("https://youtu.be/abc?t=3", False)), ("run something", ("", False)), (browser_button.UNREAD, ("", True))):
            second = subprocess.Popen([sys.executable, "-c", code, text, self.name], cwd=ROOT)
            self.assertTrue(wait(lambda: second.poll() is not None and heard, 20), (text, second.poll(), heard))
            self.assertEqual((second.returncode, heard.pop()), (0, expected))

    def test_a_busy_window_keeps_nobody_waiting(self) -> None:
        _, heard = self.open_one()
        # Nobody runs the event loop of the window meanwhile.
        self.assertTrue(instance.hand_over(browser_button.link_to("https://youtu.be/abc"), self.name))
        self.assertEqual(heard, [])
        self.assertTrue(wait(lambda: heard))
        self.assertFalse(wait(lambda: len(heard) > 1, 0.1), "the link came twice")
        self.assertEqual(heard, [("https://youtu.be/abc", False)])

    def test_many_at_the_same_moment_are_all_heard_once(self) -> None:
        _, heard = self.open_one()
        links = [f"https://youtu.be/{number}" for number in range(12)]
        with ThreadPoolExecutor(len(links)) as together:
            taken = list(together.map(lambda link: instance.hand_over(browser_button.link_to(link), self.name, patience=30), links))
        self.assertEqual(taken, [True] * len(links))
        wait(lambda: len(heard) >= len(links))
        self.assertEqual(sorted(heard), sorted((link, False) for link in links))

    def test_a_visitor_who_says_nothing_does_not_keep_others_out(self) -> None:
        with mock.patch.object(instance, "_VISIT", 0.2):
            _, heard = self.open_one()
            with open(instance._address(self.name), "r+b", buffering=0):
                self.assertTrue(instance.hand_over("show", self.name, patience=30))
        self.assertTrue(wait(lambda: heard))

    def test_visitors_may_leave_at_any_moment(self) -> None:
        _, heard = self.open_one()
        for words in [b"", b"clipdock:"] * 20:
            try:
                with open(instance._address(self.name), "r+b", buffering=0) as visitor:
                    visitor.write(words)
            except OSError:
                pass  # the one before is still being shown out
        self.assertTrue(instance.hand_over(browser_button.UNREAD, self.name, patience=30))
        self.assertTrue(wait(lambda: ("", True) in heard))

    def test_one_that_does_not_answer_is_given_up(self) -> None:
        # The name is there, but nobody listens.
        kernel32 = instance._windows()
        self.addCleanup(kernel32.CloseHandle, instance.Listener(print, self.name)._open())
        begun = time.monotonic()
        self.assertFalse(instance.hand_over("show", self.name, patience=0.3))
        self.assertLess(time.monotonic() - begun, 5)

    def test_one_that_is_closing_leaves_the_link_to_the_second(self) -> None:
        one, heard = self.open_one()
        with open(instance._address(self.name), "r+b", buffering=0), ThreadPoolExecutor(1) as elsewhere:
            second = elsewhere.submit(instance.hand_over, "show", self.name, 30)
            time.sleep(0.1)  # it waits for its turn
            one.close()
            self.assertFalse(second.result(10))
        self.assertFalse(wait(lambda: heard, 0.1))

    def test_the_next_one_takes_over_when_the_first_ends(self) -> None:
        with mock.patch.object(instance, "_RETRY", 0.05):
            first, heard_first = self.open_one()
            _, heard = self.open_one()
            first.close()
            self.assertTrue(wait(lambda: instance.hand_over("show", self.name)))
        self.assertTrue(wait(lambda: heard))
        self.assertEqual((heard_first, heard), ([], [("", False)]))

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
