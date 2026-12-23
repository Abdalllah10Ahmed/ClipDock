from __future__ import annotations

import time
import unittest

from tests.support import SiteIE, SiteTestCase, media_folder
from youtube_downloader.core import measure, ytdlp
from youtube_downloader.core.engine import _sender
from youtube_downloader.core.links import expires_at, good_until
from youtube_downloader.core.models import DownloadMode, DownloadRequest


def weight(*names: str) -> int:
    return sum((media_folder() / name).stat().st_size for name in names)


class SizeTests(SiteTestCase):
    def complete(self, name: str):
        info = self.engine.inspect(f"https://site.test/{name}")
        self.assertTrue(self.engine.lacks_sizes(info))
        return self.engine.complete(info)

    def test_a_file_without_a_stated_size_is_asked_for_it(self) -> None:
        info = self.complete("one")
        self.assertEqual((info.qualities[0].estimated_size_bytes, info.qualities[0].exact_size), (weight("silent.mp4", "sound.m4a"), True))
        self.assertLess(sum(self.site.sent.values()), 100, "more than the first byte was fetched")

    def test_a_server_without_parts_is_asked_too(self) -> None:
        self.site.parts = False
        self.assertEqual(self.complete("one").qualities[0].estimated_size_bytes, weight("silent.mp4", "sound.m4a"))

    def test_a_stream_of_pieces_is_worked_out_from_a_few(self) -> None:
        quality = self.complete("list-of-pieces").qualities[0]
        whole = sum(path.stat().st_size for path in media_folder().glob("piece*.ts"))
        self.assertFalse(quality.exact_size)
        self.assertAlmostEqual(quality.estimated_size_bytes / whole, 1, delta=0.35)
        self.assertLess(sum(self.site.sent.values()), 2_000)

    def test_a_missing_length_is_read_from_the_file(self) -> None:
        info = self.complete("untimed")
        self.assertAlmostEqual(info.duration, 6, delta=0.2)

    def test_an_error_page_has_no_size(self) -> None:
        self.site.parts = False
        self.site.refusals = {"/sound.m4a": [404, 99]}
        with self.engine._new_ydl({"quiet": True}) as ydl:
            for name in ("en.vtt", "sound.m4a"):
                self.assertIsNone(measure.size_of_file(_sender(ytdlp.load(), ydl), f"{SiteIE.base}/{name}", {}), name)

    def test_the_download_knows_the_measured_size(self) -> None:
        info, seen = self.complete("one"), []
        self.engine.download(DownloadRequest(info.normalized_url, self.folder, DownloadMode.VIDEO, info, info.qualities[0]), progress=seen.append)
        self.assertEqual({event.size for event in seen if event.done}, {weight("silent.mp4", "sound.m4a")})

    def test_a_list_inside_one_file_is_added_up(self) -> None:
        (media_folder() / "ranges.m3u8").write_text("#EXTM3U\n#EXTINF:2,\n#EXT-X-BYTERANGE:100@0\nx.ts\n#EXTINF:3,\n#EXT-X-BYTERANGE:250@100\nx.ts\n#EXT-X-ENDLIST\n", encoding="utf-8")
        with self.engine._new_ydl({"quiet": True}) as ydl:
            self.assertEqual(measure.size_of_list(_sender(ytdlp.load(), ydl), f"{SiteIE.base}/ranges.m3u8", {}), (350.0, 5.0))


class ExpiryTests(unittest.TestCase):
    def test_links_say_when_they_end(self) -> None:
        soon = int(time.time()) + 3600
        for address in (f"https://x.test/v?expire={soon}&a=1", f"https://x.test/v?oe={soon:08X}", f"https://x.test/v?hdnts=st=1~exp={soon}~acl=*", f"https://x.test/api/expire/{soon}/v.m3u8"):
            self.assertEqual(expires_at(address), soon, address)
        self.assertIsNone(expires_at("https://x.test/v?id=1234567890123"))

    def test_a_date_that_passed_long_ago_is_not_about_the_link(self) -> None:
        self.assertGreater(good_until({"formats": [{"url": "https://x.test/v?end=1500000000"}]}), time.time() + 600)


if __name__ == "__main__":
    unittest.main()
