"""Stylesheet templates for Rama Launchpad."""
from __future__ import annotations
from string import Template

from rama_launchpad_core.ui.constants import C


_QSS = Template("""
#lpTitle { font-size: 20px; font-weight: 700; color: $text; }
#lpSub { color: $muted; font-size: 11px; }
#lpSummary { color: $muted; font-size: 11px; }
#lpPanel { background: $card_hi; border: 1px solid $line; border-radius: 12px; }
#lpPanelTitle { color: $muted; font-size: 10.5px; font-weight: 600; }
#lpSearch { background: $bg1; border: 1px solid $line; border-radius: 8px;
            padding: 5px 10px; color: $text; font-size: 12px; selection-background-color: $up; }
#lpSearch:focus { border-color: $up; }
#lpRail { } /* painted by _Rail — colours come from the C palette */
#lpSection { color: $text; font-size: 11.5px; font-weight: 600; padding-top: 6px; }
#lpGlyph { border-radius: 8px; font-size: 14px; font-weight: 700; }
#lpName { font-size: 12.5px; font-weight: 650; color: $text; }
#lpStatus { font-size: 10.5px; color: $muted; }
#lpStatus[tone="up"] { color: $up; }
#lpStatus[tone="warn"] { color: $warn; }
#lpStatus[tone="err"] { color: $err; }
#lpDesc { color: $muted; font-size: 10.5px; }
#lpChip { color: $muted; background: $bg1; border-radius: 5px; padding: 1px 6px; font-size: 9.5px; }
#lpIndex { color: $muted; border: 1px solid $line; border-radius: 5px; padding: 0px 5px; font-size: 9.5px; font-weight: 700; }
#lpPin { background: transparent; border: none; color: $muted; font-size: 12px; }
#lpPin:hover, #lpPin[on="true"] { color: $warn; }
#lpLaunch { background: $up; color: white; font-weight: 700; border: none; border-radius: 7px; padding: 4px 12px; font-size: 11px; }
#lpLaunch:hover { background: #218838; }
#lpLaunch:pressed { background: #1e7e34; }
#lpLaunch:disabled { background: $bg1; color: $muted; }
#lpGhost, #lpMore { background: transparent; color: $text; border: 1px solid $line;
                    border-radius: 7px; padding: 4px 10px; font-size: 11px; }
#lpMore { padding: 4px 8px; font-weight: 700; }
#lpGhost:hover, #lpMore:hover { background: $bg1; color: $text; border-color: $line; }
#lpGhost:disabled { color: $muted; border-color: $line; }
#lpToast { background: $card; color: $text; border: 1px solid $line; border-radius: 12px;
           padding: 11px 20px; font-size: 13px; }
#lpToast[tone="ok"] { border-color: $up; }
#lpToast[tone="warn"] { border-color: $warn; }
#lpToast[tone="err"] { border-color: $err; }
#lpFoot { color: $muted; font-size: 11.5px; }
#lpEmpty { color: $muted; font-size: 14px; padding: 40px; }
#lpLog { background: $bg1; color: $text; border: 1px solid $line;
         border-radius: 8px; padding: 8px;
         font-family: "JetBrains Mono", "Cascadia Mono", "Menlo", "Consolas", monospace;
         font-size: 12px; selection-background-color: $up; }
#lpLog:focus { border-color: $up; }
#lpHost { background: transparent; }
QMenu { background: $card; border: 1px solid $line; border-radius: 10px; padding: 6px; color: $text; }
QMenu::item { padding: 7px 24px 7px 14px; border-radius: 6px; }
QMenu::item:selected { background: $bg1; }
QMenu::item:disabled { color: $muted; }
QMenu::separator { height: 1px; background: $line; margin: 5px 8px; }
QToolTip { background: $card; color: $text; border: 1px solid $line; padding: 6px 8px; }
#lpScroll QScrollBar:vertical { width: 8px; background: transparent; margin: 4px 2px; }
#lpScroll QScrollBar::handle:vertical { background: rgba(145, 160, 178, 105); border-radius: 4px; min-height: 36px; }
#lpScroll QScrollBar::handle:vertical:hover { background: rgba(145, 160, 178, 175); }
#lpScroll QScrollBar::add-line:vertical, #lpScroll QScrollBar::sub-line:vertical { height: 0; }
#lpDrawerScroll QScrollBar:vertical { width: 8px; background: transparent; margin: 4px 2px; }
#lpDrawerScroll QScrollBar::handle:vertical { background: rgba(145, 160, 178, 105); border-radius: 4px; min-height: 36px; }
#lpDrawerScroll QScrollBar::handle:vertical:hover { background: rgba(145, 160, 178, 175); }
#lpDrawerScroll QScrollBar::add-line:vertical, #lpDrawerScroll QScrollBar::sub-line:vertical { height: 0; }

/* drawer nav lists — identical to RMS's QSS_TEMPLATE list styling */
QLabel#NavSection { color: $muted; font-size: 9px; font-weight: 800;
                    letter-spacing: 2px; padding: 10px 6px 3px 6px; }
QListWidget { background: $bg1; border: 1px solid $line; border-radius: 8px;
              outline: none; }
QListWidget::item { padding: 6px; border-bottom: 1px solid $line; color: $text; }
QListWidget::item:selected { background: $bg1; color: $text; }
QListWidget::item:hover { background: $bg1; }

/* ── RMS shared chrome (copied verbatim) ── */
QMainWindow, QWidget#Root { background: $bg0; color: $text; }
QWidget { color: $text; }
QToolTip { background: $card; color: $text; border: 1px solid $line; padding: 5px 8px; }
QFrame#Sidebar { background: $bg1; border-right: 1px solid $line; }
QFrame#Topbar { background: $bg0; border-bottom: 1px solid $line; }
QLabel#Brand { font-size: 21px; font-weight: 850; color: $text; letter-spacing: 2px; }
QLabel#BrandSub { color: $muted; font-size: 9px; letter-spacing: 3px; }
QLabel#NavSection { color: $muted; font-size: 9px; font-weight: 800; letter-spacing: 2px; padding: 12px 6px 3px 6px; }
QLabel#PageTitle { font-size: 25px; font-weight: 800; color: $text; }
QLabel#PageSubtitle { color: $muted; font-size: 12px; }
QLabel#SectionTitle { font-size: 14px; font-weight: 750; color: $text; }
QLabel#Muted { color: $muted; }
QLabel#Tiny { color: $muted; font-size: 10px; }
QLabel#StatValue { font-size: 28px; font-weight: 850; color: $text; }
QLabel#StatLabel { color: $muted; font-size: 9px; letter-spacing: 1.5px; font-weight: 700; }
QLabel[badge="ok"] { background: $card; color: $up; border: 1px solid $up; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="warn"] { background: $card; color: $warn; border: 1px solid $warn; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="err"] { background: $card; color: $err; border: 1px solid $err; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="info"] { background: $card; color: #0dcaf0; border: 1px solid #0dcaf0; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QFrame#Card { background: $card; border: 1px solid $line; border-radius: 10px; }
QFrame#Hero { background: $card; border: 1px solid $line; border-radius: 12px; }
QFrame#DropZone { background: $bg1; border: 2px dashed $line; border-radius: 12px; }
QFrame#DropZone[dragActive="true"] { border-color: $up; background: $bg1; }
QPushButton { background: $card; color: $text; border: 1px solid $line; border-radius: 7px; padding: 7px 13px; font-weight: 650; }
QPushButton:hover { background: $bg1; border-color: $dim; }
QPushButton:pressed { background: $bg1; }
QPushButton:checked { background: $bg1; border-color: $up; }
QPushButton:disabled { color: $muted; background: $bg1; border-color: $line; }
QPushButton::menu-indicator { width: 0; }
QPushButton#Primary { background: $up; border: 1px solid $up; color: white; }
QPushButton#Primary:hover { background: #218838; }
QPushButton#Primary:disabled { background: $card; border-color: $line; color: $muted; }
QPushButton#Danger { background: $card; border: 1px solid $err; color: $err; }
QPushButton#Danger:hover { background: $bg1; }
QPushButton#Ghost { background: transparent; border: 1px solid transparent; color: $muted; }
QPushButton#Ghost:hover { background: $bg1; color: $text; }
QPushButton#Nav { text-align: left; padding: 9px 14px; border: 1px solid transparent; background: transparent; color: $muted; border-radius: 8px; font-weight: 650; }
QPushButton#Nav:hover { background: $bg1; color: $text; }
QPushButton#Nav:checked { background: $bg1; color: $text; border: 1px solid $bg1; }
QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox, QDoubleSpinBox {
    background: $bg1; border: 1px solid $line; border-radius: 7px;
    padding: 7px 9px; selection-background-color: $up; }
QPlainTextEdit#Mono, QTextEdit#Mono { font-family: "JetBrains Mono", "Cascadia Mono", "Menlo", "Consolas", monospace; font-size: 12px; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QTextBrowser:focus, QComboBox:focus, QSpinBox:focus { border-color: $up; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: $card; border: 1px solid $line; selection-background-color: $bg1; }
QTableWidget, QListWidget { background: $bg1; border: 1px solid $line; border-radius: 8px; gridline-color: $line; alternate-background-color: $bg1; outline: none; }
QTableWidget::item, QListWidget::item { padding: 6px; border-bottom: 1px solid $line; }
QTableWidget::item:selected, QListWidget::item:selected { background: $bg1; color: $text; }
QListWidget::item:hover { background: $bg1; }
QHeaderView::section { background: $card; color: $muted; border: none; border-bottom: 1px solid $line; padding: 7px; font-size: 9px; font-weight: 750; letter-spacing: 1px; }
QTabWidget::pane { border: 1px solid $line; border-radius: 8px; top: -1px; background: $bg1; }
QTabBar::tab { background: transparent; color: $muted; padding: 7px 14px; border: none; border-bottom: 2px solid transparent; font-weight: 650; }
QTabBar::tab:selected { color: $text; border-bottom: 2px solid $up; }
QTabBar::tab:hover { color: $text; }
QMenu { background: $card; border: 1px solid $line; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 5px; }
QMenu::item:selected { background: $bg1; }
QMenu::separator { height: 1px; background: $line; margin: 4px 8px; }
QSplitter::handle { background: $line; }
QSplitter::handle:horizontal { width: 2px; }
QSplitter::handle:vertical { height: 2px; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 4px 2px; }
QScrollBar::handle:vertical { background: rgba(145, 160, 178, 105); border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: rgba(145, 160, 178, 175); }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px 4px; }
QScrollBar::handle:horizontal { background: rgba(145, 160, 178, 105); border-radius: 4px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: rgba(145, 160, 178, 175); }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QProgressBar { background: $bg1; border: 1px solid $line; border-radius: 5px; text-align: center; height: 16px; color: $text; }
QProgressBar::chunk { background: $up; border-radius: 4px; }
QStatusBar { background: $bg1; color: $muted; border-top: 1px solid $line; }
QCheckBox { spacing: 7px; color: $muted; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid $line; border-radius: 4px; background: $bg1; }
QCheckBox::indicator:checked { background: $up; border-color: $up; }
QDialog, QMessageBox, QInputDialog { background: $bg1; }
""")


# QMenu popups can bypass the app stylesheet on macOS — give each menu an
# explicit copy of the theme so the ellipsis/options panel matches.
def _menu_qss() -> str:
    return f"""
QMenu {{ background: {C['card']}; border: 1px solid {C['line']}; border-radius: 10px;
        padding: 6px; color: {C['text']}; }}
QMenu::item {{ padding: 7px 24px 7px 14px; border-radius: 6px; color: {C['text']};
              font-size: 12.5px; }}
QMenu::item:selected {{ background: {C['bg1']}; }}
QMenu::item:disabled {{ color: {C['dim']}; }}
QMenu::separator {{ height: 1px; background: {C['line']}; margin: 5px 8px; }}
"""
