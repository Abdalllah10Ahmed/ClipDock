"""How to reach the person who makes ClipDock, and how to say thanks."""

from __future__ import annotations

import os
import platform
from urllib.parse import quote

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .. import __version__
from ..core import ytdlp
from .cards import section
from .style import S
from .widgets import Button, label

MAIL = "abdallah10ahmed10@gmail.com"
PAYPAL = "paypal.me/AbdallahAhmed011"
_ASK = "A question, an idea, or a site that does not work."


def letter() -> str:
    """An email that already says what every answer starts with asking for."""

    program = f"ClipDock {__version__}"
    body = f"\r\n\r\n\r\n{program}, yt-dlp {ytdlp.current_version()}, Windows {platform.version()}"
    return f"mailto:{MAIL}?subject={quote(program)}&body={quote(body)}"


class SupportPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(S)
        layout.addWidget(label("Support", "title"))
        layout.addWidget(label("ClipDock is free and has no adverts. It is made by Abdallah Ahmed.", "muted", wrap=True))
        self.mail_text = label(_ASK, "muted", wrap=True)
        self.copy = Button("Copy address", action=self.copy_address)
        self.write = Button("Write an email", action=self.write_mail)
        section(layout, "Write to me", ((MAIL, self.mail_text, self.copy, self.write),))
        self.donate = Button("Donate with PayPal", action=lambda: QDesktopServices.openUrl(QUrl(f"https://{PAYPAL}")))
        section(layout, "Say thanks", ((PAYPAL, label("If ClipDock is useful to you, you can support it with any amount.", "muted", wrap=True), self.donate),))
        layout.addStretch(1)

    def copy_address(self) -> None:
        QGuiApplication.clipboard().setText(MAIL)
        self.copy.setText("Copied")
        QTimer.singleShot(2000, self.copy, lambda: self.copy.setText("Copy address"))

    def write_mail(self) -> None:
        try:
            os.startfile(letter())
            self.mail_text.setText(_ASK)
        except OSError:
            # Many people only read their mail in a browser.
            self.copy_address()
            self.mail_text.setText("This computer has no mail program, so the address was copied. Paste it where you write your mail.")
