"""Collapsible, resizable drawer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from ..core.constants import DRAWER_DEFAULT, DRAWER_MAX, DRAWER_MIN

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


class _Grip(QWidget):
    """Thin drag handle on the drawer's right edge. Double-click resets width."""

    def __init__(self, drawer: Drawer):
        super().__init__(drawer)
        self.setObjectName("drawerGrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self._drawer = drawer
        self._start: tuple[float, int] | None = None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = (event.globalPosition().x(), self._drawer.width())
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._start is not None:
            x0, w0 = self._start
            self._drawer.drag_to(int(w0 + event.globalPosition().x() - x0))

    def mouseReleaseEvent(self, event) -> None:
        if self._start is not None:
            self._start = None
            self._drawer.commit_drag()

    def mouseDoubleClickEvent(self, event) -> None:
        self._drawer.widthCommitted.emit(DRAWER_DEFAULT)


class Drawer(QFrame):
    """Collapsible, resizable side drawer.

    The inner content keeps its full width while the frame animates open or
    closed, so nothing reflows mid-animation.

    [FIX 9] `full_width` and the `drawer_width` pref are *logical* (unzoomed)
    pixels; the real on-screen width is `ui.s(full_width)`.
    [FIX 11] `set_suppressed(True)` hides the drawer without losing its state
    (the shell uses it on the Settings page so settings never get clipped).
    """

    widthCommitted = Signal(int)  # user finished dragging / reset (logical px)

    GRIP = 6

    def __init__(self, title: str, ui: UIStyle | None = None):
        super().__init__()
        self.setObjectName("drawer")
        self.ui = ui
        self._available = True
        self._suppressed = False
        self._full = DRAWER_DEFAULT          # logical px
        self._expanded = True
        self._collapsed_width = 0
        self._visible = self._px(DRAWER_DEFAULT)
        self.setFixedWidth(self._visible)

        self.content = QWidget(self)
        layout = QVBoxLayout(self.content)
        self._layout = layout
        self.title_label = QLabel(title)
        self.title_label.setObjectName("drawerTitle")
        layout.addWidget(self.title_label)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.body, 1)

        self._grip = _Grip(self)
        self._anim = QPropertyAnimation(self, b"visibleWidth", self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.rescale()

    # -- zoom helpers
    def _px(self, logical: float) -> int:
        return self.ui.s(logical) if self.ui is not None else round(logical)

    def _logical(self, px: float) -> int:
        zoom = self.ui.zoom if self.ui is not None else 1.0
        return round(px / zoom)

    # -- animated property (on-screen pixels)
    def _get_visible_width(self) -> int:
        return self._visible

    def _set_visible_width(self, value: int) -> None:
        self._visible = max(0, int(value))
        shown = self._available and not self._suppressed
        self.setFixedWidth(self._visible if shown else 0)
        self.setVisible(shown and self._visible > 0)
        self._layout_children()

    visibleWidth = Property(int, _get_visible_width, _set_visible_width)

    @property
    def expanded(self) -> bool:
        return self._expanded

    @property
    def full_width(self) -> int:
        return self._full

    def set_collapsed_width(self, width: int) -> None:
        """Keep a small visible strip while collapsed when it hosts controls."""
        self._collapsed_width = max(0, int(width))
        if not self._expanded:
            self._set_visible_width(self._px(self._collapsed_width))

    def _layout_children(self) -> None:
        self.content.setGeometry(0, 0, max(self._px(self._full), self._visible), self.height())
        self._grip.setGeometry(self.width() - self.GRIP, 0, self.GRIP, self.height())
        self._grip.setVisible(self._visible > self.GRIP * 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_children()

    def rescale(self) -> None:
        m = self._px(14)
        self._layout.setContentsMargins(m, m, m, m)
        self._layout.setSpacing(self._px(10))
        # [FIX 9] a zoom change must resize the drawer itself (unless animating).
        if self._anim.state() != QPropertyAnimation.State.Running:
            width = self._full if self._expanded else self._collapsed_width
            self._set_visible_width(self._px(width))

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)

    def set_available(self, available: bool) -> None:
        """False hides the drawer entirely (single-view apps)."""
        self._available = available
        self._set_visible_width(self._visible)

    def set_suppressed(self, suppressed: bool) -> None:
        """[FIX 11] Temporarily hide the drawer (Settings page) keeping its state."""
        if suppressed != self._suppressed:
            self._suppressed = suppressed
            self._set_visible_width(self._visible)

    # -- content
    def set_body(self, widget: QWidget | None) -> None:
        while self.body.count():
            item = self.body.takeAt(0)
            if item.widget() is not None:
                item.widget().setParent(None)
        if widget is not None:
            self.body.addWidget(widget)

    # -- state
    def set_state(self, width: int, expanded: bool, animate: bool = True) -> None:
        width = max(DRAWER_MIN, min(DRAWER_MAX, int(width)))
        if width == self._full and expanded == self._expanded:
            return
        self._full, self._expanded = width, expanded
        target = self._px(width if expanded else self._collapsed_width)
        self._anim.stop()
        if animate and self.window().isVisible() and not self._suppressed:
            self._anim.setStartValue(self._visible)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_visible_width(target)
        self._layout_children()

    def drag_to(self, px_width: int) -> None:
        """Called while dragging the grip; `px_width` is in on-screen pixels."""
        px_width = max(self._px(DRAWER_MIN), min(self._px(DRAWER_MAX), int(px_width)))
        self._anim.stop()
        self._full = self._logical(px_width)
        self._set_visible_width(px_width)

    def commit_drag(self) -> None:
        self.widthCommitted.emit(self._full)
