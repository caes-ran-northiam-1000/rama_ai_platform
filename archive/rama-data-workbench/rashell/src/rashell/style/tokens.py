"""Public token and palette façade over the core semantic token engine."""
from __future__ import annotations

from collections.abc import Mapping

from ..core.tokens import Tokens, build_tokens as _build_tokens, make_palette


class Radius:
    SM, MD, LG, XL, PILL = 4, 8, 12, 16, 999


def build_tokens(
    colors: Mapping[str, str],
    zoom: float,
    chrome_alpha: int,
    drawer_alpha: int,
    reduce_motion: bool = False,
) -> Tokens:
    return _build_tokens(colors, zoom, chrome_alpha, drawer_alpha, reduce_motion)


__all__ = ["Tokens", "Radius", "build_tokens", "make_palette"]
