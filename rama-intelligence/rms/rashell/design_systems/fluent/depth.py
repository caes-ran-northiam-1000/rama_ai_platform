"""Fluent Design Depth Effect component.

Implements depth and elevation effects with shadows
and z-axis layering for Fluent Design.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Property, Signal
from PySide6.QtWidgets import QFrame, QWidget, QGraphicsDropShadowEffect
from PySide6.QtGui import QColor

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class DepthLevel(Enum):
    """Depth/elevation levels for Fluent Design."""

    DEPTH_0 = 0  # No elevation
    DEPTH_1 = 1  # Card
    DEPTH_2 = 2  # Hover
    DEPTH_3 = 3  # Dialog
    DEPTH_4 = 4  # Menu
    DEPTH_5 = 5  # Tooltip
    DEPTH_6 = 6  # Modal
    DEPTH_7 = 7  # Popup
    DEPTH_8 = 8  # Topmost


class FluentDepthEffect(QFrame):
    """Fluent Design Depth Effect.

    Applies shadows and elevation to create depth
    following Windows 11 Fluent Design guidelines.
    """

    def __init__(
        self,
        ui: UIStyle,
        depth: DepthLevel = DepthLevel.DEPTH_0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self._depth = depth
        self._shadow_effect = QGraphicsDropShadowEffect(self)
        self.setGraphicsEffect(self._shadow_effect)

        self._setup_ui()
        self._apply_style()
        self.ui.watch(self, self._apply_style)

    def _setup_ui(self) -> None:
        """Setup the depth effect widget."""
        self.setObjectName("fluentDepth")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _apply_style(self) -> None:
        """Apply Fluent Design depth styling."""
        s = self.ui.s
        colors = self.ui.colors

        # Real Qt shadow effect: QSS does not implement CSS box-shadow.
        shadow_metrics = {
            DepthLevel.DEPTH_0: (0, 0, 0),
            DepthLevel.DEPTH_1: (4, 1, 44),
            DepthLevel.DEPTH_2: (8, 2, 52),
            DepthLevel.DEPTH_3: (12, 4, 60),
            DepthLevel.DEPTH_4: (16, 5, 66),
            DepthLevel.DEPTH_5: (20, 6, 72),
            DepthLevel.DEPTH_6: (24, 7, 78),
            DepthLevel.DEPTH_7: (28, 8, 84),
            DepthLevel.DEPTH_8: (32, 9, 90),
        }
        blur, offset, alpha = shadow_metrics[self._depth]
        self._shadow_effect.setBlurRadius(s(blur))
        self._shadow_effect.setOffset(0, s(offset))
        self._shadow_effect.setColor(QColor(0, 0, 0, alpha))
        radii = {
            DepthLevel.DEPTH_0: s(4), DepthLevel.DEPTH_1: s(8),
            DepthLevel.DEPTH_2: s(8), DepthLevel.DEPTH_3: s(12),
            DepthLevel.DEPTH_4: s(8), DepthLevel.DEPTH_5: s(8),
            DepthLevel.DEPTH_6: s(12), DepthLevel.DEPTH_7: s(8),
            DepthLevel.DEPTH_8: s(8),
        }
        self.setStyleSheet(f"""
            #fluentDepth {{
                background-color: {colors.get('card', colors['sidebar'])};
                border-radius: {radii[self._depth]}px;
            }}
        """)

    def set_depth(self, depth: DepthLevel) -> None:
        """Set the depth level."""
        self._depth = depth
        self._apply_style()

    def get_depth(self) -> DepthLevel:
        """Get the current depth level."""
        return self._depth

    @Property(int)
    def depth(self) -> int:
        """Property for depth level (for animation)."""
        return self._depth.value

    @depth.setter
    def depth(self, value: int) -> None:
        """Set depth via property."""
        try:
            self._depth = DepthLevel(value)
            self._apply_style()
        except ValueError:
            pass


class DepthCard(FluentDepthEffect):
    """A card with depth effect and optional mouse/keyboard activation."""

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
            self.setAccessibleName("Interactive depth card")

    def enterEvent(self, event) -> None:
        """Handle mouse enter."""
        if self.clickable:
            self._hovered = True
            self.set_depth(DepthLevel.DEPTH_2)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        """Handle mouse leave."""
        if self.clickable:
            self._hovered = False
            self.set_depth(DepthLevel.DEPTH_1)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        """Handle mouse press."""
        if self.clickable:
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
