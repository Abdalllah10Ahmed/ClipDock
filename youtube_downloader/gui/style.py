"""The stylesheet, written once against the colour roles."""

from __future__ import annotations

from . import frame
from .themes import Theme, css

# The only distances used between and inside things.
XS, S, M, L, XL = 4, 8, 12, 16, 24
CONTROL_HEIGHT = 36

# What lights up under the mouse is drawn by the controls themselves, because it
# fades and stylesheets cannot.  Rings only appear for people who use the
# keyboard: a click does not give any of these controls the focus.
_ROLES = ("base", "panel", "card", "field", "hover", "line", "text", "muted", "accent", "on_accent", "selected", "danger", "success", "popup", "faint", "ring")


def stylesheet(theme: Theme) -> str:
    colours = theme.colours
    c = {name: css(getattr(colours, name)) for name in _ROLES}
    accent = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {c['accent']}, stop:1 {css(colours.accent_to)})" if colours.accent_to else c["accent"]
    radius, line = colours.radius, theme.line_width
    heading = f'font-family: "{theme.heading}", "Segoe UI Variable Display", "Segoe UI";' if theme.heading else ""
    # Thick lines go around everything that can be pressed, thin ones do not.
    edge = c["line"] if line > 1 else "transparent"
    inside = CONTROL_HEIGHT - 2 * line
    # Where Windows rounds the corners of a menu, it draws the line around it too.
    around = "none" if frame.rounds_popups() else f"{line}px solid {c['line']}"
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 13px; color: {c['text']}; }}
    QWidget {{ background: transparent; }}
    QToolTip {{ background: {c['popup']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px 8px; }}

    QLabel[role="title"] {{ font-size: 20px; font-weight: 600; {heading} }}
    QLabel[role="heading"] {{ font-size: 15px; font-weight: 600; {heading} }}
    QLabel[role="strong"] {{ font-weight: 600; }}
    QLabel[role="muted"] {{ color: {c['muted']}; }}
    QLabel[role="danger"] {{ color: {c['danger']}; }}
    QLabel[role="success"] {{ color: {c['success']}; }}

    QFrame[role="card"] {{ background: {c['card']}; border: {line}px solid {c['line']}; border-radius: {theme.card_radius}px; }}
    QFrame[role="notice"] {{ background: {c['selected']}; border: {line}px solid {edge}; border-radius: {radius}px; }}
    QFrame[role="line"] {{ background: {c['line']}; max-height: 1px; min-height: 1px; border: none; }}

    QPushButton, QToolButton {{
        background: {c['field']}; border: {line}px solid {edge}; border-radius: {radius}px;
        min-height: {inside}px; max-height: {inside}px; padding: 0 {M}px;
    }}
    QPushButton:focus, QToolButton:focus {{ border-color: {c['text']}; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {c['muted']}; }}
    QPushButton[role="primary"] {{ background: {accent}; color: {c['on_accent']}; font-weight: 600; padding: 0 {L}px; }}
    QPushButton[role="primary"]:focus {{ border-color: {c['text']}; }}
    QPushButton[role="primary"]:disabled {{ background: {c['field']}; color: {c['muted']}; }}
    QPushButton[role="quiet"], QToolButton[role="quiet"] {{ background: transparent; border-color: transparent; }}
    QToolButton[role="icon"] {{
        background: transparent; border: 1px solid transparent; border-radius: {min(radius, 16)}px; padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;
    }}
    QPushButton[role="quiet"]:focus, QToolButton[role="icon"]:focus {{ border-color: {c['text']}; }}
    QToolButton::menu-indicator {{ image: none; width: 0; }}

    QPushButton[role="nav"], QToolButton[role="mode"] {{ background: transparent; border-color: transparent; padding: 0 {M}px; color: {c['muted']}; }}
    QPushButton[role="nav"] {{ text-align: left; }}
    QPushButton[role="nav"]:checked, QToolButton[role="mode"]:checked {{ background: {c['selected']}; border-color: {edge}; color: {c['text']}; font-weight: 600; }}
    QPushButton[role="nav"]:focus, QToolButton[role="mode"]:focus {{ border-color: {c['text']}; }}
    QToolButton[role="mode"]:disabled {{ color: {c['faint']}; }}

    QLineEdit, QPlainTextEdit {{
        background: {c['field']}; border: {line}px solid {edge}; border-radius: {radius}px; padding: 0 {M}px;
        selection-background-color: {c['accent']}; selection-color: {c['on_accent']};
    }}
    QLineEdit {{ min-height: {inside}px; }}
    QPlainTextEdit {{ padding: {S}px; }}
    QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {c['ring'] if line == 1 else c['line']}; }}
    QLineEdit[role="link"] {{ font-size: 15px; min-height: 46px; border-radius: {max(theme.card_radius, radius)}px; padding: 0 {S}px; border-color: {c['line']}; }}
    QLineEdit[role="link"]:focus {{ border-color: {c['ring'] if line == 1 else c['line']}; }}
    QLineEdit[invalid="true"], QLineEdit[invalid="true"]:focus {{ border-color: {c['danger']}; }}

    QComboBox {{
        background: {c['field']}; border: {line}px solid {edge}; border-radius: {radius}px;
        min-height: {inside}px; padding: 0 32px 0 {M}px;
    }}
    QComboBox:focus {{ border-color: {c['text']}; }}
    QComboBox:disabled {{ color: {c['muted']}; }}
    QComboBox::drop-down {{ border: none; width: 28px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox QAbstractItemView {{ background: {c['popup']}; border: {around}; outline: none; padding: {XS}px; }}

    QMenu {{ background: {c['popup']}; border: {around}; padding: {XS}px; }}
    QMenu::item {{ padding: 8px {XL}px 8px {M}px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {c['hover']}; }}
    QMenu::item:disabled {{ color: {c['muted']}; }}
    QMenu::separator {{ height: 1px; background: {c['line']}; margin: {XS}px {S}px; }}

    QListWidget[role="photos"] {{ background: transparent; border: none; outline: none; padding: 0; }}
    QTreeWidget {{ background: {c['field']}; border: none; border-radius: {min(radius, 12)}px; outline: none; padding: {XS}px; }}
    QTreeWidget::item {{ min-height: 32px; border: none; background: transparent; color: {c['text']}; }}
    QTreeWidget::item:disabled {{ color: {c['faint']}; }}
    QTreeWidget::indicator {{ width: 16px; height: 16px; border: none; background: transparent; }}

    QScrollArea {{ border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {c['faint']}; border-radius: 3px; min-height: 36px; margin: 2px; }}
    QScrollBar::handle:vertical:hover {{ background: {c['muted']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: none; height: 0; }}
    QScrollBar:horizontal {{ height: 0; }}

    QDialog, QMessageBox {{ background: {c['popup']}; }}
    """
