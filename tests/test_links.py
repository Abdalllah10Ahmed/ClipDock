from __future__ import annotations

import unittest

from youtube_downloader.core.links import find_links, guess, is_short, reading_url, site_name
from youtube_downloader.core.models import DownloadMode
from youtube_downloader.core.urls import UrlValidationError, normalize_media_url

EXPECTED = {
    DownloadMode.VIDEO: """
        https://www.youtube.com/watch?v=aqz-KE-bpKQ
        https://youtu.be/aqz-KE-bpKQ?t=30
        https://m.youtube.com/watch?v=aqz-KE-bpKQ
        https://www.youtube.com/shorts/aqz-KE-bpKQ
        https://www.youtube.com/live/aqz-KE-bpKQ
        https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PLav47HAVZMjnTFVZL
        https://www.tiktok.com/@scout2015/video/6718335390845095173
        https://vm.tiktok.com/ZSe4FqkKd
        https://www.instagram.com/reel/Chunk8-jurw/
        https://www.instagram.com/p/CG0UU3on1l3/
        https://www.facebook.com/reel/1195289147628387
        https://www.facebook.com/facebook/videos/10153231379946729/
        https://fb.watch/abcdef/
        https://x.com/SpaceX/status/1732824684683784516
        https://twitter.com/SpaceX/status/1732824684683784516
        https://www.reddit.com/r/videos/comments/6rrwyj/title/
        https://vimeo.com/76979871
        https://vimeo.com/channels/staffpicks/76979871
        https://www.dailymotion.com/video/x5kesuj
        https://www.twitch.tv/videos/106400740
        https://clips.twitch.tv/FaintLightGullWholeWheat
        https://www.twitch.tv/somebody/clip/FaintLightGull
        https://kick.com/somebody/videos/5c697a87
        https://rumble.com/v4ht1i3-big-buck-bunny.html
        https://odysee.com/@veritasium:f/the-secret-of-synchronization:2
        https://www.bitchute.com/video/UGlrF9o9b-Q/
        https://www.bilibili.com/video/BV1uv411q7Mv
        https://www.nicovideo.jp/watch/sm9
        https://vk.com/video-22822305_456241864
        https://ok.ru/video/20079905452
        https://rutube.ru/video/3eac3b4561676c17df9132a9a1e62e3e/
        https://weibo.com/7827771738/N4xlMvjhI
        https://www.pinterest.com/pin/664281013778109217/
        https://www.linkedin.com/posts/someone_activity-7151241570371948544
        https://t.me/europa_press/613
        https://bsky.app/profile/blu3blue.bsky.social/post/3l4omssdl632g
        https://streamable.com/dnd1
        https://imgur.com/A61SaA1
        https://9gag.com/gag/ae5Ag7B
        https://www.ted.com/talks/ken_robinson_do_schools_kill_creativity
        https://archive.org/details/BigBuckBunny_124
        https://commons.wikimedia.org/wiki/File:Elephants_Dream.webm
        https://www.loom.com/share/43d05f362f734614a2e81b4694a3a523
        https://drive.google.com/file/d/0ByeS4oOUV-49Zzh4R1J6R09zazQ/edit
        https://example.com/files/holiday.mp4
        https://example.com/some/article
    """,
    DownloadMode.AUDIO: """
        https://soundcloud.com/forss/flickermood
        https://benprunty.bandcamp.com/track/lanius-battle
        https://www.mixcloud.com/spartacus/party-time/
        https://audioboom.com/posts/8166454
        https://podcasts.apple.com/us/podcast/a-show/id1135137367?i=1000665010654
        https://music.youtube.com/watch?v=kXYiU_JCYtU
        https://music.youtube.com/watch?v=kXYiU_JCYtU&list=RDAMVM
        https://example.com/episode.mp3
        https://example.com/song.M4A?download=1
    """,
    DownloadMode.PLAYLIST: """
        https://www.youtube.com/playlist?list=PLav47HAVZMjnTFVZL
        https://www.youtube.com/@BlenderOfficial
        https://www.youtube.com/@BlenderOfficial/videos
        https://www.youtube.com/@BlenderOfficial/shorts
        https://www.youtube.com/channel/UCSMOQeBJ2RAnuFungnQOxLg
        https://www.youtube.com/c/BlenderFoundation
        https://music.youtube.com/playlist?list=OLAK5uy_abc
        https://www.tiktok.com/@scout2015
        https://soundcloud.com/the-concept-band/sets/the-royal-concept-ep
        https://soundcloud.com/forss
        https://jstrecords.bandcamp.com/album/entropy-ep
        https://jstrecords.bandcamp.com/
        https://vimeo.com/showcase/3253534
        https://www.dailymotion.com/playlist/xv4bw
        https://www.twitch.tv/somebody/videos
        https://podcasts.apple.com/us/podcast/a-show/id1135137367
        https://www.ted.com/playlists/171/the_most_popular_talks
    """,
    DownloadMode.PHOTOS: """
        https://example.com/picture.jpg
        https://example.com/picture.webp?width=800
        https://pbs.twimg.com/media/ABC?format=jpg&name=large
        https://x.com/nasa/status/1732824684683784516/photo/1
        https://www.tiktok.com/@chillezy/photo/7240411748395422469
        https://www.facebook.com/photo/?fbid=10165113568399554
        https://www.facebook.com/nasa/photos/a.1/2/
        https://www.flickr.com/photos/departingyyz/16089302239
        https://www.reddit.com/gallery/hrrh23
        https://unsplash.com/photos/lsoogGC_5dg
        https://www.pexels.com/photo/brown-rocks-during-golden-hour-2014422/
        https://www.artstation.com/artwork/LQVJr
        https://www.behance.net/gallery/17386197/A-Short-Story
        https://imgur.com/a/TcBmP
        https://commons.wikimedia.org/wiki/File:The_Earth_seen_from_Apollo_17.jpg
    """,
}
BLOCKED = """
    https://www.netflix.com/watch/81234567
    https://www.disneyplus.com/video/abc
    https://www.primevideo.com/detail/abc
    https://open.spotify.com/track/abc
    https://music.apple.com/us/album/abc
    https://tv.apple.com/show/abc
    https://play.max.com/video/watch/abc
    https://shahid.mbc.net/ar/series/abc
"""


