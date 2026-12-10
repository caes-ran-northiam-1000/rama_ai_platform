"""Collapsible, resizable right-side panel (mirror of Drawer)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from ..core.constants import SIDE_PANEL_DEFAULT, SIDE_PANEL_MAX, SIDE_PANEL_MIN

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


class _SideGrip(QWidget):
    """Thin drag handle on the panel's left edge. Double-click resets width."""

    def __init__(self, panel: SidePanel):
        super().__init__(panel)
        self.setObjectName("sideGrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self._panel = panel
        self._start: tuple[float, int] | None = None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = (event.globalPosition().x(), self._panel.width())
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._start is not None:
            x0, w0 = self._start
            self._panel.drag_to(int(w0 - (event.globalPosition().x() - x0)))

    def mouseReleaseEvent(self, event) -> None:
        if self._start is not None:
            self._start = None
            self._panel.commit_drag()

    def mouseDoubleClickEvent(self, event) -> None:
        self._panel.widthCommitted.emit(SIDE_PANEL_DEFAULT)


class SidePanel(QFrame):
    """Collapsible, resizable panel on the right edge of the main panel.

    Same mechanics as ``Drawer`` mirrored horizontally: the inner content
    keeps its full width while the frame animates, a thin grip on the left
    edge drags the width, and [FIX 9]/[FIX 11] zoom + suppression behave
    identically.

    ``widthLiveChanged`` fires on every grip drag step (used by the shell to
    slide the page stack back out when dragging while fully expanded);
    ``widthCommitted`` fires once on release / double-click reset.
    """

    widthCommitted = Signal(int)     # user finished dragging / reset (logical px)
    widthLiveChanged = Signal(int)   # every drag step, on-screen px

    GRIP = 6

    def __init__(self, ui: UIStyle | None = None):
        super().__init__()
        self.setObjectName("sidePanel")
        self.ui = ui
        self._available = True
        self._suppressed = False
        self._full = SIDE_PANEL_DEFAULT     # logical px
        self._expanded = False
        self._visible = self._px(SIDE_PANEL_DEFAULT)
        self.setFixedWidth(0)

        self.content = QWidget(self)
        layout = QVBoxLayout(self.content)
        self._layout = layout
        self.title_label = QLabel("")
        self.title_label.setObjectName("drawerTitle")
        self.title_label.hide()
        layout.addWidget(self.title_label)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.body, 1)

        self._grip = _SideGrip(self)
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

    def _layout_children(self) -> None:
        self.content.setGeometry(0, 0, max(self._px(self._full), self._visible), self.height())
        self._grip.setGeometry(0, 0, self.GRIP, self.height())
        self._grip.setVisible(self._visible > self.GRIP * 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_children()

    def rescale(self) -> None:
        m = self._px(14)
        self._layout.setContentsMargins(m, m, m, m)
        self._layout.setSpacing(self._px(10))
        if self._anim.state() != QPropertyAnimation.State.Running:
            self._set_visible_width(self._px(self._full) if self._expanded else 0)

    def set_title(self, title: str) -> None:
        self.title_label.setText(title)
        self.title_label.setVisible(bool(title))

    def set_available(self, available: bool) -> None:
        """False hides the panel entirely."""
        self._available = available
        self._set_visible_width(self._visible)

    def set_suppressed(self, suppressed: bool) -> None:
        """Temporarily hide the panel (e.g. Settings page) keeping its state."""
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
        width = max(SIDE_PANEL_MIN, min(SIDE_PANEL_MAX, int(width)))
        if width == self._full and expanded == self._expanded:
            return
        self._full, self._expanded = width, expanded
        target = self._px(width) if expanded else 0
        self._anim.stop()
        if animate and self.window().isVisible() and not self._suppressed:
            self._anim.setStartValue(self._visible)
            self._anim.setEndValue(target)
            self._anim.start()
        else:
            self._set_visible_width(target)
        self._layout_children()

    def _apply_width(self, px_width: int, emit: bool) -> None:
        px_width = max(self._px(SIDE_PANEL_MIN), min(self._px(SIDE_PANEL_MAX), int(px_width)))
        self._anim.stop()
        self._full = self._logical(px_width)
        self._set_visible_width(px_width)
        if emit:
            self.widthLiveChanged.emit(px_width)

    def drag_to(self, px_width: int) -> None:
        """Grip drag step; `px_width` is in on-screen pixels."""
        self._apply_width(px_width, emit=True)

    def set_width(self, px_width: int) -> None:
        """Programmatic width set (expand slide); no live signal."""
        self._apply_width(px_width, emit=False)

    def commit_drag(self) -> None:
        self.widthCommitted.emit(self._full)
