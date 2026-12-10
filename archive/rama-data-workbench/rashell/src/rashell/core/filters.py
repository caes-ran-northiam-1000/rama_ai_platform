"""Colour filters (presets + brightness/contrast/saturation adjusters)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from PySide6.QtGui import QColor

from .color_math import best_text_on, ensure_contrast

RGB = tuple[float, float, float]


def _luma(r: float, g: float, b: float) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _matrix(m: tuple[tuple[float, float, float], ...]) -> Callable[[float, float, float], RGB]:
    def fn(r: float, g: float, b: float) -> RGB:
        return (
            m[0][0] * r + m[0][1] * g + m[0][2] * b,
            m[1][0] * r + m[1][1] * g + m[1][2] * b,
            m[2][0] * r + m[2][1] * g + m[2][2] * b,
        )

    return fn


def _saturate(factor: float) -> Callable[[float, float, float], RGB]:
    def fn(r: float, g: float, b: float) -> RGB:
        y = _luma(r, g, b)
        return y + (r - y) * factor, y + (g - y) * factor, y + (b - y) * factor

    return fn


@dataclass(frozen=True)
class ColorFilter:
    key: str
    label: str
    fn: Callable[[float, float, float], RGB]


FILTERS: dict[str, ColorFilter] = {}


def register_filter(flt: ColorFilter) -> ColorFilter:
    FILTERS[flt.key] = flt
    return flt


for _flt in (
    ColorFilter("none", "None", lambda r, g, b: (r, g, b)),
    ColorFilter("grayscale", "Grayscale", _saturate(0.0)),
    ColorFilter("sepia", "Sepia", _matrix(
        ((0.393, 0.769, 0.189), (0.349, 0.686, 0.168), (0.272, 0.534, 0.131)))),
    ColorFilter("warm", "Warm", _matrix(
        ((1.08, 0.04, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 0.80)))),
    ColorFilter("cool", "Cool", _matrix(
        ((0.84, 0.0, 0.0), (0.0, 0.98, 0.04), (0.0, 0.04, 1.14)))),
    ColorFilter("vivid", "Vivid", _saturate(1.7)),
    ColorFilter("invert", "Invert", lambda r, g, b: (1 - r, 1 - g, 1 - b)),
    # Colour-vision-deficiency simulations (standard sRGB approximations).
    ColorFilter("protanopia", "Protanopia", _matrix(
        ((0.567, 0.433, 0.0), (0.558, 0.442, 0.0), (0.0, 0.242, 0.758)))),
    ColorFilter("deuteranopia", "Deuteranopia", _matrix(
        ((0.625, 0.375, 0.0), (0.700, 0.300, 0.0), (0.0, 0.300, 0.700)))),
    ColorFilter("tritanopia", "Tritanopia", _matrix(
        ((0.950, 0.050, 0.0), (0.0, 0.433, 0.567), (0.0, 0.475, 0.525)))),
):
    register_filter(_flt)


@dataclass(frozen=True)
class ColorFilterSettings:
    """A preset plus fine adjusters. Percent-style ints, easy to persist."""

    preset: str = "none"
    amount: int = 100        # 0..100   how strongly the preset is applied
    brightness: int = 0      # -50..50
    contrast: int = 0        # -50..50
    saturation: int = 0      # -100..100

    @property
    def identity(self) -> bool:
        no_preset = self.preset == "none" or self.amount == 0
        return no_preset and not (self.brightness or self.contrast or self.saturation)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else min(x, 1.0)


def apply_color_filter(colors: Mapping[str, str], settings: ColorFilterSettings) -> dict[str, str]:
    """Run every colour of a palette through the preset + adjusters."""
    if settings.identity:
        return dict(colors)
    fn = (FILTERS.get(settings.preset) or FILTERS["none"]).fn
    amount = settings.amount / 100.0
    sat = 1.0 + settings.saturation / 100.0
    con = 1.0 + settings.contrast / 100.0
    bri = settings.brightness / 100.0

    out: dict[str, str] = {}
    for key, value in colors.items():
        q = QColor(value)
        if not q.isValid():
            out[key] = value
            continue
        r, g, b = q.redF(), q.greenF(), q.blueF()
        fr, fg, fb = fn(r, g, b)
        r, g, b = r + (fr - r) * amount, g + (fg - g) * amount, b + (fb - b) * amount
        y = _luma(r, g, b)
        r, g, b = y + (r - y) * sat, y + (g - y) * sat, y + (b - y) * sat
        r, g, b = (r - 0.5) * con + 0.5 + bri, (g - 0.5) * con + 0.5 + bri, (b - 0.5) * con + 0.5 + bri
        out[key] = QColor.fromRgbF(_clamp01(r), _clamp01(g), _clamp01(b)).name()

    # Re-evaluate text contrast after filters; filters must not silently make
    # labels unreadable. Keep hue where possible, then fall back to black/white.
    if "window" in out and "text" in out:
        out["text"] = ensure_contrast(out["text"], out["window"], 4.5)
    if "window" in out and "muted" in out:
        out["muted"] = ensure_contrast(out["muted"], out["window"], 3.0)
    if "accent" in out:
        out["accent_text"] = ensure_contrast(out.get("accent_text", best_text_on(out["accent"])), out["accent"], 4.5)
    return out
