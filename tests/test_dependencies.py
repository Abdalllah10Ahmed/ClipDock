"""Finding and installing FFmpeg.  A small stand-in replaces the download."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

from tests.support import FFMPEG
from youtube_downloader.core import dependencies
from youtube_downloader.core.errors import CancelledError, DependencyError

PROGRAM = b"MZ stand-in for ffmpeg"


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
        self.patch(dependencies, "_DOWNLOAD_RETRY_WAITS", (0.0, 0.0))
        dependencies.forget_discovery()
        self.addCleanup(dependencies.forget_discovery)

    def patch(self, *arguments: object) -> None:
        patcher = mock.patch.object(*arguments)
        patcher.start()
        self.addCleanup(patcher.stop)


class InstallTests(Case):
    def install(self, files: dict[str, bytes] | None = None, *, binary: bytes = PROGRAM, archive_ok: bool = True, cancelled: bool = False) -> Path:
        source = self.folder / "download.zip"
        with zipfile.ZipFile(source, "w") as archive:
            for name, content in (files or {"build/bin/ffmpeg.exe": binary}).items():
                archive.writestr(name, content)
        self.events = []

        def download(destination: Path, progress, is_cancelled) -> None:
            progress(dependencies.ProgressEvent("installing", 50, "Downloading FFmpeg"))
            destination.write_bytes(source.read_bytes())

        digest = hashlib.sha256(source.read_bytes()).hexdigest() if archive_ok else "0" * 64
        with (
            mock.patch.object(dependencies, "_download_archive", download), mock.patch.object(dependencies, "FFMPEG_ARCHIVE_SHA256", digest),
            mock.patch.object(dependencies, "FFMPEG_BINARY_SHA256", hashlib.sha256(PROGRAM).hexdigest()),
        ):
            return dependencies.install_ffmpeg(self.events.append, lambda: cancelled)

    def test_a_verified_download_is_installed_for_everyone(self) -> None:
        self.assertEqual(self.install(), self.shared / "ffmpeg.exe")
        self.assertEqual(dependencies.locate_device_ffmpeg().read_bytes(), PROGRAM)
        self.assertTrue(all(event.percent is not None and event.message for event in self.events))

    def test_a_locked_down_computer_gets_a_copy_for_one_user(self) -> None:
        with mock.patch.object(dependencies, "_is_writable_directory", lambda folder: folder == self.own):
            self.assertEqual(self.install(), self.own / "ffmpeg.exe")

    def test_anything_unexpected_is_refused_and_leaves_nothing(self) -> None:
        for reason, choices in {"archive": {"archive_ok": False}, "program": {"binary": b"something else"}, "contents": {"files": {"readme.txt": b"x"}}}.items():
            with self.subTest(reason), self.assertRaises(DependencyError):
                self.install(**choices)
            self.assertIsNone(dependencies.installed_ffmpeg())

    def test_cancelling_leaves_nothing(self) -> None:
        with self.assertRaises(CancelledError):
            self.install(cancelled=True)
        self.assertIsNone(dependencies.installed_ffmpeg())

    def test_a_working_copy_is_not_downloaded_again(self) -> None:
        self.shared.mkdir()
        (self.shared / "ffmpeg.exe").write_bytes(PROGRAM)
        with mock.patch.object(dependencies, "_download_archive", side_effect=AssertionError("downloaded again")):
            self.assertEqual(dependencies.install_ffmpeg(lambda _event: None, lambda: False), self.shared / "ffmpeg.exe")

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


class DownloadTests(Case):
    def attempts(self, *failures: BaseException) -> int:
        remaining, calls = list(failures), []

        def once(destination: Path, progress, is_cancelled) -> None:
            calls.append(1)
            if remaining:
                raise remaining.pop(0)

        with mock.patch.object(dependencies, "_download_archive_once", once):
            dependencies._download_archive(self.folder / "x.zip", lambda _event: None, lambda: False)
        return len(calls)

    def test_a_dropped_connection_is_tried_again(self) -> None:
        self.assertEqual(self.attempts(ConnectionResetError("reset"), TimeoutError("timed out")), 3)

    def test_an_answer_that_will_not_change_is_reported_at_once(self) -> None:
        for status, words in ((404, "no longer exists"), (403, "refused")):
            with self.subTest(status), self.assertRaisesRegex(DependencyError, words):
                self.attempts(*[urllib.error.HTTPError("https://x", status, "", None, None) for _ in range(2)])  # type: ignore[arg-type]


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
