"""Material Design 3 Chip component.

Implements chips for filtering, selection, and actions
with fill, outline, and text variants.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from PySide6.QtCore import Signal, QSize
from ...core.colors import css_color
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

if TYPE_CHECKING:
    from rashell.style.ui_style import UIStyle


class ChipVariant(Enum):
    """Chip variant types."""

    FILLED = "filled"
    OUTLINED = "outlined"
    TEXT = "text"


class MaterialChip(QPushButton):
    """Material Design 3 Chip.

    Supports filled, outlined, and text variants with
    selection state and optional icons.
    """

    selected_changed = Signal(bool)
    closed = Signal()

    def __init__(
        self,
        ui: UIStyle,
        text: str,
        variant: ChipVariant = ChipVariant.FILLED,
        selectable: bool = False,
        closable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.ui = ui
        self.variant = variant
        self.selectable = selectable
        self.closable = closable
        self._selected = False

        self._setup_ui(text)
        self._apply_style()
        self.ui.watch(self, self._rescale)
        self.setAccessibleName(text)

    def _setup_ui(self, text: str) -> None:
        """Setup the chip layout."""
        self.setCheckable(self.selectable)
        if self.selectable:
            self.toggled.connect(self._on_toggled)
        self.setText("")  # visible text is rendered by the child label
        self.setMouseTracking(True)
        self.setObjectName("materialChip")

        layout = QHBoxLayout(self)
        self._layout = layout
        layout.setContentsMargins(*(self.ui.s(v) for v in (8, 6, 8, 6)))
        layout.setSpacing(self.ui.s(6))

        # Optional leading icon; set with set_icon().
        self.icon_label = QLabel()
        self.icon_label.setAccessibleName("Chip icon")
        self.icon_label.setFixedSize(self.ui.s(18), self.ui.s(18))
        self.icon_label.hide()
        layout.addWidget(self.icon_label)

        # Text label
        self.text_label = QLabel(text)
        self.text_label.setObjectName("chipText")
        layout.addWidget(self.text_label)

        # Optional dismiss control.
        if self.closable:
            self.close_btn = QPushButton("×")
            self.close_btn.setObjectName("chipClose")
            self.close_btn.setFixedSize(self.ui.s(18), self.ui.s(18))
            self.close_btn.setAccessibleName("Remove chip")
            self.close_btn.clicked.connect(self._on_close)
            layout.addWidget(self.close_btn)

    def _apply_style(self) -> None:
        """Apply Material Design 3 styling."""
        s = self.ui.s
        colors = self.ui.colors

        # Variant-specific styles
        if self.variant == ChipVariant.FILLED:
            bg_color = colors.get("accent", "#6c8cff")
            text_color = colors.get("accent_text", "#ffffff")
            border = "none"
            hover_bg = self._adjust_color(bg_color, 0.1)
        elif self.variant == ChipVariant.OUTLINED:
            bg_color = "transparent"
            text_color = colors.get("accent", "#6c8cff")
            border = f"1px solid {colors.get('accent', '#6c8cff')}"
            hover_bg = css_color(colors.get("accent", "#6c8cff"), 24)
        else:  # TEXT
            bg_color = "transparent"
            text_color = colors.get("accent", "#6c8cff")
            border = "none"
            hover_bg = css_color(colors.get("accent", "#6c8cff"), 16)

        selected_bg = self._adjust_color(bg_color, 0.2) if self.variant != ChipVariant.TEXT else bg_color

        self.setStyleSheet(f"""
            #materialChip {{
                background-color: {bg_color};
                border: {border};
                border-radius: {s(8)}px;
                padding: {s(6)}px {s(12)}px;
                color: {text_color};
                font-size: {s(14)}px;
                font-weight: 500;
            }}
            #materialChip:hover {{
                background-color: {hover_bg};
            }}
            #materialChip:checked {{
                background-color: {selected_bg};
            }}
            #chipText {{
                color: {text_color};
                font-size: {s(14)}px;
                font-weight: 500;
            }}
            #chipClose {{
                background: none;
                border: none;
                color: {text_color};
                font-size: {s(16)}px;
                font-weight: bold;
                padding: 0;
            }}
            #chipClose:hover {{
                background-color: {hover_bg};
                border-radius: {s(9)}px;
            }}
        """)

    def _adjust_color(self, color: str, factor: float) -> str:
        """Adjust a color by a factor (lighten/darken)."""
        from PySide6.QtGui import QColor

        c = QColor(color)
        if c.lightness() > 128:
            # Lighten
            return c.lighter(int(100 + factor * 100)).name()
        else:
            # Darken
            return c.darker(int(100 + factor * 100)).name()

    def _rescale(self) -> None:
        s = self.ui.s
        self._layout.setContentsMargins(*(s(v) for v in (8, 6, 8, 6)))
        self._layout.setSpacing(s(6))
        self.icon_label.setFixedSize(s(18), s(18))
        if self.closable:
            self.close_btn.setFixedSize(s(18), s(18))
        self._apply_style()

    def _on_toggled(self, selected: bool) -> None:
        self._selected = selected
        self.selected_changed.emit(selected)

    def set_selected(self, selected: bool) -> None:
        """Set the selection state."""
        if self.selectable and self.isChecked() != selected:
            self.setChecked(selected)
        else:
            self._selected = selected

    def is_selected(self) -> bool:
        """Check if the chip is selected."""
        return self._selected

    def set_icon(self, icon_text: str) -> None:
        """Set an icon for the chip (emoji or text)."""
        self.icon_label.setText(icon_text)
        self.icon_label.setAccessibleDescription(icon_text)
        self.icon_label.setVisible(bool(icon_text))

    def _on_close(self) -> None:
        """Handle close button click."""
        self.closed.emit()
        self.deleteLater()

    def sizeHint(self) -> QSize:
        """Return the preferred size."""
        return super().sizeHint().expandedTo(QSize(self.ui.s(80), self.ui.s(32)))
