"""Fluent Design Acrylic Effect component.

Provides a themed translucent surface and tint fallback. The shell requests
native Windows 11 Mica/Acrylic blur through the platform adapter when available.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QColor, QImage
from PySide6.QtWidgets import QWidget, QGraphicsEffect

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class AcrylicType(Enum):
    """Acrylic material type."""

    DEFAULT = "default"
    BASE = "base"
    BASE_ALT = "base_alt"


class FluentAcrylicEffect(QGraphicsEffect):
    """Fluent Design Acrylic Effect.

    Applies a translucent theme tint to the source image. Native blur is
    supplied by the containing top-level window where the OS supports it.
    """

    def __init__(
        self,
        ui: UIStyle,
        acrylic_type: AcrylicType = AcrylicType.DEFAULT,
        blur_radius: int = 30,
        tint_opacity: float = 0.8,
        luminosity_opacity: float = 0.9,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.acrylic_type = acrylic_type
        self.blur_radius = blur_radius  # retained as a tuning hint for future platform adapters
        self.tint_opacity = tint_opacity
        self.luminosity_opacity = luminosity_opacity
        self.ui.watch(self, self.update)

    def draw(self, painter: QPainter) -> None:
        """Draw the acrylic effect."""
        # Get the source pixmap
        pixmap = self.sourcePixmap(Qt.CoordinateSystem.DeviceCoordinates)
        if pixmap.isNull():
            return
        # The native shell backdrop supplies real Mica/Acrylic blur where
        # supported; this portable graphics effect applies a themed tint.
        tinted = self._apply_tint(pixmap.toImage())
        painter.drawImage(0, 0, tinted)

    def _apply_tint(self, pixmap: QImage) -> QImage:
        """Apply acrylic tint and luminosity overlay."""
        from PySide6.QtGui import QPainter, QColor

        tinted = QImage(pixmap.size(), QImage.Format.Format_ARGB32)
        tinted.fill(Qt.GlobalColor.transparent)

        painter = QPainter(tinted)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw the blurred background
        painter.drawImage(0, 0, pixmap)

        # Get tint color based on type
        colors = self.ui.colors
        if self.acrylic_type == AcrylicType.BASE:
            tint_color = QColor(colors.get("card", colors["sidebar"]))
        elif self.acrylic_type == AcrylicType.BASE_ALT:
            tint_color = QColor(colors.get("window", colors["card"]))
        else:  # DEFAULT
            tint_color = QColor(colors.get("sidebar", colors["window"]))

        # Apply tint with opacity
        tint_color.setAlphaF(self.tint_opacity)
        painter.fillRect(tinted.rect(), tint_color)

        # Apply luminosity/noise overlay (simulated)
        luminosity_color = QColor(255, 255, 255, int(255 * (1 - self.luminosity_opacity)))
        painter.fillRect(tinted.rect(), luminosity_color)

        painter.end()
        return tinted


class AcrylicWidget(QWidget):
    """A widget with acrylic background effect."""

    def __init__(
        self,
        ui: UIStyle,
        acrylic_type: AcrylicType = AcrylicType.DEFAULT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.acrylic_type = acrylic_type
        self.ui.watch(self, self._enable_fallback)

        self._setup_ui()

    def _setup_ui(self) -> None:
        """Setup the acrylic widget."""
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setObjectName("acrylicWidget")

        # Enable acrylic effect (only works on Windows 11 with proper APIs)
        # On other platforms, we fall back to a translucent background
        if self._is_acrylic_supported():
            self._enable_acrylic()
        else:
            self._enable_fallback()

    def _is_acrylic_supported(self) -> bool:
        """Check the runtime platform capability rather than OS-name alone."""
        from ...platform import capabilities
        return capabilities().backdrop

    def _enable_acrylic(self) -> None:
        """Request the native backdrop for the containing top-level window."""
        from ...platform import apply_backdrop
        apply_backdrop(self.window(), "acrylic", dark=self.ui.theme.mode == "dark")
        self._enable_fallback()

    def _enable_fallback(self) -> None:
        """Enable fallback translucent background."""
        colors = self.ui.colors
        bg_color = QColor(colors.get("sidebar", colors["window"]))
        r, g, b, _alpha = bg_color.getRgb()

        self.setStyleSheet(f"""
            #acrylicWidget {{
                background-color: rgba({r}, {g}, {b}, 230);
                border-radius: 8px;
            }}
        """)
