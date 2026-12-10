"""Theme-aware outer frame used by :class:`rashell.shell.main_window.AppShell`."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame

from rashell.core.widget_properties import WidgetPropertyAliases


class ShellFrame(WidgetPropertyAliases, QFrame):
    """Draw the custom rounded frame or the native-frame client surface."""

    def __init__(self, ui, rounded: bool = True):
        super().__init__()
        self.ui = ui
        self.rounded = rounded
        self.setObjectName("chrome")
        self.setAutoFillBackground(False)

    def paintEvent(self, _event) -> None:
        width, height = self.width(), self.height()
        if width < 4 or height < 4:
            return
        surface = self.property("rashellFrameColor") or (
            "#ffffff" if self.property("rashellWhiteSurface") else self.ui.colors["window"]
        )
        painter = QPainter(self)
        if not self.rounded:
            painter.fillRect(self.rect(), QColor(surface))
            painter.end()
            return

        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(self.ui.s(24), bounds.width() / 2, bounds.height() / 2)
        path = QPainterPath()
        path.addRoundedRect(bounds, radius, radius)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        border = self.property("rashellFrameBorder") or self.ui.colors["border"]
        painter.fillPath(path, QColor(surface))
        painter.setPen(QPen(QColor(border), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()
