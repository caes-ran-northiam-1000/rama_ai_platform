"""Modern UI widgets with rounded cards and subtle shadows."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QScrollArea,
    QVBoxLayout, QWidget,
)
from PySide6.QtGui import QColor


class ModernCard(QFrame):
    """A card widget with rounded corners and a subtle shadow."""
    
    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self._title = title
        self._setup_ui()
    
    def _setup_ui(self):
        self.setFrameStyle(QFrame.NoFrame)
        self.setObjectName("modernCard")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(10)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 28))
        self.setGraphicsEffect(shadow)
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        
        if self._title:
            title_label = QLabel(self._title)
            title_label.setObjectName("cardTitle")
            layout.addWidget(title_label)
        
        self.content_layout = QVBoxLayout()
        self.content_layout.setSpacing(6)
        layout.addLayout(self.content_layout)
    
    def add_widget(self, widget: QWidget):
        """Add a widget to the card's content area."""
        self.content_layout.addWidget(widget)
    
    def add_layout(self, layout):
        """Add a layout to the card's content area."""
        self.content_layout.addLayout(layout)


class ScrollableCardContainer(QScrollArea):
    """A scrollable container for cards with smooth scrolling."""
    
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._setup_ui()
    
    def _setup_ui(self):
        self.setWidgetResizable(True)
        self.setFrameStyle(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        self.container = QWidget()
        self.container_layout = QVBoxLayout(self.container)
        self.container_layout.setContentsMargins(0, 0, 0, 0)
        self.container_layout.setSpacing(8)
        self.container_layout.addStretch()
        
        self.setWidget(self.container)
    
    def add_card(self, card: ModernCard):
        """Add a card to the container."""
        self.container_layout.insertWidget(self.container_layout.count() - 1, card)
    
    def clear_cards(self):
        """Remove all cards from the container."""
        while self.container_layout.count() > 1:
            item = self.container_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()


class SectionHeader(QLabel):
    """A styled section header for better visual hierarchy."""
    
    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("sectionHeader")


class StatusIndicator(QFrame):
    """A small status indicator with color coding."""
    
    def __init__(self, status: str = "neutral", parent: QWidget | None = None):
        super().__init__(parent)
        self._status = status
        self._setup_ui()
    
    def _setup_ui(self):
        self.setFixedSize(12, 12)
        self._update_style()
    
    def set_status(self, status: str):
        """Set the status color: 'success', 'warning', 'error', or 'neutral'."""
        self._status = status
        self._update_style()
    
    def _update_style(self):
        colors = {
            "success": "#10b981",
            "warning": "#f59e0b",
            "error": "#ef4444",
            "neutral": "#64748b",
        }
        color = colors.get(self._status, colors["neutral"])
        self.setStyleSheet(f"""
            QFrame {{
                background: {color};
                border-radius: 6px;
            }}
        """)


class ButtonRow(QWidget):
    """A horizontal row of buttons with consistent spacing."""
    
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._setup_ui()
    
    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.layout = layout
    
    def add_button(self, button):
        """Add a button to the row."""
        self.layout.addWidget(button)
    
    def add_stretch(self):
        """Add a stretch to push buttons to the left."""
        self.layout.addStretch()


class FormSection(ModernCard):
    """A card specifically designed for form layouts."""
    
    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(title, parent)
        self._setup_form()
    
    def _setup_form(self):
        from PySide6.QtWidgets import QFormLayout
        self.form_layout = QFormLayout()
        self.form_layout.setSpacing(6)
        self.form_layout.setContentsMargins(0, 0, 0, 0)
        self.add_layout(self.form_layout)
    
    def add_row(self, label: str, widget):
        """Add a form row with label and widget."""
        self.form_layout.addRow(label, widget)
