"""Design tokens for the composer package.

Colours are plain hex strings or (r, g, b, a) tuples. Use ``css()`` to get a
Qt-stylesheet-safe string and ``qcolor()`` to get a QColor.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Union

from PySide6.QtGui import QColor

Color = Union[str, tuple]


def css(c: Color) -> str:
    """Return a colour as a string usable inside a Qt stylesheet."""
    if isinstance(c, tuple):
        r, g, b, a = c
        return f"rgba({r},{g},{b},{a})"
    return c


def qcolor(c: Color) -> QColor:
    return QColor(*c) if isinstance(c, tuple) else QColor(c)


@dataclass(frozen=True)
class Theme:
    name: str = "light"
    shell: str = "#f1f1f2"          # outer rounded container
    card: str = "#ffffff"           # the input card
    border: str = "#e6e6ea"
    text: str = "#1d1d1f"
    text_muted: str = "#6e6e73"
    text_faint: str = "#a1a1a6"
    accent: str = "#3b7cf6"
    add: str = "#2f9e5b"            # "+15"
    remove: str = "#e5484d"         # "-9"
    hover: Color = (0, 0, 0, 18)
    pressed: Color = (0, 0, 0, 32)
    send_bg: str = "#1d1d1f"
    send_fg: str = "#ffffff"
    send_disabled: str = "#9a9aa0"
    shadow: tuple = (0, 0, 0, 38)
    radius_shell: int = 26
    radius_card: int = 22
    font_size: int = 14             # px, input text
    small_size: int = 13            # px, chips / bar text


LIGHT = Theme()

DARK = replace(
    LIGHT,
    name="dark",
    shell="#26262a",
    card="#323236",
    border="#444449",
    text="#f2f2f4",
    text_muted="#a8a8b0",
    text_faint="#7a7a82",
    accent="#6aa0ff",
    add="#4cc27f",
    remove="#ff6b70",
    hover=(255, 255, 255, 20),
    pressed=(255, 255, 255, 36),
    send_bg="#f2f2f4",
    send_fg="#1d1d1f",
    send_disabled="#5a5a60",
    shadow=(0, 0, 0, 110),
)

_current: Theme = LIGHT


def current_theme() -> Theme:
    """Theme used by widgets created before an explicit set_theme()."""
    return _current


def set_current_theme(theme: Theme) -> None:
    global _current
    _current = theme
