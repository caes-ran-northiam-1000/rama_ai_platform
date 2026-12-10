"""Interface font choice."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QFont, QFontDatabase

from .constants import BASE_POINT_SIZE


@dataclass(frozen=True)
class FontChoice:
    """A family + style pair. Empty family means 'system default'."""

    family: str = ""
    style: str = ""

    @property
    def label(self) -> str:
        if not self.family:
            return "System default"
        return f"{self.family} · {self.style}" if self.style else self.family


def make_font(choice: FontChoice | None = None, point_size: float | None = None) -> QFont:
    if choice is None or not choice.family:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    else:
        font = QFontDatabase.font(choice.family, choice.style, int(BASE_POINT_SIZE))
    if point_size:
        font.setPointSizeF(float(point_size))
    return font
