from __future__ import annotations

import argparse
import math
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

# One flat graphite, and white on it.
TILE = "#14171c"
INK = "#ffffff"

# The sizes the .ico carries.  256 is a ceiling imposed by the format rather than chosen
# here: an ICO directory entry stores width and height in a single byte each, where 0
# means 256, so the format cannot describe a 512-pixel entry at all.
ICO_SIZES = (16, 32, 48, 64, 128, 256)

# The standalone PNGs.  Anything the Windows shell draws is capped at 256 by the
# limit above, so a larger master has to be its own file: a web page, a document
# or a splash screen cannot upscale a 256-pixel source and call the result sharp.
PNG_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512, 1024)


def _rounded_polygon(points, radius: float) -> QPainterPath:
    """A polygon with every corner replaced by a curve tangent to both edges."""

    count = len(points)
    entries: list[tuple[float, float]] = []
    exits: list[tuple[float, float]] = []
    for index, (x, y) in enumerate(points):
        previous = points[(index - 1) % count]
        following = points[(index + 1) % count]
        ax, ay = x - previous[0], y - previous[1]
        bx, by = following[0] - x, following[1] - y
        la = math.hypot(ax, ay) or 1.0
        lb = math.hypot(bx, by) or 1.0
        r = min(radius, la / 2, lb / 2)
        entries.append((x - ax / la * r, y - ay / la * r))
        exits.append((x + bx / lb * r, y + by / lb * r))
    path = QPainterPath()
    path.moveTo(*exits[0])
    for index in range(1, count + 1):
        corner = index % count
        path.lineTo(*entries[corner])
        path.quadTo(*points[corner], *exits[corner])
    path.closeSubpath()
    return path


def _arrow_head(
    tip: tuple[float, float],
    direction: tuple[float, float],
    length: float,
    width: float,
    roundness: float,
) -> QPainterPath:
    """A download arrowhead whose axis follows ``direction``."""

    dx, dy = direction
    norm = math.hypot(dx, dy) or 1.0
    dx, dy = dx / norm, dy / norm
    nx, ny = -dy, dx
    base_x, base_y = tip[0] - dx * length, tip[1] - dy * length
    return _rounded_polygon(
        [
            tip,
            (base_x - nx * width / 2, base_y - ny * width / 2),
            (base_x + nx * width / 2, base_y + ny * width / 2),
        ],
        roundness,
    )


def _stroke(painter: QPainter, path: QPainterPath, ink: QColor, width: float) -> None:
    """Stroke a closed outline with round caps and round joins."""

    painter.save()
    pen = QPen(ink)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    painter.restore()


def _draw_mark(painter: QPainter, area: QRectF, ink: QColor) -> None:
    """The two arrowheads, without the tile, filling a square ``area``."""

    painter.save()
    painter.translate(area.topLeft())
    painter.scale(area.width(), area.height())
    # Zoom the mark 8% about its centre.  At the coordinates below it spans
    # about 63% of the canvas, and at 256 pixels anything smaller reads as an
    # afterthought floating in the middle of the tile.
    painter.translate(0.5, 0.5)
    painter.scale(1.08, 1.08)
    painter.translate(-0.5, -0.5)

    # The outer head: the main component, and the one that has to hold the shape at
    # 16 pixels.
    _stroke(
        painter,
        _arrow_head((0.500, 0.805), (0.0, 1.0), 0.500, 0.585, 0.075),
        ink,
        0.082,
    )
    # The inner head.  At 0.265 wide the clearance between the two heads is
    # about 0.028 of the canvas at its tightest, and that tightest point is
    # the inner head's base corners rather than its tip.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(ink))
    painter.drawPath(_arrow_head((0.500, 0.695), (0.0, 1.0), 0.235, 0.265, 0.050))
    painter.restore()


