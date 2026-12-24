"""Photos: finding them, finding their largest version, and saving them."""

from __future__ import annotations

import json
import struct
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tests.support import PHOTOS, SiteIE, SiteTestCase, media_folder
from youtube_downloader.core import engine as engine_module
from youtube_downloader.core import formats, history, links, pages, photos, ytdlp
from youtube_downloader.core.errors import AppError, CancelledError
from youtube_downloader.core.history import record_for, request_from
from youtube_downloader.core.models import DownloadMode, DownloadRequest, LinkDownloadRequest, Photo, PhotoFormat, PlaylistInfo, VideoInfo


def size_of(path: Path) -> tuple[int, int] | None:
    return photos.dimensions_of(path.read_bytes())


class FileTests(SiteTestCase):
    def test_a_picture_is_known_by_its_content(self) -> None:
        for name, size in PHOTOS.items():
            with self.subTest(name):
                payload = (media_folder() / name).read_bytes()
                self.assertEqual(photos.kind_of(payload), Path(name).suffix)
                self.assertEqual(photos.dimensions_of(payload[: photos.HEAD_BYTES]), tuple(map(int, size.split("x"))))
        self.assertEqual(photos.kind_of(b"<html>not found</html>"), "")

    def test_a_photo_taken_sideways_is_measured_as_it_is_seen(self) -> None:
        for order, letters in (("<", b"II"), (">", b"MM")):
            notes = letters + struct.pack(f"{order}HIHHHIHH", 42, 8, 1, 0x0112, 3, 1, 6, 0)
            mark = b"\xff\xe1" + struct.pack(">H", len(notes) + 8) + b"Exif\x00\x00" + notes
            payload = (media_folder() / "photo-1.jpg").read_bytes()
            self.assertEqual(photos.dimensions_of(payload[:2] + mark + payload[2:]), (900, 1200))


class LargestTests(unittest.TestCase):
    def test_the_address_of_the_full_version_is_known_for_many_sites(self) -> None:
        for small, full in (
            ("https://pbs.twimg.com/media/ABC?format=jpg&name=small", "https://pbs.twimg.com/media/ABC?format=jpg&name=orig"),
            ("https://pbs.twimg.com/media/ABC.jpg:large", "https://pbs.twimg.com/media/ABC?format=jpg&name=orig"),
            ("https://i.pinimg.com/736x/5e/0b/21/x.jpg", "https://i.pinimg.com/originals/5e/0b/21/x.jpg"),
            ("https://cf.preview.redd.it/my-title-v0-abc123.png?width=640&auto=webp&s=1", "https://i.redd.it/abc123.png"),
            ("https://thumb.wikimedia.org/wikipedia/commons/thumb/9/97/Earth.jpg/500px-Earth.jpg?utm=1", "https://upload.wikimedia.org/wikipedia/commons/9/97/Earth.jpg"),
            ("https://blog.test/wp-content/uploads/holiday-1024x683.jpg", "https://blog.test/wp-content/uploads/holiday.jpg"),
            ("https://images.unsplash.com/photo-1?ixlib=rb-4&w=1080&q=80", "https://images.unsplash.com/photo-1"),
            ("https://i.imgur.com/abcdefgh.jpg", "https://i.imgur.com/abcdefg.jpg"),
            ("https://i.imgur.com/abcdefg.jpg", None),
            ("https://cdn.test/photo.jpg?w=300&token=secret", None),
        ):
            with self.subTest(small):
                self.assertEqual(photos.full_versions(small)[:1], [full] if full else [])

    def test_instagram_says_in_the_address_how_large_a_version_is(self) -> None:
        base = "https://scontent.cdninstagram.com/v/1_n.jpg?stp="
        versions = [{"url": base + wish} for wish in ("c0.180.1440.1440a_dst-jpg_e35_s150x150_tt6", "dst-jpg_e35_p1080x1080_tt6", "dst-jpg_e35_tt6", "dst-jpg_e35_s640x640_tt6", "c0.180.1440.1440a_dst-jpg_e35_tt6")]
        photo = photos.from_versions(versions)
        self.assertEqual((photo.url, photo.preview), (base + "dst-jpg_e35_tt6", base + "dst-jpg_e35_s640x640_tt6"))
        self.assertEqual(formats.largest_thumbnail({"thumbnails": versions}), base + "dst-jpg_e35_tt6")

    def test_stated_sizes_decide_where_there_are_any(self) -> None:
        photo = photos.from_versions([{"url": "https://a.test/s.jpg", "width": 320, "height": 200}, {"url": "https://a.test/l.jpg", "width": 1600, "height": 1000}, {"url": "https://a.test/m.jpg", "width": 800, "height": 500}])
        self.assertEqual((photo.url, photo.dimensions, photo.preview, photo.others), ("https://a.test/l.jpg", "1600 \u00d7 1000", "https://a.test/s.jpg", ("https://a.test/m.jpg", "https://a.test/s.jpg")))
        self.assertIsNone(photos.from_versions([{"url": ""}]))


