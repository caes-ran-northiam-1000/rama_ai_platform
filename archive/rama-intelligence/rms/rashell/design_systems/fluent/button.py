"""Fluent Design Button component.

Implements buttons with Fluent Design styling including
reveal effects, hover states, and modern aesthetics.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve
from PySide6.QtWidgets import QPushButton, QWidget, QGraphicsOpacityEffect
from ...core.colors import css_color

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class ButtonStyle(Enum):
    """Fluent button style variants."""

    PRIMARY = "primary"
    SECONDARY = "secondary"
    OUTLINE = "outline"
    TEXT = "text"


class FluentButton(QPushButton):
    """Fluent Design Button.

    Modern button with reveal effects, hover states,
    and Fluent Design styling.
    """

    def __init__(
        self,
        ui: UIStyle,
        text: str = "",
        style: ButtonStyle = ButtonStyle.PRIMARY,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.ui = ui
        self.button_style = style
        self._hovered = False
        self._pressed = False
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity_effect)
        self.anim: QPropertyAnimation | None = None

        self._setup_ui()
        self.setAccessibleName(text)
        self._apply_style()
        self.ui.watch(self, self._apply_style)

    def _setup_ui(self) -> None:
        """Setup the button UI."""
        self.setObjectName("fluentButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(self.ui.s(32))

    def _apply_style(self) -> None:
        """Apply Fluent Design styling."""
        s = self.ui.s
        colors = self.ui.colors
        self.setMinimumHeight(s(32))

        # Style-specific colors
        if self.button_style == ButtonStyle.PRIMARY:
            bg_color = colors.get("accent", "#0078D4")
            text_color = colors.get("accent_text", "#ffffff")
            border = "none"
            hover_bg = self._adjust_color(bg_color, 0.1)
            press_bg = self._adjust_color(bg_color, 0.2)
        elif self.button_style == ButtonStyle.SECONDARY:
            bg_color = colors.get("card", colors["window"])
            text_color = colors["text"]
            border = "none"
            hover_bg = self._adjust_color(bg_color, 0.05)
            press_bg = self._adjust_color(bg_color, 0.1)
        elif self.button_style == ButtonStyle.OUTLINE:
            bg_color = "transparent"
            text_color = colors.get("accent", "#0078D4")
            border = f"1px solid {colors.get('accent', '#0078D4')}"
            hover_bg = css_color(colors.get("accent", "#0078D4"), 20)
            press_bg = css_color(colors.get("accent", "#0078D4"), 30)
        else:  # TEXT
            bg_color = "transparent"
            text_color = colors.get("accent", "#0078D4")
            border = "none"
            hover_bg = css_color(colors.get("accent", "#0078D4"), 20)
            press_bg = css_color(colors.get("accent", "#0078D4"), 30)

        self.setStyleSheet(f"""
            #fluentButton {{
                background-color: {bg_color};
                color: {text_color};
                border: {border};
                border-radius: {s(4)}px;
                padding: {s(8)}px {s(20)}px;
                font-size: {s(14)}px;
                font-weight: 400;
            }}
            #fluentButton:hover {{
                background-color: {hover_bg};
            }}
            #fluentButton:pressed {{
                background-color: {press_bg};
            }}
            #fluentButton:disabled {{
                background-color: {colors.get('neutral', '#737373')};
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

    def enterEvent(self, event) -> None:
        """Handle mouse enter with reveal effect."""
        self._hovered = True
        self._animate_reveal()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        """Handle mouse leave."""
        self._hovered = False
        self._opacity_effect.setOpacity(1.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        """Handle mouse press."""
        self._pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        """Handle mouse release."""
        self._pressed = False
        super().mouseReleaseEvent(event)

    def _animate_reveal(self) -> None:
        """Animate reveal effect on hover."""
        if self.ui.reduce_motion:
            self._opacity_effect.setOpacity(1.0)
            return
        if self.anim is not None:
            self.anim.stop()
        self.anim = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self.anim.setDuration(self.ui.ms("hover_ms"))
        self.anim.setStartValue(0.96)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.start()
