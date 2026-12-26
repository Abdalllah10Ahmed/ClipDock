from __future__ import annotations

import re
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QEvent, QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QComboBox, QLineEdit

from tests.gui_support import WindowTestCase, wait
from tests.support import SiteIE, media_folder, streams
from youtube_downloader.core import engine as engine_module
from youtube_downloader.core import settings, ytdlp
from youtube_downloader import __version__
from youtube_downloader.core.errors import CancelledError, DependencyError, DownloadFailure
from youtube_downloader.core.history import History
from youtube_downloader.core.models import DownloadMode, PhotoFormat, ProgressEvent, SubtitleFormat, SubtitleSource, Trim, format_size
from youtube_downloader.core.updates import DownloadedUpdate, UpdateCheck
from youtube_downloader.gui import first_start, main_window, settings_page, support_page, themes, upkeep


def link(name: str) -> str:
    return f"https://site.test/{name}"


class PastingTests(WindowTestCase):
    def test_every_mode_is_there(self) -> None:
        self.assertEqual([button.text().strip() for button in self.composer.modes.values()], ["Video", "Audio", "Photos", "Thumbnail", "Subtitles", "Playlist", "Batch"])

    def test_the_modes_fit_into_the_smallest_window(self) -> None:
        self.window.resize(self.window.minimumSize())
        self.app.processEvents()
        batch = self.composer.modes[DownloadMode.QUEUE]
        self.assertLessEqual(batch.mapTo(self.window, batch.rect().topRight()).x(), self.window.width())

    def test_a_pasted_link_is_read_without_pressing_anything(self) -> None:
        QGuiApplication.clipboard().setText(link("one"))
        self.composer.paste.click()
        self.assertTrue(wait(lambda: self.composer.info is not None))
        self.assertEqual(self.composer.title.text(), "Clip one")
        self.assertTrue(self.composer.download.isEnabled())
        self.assertEqual(self.downloads.jobs, {})

    def test_the_mode_follows_what_the_link_contains(self) -> None:
        for name, mode in (("one", DownloadMode.VIDEO), ("song", DownloadMode.AUDIO), ("list", DownloadMode.PLAYLIST)):
            with self.subTest(name):
                self.paste(link(name))
                self.assertTrue(self.composer.modes[mode].isChecked())

    def test_several_links_become_a_batch(self) -> None:
        self.paste(f"{link('one')} and {link('two')}")
        self.assertTrue(self.composer.modes[DownloadMode.QUEUE].isChecked())
        self.assertEqual(self.composer.download.text().strip(), "Download 2 links")

    def test_a_mode_picked_by_hand_stays_for_the_next_link(self) -> None:
        self.composer.modes[DownloadMode.AUDIO].click()
        self.paste(link("one"))
        self.assertIs(self.composer.requests()[0].mode, DownloadMode.AUDIO)

    def test_modes_a_link_cannot_do_are_off_and_say_why(self) -> None:
        self.paste(link("song"))
        button = self.composer.modes[DownloadMode.VIDEO]
        self.assertFalse(button.isEnabled())
        self.assertIn("no video", button.toolTip())

    def test_a_newer_link_replaces_one_that_is_still_being_read(self) -> None:
        self.composer.take(link("one"))
        self.paste(link("two"))
        wait(lambda: False, 0.3)
        self.assertEqual(self.composer.title.text(), "Clip two")

    def test_a_link_that_fails_says_why_and_offers_the_fix(self) -> None:
        self.paste(link("broken"))
        self.assertIn("changed", self.composer.message.text())
        self.assertEqual(self.composer.repair.text(), "Update and try again")
        self.composer.take("https://www.netflix.com/watch/1")
        wait(lambda: self.composer._state == "error")
        self.assertIn("Netflix", self.composer.title.text())
        self.assertFalse(self.composer.repair.isVisible())

    def test_nothing_shows_progress_before_a_download_starts(self) -> None:
        self.paste(link("one"))
        self.assertFalse(self.composer.reading.isVisible())
        self.assertEqual(self.window.list.cards, {})

    def test_dropping_a_link_reads_it_and_dropping_a_file_does_nothing(self) -> None:
        for address, expected in ((link("one"), True), ("file:///C:/holiday.mp4", False)):
            data = QMimeData()
            data.setUrls([QUrl(address)])
            event = mock.Mock(mimeData=lambda data=data: data)
            self.window.dragEnterEvent(event)
            self.assertEqual(event.acceptProposedAction.called, expected)

    def test_a_link_from_the_browser_is_only_read(self) -> None:
        self.window.receive(link("one"))
        self.assertTrue(wait(lambda: self.composer.info is not None))
        self.assertEqual(self.downloads.jobs, {})