def _encoded(pixmap: QPixmap) -> bytes:
    # The QByteArray must outlive the QBuffer, so it is kept as a named local.
    storage = QByteArray()
    buffer = QBuffer(storage)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not pixmap.save(buffer, "PNG"):
        raise RuntimeError("Qt could not encode the icon as PNG.")
    buffer.close()
    return bytes(storage)


def render_icon(size: int) -> bytes:
    """Render one square app icon and return its encoded PNG bytes."""

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        inset = size * 0.045
        span = size - inset * 2

        # The tile.  Square and full-bleed apart from a small margin, because
        # the taskbar and Alt-Tab both expect roughly square art.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(TILE)))
        painter.drawRoundedRect(
            QRectF(inset, inset, span, span), span * 0.235, span * 0.235
        )
        _draw_mark(painter, QRectF(inset, inset, span, span), QColor(INK))
    finally:
        painter.end()
    return _encoded(pixmap)


def render_side(width: int, height: int) -> bytes:
    """The picture on the installer's last page: the mark, alone on its graphite."""

    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(TILE))
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        size = width * 0.7
        _draw_mark(painter, QRectF((width - size) / 2, (height - size) * 0.44, size, size), QColor(INK))
    finally:
        painter.end()
    return _encoded(pixmap)


def write_installer_pictures(directory: Path) -> list[Path]:
    """The two pictures scripts/clipdock.iss asks for, large enough for any screen."""

    directory.mkdir(parents=True, exist_ok=True)
    pictures = {directory / "side.png": render_side(410, 785), directory / "logo.png": render_icon(148)}
    for path, content in pictures.items():
        path.write_bytes(content)
    return list(pictures)


def write_pngs(directory: Path, sizes: tuple[int, ...] = PNG_SIZES) -> list[Path]:
    """Write one PNG per size into ``directory`` and return the paths written."""

    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for size in sizes:
        target = directory / f"app-{size}.png"
        target.write_bytes(render_icon(size))
        written.append(target)
    return written


def write_ico(path: Path, sizes: tuple[int, ...] = ICO_SIZES) -> None:
    """Write a Windows .ico file containing one PNG entry per size."""

    images = [(size, render_icon(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    directory = b""
    offset = len(header) + 16 * len(images)
    for size, payload in images:
        # A dimension byte of 0 means 256 pixels.
        encoded_dimension = 0 if size >= 256 else size
        directory += struct.pack(
            "<BBBBHHII",
            encoded_dimension,
            encoded_dimension,
            0,
            0,
            1,
            32,
            len(payload),
            offset,
        )
        offset += len(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + directory + b"".join(payload for _size, payload in images))


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the application icon.")
    parser.add_argument(
        "--output",
        default=str(Path(__file__).resolve().parents[1] / "assets" / "app.ico"),
        help="Destination .ico path.",
    )
    parser.add_argument(
        "--png-dir",
        default=None,
        help="Where to write the standalone PNG ladder. Defaults to the folder "
        "holding the .ico; pass 'none' to skip.",
    )
    parser.add_argument(
        "--installer-dir",
        default=None,
        help="Where to write the installer's pictures. Left out, none are written.",
    )
    arguments = parser.parse_args()
    # A QGuiApplication must stay alive while QPixmap objects are used.
    app = QGuiApplication.instance() or QGuiApplication([])
    try:
        destination = Path(arguments.output)
        write_ico(destination, ICO_SIZES)
        print(f"Wrote {destination} ({destination.stat().st_size} bytes)")

        png_dir_arg = arguments.png_dir
        if png_dir_arg and png_dir_arg.strip().lower() == "none":
            png_dir = None
        else:
            png_dir = Path(png_dir_arg) if png_dir_arg else destination.parent
        if png_dir is not None:
            written = write_pngs(png_dir, PNG_SIZES)
            if written:
                print(f"Wrote {len(written)} PNGs in {png_dir}")
        if arguments.installer_dir:
            print(f"Wrote {len(write_installer_pictures(Path(arguments.installer_dir)))} pictures in {arguments.installer_dir}")
    finally:
        del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())