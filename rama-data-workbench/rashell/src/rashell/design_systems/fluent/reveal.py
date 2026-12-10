"""Fluent Design Reveal Focus effect.

Implements the reveal focus effect where border highlights
follow the mouse cursor in Fluent Design.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt, QPointF
from PySide6.QtGui import QPainter, QColor, QPainterPath, QRadialGradient, QBrush
from PySide6.QtWidgets import QWidget, QGridLayout

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class FluentRevealFocus(QWidget):
    """Fluent Design Reveal Focus effect.

    Adds a border highlight that follows the mouse cursor,
    creating a reveal effect common in Windows 11.
    """

    def __init__(
        self,
        ui: UIStyle,
        border_width: int = 2,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.border_width = border_width
        self._mouse_pos: QPointF | None = None
        self._hovered = False
        self._focused = False
        self.ui.watch(self, self.update)

        self._setup_ui()

    def _setup_ui(self) -> None:
        """Setup the reveal focus widget."""
        self.setObjectName("fluentRevealFocus")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)

    def paintEvent(self, event) -> None:
        """Paint the reveal focus effect."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        colors = self.ui.colors
        accent_color = colors.get("accent", "#0078D4")

        if self._hovered or self._focused:
            border_width = self.ui.s(self.border_width)
            outer = QPainterPath()
            outer.addRoundedRect(self.rect().adjusted(0.5, 0.5, -0.5, -0.5), self.ui.s(4), self.ui.s(4))
            inner = QPainterPath()
            inner_rect = self.rect().adjusted(border_width, border_width, -border_width, -border_width)
            inner.addRoundedRect(inner_rect, max(0, self.ui.s(4) - border_width), max(0, self.ui.s(4) - border_width))
            border_path = outer.subtracted(inner)
            if self._mouse_pos is not None and self._hovered:
                painter.setBrush(QBrush(self._create_reveal_gradient(accent_color)))
            else:
                focus_color = QColor(accent_color)
                focus_color.setAlpha(90)
                painter.setBrush(focus_color)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPath(border_path)
        painter.end()

    def _create_reveal_gradient(self, base_color: str) -> QRadialGradient:
        """Create a soft radial highlight centred on the pointer."""
        center = self._mouse_pos or self.rect().center()
        gradient = QRadialGradient(center, max(60.0, min(self.width(), self.height()) * 0.7))
        inner = QColor(base_color)
        inner.setAlpha(110)
        outer = QColor(base_color)
        outer.setAlpha(0)
        gradient.setColorAt(0.0, inner)
        gradient.setColorAt(1.0, outer)
        return gradient

    def set_reveal_state(self, *, hovered: bool | None = None, focused: bool | None = None, position: QPointF | None = None) -> None:
        if hovered is not None:
            self._hovered = hovered
        if focused is not None:
            self._focused = focused
        if position is not None:
            self._mouse_pos = position
        elif hovered is False:
            self._mouse_pos = None
        self.update()

    def enterEvent(self, event) -> None:
        """Handle mouse enter."""
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        """Handle mouse leave."""
        self._hovered = False
        self._mouse_pos = None
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        """Handle mouse move for reveal effect."""
        self._mouse_pos = event.position()
        self.update()
        super().mouseMoveEvent(event)

    def focusInEvent(self, event) -> None:
        """Handle focus in."""
        self._focused = True
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        """Handle focus out."""
        self._focused = False
        self.update()
        super().focusOutEvent(event)


class RevealFocusWrapper(QWidget):
    """Overlay a reveal border over a child widget without stealing its input."""

    def __init__(
        self,
        ui: UIStyle,
        child: QWidget,
        border_width: int = 2,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.border_width = border_width
        self._child = child
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        child.setParent(self)
        child.setMouseTracking(True)
        layout.addWidget(child, 0, 0)
        self._layout = layout
        self.reveal_focus = FluentRevealFocus(ui, border_width, self)
        self.reveal_focus.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.reveal_focus, 0, 0)
        self.reveal_focus.raise_()
        child.installEventFilter(self)
        self.ui.watch(self, self._rescale)

    def _rescale(self) -> None:
        margin = self.ui.s(self.border_width)
        self._layout.setContentsMargins(margin, margin, margin, margin)

    def eventFilter(self, watched, event) -> bool:
        if watched is self._child:
            if event.type() == QEvent.Type.Enter:
                self.reveal_focus.set_reveal_state(hovered=True)
            elif event.type() == QEvent.Type.Leave:
                self.reveal_focus.set_reveal_state(hovered=False)
            elif event.type() == QEvent.Type.MouseMove:
                point = event.position().toPoint()
                mapped = self._child.mapTo(self.reveal_focus, point)
                self.reveal_focus.set_reveal_state(position=QPointF(mapped))
            elif event.type() == QEvent.Type.FocusIn:
                self.reveal_focus.set_reveal_state(focused=True)
            elif event.type() == QEvent.Type.FocusOut:
                self.reveal_focus.set_reveal_state(focused=False)
        return super().eventFilter(watched, event)
