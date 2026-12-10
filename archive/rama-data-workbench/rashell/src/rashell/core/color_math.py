"""Colour maths without Qt: parsing, blending, WCAG contrast.

Layer 1 must run without a QApplication (tests, CLI tools, theme validation),
so nothing in here imports PySide6. Colours are ``#rgb`` / ``#rrggbb`` strings.
"""

from __future__ import annotations

import re

RGB = tuple[int, int, int]

_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Names themes may use instead of a hex value.
_NAMED: dict[str, str] = {
    "black": "#000000",
    "white": "#ffffff",
}


def is_valid_color(value: object) -> bool:
    """True for ``#rgb``, ``#rrggbb`` and the few supported names."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    return bool(_HEX.match(text)) or text.lower() in _NAMED


def hex_to_rgb(value: str) -> RGB:
    """Parse a colour string into 0-255 channels (ValueError when invalid)."""
    text = value.strip()
    text = _NAMED.get(text.lower(), text)
    if not _HEX.match(text):
        raise ValueError(f"Invalid colour {value!r}; expected #rgb or #rrggbb")
    body = text[1:]
    if len(body) == 3:
        body = "".join(ch * 2 for ch in body)
    return int(body[0:2], 16), int(body[2:4], 16), int(body[4:6], 16)


def rgb_to_hex(r: float, g: float, b: float) -> str:
    """0-255 channels (floats are rounded and clamped) -> ``#rrggbb``."""

    def ch(x: float) -> int:
        return max(0, min(255, round(x)))

    return f"#{ch(r):02x}{ch(g):02x}{ch(b):02x}"


def blend(a: str, b: str, t: float) -> str:
    """Linear mix: ``t=0`` gives *a*, ``t=1`` gives *b*."""
    ra, ga, ba = hex_to_rgb(a)
    rb, gb, bb = hex_to_rgb(b)
    return rgb_to_hex(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def lighten(color: str, amount: float) -> str:
    """Mix towards white."""
    return blend(color, "#ffffff", amount)


def darken(color: str, amount: float) -> str:
    """Mix towards black."""
    return blend(color, "#000000", amount)


def css_color(color: str, alpha: int) -> str:
    """Hex colour, or ``rgba()`` when translucent (QSS wants alpha as 0-255)."""
    if alpha >= 255:
        return color
    r, g, b = hex_to_rgb(color)
    return f"rgba({r}, {g}, {b}, {max(0, alpha)})"


def lightness(color: str) -> float:
    """HSL lightness, 0..1."""
    r, g, b = (c / 255 for c in hex_to_rgb(color))
    return (max(r, g, b) + min(r, g, b)) / 2


def relative_luminance(color: str) -> float:
    """WCAG 2.x relative luminance, 0..1."""

    def lin(c: float) -> float:
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in hex_to_rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG contrast ratio, 1..21."""
    la, lb = relative_luminance(fg), relative_luminance(bg)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def best_text_on(bg: str, light: str = "#ffffff", dark: str = "#0b0d12") -> str:
    """Whichever of *light* / *dark* reads better on *bg* (by real contrast)."""
    return light if contrast_ratio(light, bg) >= contrast_ratio(dark, bg) else dark


def ensure_contrast(fg: str, bg: str, minimum: float = 4.5) -> str:
    """Nudge *fg* away from *bg* until the WCAG ratio reaches *minimum*.

    Mixes towards white or black (whichever gains more contrast) so the hue
    survives as far as possible. Returns *fg* untouched when it already
    passes. If even pure white/black cannot reach *minimum* (mid-grey
    backgrounds), the better extreme is returned.
    """
    if contrast_ratio(fg, bg) >= minimum:
        return fg
    white_better = contrast_ratio("#ffffff", bg) >= contrast_ratio("#000000", bg)
    target = "#ffffff" if white_better else "#000000"
    if contrast_ratio(target, bg) < minimum:
        return target
    lo, hi = 0.0, 1.0
    for _ in range(18):  # binary search: smallest sufficient push
        mid = (lo + hi) / 2
        if contrast_ratio(blend(fg, target, mid), bg) >= minimum:
            hi = mid
        else:
            lo = mid
    return blend(fg, target, hi)
