"""Compatibility aliases for public dynamic QWidget properties."""
from __future__ import annotations

import warnings
from typing import cast

from PySide6.QtWidgets import QWidget

PROPERTY_ALIASES = {
    "rmsFrameColor": "rashellFrameColor",
    "rmsWhiteSurface": "rashellWhiteSurface",
    "rmsFrameBorder": "rashellFrameBorder",
    "rmsPanelBorder": "rashellPanelBorder",
    "ramaFocusRing": "rashellFocusRing",
    "ramaPrefKey": "rashellPrefKey",
}


def canonical_property(name: str) -> str:
    canonical = PROPERTY_ALIASES.get(name)
    if canonical is not None:
        warnings.warn(
            f"Widget property {name!r} is deprecated; use {canonical!r}",
            DeprecationWarning,
            stacklevel=3,
        )
        return canonical
    return name


def set_widget_property(widget: QWidget, name: str, value: object) -> bool:
    """Set a dynamic property, accepting deprecated spellings as aliases."""
    return widget.setProperty(canonical_property(name), value)


def get_widget_property(widget: QWidget, name: str):
    """Read a dynamic property, accepting deprecated spellings as aliases."""
    canonical = canonical_property(name)
    value = widget.property(canonical)
    if value is None:
        legacy = next(
            (old for old, current in PROPERTY_ALIASES.items() if current == canonical),
            None,
        )
        if legacy is not None:
            return widget.property(legacy)
    return value


class WidgetPropertyAliases:
    """Mixin that maps old dynamic-property names to their Rashell names."""

    def setProperty(self, name: str, value: object) -> bool:  # noqa: N802
        return QWidget.setProperty(cast(QWidget, self), canonical_property(name), value)

    def property(self, name: str):  # noqa: A003, N802
        return QWidget.property(cast(QWidget, self), canonical_property(name))
