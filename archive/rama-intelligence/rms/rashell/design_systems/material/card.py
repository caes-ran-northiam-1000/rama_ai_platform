"""Material Design 3 Card component.

Implements cards with elevation, filled/outlined variants,
and support for elevation changes on hover/press.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget, QGraphicsDropShadowEffect
from PySide6.QtGui import QColor

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class CardVariant(Enum):
    """Card variant types."""

    FILLED = "filled"
    OUTLINED = "outlined"
    ELEVATED = "elevated"


class MaterialCard(QFrame):
    """Material Design 3 Card.

    Supports filled, outlined, and elevated variants with
    elevation changes on hover and press states.
    """

    clicked = Signal()

    def __init__(
        self,
        ui: UIStyle,
        variant: CardVariant = CardVariant.ELEVATED,
        clickable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.variant = variant
        self.clickable = clickable
        self._hovered = False
        self._pressed = False
        self._shadow_effect = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(self._shadow_effect)

        self._setup_ui()
        self._apply_style()
        self.ui.watch(self, self._apply_style)

    def _setup_ui(self) -> None:
        """Setup the card layout."""
        self.setMouseTracking(True)
        self.setObjectName("materialCard")
        if self.clickable:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setAccessibleName("Interactive card")

        layout = QVBoxLayout(self)
        self._card_layout = layout
        layout.setContentsMargins(*(self.ui.s(v) for v in (16, 16, 16, 16)))
        layout.setSpacing(self.ui.s(8))

        # Container for content
        self.content_layout = QVBoxLayout()
        self.content_layout.setSpacing(self.ui.s(8))
        layout.addLayout(self.content_layout)
        layout.addStretch(1)

    def _apply_style(self) -> None:
        """Apply Material Design 3 styling."""
        s = self.ui.s
        colors = self.ui.colors
        self._card_layout.setContentsMargins(*(s(v) for v in (16, 16, 16, 16)))
        self._card_layout.setSpacing(s(8))
        self.content_layout.setSpacing(s(8))

        # Base styles based on variant
        if self.variant == CardVariant.FILLED:
            bg_color = colors.get("card", colors["sidebar"])
            border = "none"
        elif self.variant == CardVariant.OUTLINED:
            bg_color = colors.get("window", colors["card"])
            border = f"1px solid {colors.get('border', '#4c566a')}"
        else:  # ELEVATED
            bg_color = colors.get("card", colors["sidebar"])
            border = "none"

        cursor = Qt.CursorShape.PointingHandCursor if self.clickable else Qt.CursorShape.ArrowCursor
        self.setCursor(cursor)
        self.setStyleSheet(f"""
            #materialCard {{
                background-color: {bg_color};
                border: {border};
                border-radius: {s(12)}px;
            }}
        """)
        self._update_shadow()

    def _update_shadow(self) -> None:
        if self.variant != CardVariant.ELEVATED:
            level = 0
        elif self._pressed:
            level = 3
        elif self._hovered:
            level = 2
        else:
            level = 1
        self._shadow_effect.setBlurRadius(self.ui.s(4 * level) if level else 0)
        self._shadow_effect.setOffset(0, self.ui.s(level) if level else 0)
        self._shadow_effect.setColor(QColor(0, 0, 0, min(40 + level * 14, 90) if level else 0))

    def add_widget(self, widget: QWidget) -> None:
        """Add a widget to the card content."""
        self.content_layout.addWidget(widget)

    def _add_text_label(self, text: str, role: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(role == "body")
        label.setObjectName({"title": "cardTitle", "subtitle": "cardSubtitle", "body": "cardBody"}[role])

        def apply_style() -> None:
            colors = self.ui.colors
            if role == "title":
                size, weight, color = 16, 600, colors["text"]
            elif role == "subtitle":
                size, weight, color = 14, 400, colors["muted"]
            else:
                size, weight, color = 14, 400, colors["text"]
            label.setStyleSheet(
                f"font-size: {self.ui.s(size)}px; font-weight: {weight}; color: {color};"
            )

        self.ui.watch(label, apply_style)
        self.content_layout.addWidget(label)
        return label

    def add_title(self, text: str) -> QLabel:
        """Add a theme-reactive title label."""
        label = self._add_text_label(text, "title")
        if self.clickable:
            self.setAccessibleName(text)
        return label

    def add_subtitle(self, text: str) -> QLabel:
        """Add a theme-reactive subtitle label."""
        return self._add_text_label(text, "subtitle")

    def add_body(self, text: str) -> QLabel:
        """Add a theme-reactive body label."""
        return self._add_text_label(text, "body")

    def enterEvent(self, event) -> None:
        """Handle mouse enter for hover state."""
        self._hovered = True
        self._update_shadow()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        """Handle mouse leave for hover state."""
        self._hovered = False
        self._update_shadow()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        """Handle mouse press."""
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._update_shadow()
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        if self.clickable and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        """Handle mouse release."""
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            self._update_shadow()
            if self._hovered:
                self.clicked.emit()
        super().mouseReleaseEvent(event)
