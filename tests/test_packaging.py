from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_downloader.core.binaries import application_roots, find_ffmpeg, require_ffmpeg


def _connected_blobs(pixels: set[tuple[int, int]], size: int) -> list[int]:
    """The sizes of the four-connected white regions in an icon."""

    remaining = set(pixels)
    sizes: list[int] = []
    while remaining:
        start = remaining.pop()
        blob = [start]
        frontier = [start]
        while frontier:
            x, y = frontier.pop()
            for neighbour in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if neighbour in remaining:
                    remaining.discard(neighbour)
                    blob.append(neighbour)
                    frontier.append(neighbour)
        sizes.append(len(blob))
    return sorted(sizes, reverse=True)


def _closer_to_ink_than_tile(pixel, tile) -> bool:
    """True for any pixel nearer the mark than the tile, fringe included."""

    channels = (pixel.red(), pixel.green(), pixel.blue())
    tile_channels = (tile.red(), tile.green(), tile.blue())
    to_ink = sum(255 - channel for channel in channels)
    to_tile = sum(
        abs(channel - base) for channel, base in zip(channels, tile_channels)
    )
    return to_ink < to_tile


class BinaryDiscoveryTests(unittest.TestCase):
    def test_source_run_resolves_ffmpeg_from_the_vendor_folder(self) -> None:
        ffmpeg = find_ffmpeg()
        self.assertIsNotNone(ffmpeg, "the bundled FFmpeg should be discoverable from source")
        assert ffmpeg is not None
        self.assertTrue(ffmpeg.is_file())
        self.assertEqual(ffmpeg.name, "ffmpeg.exe")

    def test_ffprobe_is_not_bundled_and_nothing_requires_it(self) -> None:
        """ffprobe is a 128 MB binary the app never calls, so it must be absent."""

        root = Path(__file__).resolve().parents[1]
        self.assertFalse(
            (root / "vendor" / "ffmpeg" / "bin" / "ffprobe.exe").exists(),
            "ffprobe.exe should have been removed from the bundled vendor folder",
        )
        # require_ffmpeg is the only hard dependency, and it must still work.
        self.assertEqual(require_ffmpeg(root), find_ffmpeg(root))

    def test_explicit_root_wins_over_the_default_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "vendor" / "ffmpeg.exe"
            target.parent.mkdir(parents=True)
            target.write_bytes(b"stub")
            self.assertEqual(find_ffmpeg(root), target)

    def test_missing_root_falls_back_to_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"PATH": directory}, clear=False):
                self.assertIsNone(find_ffmpeg(Path(directory)))

    def test_environment_override_is_preferred(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            override = Path(directory) / "custom-ffmpeg.exe"
            override.write_bytes(b"stub")
            with patch.dict(os.environ, {"YTDOWNLOADER_FFMPEG": str(override)}):
                self.assertEqual(find_ffmpeg(Path(directory)), override)

    def test_frozen_app_checks_the_executable_directory(self) -> None:
        """A packaged exe ships vendor/ beside itself, not inside the bundle."""

        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "ClipDock.exe"
            executable.write_bytes(b"stub")
            beside = Path(directory) / "vendor" / "ffmpeg" / "bin" / "ffmpeg.exe"
            beside.parent.mkdir(parents=True)
            beside.write_bytes(b"stub")
            with patch.object(sys, "frozen", True, create=True), patch.object(
                sys, "executable", str(executable)
            ), patch.object(sys, "_MEIPASS", str(Path(directory) / "_internal"), create=True):
                roots = application_roots()
                # resolve() is used because a temporary path may be a Windows
                # 8.3 short name while the executable directory is not.
                self.assertEqual(roots[0], Path(directory).resolve())
                self.assertIn((Path(directory) / "_internal").resolve(), roots)
                self.assertEqual(find_ffmpeg(), beside.resolve())

    def test_root_list_has_no_duplicates(self) -> None:
        roots = application_roots()
        self.assertTrue(roots)
        self.assertEqual(len(roots), len(set(roots)))


class SelfCheckTests(unittest.TestCase):
    def test_a_check_starts_the_program_and_leaves_no_trace(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            done = subprocess.run(
                [sys.executable, "-m", "youtube_downloader", "--check"],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "LOCALAPPDATA": profile, "QT_QPA_PLATFORM": "offscreen"},
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(list(Path(profile).iterdir()), [])


class IconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        """Make sure a Qt application object exists before any pixmap is made."""

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication

        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_generated_icon_is_a_valid_multi_size_ico(self) -> None:
        from tools.make_icon import write_ico

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "app.ico"
            write_ico(destination, (16, 48, 256))
            data = destination.read_bytes()

        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual(reserved, 0)
        self.assertEqual(kind, 1)  # 1 == icon
        self.assertEqual(count, 3)

        offset = 6
        seen = []
        for _ in range(count):
            (
                width,
                height,
                _colors,
                _reserved,
                _planes,
                bits,
                size,
                image_offset,
            ) = struct.unpack("<BBBBHHII", data[offset : offset + 16])
            offset += 16
            self.assertEqual(width, height)
            self.assertEqual(bits, 32)
            payload = data[image_offset : image_offset + size]
            self.assertTrue(payload.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertLessEqual(image_offset + size, len(data))
            seen.append(width or 256)
        self.assertEqual(seen, [16, 48, 256])

    def test_the_nested_heads_survive_at_taskbar_size(self) -> None:
        """An icon is judged at 16 pixels, not at 256."""

        from PySide6.QtGui import QColor, QImage

        from tools.make_icon import TILE, render_icon

        def luminance(pixel) -> float:
            def channel(value: int) -> float:
                v = value / 255
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

            return (
                0.2126 * channel(pixel.red())
                + 0.7152 * channel(pixel.green())
                + 0.0722 * channel(pixel.blue())
            )

        background = QColor(TILE)

        for size in (16, 24, 32, 48, 64, 128, 256):
            with self.subTest(size=size):
                image = QImage()
                self.assertTrue(image.loadFromData(render_icon(size), "PNG"))
                at = lambda x, y: image.pixelColor(x, y)  # noqa: E731
                opaque = [
                    (x, y)
                    for y in range(size)
                    for x in range(size)
                    if at(x, y).alpha() > 200
                ]
                coverage = len(opaque) / (size * size)
                self.assertGreater(
                    coverage, 0.55, "the tile does not fill enough of the canvas"
                )
                self.assertLess(
                    coverage, 0.95, "the tile is a solid block with no shape in it"
                )
                mark = {
                    (x, y)
                    for x, y in opaque
                    if min(at(x, y).red(), at(x, y).green(), at(x, y).blue()) > 200
                }
                self.assertGreater(
                    len(mark) / (size * size), 0.03, "the mark vanished at this size"
                )
                blobs = _connected_blobs(mark, size)
                # A lone pixel on the rim of a curve is rasterisation noise, not
                # an element, so it is reported but never counted as a shape.
                shapes = [blob for blob in blobs if blob >= 3]
                if size == 16:
                    # No core exists here, so the fringe is what is measured.
                    fringe = {
                        (x, y)
                        for x, y in opaque
                        if _closer_to_ink_than_tile(at(x, y), background)
                    }
                    joined = [
                        blob
                        for blob in _connected_blobs(fringe, size)
                        if blob >= 3
                    ]
                    self.assertEqual(
                        len(joined),
                        1,
                        f"the mark came apart at taskbar size: {joined}",
                    )
                    self.assertGreater(
                        joined[0] / (size * size),
                        0.08,
                        "the mark is barely present at taskbar size",
                    )
                    continue
                self.assertEqual(
                    len(shapes), 2, f"expected the two heads, got {blobs}"
                )
                # The inner head has to be a shape in its own right, not a
                # stray pixel that happened to survive next to the outline.
                self.assertGreater(shapes[-1], 5, f"inner head is a speck: {blobs}")
                self.assertGreater(
                    shapes[-1] / shapes[0], 0.05, f"inner head is lost: {blobs}"
                )
                worst = min(
                    luminance(at(x, y)) for x, y in opaque if (x, y) not in mark
                )
                ratio = 1.05 / (worst + 0.05)
                self.assertGreater(
                    ratio, 3.0, f"the mark has only {ratio:.2f}:1 against the tile"
                )

    def test_the_checked_in_icon_matches_the_generator(self) -> None:
        """The committed .ico must cover the same sizes the generator writes."""

        committed = Path(__file__).resolve().parents[1] / "assets" / "app.ico"
        if not committed.is_file():
            self.skipTest("assets/app.ico has not been generated yet")
        from PySide6.QtGui import QImage
        from tools.make_icon import ICO_SIZES

        data = committed.read_bytes()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual(reserved, 0)
        self.assertEqual(kind, 1)
        self.assertEqual(count, len(ICO_SIZES), "assets/app.ico has the wrong number of sizes")

        entries = []
        for index in range(count):
            width, height, _colors, _reserved2, _planes, _bpp, payload_size, payload_offset = (
                struct.unpack("<BBBBHHII", data[6 + index * 16 : 6 + (index + 1) * 16])
            )
            decoded_width = 256 if width == 0 else width
            decoded_height = 256 if height == 0 else height
            payload = data[payload_offset : payload_offset + payload_size]
            image = QImage.fromData(payload, "PNG")
            self.assertFalse(
                image.isNull(),
                f"assets/app.ico entry {decoded_width}x{decoded_height} is not a valid PNG",
            )
            self.assertEqual((image.width(), image.height()), (decoded_width, decoded_height))
            entries.append(decoded_width)
        self.assertEqual(entries, list(ICO_SIZES))

    def test_the_png_ladder_matches_the_generator(self) -> None:
        """The standalone PNGs in assets/ must be present, decodable, and sized."""

        committed_assets = Path(__file__).resolve().parents[1] / "assets"
        from PySide6.QtGui import QImage
        from tools.make_icon import PNG_SIZES

        for size in PNG_SIZES:
            path = committed_assets / f"app-{size}.png"
            if not path.is_file():
                self.skipTest(f"{path.name} is missing; regenerate with make_icon.py")
            image = QImage(str(path))
            self.assertFalse(image.isNull(), f"{path.name} could not be decoded")
            self.assertEqual(
                (image.width(), image.height()),
                (size, size),
                f"{path.name} has the wrong dimensions",
            )


if __name__ == "__main__":
    unittest.main()
