"""Headed cards with rows, as the settings and the support page use them."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .style import L, M, S, XL
from .widgets import label, line


def card(layout: QVBoxLayout, title: str, *parts: QWidget) -> None:
    """A heading, and below it a card that holds ``parts``."""

    column = _headed(layout, title)
    column.setContentsMargins(L, L, L, M)
    column.setSpacing(S)
    for part in parts:
        column.addWidget(part)


def section(layout: QVBoxLayout, title: str, rows: tuple[tuple, ...]) -> None:
    """A heading, and below it a card with one row for each name, text and its controls."""

    column = _headed(layout, title)
    column.setContentsMargins(L, S, L, S)
    column.setSpacing(0)
    for position, (name, text, *controls) in enumerate(rows):
        if position:
            column.addWidget(line())
        row = QHBoxLayout()
        row.setContentsMargins(0, M, 0, M)
        row.setSpacing(S)
        words = QVBoxLayout()
        words.setSpacing(2)
        words.addWidget(label(name, "strong"))
        words.addWidget(text)
        row.addLayout(words, 1)
        row.addSpacing(XL)
        for control in controls:
            row.addWidget(control)
        column.addLayout(row)


def _headed(layout: QVBoxLayout, title: str) -> QVBoxLayout:
    layout.addSpacing(M)
    layout.addWidget(label(title, "heading"))
    frame = QFrame()
    frame.setProperty("role", "card")
    layout.addWidget(frame)
    return QVBoxLayout(frame)
