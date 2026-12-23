"""Colours.  One accent, and the same few roles in every theme."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient

from .frame import ACRYLIC, SOLID

SYSTEM, GLASS = "system", "glass"


@dataclass(frozen=True)
class Colours:
    """``base`` is the sidebar, ``panel`` the page, ``card`` what sits on it."""

    base: str
    panel: str
    card: str
    field: str
    hover: str
    line: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    on_accent: str
    selected: str
    danger: str
    success: str
    # Menus and lists open in windows of their own, so they are always solid.
    popup: str

    @property
    def faint(self) -> str:
        """For what cannot be used right now: readable, but clearly off."""

        return f"{self.muted[:7]}80"


@dataclass(frozen=True)
class Theme:
    id: str
    dark: bool
    colours: Colours
    backdrop: int = SOLID
    # Drawn behind everything, from the top left to the bottom right.
    gradient: tuple[str, ...] = ()

    def background(self, width: int, height: int) -> QColor | QLinearGradient:
        if not self.gradient:
            return colour(self.colours.base)
        ramp = QLinearGradient(0, 0, width, height)
        for position, stop in enumerate(self.gradient):
            ramp.setColorAt(position / (len(self.gradient) - 1), QColor(stop))
        return ramp


def colour(text: str) -> QColor:
    """Read "#rrggbb" or "#rrggbbaa".  Qt expects the alpha first."""

    return QColor(f"#{text[7:9]}{text[1:7]}") if len(text) == 9 else QColor(text)


def css(text: str) -> str:
    value = colour(text)
    return f"rgba({value.red()}, {value.green()}, {value.blue()}, {value.alphaF():.3f})"


_LIGHT = Colours(
    base="#f1f2f5", panel="#ffffff", card="#ffffff", field="#f3f4f7", hover="#e9ebf0", line="#e3e5ea", text="#1b1f27", muted="#5d6472",
    accent="#3a5bd0", accent_hover="#2f4db8", on_accent="#ffffff", selected="#e2e7f8", danger="#b3261e", success="#1f7a45", popup="#ffffff",
)
_DARK = Colours(
    base="#17191d", panel="#1d2025", card="#24282f", field="#2b3038", hover="#323842", line="#31363f", text="#e8eaee", muted="#a4abb8",
    accent="#4766d6", accent_hover="#3b58c4", on_accent="#ffffff", selected="#2b3350", danger="#ff9c93", success="#7fd3a2", popup="#262a31",
)
_GLASS_LIGHT = Colours(
    base="#f4f5f8b8", panel="#fcfcfdd9", card="#ffffffb8", field="#ffffffc4", hover="#dfe2e9b0", line="#1b1f2720", text="#161a21", muted="#4b515d",
    accent="#3452c4", accent_hover="#2a45ab", on_accent="#ffffff", selected="#d5ddf6d0", danger="#a3211a", success="#17653a", popup="#fbfbfc",
)
_GLASS_DARK = Colours(
    base="#14161ab8", panel="#1a1d22d9", card="#2a2e3699", field="#363b45a6", hover="#434a56a6", line="#ffffff1c", text="#f1f3f6", muted="#bcc2cd",
    accent="#4766d6", accent_hover="#3b58c4", on_accent="#ffffff", selected="#3a4570c8", danger="#ffaba3", success="#93dfb3", popup="#262a31",
)
_DAWN = Colours(
    base="#ffffff40", panel="#ffffffa8", card="#ffffffb0", field="#5b4a7a14", hover="#5b4a7a24", line="#5b4a7a24", text="#231f2e", muted="#575066",
    accent="#5a4fc4", accent_hover="#4a40ab", on_accent="#ffffff", selected="#ffffffd0", danger="#a3211a", success="#17653a", popup="#fdfbfe",
)
_DUSK = Colours(
    base="#0e102040", panel="#12142a99", card="#ffffff14", field="#ffffff1c", hover="#ffffff2a", line="#ffffff1f", text="#f0eff6", muted="#bdbacd",
    accent="#6a5fd0", accent_hover="#5b50c0", on_accent="#ffffff", selected="#ffffff24", danger="#ffaba3", success="#93dfb3", popup="#23223a",
)

_THEMES = {
    "light": Theme("light", False, _LIGHT),
    "dark": Theme("dark", True, _DARK),
    "glass-light": Theme("glass-light", False, _GLASS_LIGHT, ACRYLIC),
    "glass-dark": Theme("glass-dark", True, _GLASS_DARK, ACRYLIC),
    "dawn": Theme("dawn", False, _DAWN, gradient=("#efe8fa", "#e3ecfa", "#fbeee9")),
    "dusk": Theme("dusk", True, _DUSK, gradient=("#1e1f42", "#2c2348", "#152f3f")),
}

CHOICES = ((SYSTEM, "Match Windows"), ("light", "Light"), ("dark", "Dark"), (GLASS, "Glass"), ("dawn", "Dawn"), ("dusk", "Dusk"))
_IDS = {choice for choice, _ in CHOICES}


def windows_is_dark() -> bool:
    return QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Dark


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
        return _THEMES["dark" if dark else "light"]
    return _THEMES[choice if choice in _THEMES else "light"]


def every_theme() -> tuple[Theme, ...]:
    return tuple(_THEMES.values())