class ChoosingTests(WindowTestCase):
    def test_a_clip_is_part_of_the_request(self) -> None:
        self.paste(link("one"))
        self.composer.clip_start.setText("0:01")
        self.composer.clip_end.setText("0:03")
        self.assertEqual(self.composer.requests()[0].trim, Trim(1, 3))
        for start, end in (("0:04", "0:02"), ("nonsense", ""), ("9:00", "")):
            self.composer.clip_start.setText(start)
            self.composer.clip_end.setText(end)
            self.assertFalse(self.composer.download.isEnabled(), (start, end))

    def test_a_clip_does_not_carry_over_to_the_next_link(self) -> None:
        self.paste(link("one"))
        self.composer.clip_start.setText("0:01")
        self.paste(link("two"))
        self.assertIsNone(self.composer.requests()[0].trim)

    def test_playlist_videos_can_be_ticked(self) -> None:
        self.paste(link("list"))
        self.composer.every.click()
        self.assertFalse(self.composer.download.isEnabled())
        self.composer.videos.topLevelItem(0).setCheckState(0, self.composer.videos.topLevelItem(0).checkState(0).Checked)
        self.assertEqual(self.composer.requests()[0].selected_video_ids, ("one",))
        self.assertEqual(self.composer.download.text().strip(), "Download 1 video")

    def sizes(self) -> list[str]:
        return [self.composer.videos.topLevelItem(index).text(2) for index in range(self.composer.videos.topLevelItemCount())]

    def test_a_playlist_shows_the_size_of_every_video(self) -> None:
        self.paste(link("list"))
        self.assertTrue(wait(lambda: sum(map(bool, self.sizes())) == 3))
        weight = sum((media_folder() / name).stat().st_size for name in ("silent.mp4", "sound.m4a"))
        # The private one stays without, and so does the one that is closed.
        self.assertEqual(self.sizes(), [format_size(weight), "", format_size(weight), "", format_size(weight)])
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        self.assertEqual(self.composer.total.text(), f"about {format_size(weight * 4)}")
        self.composer.videos.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(self.composer.total.text(), format_size(weight * 3))

    def test_the_sizes_in_a_playlist_follow_the_choices(self) -> None:
        self.paste(link("list"))
        self.composer.media.setCurrentIndex(1)
        self.assertEqual(self.sizes()[0], format_size(6 * 320 * 1000 / 8))
        self.assertEqual(self.composer.total.text(), f"about {format_size(4 * 6 * 320 * 1000 / 8)}")
        self.assertEqual(self.sizes()[2], "", "the site did not say how long this one is")
        self.composer.media.setCurrentIndex(2)
        self.assertEqual((self.sizes(), self.composer.total.text()), ([""] * 5, ""))

    def test_a_video_read_for_its_size_is_not_read_again(self) -> None:
        self.paste(link("list"))
        self.composer.videos.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        SiteIE.reads = []
        self.composer.download.click()
        self.finish()
        self.assertEqual((len(self.files()), SiteIE.reads), (3, []))

    def test_the_size_appears_after_the_card(self) -> None:
        self.site.delay = 0.3
        self.composer.take(link("one"))
        self.assertTrue(wait(lambda: self.composer.info is not None))
        self.assertIn("getting the sizes", self.composer.meta.text())
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        weight = sum((media_folder() / name).stat().st_size for name in ("silent.mp4", "sound.m4a"))
        self.assertEqual(self.composer.quality.currentText(), f"180p \u00b7 {format_size(weight)}")
        self.assertNotIn("getting", self.composer.meta.text())

    def test_the_sizes_leave_a_choice_alone(self) -> None:
        self.site.delay = 0.3
        self.composer.modes[DownloadMode.AUDIO].click()
        self.composer.take(link("one"))
        self.assertTrue(wait(lambda: self.composer.info is not None))
        self.composer.quality.setCurrentIndex(2)
        chosen = self.composer.quality.value
        self.composer.clip_start.setText("0:02")
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        self.assertEqual((self.composer.quality.value, self.composer.clip_start.text()), (chosen, "0:02"))

    def test_a_closed_video_is_listed_with_its_reason(self) -> None:
        self.paste(link("list"))
        row = self.composer.videos.topLevelItem(3)
        self.assertEqual(row.text(1), "Private video")

    def test_subtitles_offer_each_language_and_the_automatic_ones(self) -> None:
        self.paste(link("one"))
        self.composer.modes[DownloadMode.SUBTITLES].click()
        self.assertEqual([self.composer.quality.itemText(index) for index in range(self.composer.quality.count())], ["All 3 languages", "de", "en", "fr", "en, automatic"])
        self.composer.quality.setCurrentIndex(4)
        request = self.composer.requests()[0]
        self.assertEqual((request.subtitle_source, request.subtitle_language, request.subtitle_format), (SubtitleSource.AUTO, "en", SubtitleFormat.SRT))

    def test_the_last_quality_is_remembered(self) -> None:
        self.paste(link("list"))
        self.composer.quality.setCurrentIndex(4)
        self.assertEqual(self.window.preferences.number(settings.LAST_QUALITY, 0, 0, 9999), 720)
        self.open()
        self.paste(link("list"))
        self.assertEqual(self.composer.requests()[0].quality.height, 720)

    def test_the_folder_is_remembered(self) -> None:
        self.open()
        self.assertEqual(self.composer.folder, self.folder)


class PhotoTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.object(engine_module, "_keeps_photos", lambda *_: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def look(self, name: str) -> None:
        self.paste(link(name))
        self.assertTrue(wait(lambda: not self.composer.is_busy))

    def weight(self, *names: str) -> str:
        return format_size(sum((media_folder() / name).stat().st_size for name in names))

    def test_a_photo_opens_in_the_photos_mode_by_itself(self) -> None:
        self.look("photo")
        self.assertTrue(self.composer.modes[DownloadMode.PHOTOS].isChecked())
        self.assertFalse(self.composer.grid.isVisible())
        self.assertIn("1200 \u00d7 900", self.composer.meta.text())
        self.assertEqual(self.composer.quality.currentText(), f"Original \u00b7 JPG \u00b7 {self.weight('photo-1.jpg')}")
        self.assertEqual(self.composer.quality.count(), 2, "a JPG need not be turned into a JPG")
        for mode in (DownloadMode.VIDEO, DownloadMode.THUMBNAIL):
            self.assertFalse(self.composer.modes[mode].isEnabled())

    def test_the_photos_of_an_album_can_be_chosen(self) -> None:
        self.look("album")
        grid = self.composer.grid
        self.assertEqual((grid.count(), grid.ticked()), (3, (0, 1, 2)))
        self.assertEqual(self.composer.total.text(), self.weight("photo-1.jpg", "photo-2.jpg", "photo-3.png"))
        self.assertIsNone(self.composer.requests()[0].photo_numbers)
        grid.itemClicked.emit(grid.item(1))
        self.assertEqual((self.composer.every_label.text(), self.composer.download.text().strip()), ("2 of 3 photos", "Download 2 photos"))
        self.assertEqual(self.composer.total.text(), self.weight("photo-1.jpg", "photo-3.png"))
        self.assertEqual(self.composer.requests()[0].photo_numbers, (0, 2))
        self.composer.every.click()
        self.assertEqual(grid.ticked(), (0, 1, 2))
        self.composer.every.click()
        self.assertFalse(self.composer.download.isEnabled())

    def test_a_tick_can_be_set_with_the_keyboard(self) -> None:
        self.look("album")
        self.composer.grid.setCurrentRow(2)
        self.composer.grid.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(self.composer.grid.ticked(), (0, 1))

    def test_the_photos_next_to_a_video_are_offered(self) -> None:
        self.look("both")
        self.assertTrue(self.composer.modes[DownloadMode.VIDEO].isChecked())
        self.assertEqual(self.composer.stills.text().strip(), "This also has 3 photos")
        self.composer.stills.click()
        self.assertEqual((self.composer.requests()[0].mode, self.composer.grid.isVisible()), (DownloadMode.PHOTOS, True))
        self.composer.modes[DownloadMode.VIDEO].click()
        self.assertEqual((self.composer.requests()[0].mode, self.composer.grid.isVisible()), (DownloadMode.VIDEO, False))

    def test_the_photos_next_to_several_videos_are_offered(self) -> None:
        self.look("mixed")
        self.assertEqual((self.composer._state, self.composer.stills.isVisible()), ("list", True))
        self.composer.stills.click()
        self.assertEqual((self.composer.grid.count(), self.composer.videos.isVisible(), self.composer.requests()[0].mode), (3, False, DownloadMode.PHOTOS))
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        self.composer.modes[DownloadMode.PLAYLIST].click()
        self.assertEqual((self.composer._state, self.composer.videos.topLevelItemCount()), ("list", 2))

    def test_the_choices_for_photos_are_remembered(self) -> None:
        self.look("album")
        self.composer.quality.setCurrentIndex(2)
        self.composer.side.setCurrentIndex(3)
        self.composer.together.setChecked(False)
        self.open()
        self.look("album")
        request = self.composer.requests()[0]
        self.assertEqual((request.photo_format, request.photo_side, request.photo_folder), (PhotoFormat.PNG, 1080, False))
        self.assertEqual(self.composer.quality.itemText(0), "Smaller copy \u00b7 up to 1080 px", "a choice from last time is not hidden in the options")
        self.composer.side.setCurrentIndex(0)
        self.assertEqual(self.composer.quality.itemText(0), "Original")

    def test_a_saved_album_says_what_it_is(self) -> None:
        self.look("album")
        self.composer.download.click()
        self.finish()
        job = next(iter(self.downloads.jobs.values()))
        card = self.window.list.cards[job.record.id]
        self.assertEqual((job.state, len(job.record.items), job.record.total), ("complete", 3, 3))
        self.assertIn("3 photos", card.status.text())
        self.window._on_asked("again", job.record.id)
        self.finish()
        self.assertEqual((len(self.downloads.jobs), len(job.record.files)), (2, 3), "the first download keeps its files")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir() if path.name[0] != "."), ["My album", "My album [album]"])

    def test_a_paused_album_says_how_much_of_it_is_there(self) -> None:
        self.look("mixed")
        self.composer.stills.click()
        self.assertTrue(wait(lambda: not self.composer.is_busy))
        self.site.refusals = {"/photo-3.png": [503, 2]}
        with mock.patch.object(engine_module, "_backoff", lambda n: 0.6):
            self.composer.download.click()
            job = next(iter(self.downloads.jobs.values()))
            card = self.window.list.cards[job.record.id]
            self.assertTrue(wait(lambda: len(job.record.files) == 2))
            card.pause.click()
            self.assertEqual(card.status.text(), "site.test \u00b7 Photos \u00b7 Paused \u00b7 2 of 3 saved \u00b7 67%")
            card.resume.click()
            self.finish()
        self.assertEqual((job.state, job.record.total, len(job.record.files)), ("complete", 3, 3))

    def test_a_batch_recognises_photos_by_itself(self) -> None:
        self.paste(f"{link('one')}\n{link('album')}")
        self.composer.download.click()
        self.finish()
        self.assertEqual([(job.record.mode, job.state, job.record.total) for job in self.downloads.jobs.values()], [("video", "complete", 1), ("photos", "complete", 3)])


