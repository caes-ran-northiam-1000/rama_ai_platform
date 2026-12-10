"""Material Design 3 Navigation Rail component.

Implements a vertical navigation rail with icons and labels,
supporting active states and badge indicators.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


@dataclass
class NavigationItem:
    """A navigation item for the rail."""

    key: str
    icon: str
    label: str
    callback: Callable[[], None]
    badge: str | None = None


class MaterialNavigationRail(QFrame):
    """Material Design 3 Navigation Rail.

    A vertical navigation bar with icons and optional labels,
    typically used on larger screens alongside content.
    """

    item_selected = Signal(str)

    def __init__(
        self,
        ui: UIStyle,
        show_labels: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.show_labels = show_labels
        self._items: list[NavigationItem] = []
        self._active_key: str | None = None
        self._buttons: dict[str, QPushButton] = {}
        self._button_layouts: dict[str, QHBoxLayout] = {}
        self._icon_labels: dict[str, QLabel] = {}

        self._setup_ui()
        self._apply_style()
        self.ui.watch(self, self._rescale)

    def _setup_ui(self) -> None:
        """Setup the navigation rail UI."""
        self.setFixedWidth(self.ui.s(80) if self.show_labels else self.ui.s(56))
        self.setObjectName("materialNavigationRail")

        layout = QVBoxLayout(self)
        self._outer_layout = layout
        layout.setContentsMargins(*(self.ui.s(v) for v in (8, 16, 8, 16)))
        layout.setSpacing(self.ui.s(4))

        # Header (logo or brand)
        self.header = QLabel()
        self.header.setObjectName("railHeader")
        self.header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.header.hide()
        layout.addWidget(self.header, 0, Qt.AlignmentFlag.AlignCenter)

        # Navigation items container
        self.items_container = QWidget()
        self.items_layout = QVBoxLayout(self.items_container)
        self.items_layout.setSpacing(self.ui.s(4))
        self.items_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.items_container, 1)

        # Spacer
        layout.addStretch(1)

        # Footer (user button, etc.)
        self.footer = QWidget()
        self.footer_layout = QVBoxLayout(self.footer)
        self.footer_layout.setSpacing(self.ui.s(4))
        layout.addWidget(self.footer, 0, Qt.AlignmentFlag.AlignBottom)

    def _apply_style(self) -> None:
        """Apply Material Design 3 styling."""
        s = self.ui.s
        colors = self.ui.colors

        self.setFixedWidth(s(80) if self.show_labels else s(56))
        self.setStyleSheet(f"""
            #materialNavigationRail {{
                background-color: {colors.get('sidebar', colors['window'])};
                border-right: 1px solid {colors.get('border', '#262b36')};
            }}
            #railHeader {{
                font-size: {s(20)}px;
                font-weight: 700;
                color: {colors.get('accent', '#6c8cff')};
                padding: {s(8)}px 0;
            }}
            #navItem {{
                background: transparent;
                border: none;
                border-radius: {s(16)}px;
                padding: {s(12)}px;
                text-align: left;
            }}
            #navItem:hover {{
                background-color: {colors.get('hover', self._blend(colors['card'], colors['text'], 0.07))};
            }}
            #navItem[active="true"] {{
                background-color: {self._blend(colors.get('accent', '#6c8cff'), colors['window'], 0.12)};
            }}
            #navItem QLabel {{
                color: {colors['muted']};
                font-size: {s(12)}px;
            }}
            #navItem[active="true"] QLabel {{
                color: {colors.get('accent', '#6c8cff')};
                font-weight: 600;
            }}
            #navBadge {{
                background-color: {colors.get('accent', '#6c8cff')};
                color: {colors.get('accent_text', '#ffffff')};
                border-radius: {s(10)}px;
                padding: 0 {s(6)}px;
                font-size: {s(10)}px;
                font-weight: 600;
            }}
        """)

    def _rescale(self) -> None:
        s = self.ui.s
        self._outer_layout.setContentsMargins(*(s(v) for v in (8, 16, 8, 16)))
        self._outer_layout.setSpacing(s(4))
        self.items_layout.setSpacing(s(4))
        self.footer_layout.setSpacing(s(4))
        for layout in self._button_layouts.values():
            layout.setContentsMargins(*(s(v) for v in (8, 8, 8, 8)))
            layout.setSpacing(s(8))
        for label in self._icon_labels.values():
            label.setStyleSheet(f"font-size: {s(20)}px;")
        self._apply_style()

    def add_item(self, item: NavigationItem) -> None:
        """Add a navigation item to the rail."""
        if item.key in self._buttons:
            raise ValueError(f"Navigation key already exists: {item.key}")
        self._items.append(item)

        # Create button
        btn = QPushButton()
        btn.setObjectName("navItem")
        btn.setProperty("active", "false")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setAccessibleName(item.label)

        # Button layout
        btn_layout = QHBoxLayout(btn)
        btn_layout.setContentsMargins(*(self.ui.s(v) for v in (8, 8, 8, 8)))
        btn_layout.setSpacing(self.ui.s(8))

        # Icon
        icon_label = QLabel(item.icon)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setStyleSheet(f"font-size: {self.ui.s(20)}px;")
        btn_layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignCenter)
        self._button_layouts[item.key] = btn_layout
        self._icon_labels[item.key] = icon_label

        # Label
        if self.show_labels:
            label = QLabel(item.label)
            label.setObjectName("navLabel")
            btn_layout.addWidget(label)

        # Badge
        if item.badge:
            badge = QLabel(item.badge)
            badge.setObjectName("navBadge")
            btn_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)

        btn_layout.addStretch(1)

        # Connect
        btn.clicked.connect(lambda: self._on_item_clicked(item))

        # Add to layout
        self.items_layout.addWidget(btn)
        self._buttons[item.key] = btn

    def add_footer_item(self, item: NavigationItem) -> None:
        """Add a navigation item to the footer."""
        if item.key in self._buttons:
            raise ValueError(f"Navigation key already exists: {item.key}")
        self._items.append(item)

        btn = QPushButton()
        btn.setObjectName("navItem")
        btn.setProperty("active", "false")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setAccessibleName(item.label)

        btn_layout = QHBoxLayout(btn)
        btn_layout.setContentsMargins(*(self.ui.s(v) for v in (8, 8, 8, 8)))
        btn_layout.setSpacing(self.ui.s(8))

        icon_label = QLabel(item.icon)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setStyleSheet(f"font-size: {self.ui.s(20)}px;")
        btn_layout.addWidget(icon_label, 0, Qt.AlignmentFlag.AlignCenter)
        self._button_layouts[item.key] = btn_layout
        self._icon_labels[item.key] = icon_label

        if self.show_labels:
            label = QLabel(item.label)
            label.setObjectName("navLabel")
            btn_layout.addWidget(label)

        btn.clicked.connect(lambda: self._on_item_clicked(item))
        self.footer_layout.addWidget(btn)
        self._buttons[item.key] = btn

    def set_active(self, key: str) -> None:
        """Set the active navigation item."""
        if key not in self._buttons:
            raise KeyError(f"Unknown navigation key {key!r}; available: {', '.join(self._buttons)}")
        # Deactivate previous
        if self._active_key and self._active_key in self._buttons:
            self._buttons[self._active_key].setProperty("active", "false")
            self._buttons[self._active_key].style().unpolish(self._buttons[self._active_key])
            self._buttons[self._active_key].style().polish(self._buttons[self._active_key])

        # Activate new
        self._active_key = key
        if key in self._buttons:
            self._buttons[key].setProperty("active", "true")
            self._buttons[key].style().unpolish(self._buttons[key])
            self._buttons[key].style().polish(self._buttons[key])

        self.item_selected.emit(key)

    def get_active(self) -> str | None:
        """Get the currently active item key."""
        return self._active_key

    def set_header(self, text: str) -> None:
        """Set the header text."""
        self.header.setText(text)
        self.header.show()

    def _on_item_clicked(self, item: NavigationItem) -> None:
        """Handle item click."""
        self.set_active(item.key)
        item.callback()

    def _blend(self, color1: str, color2: str, t: float) -> str:
        """Blend two colors."""
        from ...core.colors import blend
        return blend(color1, color2, t)

    def sizeHint(self) -> QSize:
        """Return the preferred size."""
        width = self.ui.s(80) if self.show_labels else self.ui.s(56)
        return QSize(width, self.ui.s(400))
