"""Rama Vector Store Manager visual theme."""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


# Modern color palettes with high contrast and accessibility
DARK_PALETTE = {
    "background": "#0a0e17",
    "surface": "#111827",
    "surface_elevated": "#1a2332",
    "card": "#161e2e",
    "card_hover": "#1e283d",
    "border": "#2a3548",
    "border_subtle": "#1f2937",
    "text_primary": "#f1f5f9",
    "text_secondary": "#94a3b8",
    "text_muted": "#64748b",
    "accent": "#3b82f6",
    "accent_hover": "#60a5fa",
    "accent_subtle": "#1e3a5f",
    "success": "#10b981",
    "warning": "#f59e0b",
    "error": "#ef4444",
    "input_background": "#0d1117",
    "input_border": "#30363d",
    "input_border_focus": "#58a6ff",
}

LIGHT_PALETTE = {
    "background": "#f8fafc",
    "surface": "#ffffff",
    "surface_elevated": "#f1f5f9",
    "card": "#ffffff",
    "card_hover": "#f8fafc",
    "border": "#e2e8f0",
    "border_subtle": "#f1f5f9",
    "text_primary": "#0f172a",
    "text_secondary": "#475569",
    "text_muted": "#94a3b8",
    "accent": "#2563eb",
    "accent_hover": "#3b82f6",
    "accent_subtle": "#dbeafe",
    "success": "#059669",
    "warning": "#d97706",
    "error": "#dc2626",
    "input_background": "#ffffff",
    "input_border": "#cbd5e1",
    "input_border_focus": "#3b82f6",
}


def detect_system_theme() -> bool:
    """Detect system theme preference (returns True for dark mode)."""
    if sys.platform == "darwin":
        # macOS: Check appearance using dark mode detection
        try:
            import subprocess
            result = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=1
            )
            return result.stdout.strip().lower() == "dark"
        except Exception:
            return True  # Default to dark on macOS if detection fails
    elif sys.platform == "linux":
        # Linux: Check GTK theme or environment variables
        import os
        gtk_theme = os.environ.get("GTK_THEME", "").lower()
        return "dark" in gtk_theme or os.environ.get("XDG_CURRENT_DESKTOP", "").lower() in ["kde", "gnome"]
    elif sys.platform == "win32":
        # Windows: Check registry or use Qt's style hint
        app = QApplication.instance()
        if app:
            style_hint = app.styleHints().colorScheme()
            return style_hint == Qt.ColorScheme.Dark
    return True  # Default to dark mode


def apply_theme(app: QApplication, dark: bool | None = None) -> None:
    """Apply the application theme."""
    app.setStyle("Fusion")
    
    # Auto-detect system theme if not specified
    if dark is None:
        dark = detect_system_theme()
    
    palette = QPalette()
    colors = DARK_PALETTE if dark else LIGHT_PALETTE
    
    if dark:
        palette.setColor(QPalette.Window, QColor(colors["background"]))
        palette.setColor(QPalette.WindowText, QColor(colors["text_primary"]))
        palette.setColor(QPalette.Base, QColor(colors["input_background"]))
        palette.setColor(QPalette.AlternateBase, QColor(colors["surface_elevated"]))
        palette.setColor(QPalette.Text, QColor(colors["text_primary"]))
        palette.setColor(QPalette.Button, QColor(colors["card"]))
        palette.setColor(QPalette.ButtonText, QColor(colors["text_primary"]))
        palette.setColor(QPalette.PlaceholderText, QColor(colors["text_muted"]))
        palette.setColor(QPalette.Highlight, QColor(colors["accent"]))
        palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        palette.setColor(QPalette.ToolTipBase, QColor(colors["surface_elevated"]))
        palette.setColor(QPalette.ToolTipText, QColor(colors["text_primary"]))
        app.setPalette(palette)
    else:
        palette.setColor(QPalette.Window, QColor(colors["background"]))
        palette.setColor(QPalette.WindowText, QColor(colors["text_primary"]))
        palette.setColor(QPalette.Base, QColor(colors["input_background"]))
        palette.setColor(QPalette.AlternateBase, QColor(colors["surface_elevated"]))
        palette.setColor(QPalette.Text, QColor(colors["text_primary"]))
        palette.setColor(QPalette.Button, QColor(colors["card"]))
        palette.setColor(QPalette.ButtonText, QColor(colors["text_primary"]))
        palette.setColor(QPalette.PlaceholderText, QColor(colors["text_muted"]))
        palette.setColor(QPalette.Highlight, QColor(colors["accent"]))
        palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
        palette.setColor(QPalette.ToolTipBase, QColor(colors["surface_elevated"]))
        palette.setColor(QPalette.ToolTipText, QColor(colors["text_primary"]))
        app.setPalette(palette)
    
    # Apply the selected palette and shared component styles.
    if dark:
        app.setStyleSheet(_dark_stylesheet(colors))
    else:
        app.setStyleSheet(_light_stylesheet(colors))