class DownloadingTests(WindowTestCase):
    def test_downloads_run_side_by_side_up_to_the_limit(self) -> None:
        self.site.delay = 0.4
        self.downloads.set_at_once(2)
        self.save("one", "two", "ready")
        self.assertEqual(len(self.downloads.running), 2)
        self.assertEqual(len(self.downloads.in_state("queued")), 1)
        self.finish()
        self.assertEqual(self.files(), ["Clip one.mp4", "Clip ready.mp4", "Clip two.mp4"])

    def test_one_can_be_paused_while_the_other_goes_on(self) -> None:
        self.site.delay = 0.4
        first, second = self.save("one", "two")
        self.window.list.cards[first.record.id].pause.click()
        self.assertTrue(wait(lambda: first.state == "paused"))
        self.finish()
        self.assertEqual((first.state, second.state), ("paused", "complete"))
        self.assertEqual(self.files(), ["Clip two.mp4"])
        self.window.list.cards[first.record.id].resume.click()
        self.finish()
        self.assertEqual(self.files(), ["Clip one.mp4", "Clip two.mp4"])

    @staticmethod
    def whole_size() -> str:
        """What the longer test video weighs.  Every computer encodes it a little differently."""

        return re.escape(format_size(sum((media_folder() / name).stat().st_size for name in ("long-picture.mp4", "long-sound.m4a"))))

    def pause_halfway(self):
        self.site.slice_time = 0.02
        job, = self.save("long")
        self.assertTrue(wait(lambda: job.record.done > 1_500_000))
        self.window.list.cards[job.record.id].pause.click()
        return job, self.window.list.cards[job.record.id]

    def test_a_paused_card_says_how_far_it_got(self) -> None:
        job, card = self.pause_halfway()
        self.assertEqual(job.state, "paused", "the card has to react at once")
        self.assertRegex(card.status.text(), rf"Paused \u00b7 \d+% \u00b7 [\d.]+ MB of {self.whole_size()}$")
        self.assertAlmostEqual(card.bar.percent, job.record.done / job.record.size * 100, delta=1)
        self.finish()
        self.assertRegex(card.status.text(), "Paused")

    def test_a_paused_card_says_the_same_after_a_restart(self) -> None:
        job, card = self.pause_halfway()
        said, percent = card.status.text(), job.record.percent
        self.close()
        self.open()
        card = next(iter(self.window.list.cards.values()))
        self.assertEqual(card.status.text(), said)
        self.site.slice_time = 0.0
        seen = []
        self.downloads.changed.connect(lambda job: seen.append(job.record.percent))
        card.resume.click()
        self.assertGreaterEqual(card.bar.percent, percent - 0.1, "the bar went back")
        self.finish()
        self.assertGreaterEqual(min(seen), percent - 0.1, "the bar went back")
        self.assertEqual(self.files(), ["Clip long.mp4"])

    def test_pausing_and_continuing_quickly_ends_well(self) -> None:
        job, card = self.pause_halfway()
        for _ in range(4):
            card.resume.click()
            wait(lambda: False, 0.15)
            card.pause.click()
        self.site.slice_time = 0.0
        card.resume.click()
        self.finish()
        self.assertEqual((job.state, self.files()), ("complete", ["Clip long.mp4"]))
        self.assertEqual(self.leftovers(), [])

    def test_a_download_shows_how_much_has_arrived(self) -> None:
        self.site.slice_time = 0.02
        job, = self.save("long")
        self.assertTrue(wait(lambda: job.record.done > 1_000_000))
        self.assertRegex(self.window.list.cards[job.record.id].status.text(), rf"\d+% \u00b7 [\d.]+ MB of {self.whole_size()}")
        self.downloads.cancel(job.record.id)
        self.finish()
        self.assertEqual(self.leftovers(), [])

    def test_cancelling_deletes_only_its_own_pieces(self) -> None:
        self.site.delay = 0.5
        first, second = self.save("one", "two")
        wait(lambda: first.record.pieces and second.record.pieces)
        self.downloads.pause(second.record.id)
        wait(lambda: second.state == "paused")
        kept = list(second.record.pieces)
        self.downloads.cancel(first.record.id)
        self.finish()
        self.assertEqual((first.state, first.record.pieces), ("cancelled", []))
        self.assertEqual(second.record.pieces, kept)

    def test_a_failed_download_can_be_tried_again(self) -> None:
        self.paste(link("one"))
        self.site.refusals = {"/silent.mp4": [404, 99]}
        self.composer.download.click()
        self.finish()
        job = next(iter(self.downloads.jobs.values()))
        self.assertEqual(job.state, "failed")
        self.assertIn("removed", self.window.list.cards[job.record.id].status.text())
        self.site.refusals = {}
        self.downloads.resume(job.record.id)
        self.finish()
        self.assertEqual((job.state, job.record.reason), ("complete", ""))

    def test_a_batch_gives_every_link_its_own_card_and_name(self) -> None:
        self.paste(f"{link('one')}\n{link('private')}\n{link('two')}")
        self.composer.download.click()
        self.assertEqual(len(self.window.list.cards), 3)
        self.finish()
        self.assertEqual({job.record.title: job.state for job in self.downloads.jobs.values()}, {"Clip one": "complete", link("private"): "failed", "Clip two": "complete"})

    def test_the_same_link_is_not_downloaded_twice_at_once(self) -> None:
        self.site.delay = 0.4
        self.save("one", "one")
        self.assertEqual(len(self.downloads.jobs), 1)

    def test_a_playlist_card_counts_and_explains(self) -> None:
        self.save("list")
        self.finish()
        job = next(iter(self.downloads.jobs.values()))
        card = self.window.list.cards[job.record.id]
        self.assertIn("3 of 4 saved", card.status.text())
        card.details.click()
        outcomes = [card.items.topLevelItem(index).text(1) for index in range(card.items.topLevelItemCount())]
        self.assertEqual(outcomes, ["Saved", "This is private or for members only.", "Saved", "Saved"])

    def test_retrying_a_playlist_only_asks_for_what_is_missing(self) -> None:
        self.save("list")
        self.finish()
        SiteIE.reads = []
        job = next(iter(self.downloads.jobs.values()))
        self.downloads.resume(job.record.id)
        self.finish()
        self.assertEqual(set(SiteIE.reads), {"private"})
        self.assertEqual(len(self.files()), 3)

    def test_the_sidebar_filters_and_counts(self) -> None:
        self.save("one")
        self.finish()
        self.paste(link("two"))
        self.site.refusals = {"/silent.mp4": [404, 99]}
        self.composer.download.click()
        self.finish()
        self.assertIn("1", self.window.nav["failed"].text())
        self.window.go("failed")
        self.assertEqual([card.title.text() for card in self.window.list.cards.values()], ["Clip two"])
        self.window.go("done")
        self.assertEqual([card.title.text() for card in self.window.list.cards.values()], ["Clip one"])

    def test_removing_a_card_keeps_the_file(self) -> None:
        job, = self.save("one")
        self.finish()
        self.downloads.remove(job.record.id)
        self.assertEqual((self.window.list.cards, self.files()), ({}, ["Clip one.mp4"]))


