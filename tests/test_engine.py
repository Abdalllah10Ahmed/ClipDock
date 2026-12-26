from __future__ import annotations

import json
import math
import re
import threading
import time
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from unittest import mock

from tests.support import FFMPEG, SiteIE, SiteTestCase, ffmpeg, media_folder, streams
from youtube_downloader.core import clips, history, staging
from youtube_downloader.core import engine as engine_module
from youtube_downloader.core.engine import Engine
from youtube_downloader.core.errors import AppError, CancelledError
from youtube_downloader.core.progress import ProgressRelay
from youtube_downloader.core.models import (
    DownloadMode, DownloadRequest, LinkDownloadRequest, PlaylistDownloadRequest, PlaylistInfo, PlaylistMedia, PlaylistQuality,
    SubtitleFormat, SubtitleSource, Trim, VideoInfo,
)


def site(name: str) -> str:
    return f"https://site.test/{name}"


class ReadingTests(SiteTestCase):
    def test_a_link_says_what_it_is(self) -> None:
        for name, kind, mode in (("one", VideoInfo, DownloadMode.VIDEO), ("song", VideoInfo, DownloadMode.AUDIO), ("list", PlaylistInfo, None), ("wrapped", VideoInfo, DownloadMode.VIDEO)):
            with self.subTest(name):
                info = self.engine.inspect(site(name))
                self.assertIsInstance(info, kind)
                if mode:
                    self.assertIs(info.natural_mode, mode)

    def test_a_private_video_does_not_break_its_playlist(self) -> None:
        info = self.engine.inspect(site("list"))
        self.assertEqual([video.video_id for video in info.selectable_videos], ["one", "private", "hidden", "two"])
        self.assertEqual([video.unavailable_reason for video in info.videos if not video.selectable], ["Private video"])

    def test_a_playlist_is_listed_without_opening_its_videos(self) -> None:
        self.engine.inspect(site("list"))
        self.assertEqual(SiteIE.reads, ["list"])

    def test_unlisted_videos_can_be_chosen(self) -> None:
        hidden = next(video for video in self.engine.inspect(site("list")).videos if video.video_id == "hidden")
        self.assertTrue(hidden.selectable)

    def test_streams_without_a_stated_size_are_still_offered(self) -> None:
        info = self.engine.inspect(site("plain"))
        self.assertEqual([quality.resolution_label for quality in info.qualities], ["Original quality"])

    def test_a_site_that_changed_offers_an_engine_update(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(site("broken"))
        self.assertEqual((caught.exception.code, caught.exception.action), ("extractor_changed", "update_engine"))

    def test_a_crash_in_the_code_for_a_site_counts_as_a_changed_site(self) -> None:
        def crash(ie, url: str) -> dict:
            return {}["missing"]

        # Made to look like a part of yt-dlp.
        code = type(crash)(crash.__code__, {"__name__": "yt_dlp.extractor.sample", "__builtins__": __builtins__})
        with mock.patch.object(SiteIE, "_real_extract", code), self.assertRaises(AppError) as caught:
            self.engine.inspect(site("one"))
        self.assertEqual(caught.exception.code, "extractor_changed")

    def test_an_empty_post_is_explained(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(site("nothing"))
        self.assertEqual(caught.exception.code, "no_media")

    def test_copy_protected_services_are_refused_without_a_request(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.engine.inspect("https://www.netflix.com/watch/81234567")
        self.assertIn("Netflix", caught.exception.message)
        self.assertEqual(SiteIE.reads, [])

    def test_nobodys_login_is_ever_used(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.engine.inspect(site("private"))
        self.assertEqual((caught.exception.code, caught.exception.action), ("private", ""))
        for via in ((), ("quick",), ("impersonate",), ("impersonate", "page")):
            self.assertFalse({"cookiefile", "cookiesfrombrowser", "username", "password", "usenetrc"} & self.engine._options(ProgressRelay(None, None), via).keys())


class SavingTests(SiteTestCase):
    def save(self, name: str, mode: DownloadMode = DownloadMode.VIDEO, **choices):
        choices.setdefault("audio_bitrate", 128 if mode is DownloadMode.AUDIO else None)
        return self.engine.download(LinkDownloadRequest(site(name), self.folder, mode, **choices))

    def test_separate_picture_and_sound_become_one_file(self) -> None:
        path = self.save("one").path
        self.assertEqual(path.name, "Clip one.mp4")
        self.assertIn("Video: h264", streams(path))
        self.assertIn("Audio: aac", streams(path))
        self.assertEqual(self.leftovers(), [])

    def test_a_video_that_cannot_go_in_an_mp4_is_converted(self) -> None:
        details = streams(self.save("webm").path)
        self.assertIn("Video: h264", details)
        self.assertIn("Audio: aac", details)

    def test_a_silent_stream_is_not_offered_when_its_sound_cannot_be_added(self) -> None:
        self.assertIn("Audio:", streams(self.save("nosound").path))

    def test_music_gets_its_tags_and_cover(self) -> None:
        path = self.save("song", DownloadMode.AUDIO).path
        details = streams(path)
        self.assertEqual(self.files(), ["Clip song.mp3"])
        for expected in ("Audio: mp3", "Clip song", "Tester", "Video: mjpeg"):
            self.assertIn(expected, details)

    def test_a_missing_cover_does_not_cost_the_song(self) -> None:
        self.site.refusals = {"/cover.jpg": [404, 99]}
        self.assertEqual(self.save("song", DownloadMode.AUDIO).path.name, "Clip song.mp3")
        self.assertEqual(self.files(), ["Clip song.mp3"])

    def test_a_picture_with_the_wrong_name_is_still_a_cover(self) -> None:
        self.site.instead = {"/cover.jpg": "cover.png"}
        self.assertIn("Video: mjpeg", streams(self.save("song", DownloadMode.AUDIO).path))

    def test_a_broken_cover_does_not_cost_the_song(self) -> None:
        self.site.instead = {"/cover.jpg": "en.vtt"}
        path = self.save("song", DownloadMode.AUDIO).path
        self.assertNotIn("Video:", streams(path))
        self.assertEqual(self.files(), ["Clip song.mp3"])

    def test_the_chosen_language_is_added_beside_the_original(self) -> None:
        details = streams(self.save("dubbed", audio_track_id="dub").path)
        self.assertEqual(details.count("Audio: aac"), 2)
        self.assertIn("es", details)

    def test_not_adding_the_chosen_language_still_leaves_sound(self) -> None:
        details = streams(self.save("dubbed", audio_track_id="dub", merge_audio_track=False).path)
        self.assertEqual(details.count("Audio: aac"), 1)

    def test_a_clip_has_the_length_that_was_asked_for(self) -> None:
        for name, mode in (("one", DownloadMode.VIDEO), ("song", DownloadMode.AUDIO)):
            with self.subTest(name):
                path = self.save(name, mode, trim=Trim(1.3, 3.3)).path
                self.assertIn("(0m01s-0m03s)", path.name)
                self.assertRegex(streams(path), r"Duration: 00:00:0(1\.9|2\.0)")

    def test_a_clip_still_works_where_only_whole_files_are_given_out(self) -> None:
        self.site.parts = False
        for name, mode in (("one", DownloadMode.VIDEO), ("webm", DownloadMode.VIDEO), ("song", DownloadMode.AUDIO)):
            with self.subTest(name):
                path = self.save(name, mode, trim=Trim(1.3, 3.3)).path
                details = streams(path)
                self.assertRegex(details, r"Duration: 00:00:0(1\.9|2\.0)")
                self.assertIn("Audio: mp3" if mode is DownloadMode.AUDIO else "Audio: aac", details)
        self.assertEqual(self.leftovers(), [])

    def test_a_clip_that_cannot_be_fetched_is_cut_from_the_whole_file(self) -> None:
        with mock.patch.object(clips, "save", side_effect=clips.NotCuttable("no")):
            for name, mode in (("one", DownloadMode.VIDEO), ("webm", DownloadMode.VIDEO), ("song", DownloadMode.AUDIO)):
                with self.subTest(name):
                    details = streams(self.save(name, mode, trim=Trim(1.3, 3.3)).path)
                    self.assertRegex(details, r"Duration: 00:00:0(1\.9|2\.0)")
                    self.assertIn("Audio: mp3" if mode is DownloadMode.AUDIO else "Audio: aac", details)
        self.assertEqual(self.leftovers(), [])

    def test_a_clip_that_lost_its_sound_is_made_another_way(self) -> None:
        # Fetching a part gives the picture alone; the whole file has both.
        with mock.patch("youtube_downloader.core.formats.video_selector", side_effect=lambda *_, lean=False, **__: "v" if lean else "v+a"):
            path = self.save("one", trim=Trim(1, 3)).path
        self.assertIn("Audio: aac", streams(path))
        self.assertRegex(streams(path), r"Duration: 00:00:0(1\.9|2\.0)")

    def test_a_clip_must_end_after_it_starts(self) -> None:
        with self.assertRaises(AppError) as caught:
            self.save("one", trim=Trim(5, 2))
        self.assertEqual(caught.exception.code, "trim_invalid")

    def test_srt_works_on_a_site_that_only_has_vtt(self) -> None:
        self.save("one", DownloadMode.SUBTITLES, subtitle_format=SubtitleFormat.SRT)
        self.assertEqual(self.files(), ["Clip one.de.srt", "Clip one.en.srt", "Clip one.fr.srt"])
        self.assertIn("00:00:00,000 --> 00:00:01,000", (self.folder / "Clip one.en.srt").read_text(encoding="utf-8"))

    def test_the_steps_after_the_download_are_named(self) -> None:
        for mode, words in ((DownloadMode.VIDEO, "Joining video and sound"), (DownloadMode.AUDIO, "Adding cover art"), (DownloadMode.SUBTITLES, "Converting subtitles")):
            with self.subTest(mode):
                heard = []
                request = LinkDownloadRequest(site("one"), self.folder, mode, audio_bitrate=128)
                self.engine.download(request, progress=lambda event: heard.append(event.message))
                self.assertIn(words, heard)

    def test_automatic_subtitles_are_a_separate_choice(self) -> None:
        self.save("one", DownloadMode.SUBTITLES, subtitle_source=SubtitleSource.AUTO, subtitle_format=SubtitleFormat.VTT)
        self.assertEqual(self.files(), ["Clip one.en.vtt"])

    def test_a_rate_limited_caption_run_continues_without_duplicates(self) -> None:
        self.site.refusals = {"/en.vtt": [429, 1]}
        result = self.save("one", DownloadMode.SUBTITLES)
        self.assertEqual(self.files(), ["Clip one.de.srt", "Clip one.en.srt", "Clip one.fr.srt"])
        self.assertEqual(result.warning, "")
        self.assertEqual(self.site.served.count("/de.vtt"), 1, "a finished language was asked for again")

    def test_captions_saved_before_a_refusal_are_kept(self) -> None:
        self.site.refusals = {"/fr.vtt": [429, 99]}
        result = self.save("one", DownloadMode.SUBTITLES)
        self.assertEqual(len(result.all_paths), 2)
        self.assertIn("2 of 3", result.warning)

    def test_a_thumbnail_is_saved_with_its_real_type(self) -> None:
        self.assertEqual(self.save("one", DownloadMode.THUMBNAIL).path.suffix, ".jpg")

    def test_an_expired_address_is_read_again(self) -> None:
        info = self.engine.inspect(site("ready"))
        self.site.refusals = {"/full.mp4": [403, 1]}
        request = DownloadRequest(info.normalized_url, self.folder, DownloadMode.VIDEO, info, info.qualities[0])
        self.assertTrue(self.engine.download(request).path.exists())
        self.assertEqual(SiteIE.reads, ["ready", "ready"])

    def test_a_video_kept_for_browsers_is_asked_for_as_one(self) -> None:
        self.site.browsers_only = True
        self.assertIn("Audio: aac", streams(self.save("ready").path))

    def test_a_server_that_stumbles_does_not_end_the_download(self) -> None:
        self.site.refusals = {"/silent.mp4": [503, 2], "/sound.m4a": [503, 1]}
        self.assertIn("Audio: aac", streams(self.save("one").path))

    def test_pressing_download_does_not_read_the_page_twice(self) -> None:
        info = self.engine.inspect(site("one"))
        self.engine.download(DownloadRequest(info.normalized_url, self.folder, DownloadMode.VIDEO, info, info.qualities[0]))
        self.assertEqual(SiteIE.reads, ["one"])


class NamingTests(SiteTestCase):
    def test_two_videos_with_one_title_get_two_files(self) -> None:
        SiteIE.titles = {"one": "Official Video [HD]", "two": "Official Video [HD]"}
        for name in ("one", "two"):
            self.engine.download(LinkDownloadRequest(site(name), self.folder))
        self.assertEqual(self.files(), ["Official Video [HD] [two].mp4", "Official Video [HD].mp4"])

    def test_the_same_holds_for_subtitles(self) -> None:
        SiteIE.titles = {"one": "Talk [Live]", "two": "Talk [Live]"}
        for name in ("one", "two"):
            self.engine.download(LinkDownloadRequest(site(name), self.folder, DownloadMode.SUBTITLES, subtitle_language="en"))
        self.assertEqual(self.files(), ["Talk [Live] [two].en.srt", "Talk [Live].en.srt"])

    def test_awkward_titles_become_usable_names(self) -> None:
        SiteIE.titles = {"one": 'What? 100% "done": a/b...'}
        path = self.engine.download(LinkDownloadRequest(site("one"), self.folder)).path
        self.assertTrue(path.exists())
        self.assertTrue(path.stem.endswith("b"))

    def test_simultaneous_downloads_never_share_a_name(self) -> None:
        SiteIE.titles = {name: "Same title" for name in ("one", "two", "three", "ready")}
        problems = []

        def save(name: str) -> None:
            try:
                self.engine.download(LinkDownloadRequest(site(name), self.folder))
            except AppError as error:
                problems.append(error)

        threads = [threading.Thread(target=save, args=(name,)) for name in SiteIE.titles]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(problems, [])
        self.assertEqual(len(self.files()), 4)

    def test_the_same_download_cannot_run_twice_at_once(self) -> None:
        info = self.engine.inspect(site("one"))
        request = DownloadRequest(info.normalized_url, self.folder, DownloadMode.VIDEO, info, info.qualities[0])
        folder = staging.work_folder(self.folder.resolve(), info.site, info.video_id, 0, *self.engine._plan(request).identity)
        staging.names.claim(folder, may_exist=True)
        self.addCleanup(staging.names.release, folder)
        with self.assertRaises(AppError) as caught:
            self.engine.download(request)
        self.assertEqual(caught.exception.code, "duplicate")


class StoppingTests(SiteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.record = history.record_for(LinkDownloadRequest(site("long"), self.folder))
        self.events: list = []

    def stop_halfway(self, enough, request=None) -> float:
        """Run a download until ``enough`` says so.  Returns how long stopping took."""

        stop, asked = threading.Event(), [0.0]

        def progress(event) -> None:
            self.events.append(event)
            if event.work and event.work not in self.record.pieces:
                self.record.pieces.append(event.work)
            if enough(event) and not stop.is_set():
                asked[0] = time.monotonic()
                stop.set()

        with self.assertRaises(CancelledError):
            self.engine.download(request or history.request_from(self.record), progress=progress, cancel_check=stop.is_set)
        return time.monotonic() - asked[0]

    def finish(self):
        self.events = []
        # Another engine, because the program may have been closed in between.
        engine = Engine(ffmpeg_path=FFMPEG)
        return engine.download(history.request_from(self.record), progress=self.events.append)

    def test_a_stopped_download_goes_on_from_the_same_byte(self) -> None:
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 1_500_000)
        self.assertEqual(self.files(), [])
        kept = staging.kept_bytes(Path(self.record.pieces[0]))
        self.assertGreater(kept, 1_400_000)
        self.site.slice_time, self.site.sent, SiteIE.reads = 0.0, Counter(), []
        path = self.finish().path
        size = sum((media_folder() / name).stat().st_size for name in ("long-picture.mp4", "long-sound.m4a"))
        self.assertLess(sum(self.site.sent.values()), size - kept + 100_000, "bytes that were already there were fetched again")
        self.assertRegex(streams(path), r"Duration: 00:00:(19\.9|20\.0)")
        self.assertEqual(self.leftovers(), [])

    def test_continuing_does_not_read_the_page_again(self) -> None:
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 500_000)
        SiteIE.reads = []
        self.site.slice_time = 0.0
        self.finish()
        self.assertEqual(SiteIE.reads, [])

    def test_links_that_expired_are_read_again_and_the_file_goes_on(self) -> None:
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 1_500_000)
        self.site.slice_time, self.site.sent, SiteIE.reads = 0.0, Counter(), []
        self.site.refusals = {"/long-picture.mp4": [403, 1]}
        self.finish()
        self.assertEqual(SiteIE.reads, ["long"])
        self.assertLess(self.site.sent["/long-picture.mp4"], (media_folder() / "long-picture.mp4").stat().st_size - 1_300_000)

    def test_the_numbers_start_where_the_download_stopped(self) -> None:
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 1_500_000)
        size = sum((media_folder() / name).stat().st_size for name in ("long-picture.mp4", "long-sound.m4a"))
        reported = [event for event in self.events if event.done]
        self.assertTrue(all(event.size == size and event.exact for event in reported))
        self.site.slice_time = 0.0
        self.finish()
        first = next(event for event in self.events if event.done)
        self.assertGreater(first.done, 1_400_000)
        self.assertAlmostEqual(first.percent, first.done / size * 100, delta=0.1)

    def test_a_file_that_had_arrived_completely_can_be_continued(self) -> None:
        # The last byte came in, and the pause came before the file was closed.
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 500_000)
        piece = next(Path(self.record.pieces[0]).glob("*.part"))
        piece.write_bytes((media_folder() / "long-picture.mp4").read_bytes())
        self.site.slice_time = 0.0
        self.assertRegex(streams(self.finish().path), r"Duration: 00:00:(19\.9|20\.0)")

    def test_a_site_that_cannot_continue_says_so_and_starts_again(self) -> None:
        self.site.slice_time = 0.01
        self.stop_halfway(lambda event: event.done > 1_500_000)
        self.site.parts, self.site.slice_time = False, 0.0
        self.assertRegex(streams(self.finish().path), r"Duration: 00:00:(19\.9|20\.0)")
        self.assertIn("restarted", [event.phase for event in self.events])

    def test_a_pause_is_quick(self) -> None:
        self.site.slice_time = 0.05
        self.assertLess(self.stop_halfway(lambda event: event.done > 300_000), 0.6)

    def test_a_download_that_is_letting_go_can_be_continued_at_once(self) -> None:
        self.site.slice_time = 0.05
        stop, started = threading.Event(), threading.Event()

        def progress(event) -> None:
            if event.work and event.work not in self.record.pieces:
                self.record.pieces.append(event.work)
            if event.done:
                started.set()

        def first() -> None:
            with self.assertRaises(CancelledError):
                self.engine.download(history.request_from(self.record), progress=progress, cancel_check=stop.is_set)

        thread = threading.Thread(target=first)
        thread.start()
        started.wait(20)
        stop.set()
        self.site.slice_time = 0.0
        self.finish()
        thread.join(20)
        self.assertEqual(self.files(), ["Clip long.mp4"])

    def test_cancelling_stops_ffmpeg_too(self) -> None:
        self.site.slice_time = 0.05
        request = LinkDownloadRequest(site("long"), self.folder, trim=Trim(3, 18))
        self.assertLess(self.stop_halfway(lambda event: event.message == clips.SAVING and event.done > 300_000, request), 3, "FFmpeg kept running after the cancel")

    def test_pieces_of_version_05_are_used(self) -> None:
        loose = self.folder / staging.STAGING_DIRNAME
        loose.mkdir(parents=True)
        content = (media_folder() / "long-picture.mp4").read_bytes()
        (loose / "Clip long.fv.mp4.part").write_bytes(content[:2_000_000])
        self.finish()
        self.assertLess(self.site.sent["/long-picture.mp4"], len(content) - 1_900_000)