def _dark_stylesheet(c: dict) -> str:
    """Generate dark mode stylesheet with modern design."""
    return f"""
        QMainWindow {{
            background: {c['background']};
        }}
        
        QWidget {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            font-size: 13px;
        }}
        
        /* Main heading */
        QLabel {{
            color: {c['text_primary']};
        }}

        QLabel#cardTitle {{
            font-size: 14px;
            font-weight: 600;
            padding-bottom: 4px;
        }}

        QLabel#sectionHeader {{
            font-size: 13px;
            font-weight: 600;
            color: {c['text_primary']};
            padding: 4px 0;
        }}

        QLabel#mainHeading {{
            font-size: 22px;
            font-weight: 700;
            color: {c['text_primary']};
            padding-bottom: 4px;
        }}

        QLabel#comparisonHeading {{
            font-size: 18px;
            font-weight: 700;
            color: {c['text_primary']};
        }}

        QLabel#mainSubheading {{
            font-size: 13px;
            color: {c['text_secondary']};
            padding-bottom: 8px;
        }}

        QLabel#dimensionWarning {{
            color: {c['error']};
            font-weight: 600;
            padding: 8px;
            background: {c['accent_subtle']};
            border: 1px solid {c['error']};
            border-radius: 8px;
        }}
        
        /* Tab Widget */
        QTabWidget::pane {{
            border: 1px solid {c['border']};
            border-radius: 16px;
            background: {c['surface']};
            top: -1px;
        }}
        
        QTabBar::tab {{
            background: {c['surface_elevated']};
            color: {c['text_secondary']};
            padding: 8px 14px;
            margin-right: 4px;
            border: 1px solid {c['border']};
            border-bottom: 0;
            border-top-left-radius: 12px;
            border-top-right-radius: 12px;
            min-width: 100px;
            font-weight: 500;
        }}
        
        QTabBar::tab:selected {{
            background: {c['surface']};
            color: {c['text_primary']};
            border-color: {c['accent']};
            border-bottom: 1px solid {c['surface']};
        }}
        
        QTabBar::tab:hover:!selected {{
            background: {c['card_hover']};
            color: {c['text_primary']};
        }}
        
        /* Buttons */
        QPushButton {{
            background: {c['card']};
            border: 1px solid {c['border']};
            border-radius: 10px;
            padding: 6px 10px;
            color: {c['text_primary']};
            font-weight: 500;
        }}
        
        QPushButton:hover {{
            background: {c['card_hover']};
            border-color: {c['accent_hover']};
        }}
        
        QPushButton:pressed {{
            background: {c['accent_subtle']};
        }}
        
        QPushButton:disabled {{
            color: {c['text_muted']};
            background: {c['surface_elevated']};
            border-color: {c['border_subtle']};
        }}
        
        /* Primary button style (will be applied via objectName) */
        QPushButton[primary="true"] {{
            background: {c['accent']};
            border: 1px solid {c['accent']};
            color: #ffffff;
        }}
        
        QPushButton[primary="true"]:hover {{
            background: {c['accent_hover']};
            border-color: {c['accent_hover']};
        }}
        
        QPushButton[primary="true"]:disabled {{
            background: {c['accent_subtle']};
            border-color: {c['accent_subtle']};
            color: {c['text_muted']};
        }}
        
        /* Danger button style */
        QPushButton[danger="true"] {{
            background: {c['error']};
            border: 1px solid {c['error']};
            color: #ffffff;
        }}
        
        QPushButton[danger="true"]:hover {{
            background: #dc2626;
            border-color: #dc2626;
        }}
        
        /* Input fields */
        QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
            background: {c['input_background']};
            border: 1px solid {c['input_border']};
            border-radius: 10px;
            padding: 6px 8px;
            selection-background-color: {c['accent']};
            color: {c['text_primary']};
        }}
        
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
            border-color: {c['input_border_focus']};
        }}
        
        QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{
            border-color: {c['border']};
        }}
        
        QComboBox::drop-down {{
            border: none;
            padding-right: 8px;
        }}
        
        QComboBox::down-arrow {{
            image: none;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 5px solid {c['text_secondary']};
        }}
        
        QComboBox QAbstractItemView {{
            background: {c['surface_elevated']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            selection-background-color: {c['accent_subtle']};
            color: {c['text_primary']};
        }}
        
        /* Spinbox arrows */
        QSpinBox::up-button, QSpinBox::down-button {{
            border: none;
            background: transparent;
            width: 16px;
        }}
        
        QSpinBox::up-arrow {{
            image: none;
            border-left: 4px solid transparent;
            border-right: 4px solid transparent;
            border-bottom: 4px solid {c['text_secondary']};
        }}
        
        QSpinBox::down-arrow {{
            image: none;
            border-left: 4px solid transparent;
            border-right: 4px solid transparent;
            border-top: 4px solid {c['text_secondary']};
        }}
        
        /* Table */
        QTableWidget {{
            background: {c['input_background']};
            border: 1px solid {c['border']};
            border-radius: 12px;
            gridline-color: {c['border_subtle']};
            color: {c['text_primary']};
        }}
        
        QTableWidget::item {{
            padding: 4px;
            border: none;
        }}
        
        QTableWidget::item:selected {{
            background: {c['accent_subtle']};
            color: {c['text_primary']};
        }}
        
        QHeaderView::section {{
            background: {c['surface_elevated']};
            border: none;
            border-bottom: 1px solid {c['border']};
            padding: 7px 10px;
            font-weight: 600;
            color: {c['text_primary']};
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
        }}
        
        QTableWidget QTableCornerButton::section {{
            background: {c['surface_elevated']};
            border: none;
            border-right: 1px solid {c['border']};
            border-bottom: 1px solid {c['border']};
            border-top-left-radius: 8px;
        }}
        
        /* Progress bar - rounded */
        QProgressBar {{
            border: 1px solid {c['border']};
            border-radius: 10px;
            text-align: center;
            min-height: 16px;
            background: {c['surface_elevated']};
            color: {c['text_primary']};
        }}
        
        QProgressBar::chunk {{
            background: {c['accent']};
            border-radius: 8px;
        }}
        
        /* Checkbox */
        QCheckBox {{
            spacing: 8px;
            color: {c['text_primary']};
        }}
        
        QCheckBox::indicator {{
            width: 20px;
            height: 20px;
            border: 2px solid {c['input_border']};
            border-radius: 6px;
            background: {c['input_background']};
        }}
        
        QCheckBox::indicator:checked {{
            background: {c['accent']};
            border-color: {c['accent']};
        }}
        
        QCheckBox::indicator:hover {{
            border-color: {c['input_border_focus']};
        }}
        
        /* Scrollbar - modern thin */
        QScrollBar:vertical {{
            border: none;
            background: {c['surface_elevated']};
            width: 10px;
            border-radius: 5px;
        }}
        
        QScrollBar::handle:vertical {{
            background: {c['border']};
            border-radius: 5px;
            min-height: 30px;
        }}
        
        QScrollBar::handle:vertical:hover {{
            background: {c['text_muted']};
        }}
        
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        
        QScrollBar:horizontal {{
            border: none;
            background: {c['surface_elevated']};
            height: 10px;
            border-radius: 5px;
        }}
        
        QScrollBar::handle:horizontal {{
            background: {c['border']};
            border-radius: 5px;
            min-width: 30px;
        }}
        
        QScrollBar::handle:horizontal:hover {{
            background: {c['text_muted']};
        }}
        
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0;
        }}
        
        /* Status bar */
        QStatusBar {{
            background: {c['surface']};
            color: {c['text_secondary']};
            border-top: 1px solid {c['border']};
        }}
        
        /* Scroll area */
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        
        QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
        
        /* Form layout styling */
        QFormLayout {{
            spacing: 16px;
        }}
        
        /* Splitter */
        QSplitter::handle {{
            background: {c['border']};
        }}
        
        QSplitter::handle:hover {{
            background: {c['accent']};
        }}
        
        /* ToolTip */
        QToolTip {{
            background: {c['surface_elevated']};
            color: {c['text_primary']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            padding: 6px 10px;
        }}
    """


