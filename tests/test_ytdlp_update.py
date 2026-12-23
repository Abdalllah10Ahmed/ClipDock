from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from youtube_downloader.core import ytdlp
from youtube_downloader.core.errors import CancelledError, DownloadFailure


def wheel(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


ENGINE = wheel({"yt_dlp/__init__.py": "", "yt_dlp-2099.1.2.dist-info/METADATA": "Name: yt-dlp\nVersion: 2099.1.2\n"})
SOLVER = wheel({"yt_dlp_ejs/__init__.py": ""})


class UpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(ytdlp._use, None)
        self.root = Path(folder.name) / "ClipDock" / "engine"
        self.payloads = {"yt-dlp": ENGINE, "yt-dlp-ejs": SOLVER}
        self.digests: dict[str, str] = {}
        for patcher in (mock.patch.dict(os.environ, {"LOCALAPPDATA": folder.name}), mock.patch.object(ytdlp, "_get", self.answer)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, url: str, limit: int, timeout: float = 0) -> bytes:
        if url == ytdlp.LATEST_RELEASE_URL:
            return json.dumps({"tag_name": "2099.01.02"}).encode()
        for name in ("yt-dlp-ejs", "yt-dlp"):
            if url.startswith(f"https://pypi.org/pypi/{name}/"):
                digest = self.digests.get(name) or hashlib.sha256(self.payloads[name]).hexdigest()
                entry = {"url": f"{ytdlp.WHEEL_HOST}{name}-py3-none-any.whl", "digests": {"sha256": digest}}
                return json.dumps({"urls": [entry], "info": {"requires_dist": ['yt-dlp-ejs==1.2.3; extra == "default"']}}).encode()
            if url.endswith(f"/{name}-py3-none-any.whl"):
                return self.payloads[name]
        raise AssertionError(url)

    def install(self, starts: bool = True, **choices) -> str:
        with mock.patch.object(ytdlp, "_starts", return_value=starts):
            return ytdlp.install("2099.01.02", **choices)

    def test_versions_compare_as_numbers(self) -> None:
        self.assertEqual(ytdlp.version_key("2026.08.19"), ytdlp.version_key("2026.8.19"))
        self.assertTrue(ytdlp.EngineUpdate("2026.9.30", "2026.10.01").available)
        self.assertFalse(ytdlp.EngineUpdate("2026.10.01", "2026.10.1").available)

    def test_a_good_update_is_selected_with_its_solver(self) -> None:
        self.assertTrue(ytdlp.check_for_update().available)
        self.install()
        self.assertEqual(ytdlp._selected_folder(), self.root / "2099.01.02")
        self.assertTrue((self.root / "2099.01.02" / "yt_dlp_ejs").is_dir())
        self.assertFalse((self.root / "2099.01.02.new").exists())

    def test_an_update_that_does_not_start_is_never_selected(self) -> None:
        with self.assertRaises(DownloadFailure):
            self.install(starts=False)
        self.assertIsNone(ytdlp._selected_folder())
        self.assertEqual([path.name for path in self.root.iterdir()], [])

    def test_a_wrong_checksum_is_refused(self) -> None:
        self.digests["yt-dlp"] = "0" * 64
        with self.assertRaises(DownloadFailure):
            self.install()
        self.assertIsNone(ytdlp._selected_folder())

    def test_a_package_cannot_write_outside_its_folder(self) -> None:
        self.payloads["yt-dlp"] = wheel({"../../evil.py": "x"})
        with self.assertRaises(DownloadFailure):
            self.install()
        self.assertFalse(list(self.root.parent.parent.rglob("evil.py")))

    def test_cancelling_leaves_nothing_behind(self) -> None:
        with self.assertRaises(CancelledError):
            self.install(is_cancelled=lambda: True)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_going_back_uses_the_built_in_copy(self) -> None:
        self.install()
        before = dict(sys.modules)
        try:
            ytdlp.reset()
        finally:
            sys.modules.update(before)
        self.assertIsNone(ytdlp._selected_folder())

    def test_an_update_older_than_the_built_in_copy_is_ignored(self) -> None:
        folder = self.root / "2020.01.01"
        (folder / "yt_dlp").mkdir(parents=True)
        (folder / "yt_dlp" / "__init__.py").touch()
        (self.root / "current.txt").write_text("2020.01.01", encoding="utf-8")
        self.assertIsNone(ytdlp._selected_folder())

    def test_the_self_check_accepts_a_real_copy_and_refuses_an_empty_one(self) -> None:
        import yt_dlp

        self.root.mkdir(parents=True)
        self.assertFalse(ytdlp._starts(self.root))
        self.assertTrue(ytdlp._starts(Path(yt_dlp.__file__).resolve().parents[1]))


if __name__ == "__main__":
    unittest.main()
