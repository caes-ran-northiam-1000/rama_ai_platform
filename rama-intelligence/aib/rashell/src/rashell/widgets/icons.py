"""Vector icons and the icon button."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QPushButton

from ..core.constants import ICON_BUTTON, ICON_SIZE

if TYPE_CHECKING:
    from ..style.ui_style import UIStyle


_ICONS: dict[str, Callable[[], QPainterPath]] = {}


def register_icon(name: str, factory: Callable[[], QPainterPath]) -> None:
    """Add a rail/title-bar glyph: `factory()` returns a stroke path in a 24x24 box."""
    _ICONS[name] = factory


def _icon_path(kind: str) -> QPainterPath:
    """Stroke-only glyphs drawn in a 24x24 coordinate space."""
    if kind in _ICONS:
        return _ICONS[kind]()
    p = QPainterPath()
    if kind == "home":
        p.moveTo(3, 11)
        p.lineTo(12, 3.5)
        p.lineTo(21, 11)
        p.moveTo(5.5, 9.5)
        p.lineTo(5.5, 20.5)
        p.lineTo(10, 20.5)
        p.lineTo(10, 14.5)
        p.lineTo(14, 14.5)
        p.lineTo(14, 20.5)
        p.lineTo(18.5, 20.5)
        p.lineTo(18.5, 9.5)
    elif kind == "sidebar":
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 15), 3, 3)
        p.moveTo(9.5, 4.5)
        p.lineTo(9.5, 19.5)
    elif kind == "gear":
        points: list[QPointF] = []
        for i in range(8):
            base = i * 45
            for offset, radius in ((-17, 7.2), (-10, 9.6), (10, 9.6), (17, 7.2)):
                angle = math.radians(base + offset)
                points.append(QPointF(12 + radius * math.cos(angle), 12 + radius * math.sin(angle)))
        p.addPolygon(QPolygonF(points))
        p.closeSubpath()
        p.addEllipse(QPointF(12, 12), 3, 3)
    elif kind == "user":
        p.addEllipse(QPointF(12, 8), 4, 4)
        p.moveTo(4.5, 20.5)
        p.cubicTo(4.5, 16, 8, 14.5, 12, 14.5)
        p.cubicTo(16, 14.5, 19.5, 16, 19.5, 20.5)
    elif kind == "sidepanel":
        p.addRoundedRect(QRectF(3.5, 4.5, 17, 15), 3, 3)
        p.moveTo(14.5, 4.5)
        p.lineTo(14.5, 19.5)
    elif kind == "expand":
        # four corner brackets
        p.moveTo(4, 9)
        p.lineTo(4, 4)
        p.lineTo(9, 4)
        p.moveTo(15, 4)
        p.lineTo(20, 4)
        p.lineTo(20, 9)
        p.moveTo(20, 15)
        p.lineTo(20, 20)
        p.lineTo(15, 20)
        p.moveTo(9, 20)
        p.lineTo(4, 20)
        p.lineTo(4, 15)
    return p


class IconButton(QPushButton):
    """Flat, custom-painted icon button that follows the theme and zoom.

    kind: "home" | "sidebar" | "sidepanel" | "expand" | "gear" | "user" | any register_icon() name.
    `set_active(True)` keeps the
    hover highlight on (used for the current page in the rail).
    """

    def __init__(self, kind: str, ui: UIStyle, tooltip: str):
        super().__init__()
        self.kind, self.ui = kind, ui
        self._active = False
        self.scale = 1.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.ui.watch(self, self.update)
        self.rescale()

    def rescale(self) -> None:
        side = round(self.ui.s(ICON_BUTTON) * self.scale)
        self.setFixedSize(side, side)
        self.update()

    def set_active(self, active: bool) -> None:
        if active != self._active:
            self._active = active
            self.update()

    def paintEvent(self, _event) -> None:
        c, s = self.ui.colors, self.ui.s
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        hot = self.underMouse() or self.isDown()
        radius = s(10)

        if self._active or hot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["hover"]))
            painter.drawRoundedRect(rect, radius, radius)
        if self.hasFocus():
            painter.setPen(QPen(QColor(c["accent"]), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), radius, radius)

        pen = QPen(QColor(c["text"] if (self._active or hot) else c["muted"]), 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        k = s(ICON_SIZE) / 24 * self.scale
        painter.translate(rect.center())
        painter.scale(k, k)
        painter.translate(-12, -12)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_icon_path(self.kind))
        painter.end()
