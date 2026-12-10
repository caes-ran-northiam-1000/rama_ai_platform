"""Attachment model and the removable-chip strip above the input."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea,
                               QWidget)

from .icons import pixmap
from .primitives import IconButton
from .theme import Theme, css, current_theme

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}


@dataclass
class Attachment:
    path: str
    name: str = ""
    kind: str = "file"          # "file" | "image"

    @classmethod
    def from_path(cls, path: str) -> "Attachment":
        ext = os.path.splitext(path)[1].lower()
        return cls(path, os.path.basename(path),
                   "image" if ext in IMAGE_EXT else "file")


class AttachmentStrip(QScrollArea):
    """Horizontal strip of attachment chips. Emits ``removed(index)``."""

    removed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._items: list[Attachment] = []
        self._theme = current_theme()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedHeight(40)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._host = QWidget()
        self._host.setStyleSheet("background:transparent;")
        self._lay = QHBoxLayout(self._host)
        self._lay.setContentsMargins(0, 2, 0, 6)
        self._lay.setSpacing(6)
        self.setWidget(self._host)
        self.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.hide()

    def set_attachments(self, items: list[Attachment]) -> None:
        self._items = list(items)
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        for i, a in enumerate(self._items):
            self._lay.addWidget(self._chip(i, a))
        self._lay.addStretch(1)
        self.setVisible(bool(self._items))

    def _chip(self, index: int, a: Attachment) -> QWidget:
        t = self._theme
        chip = QFrame()
        chip.setObjectName("AttachChip")
        chip.setStyleSheet(
            f"#AttachChip{{background:{css(t.hover)};border-radius:10px;}}")
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(8, 2, 2, 2)
        lay.setSpacing(6)
        glyph = QLabel()
        glyph.setPixmap(pixmap("image" if a.kind == "image" else "file",
                               t.text_muted, 16))
        label = QLabel(a.name)
        label.setMaximumWidth(160)
        label.setToolTip(a.path)
        label.setStyleSheet(f"color:{t.text};font-size:{t.small_size}px;"
                            f"background:transparent;")
        x = IconButton("close", "Remove", size=22, icon_px=12)
        x.apply_theme(t)
        x.clicked.connect(lambda _=False, i=index: self.removed.emit(i))
        for w in (glyph, label, x):
            lay.addWidget(w)
        return chip

    def apply_theme(self, t: Theme) -> None:
        self._theme = t
        self.set_attachments(self._items)
