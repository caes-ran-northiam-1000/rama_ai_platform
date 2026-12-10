"""Drawer navigation card: a title, an optional subtitle and a selected state.

Styled by shell.qss (#navCard, #navCardTitle, #navCardSub). Selection is the
dynamic ``selected`` property, so the look follows the active theme.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class NavCard(QFrame):
    """A clickable card for drawer navigation items."""

    clicked = Signal()

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("navCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", False)

        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("navCardTitle")
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("navCardSub")
        self.subtitle_label.setVisible(bool(subtitle))
        column.addWidget(self.title_label)
        column.addWidget(self.subtitle_label)

    def set_selected(self, selected: bool) -> None:
        if bool(self.property("selected")) == bool(selected):
            return
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)
