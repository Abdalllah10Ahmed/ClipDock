"""The stylesheet, written once against the colour roles."""

from __future__ import annotations

from .themes import Colours, css

# The only distances used between and inside things.
XS, S, M, L, XL = 4, 8, 12, 16, 24
RADIUS, CARD_RADIUS = 8, 12
CONTROL_HEIGHT = 36


def stylesheet(colours: Colours) -> str:
    c = {name: css(getattr(colours, name)) for name in (*colours.__dataclass_fields__, "faint")}
    return f"""
    * {{ font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 13px; color: {c['text']}; }}
    QWidget {{ background: transparent; }}
    QToolTip {{ background: {c['popup']}; color: {c['text']}; border: 1px solid {c['line']}; padding: 4px 8px; }}

    QLabel[role="title"] {{ font-size: 20px; font-weight: 600; }}
    QLabel[role="heading"] {{ font-size: 15px; font-weight: 600; }}
    QLabel[role="strong"] {{ font-weight: 600; }}
    QLabel[role="muted"] {{ color: {c['muted']}; }}
    QLabel[role="danger"] {{ color: {c['danger']}; }}
    QLabel[role="success"] {{ color: {c['success']}; }}

    QFrame[role="card"] {{ background: {c['card']}; border: 1px solid {c['line']}; border-radius: {CARD_RADIUS}px; }}
    QFrame[role="notice"] {{ background: {c['selected']}; border: none; border-radius: {RADIUS}px; }}
    QFrame[role="line"] {{ background: {c['line']}; max-height: 1px; min-height: 1px; border: none; }}

    QPushButton, QToolButton {{
        background: {c['field']}; border: 1px solid transparent; border-radius: {RADIUS}px;
        min-height: {CONTROL_HEIGHT - 2}px; max-height: {CONTROL_HEIGHT - 2}px; padding: 0 {M}px;
    }}
    QPushButton:hover, QToolButton:hover {{ background: {c['hover']}; }}
    QPushButton:focus, QToolButton:focus {{ border-color: {c['accent']}; }}
    QPushButton:disabled, QToolButton:disabled {{ color: {c['muted']}; }}
    QPushButton[role="primary"] {{ background: {c['accent']}; color: {c['on_accent']}; font-weight: 600; padding: 0 {L}px; }}
    QPushButton[role="primary"]:hover {{ background: {c['accent_hover']}; }}
    QPushButton[role="primary"]:focus {{ border-color: {c['text']}; }}
    QPushButton[role="primary"]:disabled {{ background: {c['field']}; color: {c['muted']}; }}
    QPushButton[role="quiet"], QToolButton[role="quiet"] {{ background: transparent; }}
    QPushButton[role="quiet"]:hover, QToolButton[role="quiet"]:hover {{ background: {c['hover']}; }}
    QToolButton[role="icon"] {{ background: transparent; padding: 0; min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; }}
    QToolButton[role="icon"]:hover {{ background: {c['hover']}; }}
    QToolButton::menu-indicator {{ image: none; width: 0; }}

    QPushButton[role="nav"] {{ background: transparent; text-align: left; padding: 0 {M}px; color: {c['muted']}; }}
    QPushButton[role="nav"]:hover {{ background: {c['hover']}; }}
    QPushButton[role="nav"]:checked {{ background: {c['selected']}; color: {c['text']}; font-weight: 600; }}

    QToolButton[role="mode"] {{ background: transparent; color: {c['muted']}; padding: 0 {M}px; }}
    QToolButton[role="mode"]:hover {{ background: {c['hover']}; }}
    QToolButton[role="mode"]:checked {{ background: {c['selected']}; color: {c['text']}; font-weight: 600; }}
    QToolButton[role="mode"]:disabled {{ color: {c['faint']}; }}

    QLineEdit, QPlainTextEdit {{
        background: {c['field']}; border: 1px solid transparent; border-radius: {RADIUS}px; padding: 0 {M}px;
        selection-background-color: {c['accent']}; selection-color: {c['on_accent']};
    }}
    QLineEdit {{ min-height: {CONTROL_HEIGHT - 2}px; }}
    QPlainTextEdit {{ padding: {S}px; }}
    QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {c['accent']}; }}
    QLineEdit[role="link"] {{ font-size: 15px; min-height: 46px; border-radius: {CARD_RADIUS}px; padding: 0 {S}px; border-color: {c['line']}; }}
    QLineEdit[role="link"]:focus {{ border-color: {c['accent']}; }}
    QLineEdit[invalid="true"] {{ border-color: {c['danger']}; }}

    QComboBox {{
        background: {c['field']}; border: 1px solid transparent; border-radius: {RADIUS}px;
        min-height: {CONTROL_HEIGHT - 2}px; padding: 0 32px 0 {M}px;
    }}
    QComboBox:hover {{ background: {c['hover']}; }}
    QComboBox:focus {{ border-color: {c['accent']}; }}
    QComboBox:disabled {{ color: {c['muted']}; }}
    QComboBox::drop-down {{ border: none; width: 28px; }}
    QComboBox::down-arrow {{ image: none; }}
    QComboBox QAbstractItemView {{
        background: {c['popup']}; border: 1px solid {c['line']}; outline: none; padding: {XS}px;
        selection-background-color: {c['selected']}; selection-color: {c['text']};
    }}
    QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 0 {S}px; }}

    QMenu {{ background: {c['popup']}; border: 1px solid {c['line']}; padding: {XS}px; }}
    QMenu::item {{ padding: 7px {XL}px 7px {M}px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {c['selected']}; }}
    QMenu::item:disabled {{ color: {c['muted']}; }}
    QMenu::separator {{ height: 1px; background: {c['line']}; margin: {XS}px {S}px; }}

    QListWidget[role="photos"] {{ background: transparent; border: none; outline: none; padding: 0; }}
    QTreeWidget {{ background: {c['field']}; border: none; border-radius: {RADIUS}px; outline: none; padding: {XS}px; }}
    QTreeWidget::item {{ min-height: 30px; border-radius: 6px; }}
    QTreeWidget::indicator {{ width: 16px; height: 16px; border: none; background: transparent; }}
    QTreeWidget::item:hover {{ background: {c['hover']}; }}
    QTreeWidget::item:selected {{ background: {c['selected']}; color: {c['text']}; }}

    QScrollArea {{ border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {c['hover']}; border-radius: 3px; min-height: 36px; margin: 2px; }}
    QScrollBar::handle:vertical:hover {{ background: {c['muted']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; border: none; height: 0; }}
    QScrollBar:horizontal {{ height: 0; }}

    QDialog, QMessageBox {{ background: {c['popup']}; }}
    """
