"""The rounded main panel and its thin edge."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QWidget

from ..core.constants import PANEL_RADIUS
from ..core.widget_properties import WidgetPropertyAliases

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


class _PanelEdge(QWidget):
    """Transparent overlay: paints the rounded border and the frame colour
    in the corners, so child widgets are visually clipped with anti-aliasing.

    The corners are written with CompositionMode_Source so they match the
    (possibly translucent) frame exactly instead of stacking on top of it.
    """

    def __init__(self, panel: QWidget, ui: UIStyle):
        super().__init__(panel)
        self.ui = ui
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        ui.watch(self, self.update)

    def paintEvent(self, _event) -> None:
        c = self.ui.colors
        panel = self.parent()
        rect = QRectF(self.rect())
        radius = self.ui.s(getattr(panel, "radius_px", None) or PANEL_RADIUS)
        inner = QPainterPath()
        inner.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        outer = QPainterPath()
        outer.addRect(rect)

        frame_hex = panel.property("rashellFrameColor") or (
            c["card"] if panel.property("rashellWhiteSurface") else c["sidebar"])
        border_hex = panel.property("rashellPanelBorder")
        if border_hex is None:
            border_hex = c["border"]
        frame = QColor(frame_hex)
        frame.setAlpha(self.ui.chrome_alpha)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillPath(outer.subtracted(inner), frame)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if border_hex:
            painter.setPen(QPen(QColor(border_hex), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(inner)
        painter.end()


class _Panel(WidgetPropertyAliases, QFrame):
    """The rounded main surface that holds the drawer and the page stack."""

    def __init__(self, ui: UIStyle):
        super().__init__()
        self.setObjectName("panel")
        self.radius_px: int | None = None
        self._edge = _PanelEdge(self, ui)

    def raise_edge(self) -> None:
        self._edge.setGeometry(self.rect())
        self._edge.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.raise_edge()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.raise_edge()