def _light_stylesheet(c: dict) -> str:
    """Generate light mode stylesheet with modern design."""
    return f"""
        QMainWindow {{
            background: {c['background']};
        }}
        
        QWidget {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, sans-serif;
            font-size: 13px;
        }}
        
        QLabel {{
            color: {c['text_primary']};
        }}

        QLabel#cardTitle {{
            font-size: 14px;
            font-weight: 600;
            padding-bottom: 4px;
        }}

        QLabel#sectionHeader {{
            font-size: 13px;
            font-weight: 600;
            color: {c['text_primary']};
            padding: 4px 0;
        }}

        QLabel#mainHeading {{
            font-size: 22px;
            font-weight: 700;
            color: {c['text_primary']};
            padding-bottom: 4px;
        }}

        QLabel#comparisonHeading {{
            font-size: 18px;
            font-weight: 700;
            color: {c['text_primary']};
        }}

        QLabel#mainSubheading {{
            font-size: 14px;
            color: {c['text_secondary']};
            padding-bottom: 8px;
        }}

        QLabel#dimensionWarning {{
            color: {c['error']};
            font-weight: 600;
            padding: 8px;
            background: {c['accent_subtle']};
            border: 1px solid {c['error']};
            border-radius: 8px;
        }}
        
        QTabWidget::pane {{
            border: 1px solid {c['border']};
            border-radius: 16px;
            background: {c['surface']};
            top: -1px;
        }}
        
        QTabBar::tab {{
            background: {c['surface_elevated']};
            color: {c['text_secondary']};
            padding: 8px 14px;
            margin-right: 4px;
            border: 1px solid {c['border']};
            border-bottom: 0;
            border-top-left-radius: 12px;
            border-top-right-radius: 12px;
            min-width: 100px;
            font-weight: 500;
        }}
        
        QTabBar::tab:selected {{
            background: {c['surface']};
            color: {c['text_primary']};
            border-color: {c['accent']};
            border-bottom: 1px solid {c['surface']};
        }}
        
        QTabBar::tab:hover:!selected {{
            background: {c['card_hover']};
            color: {c['text_primary']};
        }}
        
        QPushButton {{
            background: {c['card']};
            border: 1px solid {c['border']};
            border-radius: 10px;
            padding: 6px 10px;
            color: {c['text_primary']};
            font-weight: 500;
        }}
        
        QPushButton:hover {{
            background: {c['card_hover']};
            border-color: {c['accent_hover']};
        }}
        
        QPushButton:pressed {{
            background: {c['accent_subtle']};
        }}
        
        QPushButton:disabled {{
            color: {c['text_muted']};
            background: {c['surface_elevated']};
            border-color: {c['border_subtle']};
        }}
        
        QPushButton[primary="true"] {{
            background: {c['accent']};
            border: 1px solid {c['accent']};
            color: #ffffff;
        }}
        
        QPushButton[primary="true"]:hover {{
            background: {c['accent_hover']};
            border-color: {c['accent_hover']};
        }}
        
        QPushButton[primary="true"]:disabled {{
            background: {c['accent_subtle']};
            border-color: {c['accent_subtle']};
            color: {c['text_muted']};
        }}
        
        QPushButton[danger="true"] {{
            background: {c['error']};
            border: 1px solid {c['error']};
            color: #ffffff;
        }}
        
        QPushButton[danger="true"]:hover {{
            background: #dc2626;
            border-color: #dc2626;
        }}
        
        QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{
            background: {c['input_background']};
            border: 1px solid {c['input_border']};
            border-radius: 10px;
            padding: 6px 8px;
            selection-background-color: {c['accent']};
            color: {c['text_primary']};
        }}
        
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
            border-color: {c['input_border_focus']};
        }}
        
        QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{
            border-color: {c['border']};
        }}
        
        QComboBox::drop-down {{
            border: none;
            padding-right: 8px;
        }}
        
        QComboBox::down-arrow {{
            image: none;
            border-left: 5px solid transparent;
            border-right: 5px solid transparent;
            border-top: 5px solid {c['text_secondary']};
        }}
        
        QComboBox QAbstractItemView {{
            background: {c['surface_elevated']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            selection-background-color: {c['accent_subtle']};
            color: {c['text_primary']};
        }}
        
        QSpinBox::up-button, QSpinBox::down-button {{
            border: none;
            background: transparent;
            width: 16px;
        }}
        
        QSpinBox::up-arrow {{
            image: none;
            border-left: 4px solid transparent;
            border-right: 4px solid transparent;
            border-bottom: 4px solid {c['text_secondary']};
        }}
        
        QSpinBox::down-arrow {{
            image: none;
            border-left: 4px solid transparent;
            border-right: 4px solid transparent;
            border-top: 4px solid {c['text_secondary']};
        }}
        
        QTableWidget {{
            background: {c['input_background']};
            border: 1px solid {c['border']};
            border-radius: 12px;
            gridline-color: {c['border_subtle']};
            color: {c['text_primary']};
        }}
        
        QTableWidget::item {{
            padding: 4px;
            border: none;
        }}
        
        QTableWidget::item:selected {{
            background: {c['accent_subtle']};
            color: {c['text_primary']};
        }}
        
        QHeaderView::section {{
            background: {c['surface_elevated']};
            border: none;
            border-bottom: 1px solid {c['border']};
            padding: 7px 10px;
            font-weight: 600;
            color: {c['text_primary']};
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
        }}
        
        QTableWidget QTableCornerButton::section {{
            background: {c['surface_elevated']};
            border: none;
            border-right: 1px solid {c['border']};
            border-bottom: 1px solid {c['border']};
            border-top-left-radius: 8px;
        }}
        
        QProgressBar {{
            border: 1px solid {c['border']};
            border-radius: 10px;
            text-align: center;
            min-height: 16px;
            background: {c['surface_elevated']};
            color: {c['text_primary']};
        }}
        
        QProgressBar::chunk {{
            background: {c['accent']};
            border-radius: 8px;
        }}
        
        QCheckBox {{
            spacing: 8px;
            color: {c['text_primary']};
        }}
        
        QCheckBox::indicator {{
            width: 20px;
            height: 20px;
            border: 2px solid {c['input_border']};
            border-radius: 6px;
            background: {c['input_background']};
        }}
        
        QCheckBox::indicator:checked {{
            background: {c['accent']};
            border-color: {c['accent']};
        }}
        
        QCheckBox::indicator:hover {{
            border-color: {c['input_border_focus']};
        }}
        
        QScrollBar:vertical {{
            border: none;
            background: {c['surface_elevated']};
            width: 10px;
            border-radius: 5px;
        }}
        
        QScrollBar::handle:vertical {{
            background: {c['border']};
            border-radius: 5px;
            min-height: 30px;
        }}
        
        QScrollBar::handle:vertical:hover {{
            background: {c['text_muted']};
        }}
        
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
        
        QScrollBar:horizontal {{
            border: none;
            background: {c['surface_elevated']};
            height: 10px;
            border-radius: 5px;
        }}
        
        QScrollBar::handle:horizontal {{
            background: {c['border']};
            border-radius: 5px;
            min-width: 30px;
        }}
        
        QScrollBar::handle:horizontal:hover {{
            background: {c['text_muted']};
        }}
        
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0;
        }}
        
        QStatusBar {{
            background: {c['surface']};
            color: {c['text_secondary']};
            border-top: 1px solid {c['border']};
        }}
        
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        
        QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
        
        QFormLayout {{
            spacing: 16px;
        }}
        
        QSplitter::handle {{
            background: {c['border']};
        }}
        
        QSplitter::handle:hover {{
            background: {c['accent']};
        }}
        
        QToolTip {{
            background: {c['surface_elevated']};
            color: {c['text_primary']};
            border: 1px solid {c['border']};
            border-radius: 8px;
            padding: 6px 10px;
        }}
    """