class LookingTests(SiteTestCase):
    def setUp(self) -> None:
        super().setUp()
        from urllib.request import Request, urlopen

        self.asked: list[str] = []

        def send(address: str, headers: dict[str, str]):
            self.asked.append(address.rsplit("/", 1)[-1])
            return urlopen(Request(address, headers=headers), timeout=5)

        self.send = send

    def test_a_larger_version_is_used_when_the_server_has_it(self) -> None:
        (media_folder() / "trip.jpg").write_bytes((media_folder() / "photo-1.jpg").read_bytes())
        (media_folder() / "trip-320x240.jpg").write_bytes((media_folder() / "photo-1-small.jpg").read_bytes())
        photo = photos.look(Photo(f"{SiteIE.base}/trip-320x240.jpg", width=320, height=240), self.send)
        self.assertEqual((photo.url.rsplit("/", 1)[-1], photo.dimensions, photo.extension), ("trip.jpg", "1200 \u00d7 900", ".jpg"))
        self.assertEqual(photo.size, (media_folder() / "photo-1.jpg").stat().st_size)
        self.assertEqual(self.asked, ["trip.jpg"], "nothing can be larger than that")

    def test_the_known_version_is_used_when_there_is_no_larger_one(self) -> None:
        (media_folder() / "alone-320x240.jpg").write_bytes((media_folder() / "photo-1-small.jpg").read_bytes())
        photo = photos.look(Photo(f"{SiteIE.base}/alone-320x240.jpg"), self.send)
        self.assertEqual((photo.url.rsplit("/", 1)[-1], photo.dimensions), ("alone-320x240.jpg", "320 \u00d7 240"))
        self.assertEqual(self.asked, ["alone.jpg", "alone-320x240.jpg"])

    def test_another_address_helps_out(self) -> None:
        photo = photos.look(Photo(f"{SiteIE.base}/gone.jpg", others=(f"{SiteIE.base}/photo-2.jpg",)), self.send)
        self.assertEqual((photo.url.rsplit("/", 1)[-1], photo.dimensions), ("photo-2.jpg", "900 \u00d7 1200"))

    def test_a_photo_behind_long_notes_is_measured_all_the_same(self) -> None:
        payload = (media_folder() / "photo-1.jpg").read_bytes()
        notes = b"".join(b"\xff\xed" + struct.pack(">H", 60_002) + b"x" * 60_000 for _ in range(2))
        (media_folder() / "noted.jpg").write_bytes(payload[:2] + notes + payload[2:])
        self.assertEqual(photos.look(Photo(f"{SiteIE.base}/noted.jpg"), self.send).dimensions, "1200 \u00d7 900")