class ClipTests(SiteTestCase):
    def clip(self, name: str, start: float, end: float | None, **choices):
        return self.engine.download(LinkDownloadRequest(site(name), self.folder, trim=Trim(start, end), **choices))

    def test_only_the_wanted_part_is_fetched(self) -> None:
        # At the speed of an ordinary connection.  Over a very fast one a few
        # megabytes too many cost nothing.
        self.site.slice_time = 0.05
        self.clip("long", 13, 15)
        whole = (media_folder() / "long-picture.mp4").stat().st_size
        self.assertLess(self.site.sent["/long-picture.mp4"], whole * 0.6)

    def test_a_clip_from_a_list_of_pieces(self) -> None:
        path = self.clip("list-of-pieces", 9.5, 12.5).path
        self.assertRegex(streams(path), r"Duration: 00:00:0(2\.9|3\.0)")
        self.assertIn("Audio: aac", streams(path))
        fetched = {name for name in self.site.served if name.endswith(".ts")}
        # The first two are only looked into, to learn what kind of video this is.
        self.assertLessEqual(fetched, {f"/piece{number:02d}.ts" for number in (0, 1, 4, 5, 6, 7)})

    def test_a_clip_from_separate_parts(self) -> None:
        path = self.clip("parts", 9.5, 12.5).path
        self.assertRegex(streams(path), r"Duration: 00:00:0(2\.9|3\.0)")
        self.assertIn("Audio: aac", streams(path))
        self.assertNotIn("/part09.m4s", self.site.served)

    def test_a_clip_from_the_beginning_is_not_encoded_again(self) -> None:
        with mock.patch.object(clips, "encoders", side_effect=AssertionError("encoded")):
            path = self.clip("long", 0, 4).path
        self.assertRegex(streams(path), r"Duration: 00:00:0(3\.9|4\.0)")

    def test_a_clip_without_an_end_goes_to_the_end(self) -> None:
        self.assertRegex(streams(self.clip("long", 17, None).path), r"Duration: 00:00:0(2\.9|3\.0)")

    def test_a_clip_shows_exactly_the_asked_moment(self) -> None:
        # The first picture of the clip has to be the one at that time.
        path = self.clip("long", 7.4, 9).path
        whole = media_folder() / "long.mp4"
        likeness = ffmpeg("-i", str(path), "-ss", "7.4", "-i", str(whole), "-frames:v", "1", "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-")
        self.assertGreater(float(re.search(r"All:([\d.]+)", likeness)[1]), 0.9)

    def test_a_paused_clip_keeps_what_arrived(self) -> None:
        self.site.slice_time = 0.02
        record = history.record_for(LinkDownloadRequest(site("long"), self.folder, trim=Trim(3, 18)))
        stop = threading.Event()

        def progress(event) -> None:
            if event.work and event.work not in record.pieces:
                record.pieces.append(event.work)
            if event.done > 1_500_000:
                stop.set()

        with self.assertRaises(CancelledError):
            self.engine.download(history.request_from(record), progress=progress, cancel_check=stop.is_set)
        folder = Path(record.pieces[0])
        self.assertGreater(staging.kept_bytes(folder), 1_000_000)
        notes = [json.loads(note.read_text(encoding="utf-8")) for note in folder.glob("*.map")]
        kept = {note["size"]: set(note["blocks"]) for note in notes}
        self.site.slice_time, self.site.asked = 0.0, []
        path = self.engine.download(history.request_from(record)).path
        self.assertRegex(streams(path), r"Duration: 00:00:(14\.9|15\.0)")
        # How much is left depends on where FFmpeg looks, but nothing may come twice.
        self.assertIn("/long-picture.mp4", [name for name, _, _ in self.site.asked])
        for name, start, end in self.site.asked:
            there = kept[(media_folder() / name.strip("/")).stat().st_size]
            self.assertFalse(there & set(range(start // clips.BLOCK, math.ceil(end / clips.BLOCK))), f"a part of {name} was fetched again")
        self.assertEqual(self.leftovers(), [])

    def test_a_clip_reports_how_far_it_is(self) -> None:
        self.site.slice_time = 0.05
        seen = []
        self.engine.download(LinkDownloadRequest(site("long"), self.folder, trim=Trim(3, 18)), progress=seen.append)
        percents = [event.percent for event in seen if event.message == clips.SAVING and event.percent]
        # FFmpeg speaks twice a second, so a quick computer hears less from it.
        self.assertGreater(len(set(percents)), 1, "the bar does not move")
        self.assertEqual(percents, sorted(percents))
        self.assertTrue(any(event.done and event.size and not event.exact for event in seen))

    def test_a_broken_chip_falls_back_to_the_processor(self) -> None:
        with mock.patch.object(clips, "_hardware", return_value=("-c:v", "no_such_encoder")):
            self.assertIn("Video: h264", streams(self.clip("long", 3, 5).path))


class PlaylistTests(SiteTestCase):
    def request(self, **choices) -> PlaylistDownloadRequest:
        info = self.engine.inspect(site("list"))
        choices.setdefault("quality", PlaylistQuality(1080))
        return PlaylistDownloadRequest(info.normalized_url, self.folder, info, **choices)

    def test_one_bad_video_does_not_stop_the_rest(self) -> None:
        result = self.engine.download(self.request())
        self.assertEqual(self.files(), ["Clip hidden.mp4", "Clip one.mp4", "Clip two.mp4"])
        self.assertEqual([failure.video_id for failure in result.failures], ["private"])

    def test_continuing_skips_what_is_already_saved(self) -> None:
        request = self.request(selected_video_ids=("one", "hidden", "two"))
        record = history.record_for(request)
        stop = threading.Event()

        def progress(event) -> None:
            if event.item and event.item.state == "saved":
                record.note_item(event.item.video_id, event.item.title, event.item.state, event.item.path)
                if len(record.files) == 2:
                    stop.set()

        with self.assertRaises(CancelledError):
            self.engine.download(request, progress=progress, cancel_check=stop.is_set)
        SiteIE.reads = []
        self.engine.download(history.request_from(record))
        self.assertEqual(self.files(), ["Clip hidden.mp4", "Clip one.mp4", "Clip two.mp4"])
        self.assertEqual(SiteIE.reads, ["two"])

    def test_a_deleted_file_is_downloaded_again(self) -> None:
        record = history.record_for(self.request(selected_video_ids=("one",)))
        record.note_item("one", "One", "saved", self.folder / "missing.mp4")
        self.engine.download(history.request_from(record))
        self.assertEqual(self.files(), ["Clip one.mp4"])

    def test_the_bar_only_moves_forward_and_ends_full(self) -> None:
        seen = []
        self.engine.download(self.request(selected_video_ids=("one", "two"), media=PlaylistMedia.AUDIO, audio_bitrate=128), progress=lambda event: seen.append(event.percent))
        numbers = [value for value in seen if value is not None]
        self.assertEqual(numbers, sorted(numbers))
        self.assertEqual(numbers[-1], 100.0)

    def test_videos_in_one_post_are_saved_separately(self) -> None:
        info = self.engine.inspect(site("gallery"))
        self.engine.download(PlaylistDownloadRequest(info.normalized_url, self.folder, info, PlaylistQuality(1080)))
        self.assertEqual(self.files(), ["Clip part1.mp4", "Clip part2.mp4"])

    def test_it_stops_asking_once_a_site_refuses_everything(self) -> None:
        info = self.engine.inspect(site("list"))
        videos = tuple(replace(info.videos[0], video_id=str(number), normalized_url=site(f"v{number}")) for number in range(20))
        self.site.refusals = {"/silent.mp4": [429, 999]}
        with self.assertRaises(AppError) as caught:
            self.engine.download(PlaylistDownloadRequest(info.normalized_url, self.folder, replace(info, videos=videos), PlaylistQuality(1080)))
        self.assertEqual(caught.exception.code, "rate_limited")
        self.assertIn("3 of 20", caught.exception.message)


class FolderTests(unittest.TestCase):
    def test_pictures_are_recognised_by_their_content(self) -> None:
        self.assertEqual(engine_module.image_extension(b"\x89PNG\r\n\x1a\n...."), ".png")
        self.assertEqual(engine_module.image_extension(b"<html>", strict=True), "")

    def test_only_clipdocks_own_folder_is_ever_deleted(self) -> None:
        with mock.patch("shutil.rmtree") as rmtree:
            staging.discard(Path("C:/Users/someone/Videos"))
        rmtree.assert_not_called()


if __name__ == "__main__":
    unittest.main()
