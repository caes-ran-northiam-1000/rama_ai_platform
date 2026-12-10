"""The single semantic token engine shared by the shell and its components."""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from PySide6.QtGui import QColor, QPalette

from .colors import css_color


@dataclass(frozen=True)
class MotionTokens:
    hover_ms: int
    press_ms: int
    transition_ms: int
    reveal_ms: int


@dataclass(frozen=True)
class Tokens:
    colors: Mapping[str, str]
    spacing: Mapping[str, int]
    radius: Mapping[str, int]
    motion: MotionTokens
    qss_values: Mapping[str, str]

    def qss(self) -> dict[str, str]:
        """Return a mutable copy for ``string.Template`` substitution."""
        return dict(self.qss_values)


def build_tokens(
    colors: Mapping[str, str],
    zoom: float,
    chrome_alpha: int,
    drawer_alpha: int,
    reduce_motion: bool = False,
) -> Tokens:
    z = max(0.5, min(2.0, float(zoom)))
    spacing = {k: max(1, round(v * z)) for k, v in {
        "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "2xl": 32,
    }.items()}
    radius = {k: max(0, round(v * z)) for k, v in {
        "sm": 4, "md": 8, "lg": 12, "xl": 16, "pill": 999,
    }.items()}
    motion = MotionTokens(
        hover_ms=0 if reduce_motion else 120,
        press_ms=0 if reduce_motion else 90,
        transition_ms=0 if reduce_motion else 180,
        reveal_ms=0 if reduce_motion else 240,
    )
    qss = dict(colors)
    scale = lambda n: max(1, round(n * z))
    qss.update(
        chrome_bg=css_color(colors["sidebar"], chrome_alpha),
        drawer_bg=css_color(colors["window"], drawer_alpha),
        p_s=f"{scale(5)}px", p_m=f"{scale(8)}px", p_l=f"{scale(12)}px",
        radius=f"{scale(8)}px", radius_l=f"{scale(12)}px",
        ind=f"{scale(16)}px", ind_r=f"{scale(8)}px",
        sb=f"{scale(10)}px", sb_r=f"{scale(5)}px",
        sl_h=f"{scale(4)}px", sl_r=f"{scale(2)}px",
        sl_hd=f"{scale(14)}px", sl_hr=f"{scale(7)}px",
        sl_m=f"-{(scale(14) - scale(4)) // 2}px",
        fs_h1=f"{15 * z:.1f}pt", fs_head=f"{11.5 * z:.1f}pt",
        fs_sub=f"{10.5 * z:.1f}pt", fs_small=f"{9 * z:.1f}pt",
        fs_tiny=f"{7.5 * z:.1f}pt",
    )
    return Tokens(
        colors=MappingProxyType(dict(colors)),
        spacing=MappingProxyType(spacing),
        radius=MappingProxyType(radius),
        motion=motion,
        qss_values=MappingProxyType(qss),
    )


def make_palette(colors: Mapping[str, str]) -> QPalette:
    role = QPalette.ColorRole
    palette = QPalette()
    roles = (
        (role.Window, "window"), (role.WindowText, "text"),
        (role.Base, "input"), (role.AlternateBase, "card"),
        (role.Text, "text"), (role.Button, "card"),
        (role.ButtonText, "text"), (role.Highlight, "accent"),
        (role.HighlightedText, "accent_text"), (role.PlaceholderText, "muted"),
        (role.ToolTipBase, "card"), (role.ToolTipText, "text"),
        (role.Link, "accent"), (role.Mid, "border"),
    )
    for qt_role, key in roles:
        if key in colors:
            palette.setColor(qt_role, QColor(colors[key]))
    return palette