class RestartTests(WindowTestCase):
    def test_what_was_running_can_be_continued_after_a_restart(self) -> None:
        self.site.delay = 0.6
        self.save("one")
        wait(lambda: self.downloads.running and next(iter(self.downloads.jobs.values())).record.pieces)
        self.close()
        self.site.delay = 0.0
        self.open()
        job = next(iter(self.downloads.jobs.values()))
        self.assertEqual(job.state, "interrupted")
        self.assertIn("not finished", self.window.notice.text.text())
        self.window.notice.action.click()
        self.finish()
        self.assertEqual((job.state, self.files()), ("complete", ["Clip one.mp4"]))

    def test_finished_downloads_are_still_listed(self) -> None:
        self.save("one")
        self.finish()
        self.close()
        self.open()
        card = next(iter(self.window.list.cards.values()))
        self.assertIn("180p", card.status.text())
        self.assertTrue(card.play.isVisible())

    def test_closing_asks_only_while_something_is_unfinished(self) -> None:
        self.site.delay = 0.6
        self.save("one")
        keep = self.answer("Keep downloading")
        with keep:
            self.assertFalse(self.window.close())
        self.assertEqual(len(keep.asked), 1)
        self.assertTrue(self.window.isVisible())
        self.finish()
        nothing = self.answer("Close ClipDock")
        with nothing:
            self.assertTrue(self.window.close())
        self.assertEqual(nothing.asked, [])

    def test_a_power_cut_leaves_a_record_behind(self) -> None:
        self.site.delay = 0.6
        self.save("one")
        self.assertTrue(wait(lambda: [record.state for record in History().records] == ["interrupted"], 5))


class UpkeepTests(WindowTestCase):
    def test_an_update_closes_the_app_without_asking_about_itself(self) -> None:
        check = UpdateCheck("newer", "1", "2", installer_url="https://github.com/x")
        box = self.answer("Keep downloading")
        with mock.patch.object(upkeep, "download_update", return_value=DownloadedUpdate(self.folder / "x.exe")), mock.patch.object(upkeep, "launch_installer", return_value=True), box:
            self.window.upkeep.install_app(check)
            self.assertTrue(wait(lambda: not self.window.isVisible(), 5))
        self.assertEqual(box.asked, [])

    def test_a_skipped_version_stays_quiet_until_a_newer_one(self) -> None:
        for version, shown in (("9.0.0", True), ("9.0.0", False), ("9.1.0", True)):
            self.window.notice.hide()
            self.window.upkeep._on_app_check(UpdateCheck("newer", "1", version, installer_url="x"), asked=False)
            self.assertEqual(self.window.notice.isVisible(), shown, version)
            if shown and version == "9.0.0":
                self.window.notice.close_button.click()

    def test_no_notice_hides_a_new_version_for_good(self) -> None:
        notice, closed = self.window.notice, []
        self.window._say("continue", "A download was not finished last time.", "Continue", lambda: closed.append("continue"))
        self.window.upkeep._on_app_check(UpdateCheck("newer", "1", "9.0.0", installer_url="x"), asked=False)
        self.window._say("engine", "A newer download engine is available.", "Update", None)
        self.assertIn("9.0.0", notice.text.text())
        self.window._say("engine", "Downloading yt-dlp, 40%", "", None)
        self.assertIn("40%", notice.text.text(), "an answer comes first")
        notice.close_button.click()
        self.assertIn("9.0.0", notice.text.text())
        self.assertEqual(self.window.preferences.text(settings.SKIPPED_APP_VERSION), "", "another notice was closed")
        notice.close_button.click()
        self.assertEqual(self.window.preferences.text(settings.SKIPPED_APP_VERSION), "9.0.0")
        notice.action.click()
        self.assertEqual(closed, ["continue"])
        self.window._continue([])
        self.assertFalse(notice.isVisible())

    def test_removing_ffmpeg_works(self) -> None:
        copy = self.folder.parent / "ffmpeg.exe"
        copy.write_bytes(b"x")
        with mock.patch("youtube_downloader.core.dependencies.installed_ffmpeg", lambda: copy if copy.exists() else None), mock.patch.object(upkeep, "installed_ffmpeg", lambda: copy if copy.exists() else None):
            self.assertTrue(self.window.upkeep.remove_ffmpeg())
        self.assertFalse(copy.exists())

    def test_closing_during_an_ffmpeg_install_is_safe(self) -> None:
        stopped = []

        def install(progress, is_cancelled):
            while not is_cancelled():
                pass
            stopped.append(True)
            raise DownloadFailure("stopped")

        with mock.patch.object(upkeep, "install_ffmpeg", install):
            self.window.upkeep.install_ffmpeg()
            self.close()
            self.assertTrue(wait(lambda: stopped, 5))

    def test_a_failed_site_can_update_the_engine_and_try_again(self) -> None:
        self.paste(link("broken"))
        SiteIE.reads = []
        update = ytdlp.EngineUpdate("2020.1.1", "2099.1.1")
        with mock.patch.object(ytdlp, "check_for_update", return_value=update), mock.patch.object(ytdlp, "install", return_value="2099.1.1") as install, mock.patch.object(ytdlp, "reload"):
            self.composer.repair.click()
            self.assertTrue(wait(lambda: SiteIE.reads, 5))
        install.assert_called_once()

    def test_an_engine_that_is_already_new_says_so(self) -> None:
        self.paste(link("broken"))
        with mock.patch.object(ytdlp, "check_for_update", return_value=ytdlp.EngineUpdate("2099.1.1", "2099.1.1")):
            self.composer.repair.click()
            self.assertTrue(wait(lambda: "already" in self.window.notice.text.text(), 5))
        self.paste(link("one"))
        self.assertFalse(self.window.notice.isVisible())

    def test_the_engine_is_never_switched_under_a_running_download(self) -> None:
        self.site.delay = 0.5
        self.save("one")
        with mock.patch.object(ytdlp, "reload") as reload:
            self.window.upkeep._switch_engine()
            self.assertFalse(reload.called)
            self.finish()
            self.assertTrue(wait(lambda: reload.called, 5))


