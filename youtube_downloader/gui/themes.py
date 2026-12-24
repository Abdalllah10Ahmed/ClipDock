"""The looks.  Each has the same few colour roles, and a character of its own."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPixmap, QRadialGradient

from .frame import ACRYLIC, SOLID

SYSTEM, GLASS = "system", "glass"


@dataclass(frozen=True)
class Colours:
    """``base`` is the sidebar, ``panel`` the page, ``card`` what sits on it."""

    base: str
    panel: str
    card: str
    field: str
    line: str
    text: str
    muted: str
    accent: str
    on_accent: str
    # What is chosen, and what the mouse is over.  Never the accent: a coloured
    # box around everything that is touched is tiring to look at.
    selected: str
    danger: str
    success: str
    # Menus and lists open in windows of their own, so they are always solid.
    popup: str
    # The other end, where the accent runs from one colour into another.
    accent_to: str = ""
    # The accent for icons, where a thin line in it would be hard to see.
    accent_line: str = ""
    # How round buttons and fields are.
    radius: int = 8

    @property
    def mark(self) -> str:
        return self.accent_line or self.accent

    @property
    def hover(self) -> str:
        """A trace of the ink, which is right on any background."""

        return f"{self.text[:7]}17"

    @property
    def faint(self) -> str:
        """For what cannot be used right now: readable, but clearly off."""

        return f"{self.muted[:7]}80"

    @property
    def ring(self) -> str:
        """Around a field that is being typed in."""

        return f"{self.muted[:7]}99"


@dataclass(frozen=True)
class Light:
    """A soft light behind the window.  Place and size are parts of its width and height."""

    x: float
    y: float
    size: float
    colour: str


@dataclass(frozen=True)
class Theme:
    id: str
    dark: bool
    colours: Colours
    backdrop: int = SOLID
    # Drawn behind everything, from the top left to the bottom right.
    gradient: tuple[str, ...] = ()
    lights: tuple[Light, ...] = ()
    # Fine noise.  It gives paper its feel and keeps dark gradients free of steps.
    grain: float = 0.0
    card_radius: int = 12
    line_width: int = 1
    # Set in another typeface, headings change the whole mood.
    heading: str = ""

    @property
    def plain(self) -> bool:
        return not (self.gradient or self.lights or self.grain)

    def paint(self, painter: QPainter, area: QRectF) -> None:
        """What is behind the sidebar and the page, for a window of this size."""

        if not self.gradient:
            painter.fillRect(area, colour(self.colours.base))
        else:
            ramp = QLinearGradient(area.topLeft(), area.bottomRight())
            for position, stop in enumerate(self.gradient):
                ramp.setColorAt(position / (len(self.gradient) - 1), colour(stop))
            painter.fillRect(area, ramp)
        for light in self.lights:
            reach = light.size * max(area.width(), area.height())
            glow = QRadialGradient(QPointF(area.x() + light.x * area.width(), area.y() + light.y * area.height()), reach)
            shine, gone = colour(light.colour), colour(light.colour)
            gone.setAlpha(0)
            half = QColor(shine)
            half.setAlphaF(shine.alphaF() * 0.4)
            glow.setColorAt(0.0, shine)
            glow.setColorAt(0.45, half)
            glow.setColorAt(1.0, gone)
            painter.fillRect(area, glow)
        if self.gradient:
            painter.fillRect(area, colour(self.colours.base))

    def paint_grain(self, painter: QPainter, area: QRectF) -> None:
        if self.grain:
            painter.save()
            painter.setOpacity(self.grain)
            painter.drawTiledPixmap(area, _noise())
            painter.restore()


@lru_cache(maxsize=1)
def _noise() -> QPixmap:
    import random

    size, chance = 160, random.Random(7)
    picture = QImage(bytes(chance.randrange(256) for _ in range(size * size)), size, size, size, QImage.Format.Format_Grayscale8)
    return QPixmap.fromImage(picture.copy())


def colour(text: str) -> QColor:
    """Read "#rrggbb" or "#rrggbbaa".  Qt expects the alpha first."""

    return QColor(f"#{text[7:9]}{text[1:7]}") if len(text) == 9 else QColor(text)


def css(text: str) -> str:
    value = colour(text)
    return f"rgba({value.red()}, {value.green()}, {value.blue()}, {value.alphaF():.3f})"


def luminance(ink: QColor) -> float:
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in (ink.redF(), ink.greenF(), ink.blueF())]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


# -------------------------------------------------------------------- the looks

_LIGHT = Theme("light", False, Colours(
    base="#f1f2f5", panel="#ffffff", card="#ffffff", field="#f3f4f7", line="#e3e5ea", text="#1b1f27", muted="#5d6472", accent="#3a5bd0", on_accent="#ffffff",
    selected="#e4e6ec", danger="#b3261e", success="#1f7a45", popup="#ffffff",
))
_DARK = Theme("dark", True, Colours(
    base="#17191d", panel="#1d2025", card="#24282f", field="#2d323a", line="#31363f", text="#e8eaee", muted="#a4abb8", accent="#4260cf", on_accent="#ffffff",
    selected="#2a2e36", danger="#ff9c93", success="#7fd3a2", popup="#262a31", accent_line="#7c93f0",
))
# Pure black, and white where other themes have a colour.
_MIDNIGHT = Theme("midnight", True, Colours(
    base="#000000", panel="#000000", card="#0b0b0c", field="#18181b", line="#27272b", text="#fafafa", muted="#a0a0aa", accent="#ffffff", on_accent="#000000",
    selected="#1d1d20", danger="#ff8f87", success="#7ee2a8", popup="#111113", radius=10,
), card_radius=14)
# A page from an old book: cream, brown ink and a serif.
_PAPER = Theme("paper", False, Colours(
    base="#eae0cd", panel="#f6efe1", card="#fffaef", field="#f0e6d3", line="#d9cab0", text="#33271a", muted="#6b5a45", accent="#a03f22", on_accent="#fffaef",
    selected="#dccdb2", danger="#9c1f16", success="#3a6631", popup="#fffaef", radius=4,
), grain=0.035, card_radius=6, heading="Georgia")
_MATCHA = Theme("matcha", False, Colours(
    base="#d5e3c9", panel="#edf4e6", card="#fbfdf8", field="#e4eedb", line="#c8d9bb", text="#1c2a1a", muted="#4c5c48", accent="#33693f", on_accent="#ffffff",
    selected="#bfd3b0", danger="#a3211a", success="#33693f", popup="#fbfdf8", radius=17,
), card_radius=20)
_MOCHA = Theme("mocha", True, Colours(
    base="#1d1613", panel="#261e1a", card="#322823", field="#40342d", line="#46392f", text="#f5ebe0", muted="#c4b1a0", accent="#e3a869", on_accent="#2b1a0c",
    selected="#3b2f28", danger="#ffa08f", success="#b0d391", popup="#322823", radius=12,
), card_radius=16)
_GLASS_LIGHT = Theme("glass-light", False, Colours(
    base="#f4f6fa8c", panel="#ffffff9e", card="#ffffffa8", field="#ffffffc8", line="#ffffffd0", text="#131820", muted="#434a57", accent="#0b62d6", on_accent="#ffffff",
    selected="#ffffffd0", danger="#a3211a", success="#17653a", popup="#f9fafc", radius=17,
), ACRYLIC, card_radius=20)
_GLASS_DARK = Theme("glass-dark", True, Colours(
    base="#10131880", panel="#171b22a8", card="#ffffff14", field="#ffffff1f", line="#ffffff33", text="#f6f8fb", muted="#ccd2dc", accent="#8cc8ff", on_accent="#06203a",
    selected="#ffffff22", danger="#ffb3ac", success="#a0e6bd", popup="#23272f", accent_line="#a8d6ff", radius=17,
), ACRYLIC, card_radius=20)
# Peach, pink and lilac, like the sky before the sun is up.
_DAWN = Theme("dawn", False, Colours(
    base="#ffffff30", panel="#ffffff85", card="#ffffffb5", field="#8a2f6012", line="#8a2f6026", text="#32192a", muted="#6a465c", accent="#c22a63", on_accent="#ffffff",
    selected="#ffffffb0", danger="#a3211a", success="#17653a", popup="#fff8fa", accent_to="#c0481c", radius=17,
), gradient=("#ffd9c2", "#ffc9dc", "#dccdff"), lights=(Light(0.0, 0.0, 0.6, "#ffb48acc"), Light(1.0, 0.15, 0.55, "#ff9fc4b0"), Light(0.35, 1.05, 0.6, "#b9a5ffc0")), grain=0.03, card_radius=20)
# The last light of a sunset.
_DUSK = Theme("dusk", True, Colours(
    base="#1206202e", panel="#170a24b8", card="#ffffff12", field="#ffffff1c", line="#ffffff22", text="#fdf1f2", muted="#dcc3cf", accent="#ff8a65", on_accent="#2c0f12",
    selected="#ffffff26", danger="#ffb3a6", success="#a5e3b4", popup="#2a1636", accent_to="#ffc06e", radius=12,
), gradient=("#160a2c", "#43184f", "#8f3348"), lights=(Light(1.0, 1.0, 0.62, "#ff8a4cd0"), Light(0.0, 0.75, 0.45, "#c0287a90"), Light(0.55, 0.0, 0.5, "#4a2a9a80")), grain=0.04, card_radius=16)
# Green and violet lights over a cold night.
_AURORA = Theme("aurora", True, Colours(
    base="#04101a66", panel="#05121cb0", card="#ffffff10", field="#ffffff1a", line="#ffffff20", text="#ecfdf8", muted="#bdd8d5", accent="#34e5ac", on_accent="#032419",
    selected="#ffffff1c", danger="#ffb0a8", success="#8ff0c4", popup="#0c2530", accent_to="#44d3f7", radius=12,
), gradient=("#04101b", "#06202b", "#0a1230"), lights=(Light(0.12, 0.0, 0.55, "#17e6a0a8"), Light(0.7, -0.1, 0.5, "#19b8d890"), Light(1.0, 0.75, 0.5, "#7a4dffa0"), Light(0.0, 1.0, 0.35, "#0fbf8f60")), grain=0.04, card_radius=16)
# Thick black lines and flat, loud colours.
_POP = Theme("pop", False, Colours(
    base="#ffd23f", panel="#fff6dc", card="#ffffff", field="#ffeeb8", line="#141414", text="#141414", muted="#4c4736", accent="#5b3df5", on_accent="#ffffff",
    selected="#ffffff", danger="#b3130a", success="#136b38", popup="#ffffff", radius=8,
), card_radius=10, line_width=2, heading="Segoe UI Black")

_THEMES = {theme.id: theme for theme in (_LIGHT, _DARK, _MIDNIGHT, _PAPER, _MATCHA, _MOCHA, _GLASS_LIGHT, _GLASS_DARK, _DAWN, _DUSK, _AURORA, _POP)}

CHOICES = (
    (SYSTEM, "Match Windows"), ("light", "Light"), ("dark", "Dark"), ("midnight", "Midnight"), (GLASS, "Glass"), ("aurora", "Aurora"),
    ("dawn", "Dawn"), ("dusk", "Dusk"), ("paper", "Paper"), ("matcha", "Matcha"), ("mocha", "Mocha"), ("pop", "Pop"),
)
_IDS = {choice for choice, _ in CHOICES}


# --------------------------------------------------------------------- choosing


def windows_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Dark


def with_accent(theme: Theme, accent: QColor) -> Theme:
    """The theme in someone's own colour, moved until words on it can be read."""

    if not accent.isValid():
        return theme
    shade = QColor(accent.red(), accent.green(), accent.blue())
    for _ in range(40):
        # White on it as long as that is readable, and black on light colours.
        light = 1.05 / (luminance(shade) + 0.05)
        dark = (luminance(shade) + 0.05) / 0.05
        if light >= 4.5 or dark >= 9:
            break
        shade = shade.darker(104)
    return replace(theme, colours=replace(theme.colours, accent=shade.name(), on_accent="#ffffff" if light >= 4.5 else "#000000", accent_line=_visible(shade, colour(theme.colours.selected)).name()))


