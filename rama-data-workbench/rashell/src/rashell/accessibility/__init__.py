"""Small, composable accessibility helpers for PySide6 widgets."""
from __future__ import annotations
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

def set_accessible(widget: QWidget, name: str, description: str = "") -> QWidget:
    """Set screen-reader metadata and ensure a meaningful focus policy."""
    widget.setAccessibleName(name)
    if description:
        widget.setAccessibleDescription(description)
    if widget.focusPolicy() == Qt.FocusPolicy.NoFocus:
        widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    return widget

def set_focus_ring(widget: QWidget, enabled: bool = True) -> None:
    """Toggle the semantic focus-ring property used by the shell stylesheet."""
    widget.setProperty("ramaFocusRing", bool(enabled))
    style = widget.style()
    style.unpolish(widget); style.polish(widget); widget.update()