class FirstStartTests(WindowTestCase):
    """ClipDock on a computer that has no FFmpeg yet."""

    def setUp(self) -> None:
        super().setUp()
        self.window.upkeep._on_ffmpeg_look(False)
        self.card = self.window.setup

    def test_somebody_new_is_told_what_is_missing_and_how_it_works(self) -> None:
        self.assertIn("first download", self.card.title.text())
        self.assertEqual((self.card.go.text(), self.card.go.isVisible(), self.card.bar.isVisible()), ("Download 186 MB", True, False))
        self.assertTrue(self.window.list.steps.isVisible())
        self.paste(link("one"))
        self.assertFalse(self.window.list.steps.isVisible())

    def test_it_only_explains_itself_until_there_is_a_download(self) -> None:
        self.window.upkeep._on_ffmpeg_here(None)
        self.save("one")
        self.finish()
        self.composer.reset()
        self.assertFalse(self.window.list.steps.isVisible())
        self.close()
        self.open()
        self.window.upkeep._on_ffmpeg_look(False)
        self.assertEqual((self.window.list.steps.isVisible(), self.window.setup.title.text()), (False, "FFmpeg is missing"))

    def test_downloads_wait_for_ffmpeg_and_start_by_themselves(self) -> None:
        self.card.later.click()
        self.assertFalse(self.card.isVisible())
        job, = self.save("one")
        self.assertEqual((job.state, self.card.isVisible(), self.card.title.text()), ("queued", True, "Your download is waiting for FFmpeg"))
        self.assertFalse(self.card.later.isVisible())
        self.assertIn("Waiting for FFmpeg", self.window.list.cards[job.record.id].status.text())
        with mock.patch.object(upkeep, "install_ffmpeg", lambda progress, is_cancelled: None):
            self.card.go.click()
            self.assertTrue(wait(lambda: self.card.state == upkeep.READY, 5))
        self.finish()
        self.assertEqual((job.state, self.files()), ("complete", ["Clip one.mp4"]))
        self.assertIn("has started", self.card.text.text())

    def test_a_waiting_download_can_be_cancelled_and_asked_for_again(self) -> None:
        job, = self.save("one")
        self.downloads.cancel(job.record.id)
        self.assertEqual((job.state, self.card.isVisible()), ("cancelled", False))
        self.downloads.resume(job.record.id)
        self.assertEqual((job.state, self.card.isVisible()), ("queued", True))

    def test_what_needs_no_ffmpeg_does_not_wait(self) -> None:
        self.paste(link("one"))
        self.composer.modes[DownloadMode.SUBTITLES].click()
        self.composer.download.click()
        self.finish()
        self.assertEqual([job.state for job in self.downloads.jobs.values()], ["complete"])

    def test_it_can_be_paused_and_continued(self) -> None:
        starts, ends = [], []

        def install(progress, is_cancelled):
            starts.append(True)
            progress(ProgressEvent("downloading", 40, "Downloading FFmpeg", "2 MB/s", "50s left", done=80_000_000, size=195_110_184))
            while not is_cancelled():
                time.sleep(0.005)
            time.sleep(0.2)  # it takes a moment to notice
            ends.append(True)
            raise CancelledError()

        with mock.patch.object(upkeep, "install_ffmpeg", install), mock.patch.object(first_start, "arrived_bytes", lambda: 80_000_000):
            self.card.go.click()
            self.assertTrue(wait(lambda: self.card.bar.percent == 40, 5))
            self.assertEqual(self.card.numbers.text(), "40% \u00b7 76.3 MB of 186.1 MB \u00b7 2 MB/s \u00b7 50s left")
            self.assertEqual((self.window.settings_page.ffmpeg_text.text(), self.window.settings_page.ffmpeg_button.text()), ("Downloading FFmpeg, 40%", "Pause"))
            self.card.pause.click()
            self.assertEqual((self.card.state, self.card.go.text()), (upkeep.PAUSED, "Continue"))
            self.card.go.click()
            self.assertTrue(wait(lambda: len(starts) == 2 and ends, 5))
            wait(lambda: False, 0.1)
            self.assertEqual(self.card.state, upkeep.COMING, "the end of the first try is no news")
            self.window.settings_page.ffmpeg_button.click()
            self.assertEqual((self.card.state, self.window.settings_page.ffmpeg_button.text()), (upkeep.PAUSED, "Continue"))
            self.assertTrue(wait(lambda: len(ends) == 2, 5))

    def test_a_failure_says_why_and_can_be_tried_again(self) -> None:
        answers = [DependencyError("The server could not be reached."), None]

        def install(progress, is_cancelled):
            answer = answers.pop(0)
            if answer is not None:
                raise answer

        with mock.patch.object(upkeep, "install_ffmpeg", install):
            self.card.go.click()
            self.assertTrue(wait(lambda: self.card.state == upkeep.TROUBLE, 5))
            self.assertEqual((self.card.text.text(), self.card.go.text()), ("The server could not be reached.", "Try again"))
            self.card.go.click()
            self.assertTrue(wait(lambda: self.card.state == upkeep.READY, 5))

    def test_every_repair_that_waits_for_it_is_done(self) -> None:
        done = []
        with mock.patch.object(upkeep, "install_ffmpeg", lambda progress, is_cancelled: time.sleep(0.1)):
            for name in ("first", "second"):
                self.window._repair("install_ffmpeg", lambda name=name: done.append(name))
            self.assertTrue(wait(lambda: len(done) == 2, 5))


class SupportTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.window.nav["support"].click()
        self.page = self.window.support_page

    def test_the_sidebar_leads_there(self) -> None:
        self.assertTrue(self.page.isVisible())
        self.window.nav["all"].click()
        self.assertTrue(self.composer.isVisible())

    def test_an_email_is_addressed_and_says_which_version_it_is_about(self) -> None:
        with mock.patch.object(support_page.os, "startfile") as start:
            self.page.write.click()
        address = urlsplit(start.call_args.args[0])
        fields = parse_qs(address.query)
        self.assertEqual((address.scheme, address.path), ("mailto", "abdallah10ahmed10@gmail.com"))
        self.assertEqual(fields["subject"], [f"ClipDock {__version__}"])
        self.assertIn("yt-dlp", fields["body"][0])

    def test_without_a_mail_program_the_address_is_copied(self) -> None:
        with mock.patch.object(support_page.os, "startfile", side_effect=OSError("no application")):
            self.page.write.click()
        self.assertEqual(QGuiApplication.clipboard().text(), support_page.MAIL)
        self.assertIn("was copied", self.page.mail_text.text())
        self.assertEqual(self.page.copy.text(), "Copied")

    def test_the_donation_opens_paypal(self) -> None:
        with mock.patch.object(support_page.QDesktopServices, "openUrl") as opened:
            self.page.donate.click()
        self.assertEqual(opened.call_args.args[0].toString(), "https://paypal.me/AbdallahAhmed011")


