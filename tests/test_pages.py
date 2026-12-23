"""The page reader: finding media where yt-dlp has no answer."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from tests.support import SiteTestCase, media_folder, streams
from youtube_downloader.core import pages, ytdlp
from youtube_downloader.core.engine import Engine
from youtube_downloader.core.errors import AppError, failure
from youtube_downloader.core.models import DownloadMode, LinkDownloadRequest, PlaylistInfo, SiteAccess


def described(kind: str = "VideoObject", **details: object) -> str:
    return f'<script type="application/ld+json">{json.dumps({"@type": kind, **details})}</script>'


class MarkupTests(unittest.TestCase):
    def test_files_are_found_inside_escaped_scripts(self) -> None:
        page = r'{"hls":"https:\/\/cdn.test\/a\/master.m3u8?t=1\u0026region=us","mp4":"https://cdn.test/a/clip-720.mp4"}'
        self.assertEqual(pages.files(page), {"stream": ["https://cdn.test/a/master.m3u8?t=1&region=us"], "video": ["https://cdn.test/a/clip-720.mp4"], "audio": []})

    def test_sounds_and_decorations_of_the_page_are_left_out(self) -> None:
        page = '"https://x.test/rsrc.php/ping.mp3" "https://x.test/hero-video.mp4" "https://x.test/ads/spot.mp4" "https://x.test/talk.mp4"'
        self.assertEqual(pages.files(page)["video"], ["https://x.test/talk.mp4"])
        self.assertEqual(pages.files(page)["audio"], [])

    def test_sizes_of_one_video_belong_together(self) -> None:
        addresses = ["https://x.test/v1/a-1080.mp4", "https://x.test/v1/a-720.mp4", "https://x.test/v2/next-story.mp4"]
        self.assertEqual(pages.same_video(addresses), addresses[:2])
        self.assertEqual(pages.same_video([]), [])

    def test_titles_lose_the_name_of_the_site(self) -> None:
        page = '<meta property="og:title" content="A &amp; B | The Site"><meta content="The Site" property="og:site_name"/>'
        self.assertEqual(pages.title_of(page), "A & B")
        self.assertEqual(pages.title_of("<title>\n Only  this </title>"), "Only this")

    def test_descriptions_for_search_engines_are_read_at_any_depth(self) -> None:
        page = described("NewsArticle", video={"@type": "VideoObject", "name": "Inner"}) + "<script type='application/ld+json'>{broken</script>"
        self.assertEqual([item["name"] for item in pages.declared(page)], ["Inner"])

    def test_known_players_are_recognised_wherever_they_are(self) -> None:
        for page, player in (
            (r'{"url":"https:\/\/www.youtube.com\/embed\/aqz-KE-bpKQ?rel=0"}', "https://www.youtube.com/embed/aqz-KE-bpKQ?rel=0"),
            ('data-src="//player.vimeo.com/video/1084537"', "https://player.vimeo.com/video/1084537"),
            ("https://www.facebook.com/plugins/video.php?height=3&href=https%3A%2F%2Fwww.facebook.com%2Freel%2F16%2F&show_text=0", "https://www.facebook.com/reel/16/"),
            ('"BRIGHTCOVE_ACCOUNTID":"6057949432001" <div data-videoid="1884909585436036431">', "https://players.brightcove.net/6057949432001/default_default/index.html?videoId=1884909585436036431"),
        ):
            with self.subTest(player):
                self.assertEqual(pages.players(page), [player])

    def test_a_threads_post_is_picked_out_of_its_page(self) -> None:
        post = {"code": "AbC-1", "video_versions": [{"url": "https://x.test/v.mp4"}]}
        other = {"code": "Zzz", "video_versions": None}
        page = f'<script type="application/json" data-sjs>{json.dumps({"a": [{"thread_items": [{"post": other}, {"post": post}]}]})}</script>'
        self.assertEqual(pages.threads_post(page, "AbC-1"), post)
        self.assertIsNone(pages.threads_post(page, "nope"))

    def test_a_reddit_post_says_what_it_holds(self) -> None:
        video = pages.reddit_post('<h1 class="x">Cat &amp; dog</h1><shreddit-player src="https://cf.v.redd.it/abc123/HLSPlaylist.m3u8?a=1">')
        self.assertEqual((video["title"], video["video"]), ("Cat & dog", "abc123"))
        linked = pages.reddit_post('<h1>Look</h1><a href="https://www.reddit.com/x"></a><a href="https://youtu.be/aqz-KE-bpKQ">')
        self.assertEqual((linked["video"], linked["links"]), ("", ["https://youtu.be/aqz-KE-bpKQ"]))

    def test_only_pages_that_can_help_are_read(self) -> None:
        self.assertTrue(pages.worth_reading("https://news.example.com/story"))
        for address in ("https://www.youtube.com/watch?v=1", "https://www.instagram.com/p/1/", "https://x.com/a/status/1"):
            self.assertFalse(pages.worth_reading(address), address)
        self.assertTrue(pages.comes_first("https://www.threads.net/@a/post/C6cqebdCfBi"))
        self.assertTrue(pages.has_route("https://vimeo.com/channels/staffpicks/76979871"))
        self.assertTrue(pages.has_route("https://www.reddit.com/r/videos/comments/6rrwyj/title/"))
        self.assertFalse(pages.has_route("https://www.reddit.com/r/videos/"))


class PageTests(SiteTestCase):
    """Real yt-dlp against pages on a local server."""

    def setUp(self) -> None:
        super().setUp()
        self.real = ytdlp.load
        loaded = ytdlp._import()
        for patcher in (mock.patch.object(ytdlp, "load", lambda: loaded), mock.patch.object(pages, "SMALLEST_FILE", 1_000)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from tests.support import SiteIE

        self.home = SiteIE.base

    def page(self, name: str, body: str) -> str:
        path = media_folder() / f"{name}.html"
        path.write_text(f"<html><head><title>Story {name}</title></head><body>{body}</body></html>", encoding="utf-8")
        return f"{self.home}/{name}.html"

    def save(self, address: str, mode: DownloadMode = DownloadMode.VIDEO):
        return self.engine.download(LinkDownloadRequest(address, self.folder, mode, audio_bitrate=128))

    def test_a_file_only_named_in_a_script_is_saved(self) -> None:
        address = self.page("script", f'<script>window.data = {{"clip": "{self.home}/full.mp4"}}</script>'.replace("/full", "\\/full"))
        info = self.engine.inspect(address)
        self.assertEqual((info.title, info.via), ("Story script", ("impersonate", "page")))
        path = self.save(address).path
        self.assertEqual(path.name, "Story script.mp4")
        self.assertIn("Audio: aac", streams(path))

    def test_a_player_on_a_page_of_its_own_is_followed(self) -> None:
        inner = self.page("embed-player", f'<script>setup("{self.home}/full.mp4")</script>')
        self.assertEqual(self.save(self.page("outer", f'<iframe src="{inner}"></iframe>')).path.name, "Story outer.mp4")

    def test_sound_on_a_page_opens_as_audio(self) -> None:
        address = self.page("episode", f'<div data-audio=\'{{"audioUrl":"{self.home}/sound.m4a?d=6"}}\'></div>')
        info = self.engine.inspect(address)
        self.assertEqual(info.natural_mode, DownloadMode.AUDIO)
        self.assertIn("Audio: mp3", streams(self.save(address, DownloadMode.AUDIO).path))

    def test_several_described_videos_become_a_list(self) -> None:
        items = "".join(described(name=f"Part {number}", contentUrl=f"{self.home}/{file}") for number, file in ((1, "full.mp4"), (2, "silent.mp4")))
        info = self.engine.inspect(self.page("series", items))
        self.assertIsInstance(info, PlaylistInfo)
        self.assertEqual([video.title for video in info.videos], ["Part 1", "Part 2"])

    def test_the_pages_own_video_wins_over_the_next_ones(self) -> None:
        own = described(name="This one", url=f"{self.home}/story.html", contentUrl=f"{self.home}/full.mp4")
        following = described(name="Next", url=f"{self.home}/next.html", contentUrl=f"{self.home}/silent.mp4")
        self.assertEqual(self.engine.inspect(self.page("story", following + own)).title, "This one")

    def test_several_players_are_listed_by_name(self) -> None:
        frames = "".join(f'<iframe src="https://www.youtube.com/embed/{code}"></iframe>' for code in ("aqz-KE-bpKQ", "eRsGyueVLvQ"))
        info = self.engine.inspect(self.page("two", frames + "<script>window.stop = 1</script>"))
        self.assertEqual([video.title for video in info.videos], ["Story two (1)", "Story two (2)"])
        self.assertTrue(all("youtube.com" in video.normalized_url for video in info.videos))

    def test_a_live_stream_is_recognised(self) -> None:
        folder = media_folder()
        for name, ending in (("live", ""), ("ended", "#EXT-X-ENDLIST\n")):
            (folder / f"{name}.m3u8").write_text(f"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nfull.mp4\n{ending}", encoding="utf-8")
            with self.subTest(name):
                info = self.engine.inspect(self.page(f"{name}-page", f'<script>play("{self.home}/{name}.m3u8")</script>'))
                self.assertIs(info.is_live, not ending)

    def test_a_podcast_page_lists_its_episodes(self) -> None:
        feed = media_folder() / "feed.xml"
        items = "".join(f"<item><title>Episode {number}</title><enclosure url='{self.home}/sound.m4a?e={number}' type='audio/mp4'/></item>" for number in (1, 2))
        feed.write_text(f"<?xml version='1.0'?><rss version='2.0'><channel><title>Show</title>{items}</channel></rss>", encoding="utf-8")
        address = self.page("show", f'<link rel="alternate" type="application/rss+xml" href="/feed.xml"><b data-a="{self.home}/sound.m4a?e=1" data-b="{self.home}/dub.m4a"></b>')
        info = self.engine.inspect(address)
        self.assertEqual([video.title for video in info.videos], ["Episode 1", "Episode 2"])

    def test_an_ordinary_page_says_there_is_no_video(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(self.page("text", "<p>Only words</p>"))
        self.assertEqual(caught.exception.code, "unsupported_url")

    def test_a_check_for_robots_is_named_as_such(self) -> None:
        address = self.page("wall", "<script>window.awsWafCookieDomainList = []</script>")
        for refusals in ({}, {"/wall.html": [403, 99]}):
            self.site.refusals, self.site.refusal_text = refusals, "NG Guard"
            with self.subTest(refusals), self.assertRaises(AppError) as caught:
                self.engine.inspect(address)
            self.assertEqual((caught.exception.code, caught.exception.action), ("verification_required", "sign_in"))

    def test_a_plain_refusal_is_not_called_a_robot_check(self) -> None:
        address = self.page("closed", "")
        self.site.refusals = {"/closed.html": [403, 99]}
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(address)
        self.assertEqual(caught.exception.code, "refused")


class LadderTests(unittest.TestCase):
    """Which approach follows which refusal."""

    def another(self, url: str, code: str, *via: str, browser: str = ""):
        return Engine(access=lambda: SiteAccess(browser=browser))._another_way(url, code, via)

    def test_a_refusal_is_answered_like_a_browser_and_then_from_the_page(self) -> None:
        self.assertEqual(self.another("https://a.test/v", "refused"), ("impersonate",))
        self.assertEqual(self.another("https://a.test/v", "refused", "impersonate"), ("impersonate", "page"))
        self.assertIsNone(self.another("https://a.test/v", "refused", "impersonate", "page"))

    def test_a_page_behind_a_login_is_not_searched_for_something_else(self) -> None:
        self.assertIsNone(self.another("https://a.test/v", "login_required"))
        self.assertEqual(self.another("https://vimeo.com/1084537", "login_required"), ("impersonate", "page"))
        self.assertEqual(self.another("https://vimeo.com/1084537", "login_required", browser="firefox"), ("sign_in",))

    def test_a_site_that_says_removed_is_believed(self) -> None:
        self.assertIsNone(self.another("https://a.test/v", "unavailable"))
        self.assertEqual(self.another("https://a.test/v", "not_found"), ("impersonate", "page"))
        self.assertIsNone(self.another("https://www.youtube.com/watch?v=1", "not_found"))

    def test_every_wait_can_be_called_the_way_yt_dlp_calls_it(self) -> None:
        from youtube_downloader.core.progress import ProgressRelay

        waits = Engine()._options(ProgressRelay(None, None))["retry_sleep_functions"]
        self.assertEqual(set(waits), {"http", "fragment", "extractor", "file_access"})
        for wait in waits.values():
            self.assertGreaterEqual(wait(n=0), 0)

    def test_the_sites_own_reason_is_kept_when_the_page_has_nothing(self) -> None:
        engine = Engine()
        answers = iter([failure("extractor_changed"), failure("extractor_changed"), failure("unsupported_url")])

        def refuse(options):
            raise next(answers)

        with mock.patch.object(engine, "_new_ydl", refuse), self.assertRaises(AppError) as caught:
            engine.inspect("https://a.test/v")
        self.assertEqual(caught.exception.code, "extractor_changed")


if __name__ == "__main__":
    unittest.main()