def _visible(ink: QColor, ground: QColor) -> QColor:
    """The same colour, moved away from the ground until an icon in it stands out."""

    below = luminance(ground) + 0.05
    goal = 255 if below < 0.2 else 0
    for _ in range(60):
        above = luminance(ink) + 0.05
        if max(above, below) / min(above, below) >= 4:
            break
        ink = QColor(*(round(part + (goal - part) * 0.06) for part in (ink.red(), ink.green(), ink.blue())))
    return ink


def stored_choice(value: str) -> str:
    """A usable choice from the settings file, whatever version wrote it."""

    if not value or value in _IDS:
        return value or SYSTEM
    # One of the ten themes of ClipDock 0.5.  All but the light ones were dark.
    return "light" if "light" in value else "dark"


def resolve(choice: str, *, glass_available: bool) -> Theme:
    dark = windows_is_dark()
    if choice == GLASS and glass_available:
        return _THEMES["glass-dark" if dark else "glass-light"]
    if choice in {SYSTEM, GLASS}:
        plain = _THEMES["dark" if dark else "light"]
        return with_accent(plain, QGuiApplication.palette().accent().color()) if choice == SYSTEM else plain
    return _THEMES[choice if choice in _THEMES else "light"]


def every_theme() -> tuple[Theme, ...]:
    return tuple(_THEMES.values())
