"""Fluent Design Card component.

Implements cards with Fluent Design styling including
depth effects, hover states, and clean aesthetics.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .depth import DepthLevel, FluentDepthEffect

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class FluentCard(FluentDepthEffect):
    """Fluent Design Card.

    A card component with Fluent Design styling, depth effects,
    and optional clickability with hover states.
    """

    clicked = Signal()

    def __init__(
        self,
        ui: UIStyle,
        depth: DepthLevel = DepthLevel.DEPTH_1,
        clickable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(ui, depth, parent)
        self.clickable = clickable
        self._hovered = False
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setAccessibleName("Interactive card")
        self._setup_content()
        self.ui.watch(self, self._rescale_content)

    def _setup_content(self) -> None:
        """Setup the card content layout."""
        layout = QVBoxLayout(self)
        self._content_outer = layout
        layout.setContentsMargins(*(self.ui.s(v) for v in (16, 16, 16, 16)))
        layout.setSpacing(self.ui.s(12))

        # Content container
        self.content_layout = QVBoxLayout()
        self.content_layout.setSpacing(self.ui.s(8))
        layout.addLayout(self.content_layout)
        layout.addStretch(1)

    def add_widget(self, widget: QWidget) -> None:
        """Add a widget to the card."""
        self.content_layout.addWidget(widget)

    def _rescale_content(self) -> None:
        s = self.ui.s
        self._content_outer.setContentsMargins(*(s(v) for v in (16, 16, 16, 16)))
        self._content_outer.setSpacing(s(12))
        self.content_layout.setSpacing(s(8))

    def _add_text_label(self, text: str, role: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(role == "body")
        label.setObjectName({"title": "fluentCardTitle", "subtitle": "fluentCardSubtitle", "body": "fluentCardBody"}[role])

        def apply_style() -> None:
            colors = self.ui.colors
            size = 18 if role == "title" else 14
            weight = 600 if role == "title" else 400
            color = colors["muted"] if role == "subtitle" else colors["text"]
            label.setStyleSheet(f"font-size: {self.ui.s(size)}px; font-weight: {weight}; color: {color};")

        self.ui.watch(label, apply_style)
        self.content_layout.addWidget(label)
        return label

    def add_title(self, text: str) -> QLabel:
        label = self._add_text_label(text, "title")
        if self.clickable:
            self.setAccessibleName(text)
        return label

    def add_subtitle(self, text: str) -> QLabel:
        return self._add_text_label(text, "subtitle")

    def add_body(self, text: str) -> QLabel:
        return self._add_text_label(text, "body")

    def enterEvent(self, event) -> None:
        self._hovered = True
        if self.clickable:
            self.set_depth(DepthLevel.DEPTH_2)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if self.clickable:
            self.set_depth(DepthLevel.DEPTH_1)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        """Handle mouse press."""
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self.set_depth(DepthLevel.DEPTH_1)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        """Handle mouse release."""
        if self.clickable and event.button() == Qt.MouseButton.LeftButton:
            self.set_depth(DepthLevel.DEPTH_2 if self._hovered else DepthLevel.DEPTH_1)
            if self._hovered:
                self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if self.clickable and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit()
            event.accept()
            return
        super().keyPressEvent(event)