class PageTests(unittest.TestCase):
    ADDRESS = "https://news.test/2026/trip.html"

    def found(self, body: str, address: str = ADDRESS) -> list[str]:
        return [photo.url.rsplit("/", 1)[-1] for photo in photos.on_page(body, address)[0]]

    def test_the_photos_of_an_article_are_found_in_order(self) -> None:
        page = """
            <meta property="og:image" content="https://news.test/img/pyramids-at-dawn-600x315.jpg">
            <img src="/img/site-logo.png" width="900"><img src="/img/avatar-7.jpg" width="640">
            <img src="/img/pyramids-at-dawn-1024x683.jpg" width="1024" alt="The pyramids &amp; the sky">
            <picture><source srcset="/img/nile-by-night-800.webp 800w, /img/nile-by-night-1600.webp 1600w"><img src="/img/nile-by-night-800.jpg" width="800"></picture>
            <a href="/img/cairo-tower-original.jpg"><img src="/img/tower-small.jpg" width="500"></a>
            <img src="/img/tiny.jpg" width="80">
            <footer><img src="/img/another-story.jpg" width="900"></footer>
        """
        self.assertEqual(self.found(page), ["pyramids-at-dawn-1024x683.jpg", "nile-by-night-1600.webp", "cairo-tower-original.jpg"])
        first, _, third = photos.on_page(page, self.ADDRESS)[0]
        self.assertEqual((first.name, third.preview), ("The pyramids & the sky", "https://news.test/img/tower-small.jpg"))

    def test_addresses_with_commas_are_not_torn_apart(self) -> None:
        page = '<img src="a.jpg" srcset="https://cdn.test/f/w_600,h_400,q_75/harbour-in-the-morning.jpg 600w, https://cdn.test/f/w_1400,h_900,q_75/harbour-in-the-morning.jpg 1400w">'
        self.assertEqual([photo.url for photo in photos.on_page(page, self.ADDRESS)[0]], ["https://cdn.test/f/w_1400,h_900,q_75/harbour-in-the-morning.jpg"])

    def test_two_photos_with_numbers_from_a_camera_stay_two(self) -> None:
        page = "".join(f'<img src="/img/IMG_{number}.jpg" width="1200">' for number in (1023, 1024, 1080))
        self.assertEqual(len(self.found(page)), 3)

    def test_a_page_about_one_photo_leaves_out_the_ones_like_it(self) -> None:
        page = '<meta property="og:image" content="https://images.pexels.com/photos/11/rocks.jpg?w=1200">' + "".join(f'<img src="https://images.pexels.com/photos/{number}/other-{number}.jpg" width="900">' for number in range(20, 26))
        self.assertEqual(self.found(page, "https://www.pexels.com/photo/rocks-11/"), ["rocks.jpg?w=1200"])
        self.assertEqual(len(self.found(page)), 6)

    def test_the_page_of_a_file_on_wikipedia_leads_to_the_original(self) -> None:
        page = '<div class="fullImageLink" id="file"><a href="https://upload.wikimedia.org/wikipedia/commons/9/97/Earth.jpg?utm=1"><img alt="File:Earth.jpg" src="https://thumb.wikimedia.org/x/1280px-Earth.jpg"></a></div><img src="/other.jpg" width="900">'
        sure, _ = photos.on_page(page, "https://commons.wikimedia.org/wiki/File:Earth.jpg")
        self.assertEqual([(photo.url, photo.preview) for photo in sure], [("https://upload.wikimedia.org/wikipedia/commons/9/97/Earth.jpg", "https://thumb.wikimedia.org/x/1280px-Earth.jpg")])

    def test_pictures_without_a_stated_size_are_only_a_guess(self) -> None:
        sure, unsure = photos.on_page('<img src="/a/holiday-photo.jpg"><video><source src="/a/clip.mp4"></video>', self.ADDRESS)
        self.assertEqual((sure, [photo.url for photo in unsure]), ([], ["https://news.test/a/holiday-photo.jpg"]))


