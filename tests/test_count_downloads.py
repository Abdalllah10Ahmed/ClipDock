"""The number of downloads in the README."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from unittest import mock

from tools import count_downloads

SVG = "{http://www.w3.org/2000/svg}"


def release(*downloads: int) -> dict:
    return {"assets": [{"name": f"file-{number}", "download_count": times} for number, times in enumerate(downloads)]}


class CountDownloadsTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.picture = Path(folder.name) / "new folder" / "downloads.svg"

    def run_against(self, *answers: object) -> list[str]:
        """Run the tool against these answers from GitHub; returns what it asked for."""

        replies = [answer if isinstance(answer, Exception) else io.BytesIO(json.dumps(answer).encode()) for answer in answers]
        with (
            mock.patch.object(count_downloads.urllib.request, "urlopen", side_effect=replies) as urlopen,
            mock.patch.object(count_downloads, "RETRY_WAITS", (0, 0)),
            mock.patch("builtins.print"),
        ):
            try:
                count_downloads.main([str(self.picture)])
            finally:
                self.asked = [call.args[0].full_url for call in urlopen.call_args_list]
        return self.asked

    def shown(self) -> str:
        return ElementTree.parse(self.picture).getroot().findtext(f"{SVG}title", "")

    def test_every_file_of_every_release_counts(self) -> None:
        self.run_against([release(5), release(64, 3), release(), release(29)])
        self.assertEqual(self.shown(), "downloads: 101")

    def test_it_reads_on_until_the_last_page(self) -> None:
        asked = self.run_against([release(1)] * 100, [release(1)] * 100, [release(1)] * 3)
        self.assertEqual(self.shown(), "downloads: 203")
        self.assertEqual([address.rpartition("page=")[2] for address in asked], ["1", "2", "3"])

    def test_a_hiccup_is_tried_again(self) -> None:
        refused = urllib.error.HTTPError(count_downloads.RELEASES, 403, "Forbidden", None, None)
        self.addCleanup(refused.close)
        self.run_against(refused, TimeoutError(), [release(7)])
        self.assertEqual(self.shown(), "downloads: 7")

    def test_without_an_answer_the_old_number_stays(self) -> None:
        for answers in ([[]], [urllib.error.URLError("no network")] * 3):
            with self.subTest(answers=answers), self.assertRaises((SystemExit, OSError)):
                self.run_against(*answers)
            self.assertFalse(self.picture.exists())

    def test_the_badge_grows_with_the_number(self) -> None:
        for downloads, wanted in ((0, "0"), (101, "101"), (12_345, "12,345"), (1_234_567, "1,234,567")):
            with self.subTest(downloads=downloads):
                badge = ElementTree.fromstring(count_downloads.draw(downloads))
                width = int(badge.get("width"))
                green = badge.findall(f"{SVG}g/{SVG}rect")[1]
                left, right = int(green.get("x")), int(green.get("x")) + int(green.get("width"))
                self.assertEqual(right, width)
                numbers = [text for text in badge.iter(f"{SVG}text") if text.text == wanted]
                self.assertEqual(len(numbers), 3, "the number and its shadow")
                for text in numbers:
                    middle, half = int(text.get("x")) / 10, int(text.get("textLength")) / 20
                    self.assertGreater(middle - half, left)
                    self.assertLess(middle + half, right)


if __name__ == "__main__":
    unittest.main()