class SettingsLinkTests(WindowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.window.nav["settings"].click()
        self.buttons = {button.text(): button for button in self.window.settings_page.findChildren(QAbstractButton)}

    def test_they_open_the_website_and_the_code(self) -> None:
        for text, address in (("Website", "https://getclipdock.github.io/"), ("Code on GitHub", "https://github.com/Abdalllah10Ahmed/ClipDock")):
            with self.subTest(text), mock.patch.object(settings_page.QDesktopServices, "openUrl") as opened:
                self.buttons[text].click()
                self.assertEqual(opened.call_args.args[0].toString(), address)

    def test_they_fit_into_the_smallest_window(self) -> None:
        self.window.resize(self.window.minimumSize())
        self.app.processEvents()
        last = self.buttons["Open the log folder"]
        self.assertLessEqual(last.mapTo(self.window, last.rect().topRight()).x(), self.window.width())


class LookTests(WindowTestCase):
    def test_every_theme_can_be_chosen_and_is_remembered(self) -> None:
        tiles = self.window.settings_page.theme.tiles
        for choice, _ in themes.CHOICES:
            with self.subTest(choice):
                tiles[choice].click()
                self.assertFalse(self.window.grab().isNull())
                self.assertEqual(self.window.preferences.text(settings.THEME), choice)
        self.open()
        self.assertEqual((self.window.theme.id, self.window.settings_page.theme.value), (themes.CHOICES[-1][0],) * 2)

    def test_a_click_leaves_no_ring_behind(self) -> None:
        """Rings are for the keyboard; the mouse shows where it is by itself."""

        self.paste(link("one"))
        self.composer.more.click()
        controls = [control for kind in (QAbstractButton, QComboBox) for control in self.window.findChildren(kind) if control.isVisible() and control.isEnabled()]
        self.assertGreater(len(controls), 12)
        for control in controls:
            with self.subTest(control.accessibleName() or getattr(control, "text", str)()):
                self.assertFalse(control.focusPolicy() & Qt.FocusPolicy.ClickFocus)

    def test_what_is_under_the_mouse_fades_in_and_out(self) -> None:
        button = self.composer.paste
        button._light(True)
        self.assertTrue(wait(lambda: button._lit == 1.0, 2))
        self.assertFalse(button.grab().isNull())
        button._light(False)
        self.assertTrue(wait(lambda: button._lit == 0.0, 2))
        button._light(True)
        wait(lambda: button._lit > 0.3, 2)
        button.hide()
        self.assertEqual(button._lit, 0.0, "a button that is taken away must not stay lit")

    def test_a_row_is_ticked_wherever_it_is_clicked(self) -> None:
        self.paste(link("list"))
        rows = self.composer.videos
        first, closed = rows.topLevelItem(0), rows.topLevelItem(3)
        for column in range(3):
            QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(first).topLeft() + QPoint(4 + rows.columnViewportPosition(column), 8))
        self.assertIs(first.checkState(0), Qt.CheckState.Unchecked, "three clicks are one")
        rows.itemClicked.emit(closed, 0)
        self.assertFalse(closed.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        rows.setCurrentItem(first)
        QTest.keyClick(rows, Qt.Key.Key_Space)
        self.assertIs(first.checkState(0), Qt.CheckState.Checked)
        QTest.mouseMove(rows.viewport(), rows.visualItemRect(first).center())
        self.assertFalse(rows.grab().isNull())

    def test_themes_from_older_versions_still_open(self) -> None:
        for old, new in (("dracula", "dark"), ("solarized_light", "light"), ("", "system"), ("glass", "glass")):
            self.assertEqual(themes.stored_choice(old), new)

    def test_everything_that_can_be_pressed_has_a_name(self) -> None:
        self.save("one")
        self.finish()
        for kind in (QAbstractButton, QComboBox, QLineEdit):
            for control in self.window.findChildren(kind):
                if control.isVisibleTo(self.window) and control.isEnabled() and not control.testAttribute(main_window.Qt.WidgetAttribute.WA_TransparentForMouseEvents):
                    self.assertTrue(control.accessibleName() or getattr(control, "text", str)(), control)

    def fits(self) -> None:
        """Nothing on the page is wider than the place it is shown in."""

        wait(lambda: False, 0.05)
        area = self.window.pages.currentWidget()
        self.assertLessEqual(area.widget().minimumSizeHint().width(), area.viewport().width())
        for widget in area.widget().findChildren(QAbstractButton):
            if widget.isVisible():
                edge = widget.mapTo(area.viewport(), widget.rect().topRight()).x()
                self.assertLessEqual(edge, area.viewport().width(), widget.accessibleName() or widget.text())

    def test_nothing_is_cut_off_in_a_small_window(self) -> None:
        folder = self.folder / "A folder with a really long name that somebody chose years ago and never changed"
        folder.mkdir(parents=True)
        self.composer.set_folder(folder)
        for width in (780, main_window.NARROW, 1060):
            self.window.resize(width, 560)
            for name in ("one", "list", "song", "broken"):
                with self.subTest(width=width, link=name):
                    self.paste(link(name))
                    if name != "broken":
                        self.composer._options.show()
                    self.fits()
            self.composer.modes[DownloadMode.QUEUE].click()
            self.fits()
            self.composer.modes[DownloadMode.VIDEO].click()
            self.window.go("settings")
            self.fits()
            self.window.go("all")

    def test_a_small_window_shows_the_sidebar_as_icons_with_names(self) -> None:
        self.window.resize(1060, 700)
        self.assertEqual(self.window.nav["failed"].text().strip(), "Needs attention")
        self.window.resize(780, 560)
        wait(lambda: False, 0.05)
        self.assertEqual(self.window.nav["failed"].text(), "")
        self.assertEqual(self.window.nav["failed"].toolTip(), "Needs attention")

    def test_a_picker_shrinks_with_its_entries(self) -> None:
        picker = self.composer.quality
        picker.fill([("2160p 60fps \u00b7 1.9 GB \u00b7 needs an HEVC player", 1)])
        wide = picker.minimumSizeHint().width()
        picker.fill([("Up to 720p", 1)])
        self.assertLess(picker.minimumSizeHint().width(), wide / 1.5)

    def test_a_short_folder_name_is_shown_whole(self) -> None:
        self.window.resize(1060, 740)
        self.paste(link("one"))
        wait(lambda: False, 0.05)
        self.assertEqual(self.composer.where.text().strip(), "Downloads")
        self.assertGreaterEqual(self.composer.where.width(), self.composer.where.sizeHint().width())

    def test_an_open_card_does_not_share_the_page_with_an_empty_list(self) -> None:
        self.assertTrue(self.window.list.steps.isVisible())
        self.paste(link("one"))
        self.assertFalse(self.window.list.steps.isVisible() or self.window.list.empty.isVisible())
        self.composer.reset()
        self.assertTrue(self.window.list.steps.isVisible())
        self.window.go("done")
        self.assertEqual((self.window.list.steps.isVisible(), self.window.list.empty.isVisible()), (False, True))

    def test_changing_the_page_leaves_no_button_in_focus(self) -> None:
        self.save("song")
        self.finish()
        self.composer.link.setFocus()
        self.window.go("done")
        self.assertFalse(isinstance(self.app.focusWidget(), QAbstractButton))

    def test_the_mouse_wheel_never_changes_a_choice(self) -> None:
        event = mock.Mock()
        self.composer.quality.wheelEvent(event)
        event.ignore.assert_called_once()

    def test_a_window_saved_on_a_missing_screen_opens_in_view(self) -> None:
        self.window.preferences.put(settings.WINDOW, "90000,90000,900,700,0")
        self.open()
        self.assertTrue(self.window.screen().availableGeometry().intersects(self.window.geometry()))


class EndToEndTests(WindowTestCase):
    def test_from_paste_to_a_file_that_plays(self) -> None:
        self.save("one")
        self.finish()
        details = streams(self.folder / "Clip one.mp4")
        self.assertIn("Video: h264", details)
        self.assertIn("Audio: aac", details)


if __name__ == "__main__":
    unittest.main()