class ReadingTests(SiteTestCase):
    def setUp(self) -> None:
        super().setUp()
        loaded = ytdlp._import()
        for patcher in (mock.patch.object(ytdlp, "load", lambda: loaded), mock.patch.object(pages, "SMALLEST_FILE", 1_000)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self, name: str, body: str) -> str:
        (media_folder() / f"{name}.html").write_text(f"<html><head><title>{name}</title></head><body>{body}</body></html>", encoding="utf-8")
        return f"{SiteIE.base}/{name}.html"

    def test_a_page_without_a_video_offers_its_photos(self) -> None:
        info = self.engine.inspect(self.page("walk", '<img src="photo-1.jpg" width="1200"><img src="photo-2.jpg" width="900"><img src="cover.jpg" width="60">'))
        self.assertEqual((info.natural_mode, [photo.url.rsplit("/", 1)[-1] for photo in info.photos]), (DownloadMode.PHOTOS, ["photo-1.jpg", "photo-2.jpg"]))

    def test_small_pictures_nobody_measured_are_left_out(self) -> None:
        info = self.engine.inspect(self.page("plain-photos", '<img src="photo-2.jpg"><img src="photo-6.bmp">'))
        self.assertEqual([photo.dimensions for photo in info.photos], ["900 \u00d7 1200"])

    def test_a_page_with_a_video_offers_its_photos_on_the_side(self) -> None:
        info = self.engine.inspect(self.page("video-and-photos", f'<script>play("{SiteIE.base}/full.mp4")</script><img src="photo-1.jpg" width="1200"><img src="photo-2.jpg" width="900">'))
        self.assertEqual((info.natural_mode, len(info.photos)), (DownloadMode.VIDEO, 2))

    def test_a_page_with_a_recording_is_about_the_recording(self) -> None:
        info = self.engine.inspect(self.page("episode-and-photos", f'<div data-play=\'{{"audioUrl":"{SiteIE.base}/sound.m4a?d=6"}}\'></div><img src="photo-1.jpg" width="1200"><img src="photo-2.jpg" width="900">'))
        self.assertEqual((info.natural_mode, info.only_photos, len(info.photos)), (DownloadMode.AUDIO, False, 2))

    def test_a_poster_is_not_offered_instead_of_the_video(self) -> None:
        poster = f'<meta property="og:image" content="{SiteIE.base}/photo-1.jpg"><video data-player="locked"></video>'
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(self.page("locked-player", poster))
        self.assertEqual(caught.exception.code, "unsupported_url")
        info = self.engine.inspect(self.page("locked-story", poster + '<img src="photo-2.jpg" width="900"><img src="photo-3.png" width="800">'))
        self.assertEqual(len(info.photos), 2)
        self.assertIn("could not be read", info.note)
        self.assertEqual(self.engine.inspect(self.page("just-a-photo", poster.split("<video")[0])).note, "")

    def test_music_under_a_slideshow_leaves_it_a_slideshow(self) -> None:
        raw = {"id": "x", "title": "Slides", "photos": [{"url": "https://a.test/1.jpg"}], "formats": [{"url": "https://a.test/m.mp3", "format_id": "sound", "ext": "mp3", "vcodec": "none"}]}
        info = self.engine._describe_video(raw, "https://a.test/x", ())
        self.assertEqual((info.natural_mode, info.only_photos, info.audio_available), (DownloadMode.PHOTOS, True, True))

    def test_photos_do_not_stand_in_for_a_video_that_was_out_of_reach(self) -> None:
        address = self.page("out-of-reach", '<script>play("http://127.0.0.1:9/clip.mp4")</script><img src="photo-1.jpg" width="1200"><img src="photo-2.jpg" width="900">')
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(address)
        self.assertEqual(caught.exception.code, "network_failure")

    def test_a_link_straight_to_a_picture_is_one_photo(self) -> None:
        info = self.engine.inspect(f"{SiteIE.base}/photo-4.webp")
        self.assertEqual((info.title, info.natural_mode, info.photos[0].dimensions, info.photos[0].extension), ("photo-4", DownloadMode.PHOTOS, "640 \u00d7 480", ".webp"))

    def test_what_only_looks_like_a_picture_is_read_as_a_page(self) -> None:
        (media_folder() / "gallery.jpg").write_text(f'<title>Gallery</title><img src="{SiteIE.base}/photo-1.jpg" width="1200">', encoding="utf-8")
        self.site.instead = {"/gallery.jpg": "gallery-page.html"}
        (media_folder() / "gallery-page.html").write_text('<title>Gallery</title><img src="photo-1.jpg" width="1200"><img src="photo-3.png" width="800">', encoding="utf-8")
        self.assertEqual(len(self.engine.inspect(f"{SiteIE.base}/gallery.jpg").photos), 2)

    def test_a_short_link_is_read_as_what_it_leads_to(self) -> None:
        self.site.moved = {"/go/1": f"{SiteIE.base}/photo-1.jpg", "/go/2": f"{SiteIE.base}/"}
        with mock.patch.object(links, "is_short", lambda url: "/go/" in url):
            info = self.engine.inspect(f"{SiteIE.base}/go/1")
            self.assertEqual((info.title, info.normalized_url), ("photo-1", f"{SiteIE.base}/photo-1.jpg"))
            for number in (2, 3):
                with self.subTest(number), self.assertRaises(AppError) as caught:
                    self.engine.inspect(f"{SiteIE.base}/go/{number}")
                self.assertEqual(caught.exception.code, "not_found")

    def test_a_site_that_calls_a_picture_a_video_is_understood(self) -> None:
        info = self.engine._describe_video({"id": "x", "title": "Earth", "ext": "jpg", "url": "https://a.test/earth.jpg", "width": 3000, "height": 3002, "filesize": 5}, "https://a.test/x", ())
        self.assertEqual((info.natural_mode, info.photos[0].dimensions), (DownloadMode.PHOTOS, "3000 \u00d7 3002"))

    def test_an_instagram_post_keeps_photos_and_videos_apart(self) -> None:
        still = {"id": "a", "extractor_key": "Instagram", "formats": [], "thumbnails": [{"url": "https://cdn.test/still.jpg?stp=dst-jpg_e35_tt6"}]}
        clip = {"id": "b", "title": "Video by nasa", "extractor_key": "Instagram", "formats": [{"format_id": "0", "url": "https://cdn.test/v.mp4", "ext": "mp4", "height": 1080, "width": 1080}]}
        post = {"_type": "playlist", "id": "post", "title": "Post by nasa", "channel": "nasa"}
        address = "https://www.instagram.com/p/x/"
        album = self.engine._describe({**post, "entries": [still, still]}, address, ())
        self.assertEqual((album.title, len(album.photos), album.natural_mode), ("Post by nasa", 2, DownloadMode.PHOTOS))
        one = self.engine._describe({**post, "entries": [still, clip, still]}, address, ())
        self.assertEqual((one.entry_index, len(one.photos), one.natural_mode), (2, 2, DownloadMode.VIDEO))
        several = self.engine._describe({**post, "entries": [clip, still, clip]}, address, ())
        self.assertIsInstance(several, PlaylistInfo)
        self.assertEqual(([video.entry_index for video in several.videos], len(several.photos), several.album.only_photos), ([1, 3], 1, True))
        self.assertEqual([video.title for video in several.videos], ["Video by nasa (1)", "Video by nasa (2)"])


