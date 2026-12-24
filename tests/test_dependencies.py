"""Finding and installing FFmpeg.  A small stand-in is fetched from a local server."""

from __future__ import annotations

import hashlib
import os
import random
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.support import FFMPEG, SITE, serve
from youtube_downloader.core import dependencies
from youtube_downloader.core.errors import CancelledError, DependencyError

PROGRAM = b"MZ stand-in for ffmpeg" + random.Random(1).randbytes(400_000)
ADDRESS = "/ffmpeg.zip"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.shared, self.own = self.folder / "shared", self.folder / "own"
        # Only files that contain the stand-in count as a working FFmpeg.
        self.patch(dependencies, "install_targets", lambda: (self.shared, self.own))
        self.patch(dependencies, "ffmpeg_version", lambda path: "ffmpeg version 9" if Path(path).read_bytes() == PROGRAM else None)
        self.patch(dependencies, "_device_search_roots", lambda: [self.folder / "elsewhere"])
        self.patch(dependencies.shutil, "which", lambda _name: None)
        self.patch(dependencies, "_RETRY_WAITS", (0.0, 0.0))
        self.patch(dependencies, "_WORTH_MORE_TRIES", 10_000)
        self.patch(dependencies, "_CHUNK", 16_384)
        self.patch(dependencies, "FFMPEG_BINARY_SHA256", hashlib.sha256(PROGRAM).hexdigest())
        dependencies.forget_discovery()
        self.addCleanup(dependencies.forget_discovery)
        self.site = SITE
        self.events: list = []
        self.offer()

    def patch(self, *arguments: object) -> None:
        patcher = mock.patch.object(*arguments)
        patcher.start()
        self.addCleanup(patcher.stop)

    def offer(self, files: dict[str, bytes] | None = None, *, digest: str = "") -> None:
        """Put an archive on the server that ClipDock takes for the real one."""

        web = self.folder / "web"
        web.mkdir(exist_ok=True)
        with zipfile.ZipFile(web / "ffmpeg.zip", "w") as archive:
            for name, content in (files or {"build/bin/ffmpeg.exe": PROGRAM}).items():
                archive.writestr(name, content)
        self.archive = (web / "ffmpeg.zip").read_bytes()
        self.patch(dependencies, "FFMPEG_URL", serve(self, web) + ADDRESS)
        self.patch(dependencies, "FFMPEG_DOWNLOAD_BYTES", len(self.archive))
        self.patch(dependencies, "FFMPEG_ARCHIVE_SHA256", digest or hashlib.sha256(self.archive).hexdigest())

    def install(self, stop_after: int | None = None) -> Path:
        def note(event) -> None:
            self.events.append(event)

        def is_cancelled() -> bool:
            return stop_after is not None and dependencies.arrived_bytes() >= stop_after

        return dependencies.install_ffmpeg(note, is_cancelled)

    def leftovers(self) -> list[Path]:
        return [path for folder in (self.shared, self.own) if folder.exists() for path in folder.iterdir() if path.name != "ffmpeg.exe"]


class InstallTests(Case):
    def test_a_verified_download_is_installed_for_everyone(self) -> None:
        self.assertEqual(self.install(), self.shared / "ffmpeg.exe")
        self.assertEqual(dependencies.locate_device_ffmpeg().read_bytes(), PROGRAM)
        self.assertEqual(self.leftovers(), [])

    def test_its_progress_has_the_same_numbers_as_any_download(self) -> None:
        self.site.slice_time = 0.03
        self.install()
        coming = [event for event in self.events if event.phase == "downloading"]
        self.assertGreater(len(coming), 1)
        self.assertEqual({event.size for event in coming}, {len(self.archive)})
        self.assertEqual([event.done for event in coming], sorted(event.done for event in coming))
        self.assertTrue(all(0 < event.percent <= 99 for event in coming))

    def test_a_locked_down_computer_gets_a_copy_for_one_user(self) -> None:
        with mock.patch.object(dependencies, "_is_writable_directory", lambda folder: folder == self.own):
            self.assertEqual(self.install(), self.own / "ffmpeg.exe")

    def test_anything_unexpected_is_refused_and_leaves_nothing(self) -> None:
        for reason, choices in {"archive": {"digest": "0" * 64}, "program": {"files": {"ffmpeg.exe": b"something else"}}, "contents": {"files": {"readme.txt": b"x"}}}.items():
            self.offer(**choices)
            with self.subTest(reason), self.assertRaises(DependencyError):
                self.install()
            self.assertIsNone(dependencies.installed_ffmpeg())
            self.assertEqual(self.leftovers(), [])

    def test_too_little_room_is_said_before_anything_is_fetched(self) -> None:
        with mock.patch.object(dependencies, "free_space_bytes", lambda _folder: 1000), self.assertRaisesRegex(DependencyError, "not enough room on drive"):
            self.install()
        self.assertEqual(self.site.served, [])

    def test_a_working_copy_is_not_downloaded_again(self) -> None:
        self.shared.mkdir()
        (self.shared / "ffmpeg.exe").write_bytes(PROGRAM)
        self.assertEqual(self.install(), self.shared / "ffmpeg.exe")
        self.assertEqual(self.site.served, [])

    def test_a_broken_copy_is_replaced(self) -> None:
        self.shared.mkdir()
        (self.shared / "ffmpeg.exe").write_bytes(b"half a download")
        self.assertEqual(self.install().read_bytes(), PROGRAM)

    def test_removing_only_touches_clipdocks_copy(self) -> None:
        self.install()
        other = self.folder / "elsewhere" / "ffmpeg.exe"
        other.parent.mkdir()
        other.write_bytes(PROGRAM)
        self.assertTrue(dependencies.clear_cached_ffmpeg())
        self.assertEqual((dependencies.installed_ffmpeg(), other.exists()), (None, True))


