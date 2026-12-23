from __future__ import annotations

import unittest

from tests.gui_support import application
from youtube_downloader.gui import icons, themes
from youtube_downloader.gui.style import stylesheet

# The darkest and lightest that Windows' blur was measured to show through,
# with a black and a white window behind ClipDock.
GLASS_EXTREMES = {True: ("#000000", "#a0a0a0"), False: ("#808080", "#ffffff")}


def over(top: str, below: tuple[float, float, float]) -> tuple[float, float, float]:
    paint = themes.colour(top)
    alpha = paint.alphaF()
    return tuple(channel * alpha + under * (1 - alpha) for channel, under in zip((paint.redF(), paint.greenF(), paint.blueF()), below))  # type: ignore[return-value]


def luminance(rgb: tuple[float, float, float]) -> float:
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: tuple[float, float, float], second: tuple[float, float, float]) -> float:
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class ThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        application()

    def test_text_is_readable_on_every_surface_of_every_theme(self) -> None:
        for theme in themes.every_theme():
            c = theme.colours
            behind = theme.gradient or (GLASS_EXTREMES[theme.dark] if theme.backdrop != themes.SOLID else ("#000000",))
            for stop in behind:
                base = over(c.base, over(stop, (0, 0, 0)))
                panel = over(c.panel, base)
                card = over(c.card, panel)
                field = over(c.field, card)
                surfaces = {"sidebar": base, "selected": over(c.selected, base), "page": panel, "card": card, "field": field, "popup": over(c.popup, panel)}
                pairs = [(name, role, getattr(c, role)) for name in surfaces for role in ("text", "muted")]
                pairs += [("card", "danger", c.danger), ("card", "success", c.success)]
                for surface, role, ink in pairs:
                    with self.subTest(theme=theme.id, behind=stop, surface=surface, role=role):
                        self.assertGreaterEqual(round(contrast(over(ink, surfaces[surface]), surfaces[surface]), 2), 4.5)
                for button in (c.accent, c.accent_hover):
                    with self.subTest(theme=theme.id, button=button):
                        self.assertGreaterEqual(round(contrast(over(c.on_accent, (0, 0, 0)), over(button, card)), 2), 4.5)

    def test_every_choice_leads_to_a_theme(self) -> None:
        for choice, _ in themes.CHOICES:
            for glass in (True, False):
                self.assertIn(themes.resolve(choice, glass_available=glass), themes.every_theme())

    def test_glass_falls_back_to_a_solid_theme(self) -> None:
        self.assertEqual(themes.resolve("glass", glass_available=False).backdrop, themes.SOLID)

    def test_the_stylesheet_has_no_leftover_placeholders(self) -> None:
        for theme in themes.every_theme():
            sheet = stylesheet(theme.colours)
            self.assertNotIn("{{", sheet)
            self.assertEqual(sheet.count("{"), sheet.count("}"))

    def test_every_icon_draws_something(self) -> None:
        for name in icons._SHAPES:
            picture = icons.pixmap(name, "#000000", 24, 1.0).toImage()
            self.assertTrue(any(picture.pixelColor(x, y).alpha() for x in range(24) for y in range(24)), name)


if __name__ == "__main__":
    unittest.main()
