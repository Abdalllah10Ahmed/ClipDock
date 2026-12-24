from __future__ import annotations

import unittest

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from tests.gui_support import application
from youtube_downloader.gui import icons, themes
from youtube_downloader.gui.style import stylesheet
from youtube_downloader.gui.theme_picker import ThemePicker

# The darkest and lightest that Windows' blur was measured to show through,
# with a black and a white window behind ClipDock.
GLASS_EXTREMES = {True: ("#000000", "#a0a0a0"), False: ("#808080", "#ffffff")}

Paint = tuple[float, float, float]


def over(top: str, below: Paint) -> Paint:
    paint = themes.colour(top)
    alpha = paint.alphaF()
    return tuple(channel * alpha + under * (1 - alpha) for channel, under in zip((paint.redF(), paint.greenF(), paint.blueF()), below))  # type: ignore[return-value]


def luminance(paint: Paint) -> float:
    return themes.luminance(QColor.fromRgbF(*(min(1.0, max(0.0, channel)) for channel in paint)))


def contrast(first: Paint, second: Paint) -> float:
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def grounds(theme: themes.Theme) -> tuple[list[Paint], list[Paint]]:
    """What is behind the sidebar, and behind the page, at many points of the window."""

    if theme.backdrop != themes.SOLID:
        behind = [over(theme.colours.base, over(extreme, (0, 0, 0))) for extreme in GLASS_EXTREMES[theme.dark]]
        return behind, behind
    width, height = 160, 110
    picture = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(picture)
    theme.paint(painter, QRectF(0, 0, width, height))
    painter.end()
    points = {(x, y): picture.pixelColor(x, y) for x in range(0, width, 8) for y in range(0, height, 9)}
    found = {place: (ink.redF(), ink.greenF(), ink.blueF()) for place, ink in points.items()}
    # The sidebar is a fifth of a small window and less of a large one.
    return [paint for (x, _), paint in found.items() if x < width * 0.24], [paint for (x, _), paint in found.items() if x > width * 0.06]


class ThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        application()

    def test_text_is_readable_on_every_surface_of_every_theme(self) -> None:
        for theme in themes.every_theme():
            c = theme.colours
            sides, pages = grounds(theme)
            surfaces: dict[str, list[Paint]] = {"sidebar": sides, "selected": [over(c.selected, paint) for paint in sides], "page": [over(c.panel, paint) for paint in pages]}
            surfaces["mode"] = [over(c.selected, paint) for paint in surfaces["page"]]
            surfaces["card"] = [over(c.card, paint) for paint in surfaces["page"]]
            surfaces["field"] = [over(c.field, paint) for paint in (*surfaces["card"], *surfaces["page"])]
            surfaces["popup"] = [over(c.popup, (0, 0, 0))]
            surfaces["lit"] = [over(c.hover, paint) for name in ("card", "field", "popup") for paint in surfaces[name]]
            # What is chosen is written in the full ink, and so is what lights up.
            pairs = [(name, role) for name in surfaces for role in ("text", "muted") if role == "text" or name not in {"selected", "mode", "lit"}]
            for surface, role in (*pairs, ("card", "danger"), ("card", "success"), ("page", "danger")):
                worst = min(contrast(over(getattr(c, role), paint), paint) for paint in surfaces[surface])
                with self.subTest(theme=theme.id, surface=surface, role=role):
                    self.assertGreaterEqual(round(worst, 2), 4.5)
            # Icons need less than words do, but thin lines are easily lost.
            for surface, role in (("selected", "mark"), ("mode", "mark"), ("card", "mark")):
                worst = min(contrast(over(getattr(c, role), paint), paint) for paint in surfaces[surface])
                with self.subTest(theme=theme.id, surface=surface, role=role):
                    self.assertGreaterEqual(round(worst, 2), 3)
            for button in filter(None, (c.accent, c.accent_to)):
                for light in ("#00000000", c.hover):
                    with self.subTest(theme=theme.id, button=button, light=light):
                        self.assertGreaterEqual(round(contrast(over(c.on_accent, (0, 0, 0)), over(light, over(button, (0, 0, 0)))), 2), 4.5)

    def test_no_two_themes_look_alike(self) -> None:
        """Every pair differs clearly in its ground, its page or its accent."""

        def distance(first: Paint, second: Paint) -> float:
            return sum(abs(one - other) for one, other in zip(first, second))

        looks = {}
        for theme in themes.every_theme():
            sides, pages = grounds(theme)
            page = over(theme.colours.panel, pages[len(pages) // 2])
            looks[theme.id] = (sides[len(sides) // 2], page, over(theme.colours.accent, (0, 0, 0)))
        for name, look in looks.items():
            for other, its in looks.items():
                if name < other:
                    with self.subTest(f"{name} and {other}"):
                        self.assertGreater(sum(map(distance, look, its)), 0.3)

    def test_the_colour_of_windows_is_made_readable(self) -> None:
        for shade in ("#0078d4", "#ffb900", "#e3008c", "#00b294", "#4a5459", "#ffffff", "#000000"):
            with self.subTest(shade):
                c = themes.with_accent(themes._LIGHT, QColor(shade)).colours
                self.assertGreaterEqual(round(contrast(over(c.on_accent, (0, 0, 0)), over(c.accent, (0, 0, 0))), 2), 4.5)
                for theme in (themes._LIGHT, themes._DARK):
                    c = themes.with_accent(theme, QColor(shade)).colours
                    self.assertGreaterEqual(round(contrast(over(c.mark, (0, 0, 0)), over(c.selected, (0, 0, 0))), 2), 3)
        self.assertEqual(themes.with_accent(themes._LIGHT, QColor()), themes._LIGHT)

    def test_every_choice_leads_to_a_theme(self) -> None:
        known = {theme.id for theme in themes.every_theme()}
        for choice, _ in themes.CHOICES:
            for glass in (True, False):
                self.assertIn(themes.resolve(choice, glass_available=glass).id, known)

    def test_glass_falls_back_to_a_solid_theme(self) -> None:
        self.assertEqual(themes.resolve("glass", glass_available=False).backdrop, themes.SOLID)

    def test_every_theme_has_a_picture_of_its_own(self) -> None:
        picker = ThemePicker("dusk")
        picker.resize(780, 230)
        seen = set()
        for name, tile in picker.tiles.items():
            tile.resize(120, tile.height())
            tile.apply_colours(themes._LIGHT.colours)
            picture = tile.grab().toImage()
            self.assertGreater(len({picture.pixel(x, y) for x in range(0, 120, 3) for y in range(6, 70, 3)}), 4, name)
            seen.add(bytes(picture.constBits()))
        self.assertEqual((len(seen), picker.value), (len(themes.CHOICES), "dusk"))

    def test_the_stylesheet_has_no_leftover_placeholders(self) -> None:
        for theme in themes.every_theme():
            sheet = stylesheet(theme)
            self.assertNotIn("{{", sheet)
            self.assertEqual(sheet.count("{"), sheet.count("}"))

    def test_nothing_is_boxed_in_the_accent(self) -> None:
        """What is touched or chosen is shown in neutral shades."""

        for theme in themes.every_theme():
            accent = themes.css(theme.colours.accent)
            for rule in stylesheet(theme).split("}"):
                if ":focus" in rule or ":selected" in rule or ":hover" in rule or ":checked" in rule:
                    self.assertNotIn(accent, rule, theme.id)

    def test_every_icon_draws_something(self) -> None:
        for name in icons._SHAPES:
            picture = icons.pixmap(name, "#000000", 24, 1.0).toImage()
            self.assertTrue(any(picture.pixelColor(x, y).alpha() for x in range(24) for y in range(24)), name)


if __name__ == "__main__":
    unittest.main()