class ContinuingTests(Case):
    def test_a_stopped_download_goes_on_from_the_same_byte(self) -> None:
        self.site.slice_time = 0.01
        with self.assertRaises(CancelledError):
            self.install(stop_after=100_000)
        here = dependencies.arrived_bytes()
        self.assertGreaterEqual(here, 100_000)
        self.assertLess(here, len(self.archive))
        time.sleep(0.2)  # the server may still be busy with the first try
        self.site.sent.clear()
        self.assertEqual(self.install().read_bytes(), PROGRAM)
        self.assertEqual(self.site.sent[ADDRESS], len(self.archive) - here)
        self.assertEqual(self.leftovers(), [])

    def test_a_weak_connection_gets_there_without_fetching_anything_twice(self) -> None:
        # More breaks than there are tries for one that brings nothing.
        self.site.cuts = {ADDRESS: [60_000, 6]}
        self.assertEqual(self.install().read_bytes(), PROGRAM)
        self.assertEqual(self.site.cuts[ADDRESS][1], 0)
        self.assertEqual(self.site.sent[ADDRESS], len(self.archive))

    def test_a_server_that_only_sends_whole_files_starts_again(self) -> None:
        self.site.parts, self.site.cuts = False, {ADDRESS: [60_000, 1]}
        self.assertEqual(self.install().read_bytes(), PROGRAM)

    def test_a_download_that_was_complete_is_only_unpacked(self) -> None:
        self.own.mkdir()
        dependencies.unfinished_archive().write_bytes(self.archive)
        self.assertEqual(self.install().read_bytes(), PROGRAM)
        self.assertEqual(self.site.served, [])

    def test_a_connection_that_never_brings_anything_is_given_up(self) -> None:
        self.site.cuts = {ADDRESS: [0, 99]}
        with self.assertRaisesRegex(DependencyError, "interrupted"):
            self.install()
        self.assertEqual(len(self.site.served), 3)

    def test_an_answer_that_will_not_change_is_reported_at_once(self) -> None:
        for status, words in ((404, "no longer there"), (403, "refused")):
            self.site.refusals = {ADDRESS: [status, 2]}
            with self.subTest(status), self.assertRaisesRegex(DependencyError, words):
                self.install()
            self.assertEqual(self.site.refusals[ADDRESS][1], 1)

    def test_what_is_left_of_another_version_is_deleted(self) -> None:
        self.own.mkdir()
        old = self.own / "ffmpeg-1.0.zip.part"
        old.write_bytes(b"x")
        dependencies.discard_unfinished()
        self.assertFalse(old.exists())


class LookupTests(Case):
    def test_the_scan_finds_a_copy_from_another_program(self) -> None:
        other = self.folder / "elsewhere" / "ffmpeg" / "bin" / "ffmpeg.exe"
        other.parent.mkdir(parents=True)
        other.write_bytes(PROGRAM)
        self.assertEqual(os.path.normcase(dependencies.locate_device_ffmpeg()), os.path.normcase(other.resolve()))

    def test_a_file_that_does_not_run_is_not_ffmpeg(self) -> None:
        other = self.folder / "elsewhere" / "ffmpeg.exe"
        other.parent.mkdir(parents=True)
        other.write_bytes(b"something else")
        self.assertIsNone(dependencies.locate_device_ffmpeg())


class RealProgramTests(unittest.TestCase):
    @unittest.skipIf(FFMPEG is None, "needs FFmpeg")
    def test_the_real_ffmpeg_identifies_itself(self) -> None:
        self.assertIn("ffmpeg version", dependencies.ffmpeg_version(FFMPEG))

    def test_a_truncated_program_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "ffmpeg.exe"
            broken.write_bytes(b"MZ" + b"\x00" * 4096)
            self.assertIsNone(dependencies.ffmpeg_version(broken))


if __name__ == "__main__":
    unittest.main()