class RouteTests(unittest.TestCase):
    """The ways in to big sites, with their answers written down."""

    def read(self, method: str, address: str, *answers: str, **sites: object) -> dict:
        reader = pages.make_extractor()()
        reader.set_downloader(mock.Mock(get_info_extractor=lambda name: sites[name]))
        waiting = iter(answers)
        with mock.patch.object(reader, "_open", lambda *_, **__: (next(waiting), address, None)):
            return getattr(reader, method)(address, pages.re.match(pages.ROUTES[method], address))

    def test_photos_on_x_are_asked_for_at_their_full_size(self) -> None:
        photo = {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/A.jpg", "original_info": {"width": 4096, "height": 2731}}
        site = mock.Mock(**{"_extract_status.return_value": {"full_text": "Sunset https://t.co/a", "user": {"name": "Mona"}, "extended_entities": {"media": [photo, photo]}}})
        post = self.read("_x", "https://x.com/mona/status/12", Twitter=site)
        self.assertEqual((post["title"], [item["url"] for item in post["photos"]]), ("Mona - Sunset", ["https://pbs.twimg.com/media/A?format=jpg&name=orig"] * 2))
        site.extract.assert_not_called()

    def test_a_post_on_x_with_both_is_only_asked_for_once(self) -> None:
        photo = {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/A.jpg"}
        status = {"user": {}, "extended_entities": {"media": [photo, {"type": "video"}]}}

        class Site:
            asked = 0

            def _extract_status(self, post_id: str) -> dict:
                Site.asked += 1
                return status

            def extract(self, address: str) -> dict:
                self._extract_status("12")
                return {"formats": ["one"], "address": address}

        site = Site()
        post = self.read("_x", "https://x.com/mona/status/12/photo/1", Twitter=site)
        self.assertEqual((Site.asked, post["formats"], post["address"], len(post["photos"])), (1, ["one"], "https://x.com/mona/status/12", 1))
        self.assertNotIn("_extract_status", vars(site))

    def test_a_gallery_on_reddit(self) -> None:
        page = '<h1>Trip</h1>' + "".join(f'<img src="https://cf.preview.redd.it/trip-v0-{name}.jpg?width=640&amp;s=1"><img src="https://cf.preview.redd.it/trip-v0-{name}.jpg?width=1080&amp;s=2">' for name in ("aaa111", "bbb222"))
        post = self.read("_reddit", "https://www.reddit.com/r/travel/comments/x1/trip/", page)
        self.assertEqual((post["title"], [photos.full_versions(item["url"])[0] for item in post["photos"]]), ("Trip", ["https://i.redd.it/aaa111.jpg", "https://i.redd.it/bbb222.jpg"]))

    def test_an_artwork_on_artstation(self) -> None:
        project = {"title": "Rain", "user": {"full_name": "Sung"}, "assets": [{"has_image": True, "image_url": "https://cdna.artstation.com/p/1/large/rain.jpg?1", "width": 1920, "height": 1080}, {"has_image": False}]}
        post = self.read("_artstation", "https://www.artstation.com/artwork/LQVJr", json.dumps(project))
        self.assertEqual((post["uploader"], len(post["photos"]), post["photos"][0]["preview"]), ("Sung", 1, "https://cdna.artstation.com/p/1/small/rain.jpg?1"))

    def test_the_sizes_of_a_photo_on_flickr(self) -> None:
        sizes = ",".join(f'{{"displayUrl":"\\/\\/live.staticflickr.com\\/7463\\/160_ab{letter}.jpg","width":{width},"height":{width // 2}}}' for letter, width in (("_s", 75), ("_n", 320), ("_b", 1024)))
        post = self.read("_flickr", "https://www.flickr.com/photos/someone/160", f"<title>Gate</title>[{sizes}]")
        self.assertEqual((post["photos"][0]["url"], post["photos"][0]["width"], post["photos"][0]["preview"]), ("https://live.staticflickr.com/7463/160_ab_b.jpg", 1024, "https://live.staticflickr.com/7463/160_ab_n.jpg"))

    @staticmethod
    def facebook(*nodes: dict, own: str = "") -> str:
        head = f'<title>Facebook</title><meta property="og:url" content="https://www.facebook.com/NASA/posts/{own}/" />' if own else "<title>Facebook</title>"
        return head + "".join(f'<script type="application/json" data-sjs>{json.dumps({"require": [["x", [node]]]})}</script>' for node in nodes)

    @staticmethod
    def facebook_photo(name: str, width: int = 512, key: str = "photo_image") -> dict:
        return {"__typename": "Photo", "id": name, key: {"uri": f"https://scontent.fna.fbcdn.net/v/{name}_n.jpg?stp=dst-jpg_tt6&cstp=mx2048x1250&ctp=s{width}x{width}&oh=1", "width": width, "height": width}}

    def test_a_photo_on_facebook(self) -> None:
        page = self.facebook({"currMedia": {**self.facebook_photo("1000001", 2048, "image"), "owner": {"name": "Mona"}}}, {"nextMedia": self.facebook_photo("1000002", 2048, "image")}, {"__typename": "Photo", "id": "1000001", "message": {"text": "Sunset\nin Cairo"}})
        post = self.read("_facebook", "https://www.facebook.com/photo/?fbid=1000001&set=a.5", page)
        self.assertEqual((post["title"], [(item["width"], item["height"]) for item in post["photos"]]), ("Mona - Sunset in Cairo", [(2048, 2048)]))

    def test_a_post_on_facebook_without_the_posts_around_it(self) -> None:
        story = {
            "post_id": "1720326", "message": {"text": "Snapshots"}, "actors": [{"name": "NASA"}], "attachments": [{"media": self.facebook_photo("1000001")}, {"media": self.facebook_photo("1000002")}],
            "feedback": {"comments": [{"attachments": [{"media": self.facebook_photo("1000003")}]}]},
        }
        page = self.facebook({"data": {"node_v2": story}}, {"recent_posts": [{"post_id": "999999", "attachments": [{"media": self.facebook_photo("1000004")}]}]}, own="1720326")
        post = self.read("_facebook", "https://www.facebook.com/NASA/posts/pfbid0abc", page)
        self.assertEqual((post["title"], len(post["photos"]), post["id"]), ("NASA - Snapshots", 2, "1720326"))
        # The page only links to small versions; the address without its limit is the large one.
        self.assertEqual(photos.full_versions(post["photos"][0]["url"]), ["https://scontent.fna.fbcdn.net/v/1000001_n.jpg?stp=dst-jpg_tt6&cstp=mx2048x1250&oh=1"])

    def test_a_post_on_facebook_that_shares_a_video(self) -> None:
        shared = {"post_id": "148550", "attachments": [{"media": {"__typename": "Video", "id": "1532221"}}]}
        page = self.facebook({"node_v2": {"content": {"story": {"attached_story": shared}}}}, {"recent_posts": [{"post_id": "999999", "attachments": [{"media": self.facebook_photo("1000004")}]}]}, own="172902")
        self.assertEqual(self.read("_facebook", "https://www.facebook.com/NASA/posts/pfbid0abc", page)["url"], "https://www.facebook.com/watch/?v=1532221")

    def test_facebook_is_asked_again_when_its_page_comes_empty(self) -> None:
        full = self.facebook({"currMedia": self.facebook_photo("1000001", 2048, "image")})
        self.assertEqual(len(self.read("_facebook", "https://www.facebook.com/photo/?fbid=1000001", self.facebook(), full)["photos"]), 1)
        with self.assertRaisesRegex(Exception, "registered users"):
            self.read("_facebook", "https://www.facebook.com/photo/?fbid=1000001", *[self.facebook()] * 3)

    def test_a_post_without_anything_says_so(self) -> None:
        with self.assertRaisesRegex(Exception, "no video"):
            self.read("_telegram", "https://t.me/durov/43", "<p>Only words</p>")


class SavingTests(SiteTestCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(engine_module, "_keeps_photos", lambda *_: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def request(self, name: str = "album", **choices) -> DownloadRequest:
        info = self.engine.inspect(f"https://site.test/{name}")
        return DownloadRequest(info.normalized_url, self.folder, DownloadMode.PHOTOS, info, **choices)

    def names(self) -> list[str]:
        return sorted(path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file())

    def test_an_album_is_saved_in_a_folder_of_its_own(self) -> None:
        result = self.engine.download(self.request())
        self.assertEqual(self.names(), ["My album/My album 1.jpg", "My album/My album 2.jpg", "My album/My album 3.png"])
        for number, path in enumerate(result.all_paths, 1):
            original = next(media_folder().glob(f"photo-{number}.*"))
            self.assertEqual(path.read_bytes(), original.read_bytes(), "the original has to stay as it is")

    def test_one_photo_needs_no_folder(self) -> None:
        self.engine.download(self.request("photo"))
        self.engine.download(self.request("photo"))
        self.assertEqual(self.names(), ["My photo [photo].jpg", "My photo.jpg"])

    def test_the_folder_can_be_left_out(self) -> None:
        self.engine.download(self.request(photo_folder=False, photo_numbers=(0, 2)))
        self.assertEqual(self.names(), ["My album 1.jpg", "My album 2.png"])

    def test_photos_can_be_turned_into_another_format(self) -> None:
        for wanted in (PhotoFormat.JPG, PhotoFormat.PNG):
            with self.subTest(wanted):
                result = self.engine.download(self.request(photo_format=wanted))
                self.assertEqual({path.suffix for path in result.all_paths}, {f".{wanted.value}"})
                for path in result.all_paths:
                    self.assertEqual(photos.kind_of(path.read_bytes()), path.suffix)
                self.assertEqual([size_of(path) for path in result.all_paths], [(1200, 900), (900, 1200), (800, 800)])

    def test_a_photo_that_has_the_format_already_is_not_encoded_again(self) -> None:
        result = self.engine.download(self.request("photo", photo_format=PhotoFormat.JPG))
        self.assertEqual(result.path.read_bytes(), (media_folder() / "photo-1.jpg").read_bytes())

    def test_large_photos_are_made_smaller_on_request(self) -> None:
        result = self.engine.download(self.request(photo_side=1000))
        self.assertEqual([size_of(path) for path in result.all_paths], [(1000, 750), (750, 1000), (800, 800)])
        self.assertEqual(result.all_paths[2].read_bytes(), (media_folder() / "photo-3.png").read_bytes())

    def test_see_through_parts_become_white_in_a_jpeg(self) -> None:
        from tests.support import ffmpeg

        ffmpeg("-f", "lavfi", "-i", "color=c=black@0.0:size=500x500,format=rgba", "-frames:v", "1", str(media_folder() / "clear.png"))
        self.site.instead = {"/photo-1.jpg": "clear.png"}
        path = self.engine.download(self.request("photo", photo_format=PhotoFormat.JPG)).path
        raw = media_folder() / "clear.rgb"
        ffmpeg("-i", str(path), "-pix_fmt", "rgb24", "-f", "rawvideo", str(raw))
        self.assertGreater(min(raw.read_bytes()[:3000]), 245)

    def test_a_photo_that_is_gone_does_not_cost_the_others(self) -> None:
        request = self.request()
        self.site.refusals = {"/photo-2.jpg": [404, 99]}
        result = self.engine.download(request)
        self.assertEqual((len(result.all_paths), result.warning.split(".")[0]), (2, "2 of 3 photos were saved"))

    def test_addresses_that_expired_are_read_again(self) -> None:
        request = self.request()
        request = replace(request, info=replace(request.info, photos=tuple(replace(photo, url=photo.url.replace("photo-", "expired-")) for photo in request.info.photos)))
        SiteIE.reads = []
        result = self.engine.download(request)
        self.assertEqual((len(result.all_paths), result.warning, SiteIE.reads), (3, "", ["album"]))

    def test_an_answer_that_is_no_picture_is_refused(self) -> None:
        self.site.instead = {"/photo-1.jpg": "en.vtt"}
        with self.assertRaises(AppError):
            self.engine.download(self.request("photo"))
        self.assertEqual(self.names(), [])
        self.assertEqual([path for path in self.folder.iterdir() if path.name != ".clipdock-parts"], [], "no empty folder is left")

    def test_photos_of_an_album_arrive_side_by_side(self) -> None:
        request = self.request()
        self.site.delay = 0.5
        begun = time.monotonic()
        self.engine.download(request)
        self.assertLess(time.monotonic() - begun, 6 * 0.5, "two requests for each of three photos, one after another")

    def test_a_stopped_album_goes_on_where_it_was(self) -> None:
        request = self.request()
        record = record_for(request)
        saved = []

        def progress(event) -> None:
            if event.item is not None:
                saved.append(event.item)
                record.note_item(event.item.video_id, event.item.title, event.item.state, event.item.path)

        with self.assertRaises(CancelledError):
            self.engine.download(request, progress=progress, cancel_check=lambda: len(saved) >= 2)
        self.assertEqual(len(self.names()), 2)
        missing = next(name for number, name in enumerate(("/photo-1.jpg", "/photo-2.jpg", "/photo-3.png")) if number not in {int(item.video_id) for item in saved})
        self.site.served.clear()
        self.engine.download(request_from(record))
        self.assertEqual(self.names(), ["My album/My album 1.jpg", "My album/My album 2.jpg", "My album/My album 3.png"])
        self.assertEqual({path for path in self.site.served if path.startswith("/photo")}, {missing})

    def test_the_bar_only_moves_forward(self) -> None:
        seen = []
        self.engine.download(self.request(), progress=lambda event: event.percent is not None and seen.append(event.percent))
        self.assertEqual((seen, seen[-1]), (sorted(seen), 100.0))

    def test_a_batch_saves_the_photos_of_a_post_without_a_video(self) -> None:
        self.engine.download(LinkDownloadRequest("https://site.test/album", self.folder, DownloadMode.VIDEO))
        self.assertEqual(len(self.names()), 3)

    def test_the_photos_next_to_videos_can_be_saved_too(self) -> None:
        for name in ("both", "mixed"):
            with self.subTest(name):
                result = self.engine.download(LinkDownloadRequest(f"https://site.test/{name}", self.folder, DownloadMode.PHOTOS))
                self.assertEqual(len(result.all_paths), 3)

    def test_sizes_are_known_before_saving(self) -> None:
        info = self.engine.inspect("https://site.test/album")
        self.assertTrue(self.engine.lacks_sizes(info))
        better = self.engine.complete(info)
        self.assertEqual([photo.dimensions for photo in better.photos], ["1200 \u00d7 900", "900 \u00d7 1200", "800 \u00d7 800"])
        self.assertTrue(all(photo.size for photo in better.photos))
        self.assertFalse(self.engine.lacks_sizes(better))


class RememberingTests(unittest.TestCase):
    INFO = VideoInfo("a", "Trip", photos=tuple(Photo(f"https://a.test/{number}.jpg") for number in range(5)), normalized_url="https://a.test/trip")

    def test_the_choices_survive_a_restart(self) -> None:
        request = DownloadRequest("https://a.test/trip", Path("C:/Photos"), DownloadMode.PHOTOS, self.INFO, photo_numbers=(1, 3), photo_format=PhotoFormat.PNG, photo_side=2048, photo_folder=False)
        record = history.Record(**json.loads(json.dumps(record_for(request).__dict__)))
        self.assertEqual((record.total, record.detail), (2, "Photos, PNG, up to 2048 px"))
        rebuilt = request_from(record)
        self.assertEqual((rebuilt.media, rebuilt.photo_numbers, rebuilt.photo_format, rebuilt.photo_side, rebuilt.photo_folder), (DownloadMode.PHOTOS, (1, 3), PhotoFormat.PNG, 2048, False))
        self.assertEqual(record_for(replace(request, photo_numbers=None)).total, 5)

    def test_downloading_again_means_all_of_it(self) -> None:
        record = record_for(DownloadRequest("https://a.test/trip", Path("."), DownloadMode.PHOTOS, self.INFO))
        record.note_item("0", "Trip 1", "saved", Path(__file__))
        self.assertEqual(request_from(record).saved_photos, ((0, __file__),))
        self.assertEqual(request_from(record, everything=True).saved_photos, ())


if __name__ == "__main__":
    unittest.main()
