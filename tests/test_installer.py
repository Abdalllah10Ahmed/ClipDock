"""The installer script and the build: what a person's computer ends up with."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

from youtube_downloader import WEBSITE, __version__

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SCRIPT = (ROOT / "scripts/clipdock.iss").read_text(encoding="utf-8")
BUILD = (ROOT / "scripts/build_exe.ps1").read_text(encoding="utf-8")


def section(name: str) -> str:
    match = re.search(rf"^\[{name}\]$(.*?)(?=^\[|\Z)", SCRIPT, re.M | re.S)
    return "\n".join(line for line in (match.group(1) if match else "").splitlines() if not line.startswith(";"))


def setting(name: str) -> str:
    return re.search(rf"^{name}=(.*)$", section("Setup"), re.M).group(1)


class InstallerTests(unittest.TestCase):
    def test_it_names_the_same_version_as_the_program(self) -> None:
        self.assertIn(f'#define ProductVersion "{__version__}"', SCRIPT)

    def test_windows_and_the_program_know_the_same_website(self) -> None:
        self.assertEqual(WEBSITE, "https://getclipdock.github.io/")
        self.assertIn(f'#define ProductSite "{WEBSITE}"', SCRIPT)
        self.assertEqual(setting("AppPublisherURL"), "{#ProductSite}")

    def test_an_update_replaces_the_old_version(self) -> None:
        self.assertIn('#define ProductAppId "{{00AB9811-ADF8-4A3C-AC93-3CDACB060EF1}"', SCRIPT)
        self.assertIn(r"{app}\_internal", section("InstallDelete"))

    def test_it_never_needs_an_administrator(self) -> None:
        self.assertEqual(setting("PrivilegesRequired"), "lowest")
        self.assertTrue(setting("DefaultDirName").startswith("{localappdata}"))
        self.assertNotIn("HKLM", SCRIPT)

    def test_nothing_extra_is_ticked(self) -> None:
        for line in section("Tasks").strip().splitlines():
            self.assertIn("Flags: unchecked", line)

    def test_starting_with_windows_is_taken_back_when_not_wanted(self) -> None:
        entries = [line for line in section("Registry").splitlines() if r"CurrentVersion\Run" in line]
        self.assertTrue(any("uninsdeletevalue" in line and "Tasks: openatsignin" in line for line in entries))
        self.assertTrue(any("deletevalue;" in line and "Tasks: not openatsignin" in line for line in entries))

    def test_browser_links_are_registered_and_removed(self) -> None:
        registry = section("Registry")
        self.assertIn(r'Software\Classes\clipdock"; ValueType: string; ValueName: ""; ValueData: "URL:{#ProductName}"; Flags: uninsdeletekey', registry)
        self.assertIn(r'""%1"""', registry)

    def test_uninstalling_leaves_the_users_files_alone(self) -> None:
        self.assertEqual(section("UninstallDelete").strip(), r'Type: files; Name: "{localappdata}\{#ProductName}\runtime\ffmpeg*.zip.part"')

    def test_it_shows_clipdocks_own_pictures_in_light_and_dark(self) -> None:
        for name in ("WizardImageFile", "WizardSmallImageFile"):
            self.assertTrue((ROOT / "scripts" / setting(name)).is_file(), name)
            self.assertEqual(setting(f"{name}DynamicDark"), setting(name))


class BuildTests(unittest.TestCase):
    def test_the_small_build_still_solves_youtubes_challenge(self) -> None:
        for piece in ("vendor\\quickjs", "yt_dlp_ejs", "curl_cffi", '"browser"', '"assets"'):
            self.assertIn(piece, BUILD)

    def test_the_program_is_started_before_it_is_called_built(self) -> None:
        self.assertIn('"--check"', BUILD)
        self.assertLess(BUILD.index("$check.ExitCode"), BUILD.index("The self-check passed"))

    def test_the_program_file_names_its_version(self) -> None:
        from tools.make_version_file import render

        resource = render("ClipDock", __version__, "ClipDock")
        self.assertIn(f"StringStruct(u'FileVersion', u'{__version__}')", resource)
        self.assertIn("--version-file", BUILD)

    def test_everything_downloaded_is_pinned_by_checksum(self) -> None:
        from tools import fetch_dependencies

        for digest in (fetch_dependencies.QUICKJS_SHA256, fetch_dependencies.FFMPEG_ARCHIVE_SHA256, fetch_dependencies.FFMPEG_BINARY_SHA256):
            self.assertRegex(digest, r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