class LinkTypeTests(unittest.TestCase):
    def test_every_kind_of_link_is_recognised(self) -> None:
        for mode, addresses in EXPECTED.items():
            for address in addresses.split():
                with self.subTest(address):
                    found = guess(address)
                    self.assertEqual(found.mode, mode)
                    self.assertEqual(found.blocked, "")

    def test_copy_protected_services_say_so_by_name(self) -> None:
        for address in BLOCKED.split():
            with self.subTest(address):
                self.assertIn("DRM", guess(address).blocked)

    def test_an_instagram_profile_is_answered_without_a_request(self) -> None:
        self.assertIn("post or reel", guess("https://www.instagram.com/nasa/").blocked)
        for path in ("p/CG0UU3on1l3/", "reel/Chunk8-jurw/", "reels/Chunk8-jurw/", "stories/nasa/123/"):
            self.assertEqual(guess(f"https://www.instagram.com/{path}").blocked, "", path)

    def test_a_similar_name_is_not_a_blocked_site(self) -> None:
        self.assertEqual(guess("https://notnetflix.com/watch/1").blocked, "")
        self.assertEqual(guess("https://podcasts.apple.com/us/podcast/a/id1?i=2").blocked, "")

    def test_a_video_opened_from_a_playlist_offers_the_playlist(self) -> None:
        self.assertEqual(guess("https://www.youtube.com/watch?v=abc&list=PL123").playlist_url, "https://www.youtube.com/playlist?list=PL123")
        self.assertEqual(guess("https://www.youtube.com/watch?v=abc&list=RDabc").playlist_url, "", "a mix never ends")

    def test_a_channels_front_page_is_read_as_its_videos(self) -> None:
        self.assertEqual(reading_url("https://www.youtube.com/@Blender"), "https://www.youtube.com/@Blender/videos")
        self.assertEqual(reading_url("https://www.youtube.com/@Blender/shorts"), "https://www.youtube.com/@Blender/shorts")

    def test_a_link_that_only_leads_to_another_is_known(self) -> None:
        for address in ("https://vm.tiktok.com/ZSe4FqkKd", "https://vt.tiktok.com/ZSe4FqkKd/", "https://www.tiktok.com/t/ZTd1/", "https://pin.it/1xCWnLgZJ", "https://redd.it/6rrwyj", "https://bit.ly/3cLA6fK", "https://www.instagram.com/share/p/BAx/"):
            self.assertTrue(is_short(address), address)
        for address in ("https://www.tiktok.com/@a/video/1", "https://pinterest.com/pin/1/", "https://t.me/a/1", "https://youtu.be/abc", "https://notbit.ly/x"):
            self.assertFalse(is_short(address), address)

    def test_sites_have_the_names_people_use(self) -> None:
        self.assertEqual(site_name("https://m.youtube.com/watch?v=1"), "YouTube")
        self.assertEqual(site_name("https://music.youtube.com/watch?v=1"), "YouTube Music")
        self.assertEqual(site_name("https://www.example.org/x"), "example.org")


class FindingTests(unittest.TestCase):
    def test_links_are_found_inside_a_message(self) -> None:
        text = "watch this (https://youtu.be/abc), then www.tiktok.com/@a/video/1.\n\u0634\u0648\u0641 https://x.com/a/status/2\u060c \u062d\u0644\u0648"
        self.assertEqual(find_links(text), ["https://youtu.be/abc", "https://www.tiktok.com/@a/video/1", "https://x.com/a/status/2"])

    def test_repeats_are_listed_once(self) -> None:
        self.assertEqual(find_links("https://youtu.be/abc\nhttps://youtu.be/abc"), ["https://youtu.be/abc"])

    def test_a_bare_address_counts_and_ordinary_text_does_not(self) -> None:
        self.assertEqual(find_links("youtu.be/abc"), ["https://youtu.be/abc"])
        for text in ("", "hello there", "C:\\Users\\me\\file.mp4", "file:///C:/x.mp4", "ftp://example.com/x", "javascript:alert(1)"):
            with self.subTest(text):
                self.assertEqual(find_links(text), [])


class AddressTests(unittest.TestCase):
    def test_unusable_addresses_are_refused(self) -> None:
        for raw in ("", "   ", "ftp://example.com/video", "https://user:password@example.com/", "https://[malformed", "https:///missing", "not a url"):
            with self.subTest(raw), self.assertRaises(UrlValidationError):
                normalize_media_url(raw)

    def test_the_address_itself_is_not_changed(self) -> None:
        self.assertEqual(normalize_media_url(" youtube.com/watch?v=abc#t=3 "), "https://youtube.com/watch?v=abc")


if __name__ == "__main__":
    unittest.main()
