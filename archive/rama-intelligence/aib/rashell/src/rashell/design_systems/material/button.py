"""Material Design 3 Button component.

Implements Material Design 3 buttons with filled, outlined,
text, and tonal variants with elevation states.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from ...core.colors import css_color

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import QPushButton, QWidget, QGraphicsDropShadowEffect
from PySide6.QtGui import QColor

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class ButtonVariant(Enum):
    """Button variant types."""

    FILLED = "filled"
    OUTLINED = "outlined"
    TEXT = "text"
    TONAL = "tonal"
    ELEVATED = "elevated"


class ButtonSize(Enum):
    """Button size presets."""

    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"


class MaterialButton(QPushButton):
    """Material Design 3 Button.

    Supports multiple variants, sizes, and elevation states
    with proper Material Design 3 styling.
    """

    def __init__(
        self,
        ui: UIStyle,
        text: str = "",
        variant: ButtonVariant = ButtonVariant.FILLED,
        size: ButtonSize = ButtonSize.MEDIUM,
        icon: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.ui = ui
        self.variant = variant
        self.button_size = size
        self.icon_text = icon
        self._shadow_effect = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(self._shadow_effect)

        self._setup_ui()
        self._apply_style()
        self.ui.watch(self, self._apply_style)

    def _setup_ui(self) -> None:
        """Setup the button UI."""
        self.setObjectName("materialButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        if self.icon_text:
            self.setText(f"{self.icon_text}  {self.text()}")
        self.setAccessibleName(self.text())

    def _apply_style(self) -> None:
        """Apply Material Design 3 styling."""
        s = self.ui.s
        colors = self.ui.colors

        # Size presets
        size_map = {
            ButtonSize.SMALL: {"padding": f"{s(8)}px {s(16)}px", "radius": s(8), "font": s(12)},
            ButtonSize.MEDIUM: {"padding": f"{s(10)}px {s(24)}px", "radius": s(20), "font": s(14)},
            ButtonSize.LARGE: {"padding": f"{s(12)}px {s(32)}px", "radius": s(24), "font": s(16)},
        }
        size_config = size_map[self.button_size]

        # Variant-specific styles
        if self.variant == ButtonVariant.FILLED:
            bg_color = colors.get("accent", "#6c8cff")
            text_color = colors.get("accent_text", "#ffffff")
            border = "none"
            hover_bg = self._adjust_color(bg_color, 0.08)
            press_bg = self._adjust_color(bg_color, 0.12)
        elif self.variant == ButtonVariant.OUTLINED:
            bg_color = "transparent"
            text_color = colors.get("accent", "#6c8cff")
            border = f"1px solid {colors.get('accent', '#6c8cff')}"
            hover_bg = css_color(colors.get("accent", "#6c8cff"), 20)
            press_bg = css_color(colors.get("accent", "#6c8cff"), 30)
        elif self.variant == ButtonVariant.TEXT:
            bg_color = "transparent"
            text_color = colors.get("accent", "#6c8cff")
            border = "none"
            hover_bg = css_color(colors.get("accent", "#6c8cff"), 20)
            press_bg = css_color(colors.get("accent", "#6c8cff"), 30)
        elif self.variant == ButtonVariant.TONAL:
            bg_color = self._blend(colors.get("accent", "#6c8cff"), colors["window"], 0.08)
            text_color = colors.get("accent", "#6c8cff")
            border = "none"
            hover_bg = self._blend(colors.get("accent", "#6c8cff"), colors["window"], 0.12)
            press_bg = self._blend(colors.get("accent", "#6c8cff"), colors["window"], 0.16)
        else:  # ELEVATED
            bg_color = colors.get("accent", "#6c8cff")
            text_color = colors.get("accent_text", "#ffffff")
            border = "none"
            hover_bg = self._adjust_color(bg_color, 0.08)
            press_bg = self._adjust_color(bg_color, 0.12)

        elevated = self.variant == ButtonVariant.ELEVATED
        self._shadow_effect.setBlurRadius(self.ui.s(7) if elevated else 0)
        self._shadow_effect.setOffset(0, self.ui.s(2) if elevated else 0)
        self._shadow_effect.setColor(QColor(0, 0, 0, 64 if elevated else 0))

        self.setStyleSheet(f"""
            #materialButton {{
                background-color: {bg_color};
                color: {text_color};
                border: {border};
                border-radius: {size_config['radius']}px;
                padding: {size_config['padding']};
                font-size: {size_config['font']}px;
                font-weight: 500;
            }}
            #materialButton:hover {{
                background-color: {hover_bg};
            }}
            #materialButton:pressed {{
                background-color: {press_bg};
            }}
            #materialButton:disabled {{
                background-color: {colors.get('card', '#8a92a6')};
                color: {colors.get('muted', '#8a92a6')};
            }}
        """)

    def _adjust_color(self, color: str, factor: float) -> str:
        """Adjust a color by a factor."""
        from PySide6.QtGui import QColor

        c = QColor(color)
        if c.lightness() > 128:
            return c.lighter(int(100 + factor * 100)).name()
        else:
            return c.darker(int(100 + factor * 100)).name()

    def _blend(self, color1: str, color2: str, t: float) -> str:
        """Blend two colors."""
        from ...core.colors import blend
        return blend(color1, color2, t)

    def set_icon(self, icon: str) -> None:
        """Set the button icon (emoji or text)."""
        previous = self.icon_text
        label = self.text()
        if previous and label.startswith(previous + "  "):
            label = label[len(previous) + 2:]
        self.icon_text = icon
        self.setText(f"{icon}  {label}" if icon else label)
        self.setAccessibleName(label)

    def sizeHint(self) -> QSize:
        """Return the preferred size."""
        height = 32 if self.button_size == ButtonSize.SMALL else 40 if self.button_size == ButtonSize.MEDIUM else 48
        return super().sizeHint().expandedTo(QSize(self.ui.s(80), self.ui.s(height)))
