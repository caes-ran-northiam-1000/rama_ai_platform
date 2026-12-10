#!/usr/bin/env python3
"""
RMS 4.0 — RAG Management System client (PySide6).

The desktop control plane connects to the single shared Rama backend
(``rama-platform`` → ``rama_server``) over HTTP. See README.md and WIRING.md.
Run:      python main.py
"""
from __future__ import annotations

import csv
import copy
import fnmatch
import hashlib
import html
import inspect
import json
import logging
import logging.handlers
import os
import platform
import re
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

import requests
from PySide6.QtCore import (
    QByteArray, QItemSelectionModel, QObject, QPointF, QRectF, QRunnable, QSize, Qt,
    QStringListModel, QThreadPool, QTimer, QUrl, Signal, Slot,
)
from PySide6.QtGui import (
    QBrush, QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence,
    QLinearGradient, QPainter, QPainterPath, QPen, QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QCompleter, QDialog,
    QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget,
    QTextBrowser, QTreeWidget, QTreeWidgetItem, QStyle, QVBoxLayout, QWidget,
)

VERSION = "1.0.0"
APP_HOME = Path(os.environ.get("RMS_HOME", Path.home() / ".rms"))
SETTINGS_FILE = APP_HOME / "settings.json"
AUDIT_FILE = APP_HOME / "audit.jsonl"
from rashell import WidgetShell as AppShell

LOG_FILE = APP_HOME / "rms.log"
SESSION_FILE = APP_HOME / "session.json"
SUPPORTED = {
    ".txt", ".md", ".markdown", ".rst", ".html", ".htm", ".csv", ".tsv",
    ".json", ".jsonl", ".ndjson", ".rtf", ".pdf", ".docx", ".epub", ".xlsx",
    ".pptx", ".xml", ".yaml", ".yml", ".log", ".eml",
}
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env"}
FILE_FILTER = "Documents (" + " ".join(f"*{e}" for e in sorted(SUPPORTED)) + ")"
STATUS_LABELS = {"ok": "Ready", "too_large": "Too large", "cancel_requested": "Cancelling"}
DB_ERRORS = (sqlite3.Error, OSError)

log = logging.getLogger("rama")

QSS = """
* { font-family: "Inter", "Segoe UI", "SF Pro Text", sans-serif; font-size: 13px; }
QMainWindow, QWidget#Root { background: #0a0d13; color: #dbe2ef; }
QWidget { color: #dbe2ef; }
QToolTip { background: #17202f; color: #dbe2ef; border: 1px solid #2c3a52; padding: 5px 8px; }
QFrame#Sidebar { background: #0d1119; border-right: 1px solid #1a2230; }
QFrame#Topbar { background: #0a0d13; border-bottom: 1px solid #1a2230; }
QLabel#Brand { font-size: 21px; font-weight: 850; color: #f6f8ff; letter-spacing: 2px; }
QLabel#BrandSub { color: #5f6b80; font-size: 9px; letter-spacing: 3px; }
QLabel#NavSection { color: #4d5a70; font-size: 9px; font-weight: 800; letter-spacing: 2px; padding: 12px 6px 3px 6px; }
QLabel#PageTitle { font-size: 25px; font-weight: 800; color: #f6f8ff; }
QLabel#PageSubtitle { color: #8490a5; font-size: 12px; }
QLabel#SectionTitle { font-size: 14px; font-weight: 750; color: #eef2ff; }
QLabel#Muted { color: #78849a; }
QLabel#Tiny { color: #5f6b80; font-size: 10px; }
QLabel#StatValue { font-size: 28px; font-weight: 850; color: #f6f8ff; }
QLabel#StatLabel { color: #6f7c91; font-size: 9px; letter-spacing: 1.5px; font-weight: 700; }
QLabel[badge="ok"] { background: #10251a; color: #4ade80; border: 1px solid #1f5134; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="warn"] { background: #2a2414; color: #fbbf24; border: 1px solid #5c4a1e; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="err"] { background: #2a1720; color: #fb7185; border: 1px solid #5c2637; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QLabel[badge="info"] { background: #101c33; color: #60a5fa; border: 1px solid #23406e; border-radius: 10px; padding: 3px 10px; font-weight: 800; font-size: 10px; }
QFrame#Card { background: #101620; border: 1px solid #1c2636; border-radius: 10px; }
QFrame#Hero { background: #111a28; border: 1px solid #22324c; border-radius: 12px; }
QFrame#DropZone { background: #0d1420; border: 2px dashed #2a3a52; border-radius: 12px; }
QFrame#DropZone[dragActive="true"] { border-color: #5b7cfa; background: #111c33; }
QPushButton { background: #17202f; color: #dbe2ef; border: 1px solid #263248; border-radius: 7px; padding: 7px 13px; font-weight: 650; }
QPushButton:hover { background: #1f2b3e; border-color: #3a4c69; }
QPushButton:pressed { background: #131b29; }
QPushButton:checked { background: #162a4d; border-color: #5b7cfa; }
QPushButton:disabled { color: #525d70; background: #111722; border-color: #1b2331; }
QPushButton::menu-indicator { width: 0; }
QPushButton#Primary { background: #5b7cfa; border: 1px solid #7390ff; color: white; }
QPushButton#Primary:hover { background: #6d8bff; }
QPushButton#Primary:disabled { background: #26325a; border-color: #2e3d6e; color: #7480a8; }
QPushButton#Danger { background: #2a1720; border: 1px solid #5c2637; color: #ff9db3; }
QPushButton#Danger:hover { background: #3a1c28; }
QPushButton#Ghost { background: transparent; border: 1px solid transparent; color: #98a4b8; }
QPushButton#Ghost:hover { background: #141c29; color: #e6ecf7; }
QPushButton#Nav { text-align: left; padding: 9px 14px; border: 1px solid transparent; background: transparent; color: #8490a5; border-radius: 8px; font-weight: 650; }
QPushButton#Nav:hover { background: #131b27; color: #dbe2ef; }
QPushButton#Nav:checked { background: #162033; color: #ffffff; border: 1px solid #26344d; }
QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #0c111a; border: 1px solid #222d40; border-radius: 7px;
    padding: 7px 9px; selection-background-color: #3d5bd9; }
QPlainTextEdit#Mono, QTextEdit#Mono { font-family: "JetBrains Mono", "Cascadia Mono", "Menlo", "Consolas", monospace; font-size: 12px; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QTextBrowser:focus, QComboBox:focus, QSpinBox:focus { border-color: #5b7cfa; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: #101620; border: 1px solid #263248; selection-background-color: #22304a; }
QTableWidget, QListWidget { background: #0c111a; border: 1px solid #1c2636; border-radius: 8px; gridline-color: #161f2d; alternate-background-color: #0e141e; outline: none; }
QTableWidget::item, QListWidget::item { padding: 6px; border-bottom: 1px solid #141c28; }
QTableWidget::item:selected, QListWidget::item:selected { background: #1a2740; color: #ffffff; }
QListWidget::item:hover { background: #121a28; }
QHeaderView::section { background: #101620; color: #6f7c91; border: none; border-bottom: 1px solid #222d40; padding: 7px; font-size: 9px; font-weight: 750; letter-spacing: 1px; }
QTabWidget::pane { border: 1px solid #1c2636; border-radius: 8px; top: -1px; background: #0c111a; }
QTabBar::tab { background: transparent; color: #78849a; padding: 7px 14px; border: none; border-bottom: 2px solid transparent; font-weight: 650; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid #5b7cfa; }
QTabBar::tab:hover { color: #dbe2ef; }
QMenu { background: #101620; border: 1px solid #263248; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 5px; }
QMenu::item:selected { background: #22304a; }
QMenu::separator { height: 1px; background: #1c2636; margin: 4px 8px; }
QSplitter::handle { background: #141c28; }
QSplitter::handle:horizontal { width: 2px; }
QSplitter::handle:vertical { height: 2px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #263248; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #33415a; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #263248; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QProgressBar { background: #0c111a; border: 1px solid #222d40; border-radius: 5px; text-align: center; height: 16px; color: #dbe2ef; }
QProgressBar::chunk { background: #5b7cfa; border-radius: 4px; }
QStatusBar { background: #0d1119; color: #78849a; border-top: 1px solid #1a2230; }
QCheckBox { spacing: 7px; color: #aab4c5; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #33415a; border-radius: 4px; background: #0c111a; }
QCheckBox::indicator:checked { background: #5b7cfa; border-color: #7390ff; }
QDialog, QMessageBox, QInputDialog { background: #0d1119; }
"""

# Theme-templated variant for rama-shell ($tokens resolved by UIStyle on every restyle).
QSS_TEMPLATE = """
QMainWindow, QWidget#Root { background: $window; color: $text; }
QWidget { color: $text; }
QToolTip { background: $card; color: $text; border: 1px solid $border; padding: 5px 8px; }
QFrame#Sidebar { background: $sidebar; border-right: 1px solid $border; }
QFrame#Topbar { background: $window; border-bottom: 1px solid $border; }
QLabel#Brand { font-size: $fs_h1; font-weight: 850; color: $text; letter-spacing: 2px; }
QLabel#BrandSub { color: $muted; font-size: $fs_tiny; letter-spacing: 3px; }
QLabel#NavSection { color: $muted; font-size: $fs_tiny; font-weight: 800; letter-spacing: 2px; padding: $p_l $p_s $p_s $p_s; }
QLabel#PageTitle { font-size: $fs_h1; font-weight: 800; color: $text; }
QLabel#PageSubtitle { color: $muted; font-size: $fs_sub; }
QLabel#SectionTitle { font-size: $fs_head; font-weight: 750; color: $text; }
QLabel#Muted { color: $muted; }
QLabel#Tiny { color: $muted; font-size: $fs_small; }
QLabel#StatValue { font-size: $fs_h1; font-weight: 850; color: $text; }
QLabel#StatLabel { color: $muted; font-size: $fs_tiny; letter-spacing: 1.5px; font-weight: 700; }
QLabel[badge="ok"] { background: $card; color: $success; border: 1px solid $success; border-radius: $radius_l; padding: $p_s $p_l; font-weight: 800; font-size: $fs_small; }
QLabel[badge="warn"] { background: $card; color: $warning; border: 1px solid $warning; border-radius: $radius_l; padding: $p_s $p_l; font-weight: 800; font-size: $fs_small; }
QLabel[badge="err"] { background: $card; color: $danger; border: 1px solid $danger; border-radius: $radius_l; padding: $p_s $p_l; font-weight: 800; font-size: $fs_small; }
QLabel[badge="info"] { background: $card; color: $info; border: 1px solid $info; border-radius: $radius_l; padding: $p_s $p_l; font-weight: 800; font-size: $fs_small; }
QFrame#Card { background: $card; border: 1px solid $border; border-radius: 10px; }
QFrame#Hero { background: $card; border: 1px solid $border; border-radius: $radius_l; }
QFrame#DropZone { background: $input; border: 2px dashed $border; border-radius: 12px; }
QFrame#DropZone[dragActive="true"] { border-color: $accent; background: $hover; }
QPushButton { background: $card; color: $text; border: 1px solid $border; border-radius: $radius; padding: $p_m $p_l; font-weight: 650; }
QPushButton:hover { background: $hover; border-color: $border; }
QPushButton:pressed { background: $hover; }
QPushButton:checked { background: $hover; border-color: $accent; }
QPushButton:disabled { color: $muted; background: $input; border-color: $border; }
QPushButton::menu-indicator { width: 0; }
QPushButton#Primary { background: $accent; border: 1px solid $accent; color: $accent_text; }
QPushButton#Primary:hover { background: $accent; }
QPushButton#Primary:disabled { background: $card; border-color: $border; color: $muted; }
QPushButton#Danger { background: $card; border: 1px solid $danger; color: $danger; }
QPushButton#Danger:hover { background: $hover; }
QPushButton#Ghost { background: transparent; border: 1px solid transparent; color: $muted; }
QPushButton#Ghost:hover { background: $hover; color: $text; }
QPushButton#Nav { text-align: left; padding: $p_m $p_l; border: 1px solid transparent; background: transparent; color: $muted; border-radius: $radius; font-weight: 650; }
QPushButton#Nav:hover { background: $hover; color: $text; }
QPushButton#Nav:checked { background: $hover; color: $text; border: 1px solid $hover; }
QLineEdit, QTextEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox, QDoubleSpinBox {
    background: $input; border: 1px solid $border; border-radius: $radius;
    padding: $p_m $p_l; selection-background-color: $accent; }
QPlainTextEdit#Mono, QTextEdit#Mono { font-family: "JetBrains Mono", "Cascadia Mono", "Menlo", "Consolas", monospace; font-size: $fs_sub; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QTextBrowser:focus, QComboBox:focus, QSpinBox:focus { border-color: $accent; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: $card; border: 1px solid $border; selection-background-color: $hover; }
QTableWidget, QListWidget { background: $input; border: 1px solid $border; border-radius: $radius; gridline-color: $border; alternate-background-color: $input; outline: none; }
QTableWidget::item, QListWidget::item { padding: $p_s; border-bottom: 1px solid $border; }
QTableWidget::item:selected, QListWidget::item:selected { background: $hover; color: $text; }
QListWidget::item:hover { background: $hover; }
QHeaderView::section { background: $card; color: $muted; border: none; border-bottom: 1px solid $border; padding: $p_m; font-size: $fs_tiny; font-weight: 750; letter-spacing: 1px; }
QTabWidget::pane { border: 1px solid $border; border-radius: $radius; top: -1px; background: $input; }
QTabBar::tab { background: transparent; color: $muted; padding: $p_m $p_l; border: none; border-bottom: 2px solid transparent; font-weight: 650; }
QTabBar::tab:selected { color: $text; border-bottom: 2px solid $accent; }
QTabBar::tab:hover { color: $text; }
QMenu { background: $card; border: 1px solid $border; padding: $p_s; }
QMenu::item { padding: $p_s $p_l; border-radius: $radius; }
QMenu::item:selected { background: $hover; }
QMenu::separator { height: 1px; background: $border; margin: 4px 8px; }
QSplitter::handle { background: $hover; }
QSplitter::handle:horizontal { width: 2px; }
QSplitter::handle:vertical { height: 2px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $border; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: $border; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $border; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QProgressBar { background: $input; border: 1px solid $border; border-radius: $radius; text-align: center; height: $ind; color: $text; }
QProgressBar::chunk { background: $accent; border-radius: $radius; }
QStatusBar { background: $sidebar; color: $muted; border-top: 1px solid $border; }
QCheckBox { spacing: 7px; color: $muted; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid $border; border-radius: 4px; background: $input; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }
QDialog, QMessageBox, QInputDialog { background: $sidebar; }
"""

RMS_CANVAS_QSS = """
QMainWindow#RMSShell { background: transparent; border: 1px solid $border; border-radius: $radius_l; }
QFrame#chrome { background: transparent; border: 0; }
QWidget#RMSCanvas { background: $window; color: $text; }
QWidget#RMSCanvas QWidget { color: $text; }
QFrame#panel[rmsWhiteSurface="true"],
QFrame#drawer[rmsWhiteSurface="true"],
QFrame#drawer[rmsWhiteSurface="true"] QWidget,
QFrame#sidePanel[rmsWhiteSurface="true"],
QFrame#sidePanel[rmsWhiteSurface="true"] QWidget,
QWidget#RMSCanvas[rmsWhiteSurface="true"] { background: #ffffff; }
QWidget#RMSCanvas QScrollArea, QWidget#RMSCanvas QScrollArea > QWidget > QWidget { background: transparent; border: 0; }
QWidget#RMSCanvas QLabel#PageTitle { color: $text; font-size: $fs_h1; font-weight: 750; }
QWidget#RMSCanvas QLabel#PageSubtitle { color: $muted; font-size: $fs_sub; }
QWidget#RMSCanvas QLabel#SectionTitle { color: $text; font-size: $fs_head; font-weight: 700; }
QWidget#RMSCanvas QLabel#Muted, QWidget#RMSCanvas QLabel#Tiny { color: $muted; }
QWidget#RMSCanvas QFrame#Card, QWidget#RMSCanvas QFrame#Hero {
  background: $card; border: 1px solid $border; border-radius: $radius_l;
}
QWidget#RMSCanvas QLineEdit, QWidget#RMSCanvas QTextEdit, QWidget#RMSCanvas QPlainTextEdit,
QWidget#RMSCanvas QTextBrowser, QWidget#RMSCanvas QComboBox, QWidget#RMSCanvas QSpinBox {
  background: $input; color: $text; border: 1px solid $border; border-radius: $radius; padding: $p_m $p_l;
}
QWidget#RMSCanvas QTableWidget, QWidget#RMSCanvas QListWidget {
  background: $card; color: $text; border: 1px solid $border; border-radius: $radius_l;
  gridline-color: $border; alternate-background-color: $window;
}
QWidget#RMSCanvas QTableWidget::item, QWidget#RMSCanvas QListWidget::item {
  padding: $p_s; border-bottom: 1px solid $border;
}
QWidget#RMSCanvas QTableWidget::item:selected, QWidget#RMSCanvas QListWidget::item:selected {
  background: $hover; color: $text;
}
QWidget#RMSCanvas QHeaderView::section {
  background: $sidebar; color: $muted; border: 0; border-bottom: 1px solid $border;
  padding: $p_m; font-size: $fs_small; font-weight: 750;
}
QWidget#RMSCanvas QPushButton { background: $card; color: $text; border: 1px solid $border; border-radius: $radius; padding: $p_m $p_l; }
QWidget#RMSCanvas QPushButton:hover { background: $hover; }
QWidget#RMSCanvas QPushButton#Primary { background: $accent; color: $accent_text; border-color: $accent; }
QWidget#RMSCanvas QPushButton#Danger { background: $card; color: $danger; border-color: $danger; }
QWidget#RMSCanvas QTabWidget::pane { background: $card; border: 1px solid $border; border-radius: $radius; }
QWidget#RMSCanvas QTabBar::tab { background: transparent; color: $muted; padding: $p_m $p_l; border: 0; border-bottom: 2px solid transparent; }
QWidget#RMSCanvas QTabBar::tab:selected { color: $text; border-bottom-color: $accent; }
QWidget#RMSCanvas QSplitter::handle { background: $border; }
QWidget#RMSCanvas QSplitter::handle:horizontal { width: 5px; }
QWidget#RMSCanvas QSplitter::handle:vertical { height: 5px; }
QWidget#RMSWorkspaceTabs { background: transparent; }
/* Launchpad-style chrome. Exact colours/sizes are applied per theme and zoom by
   RMSShell._style_chrome(); these are the theme-token fallbacks. */
QFrame#RMSWorkspaceRail {
  background: $hover; border: 0; border-radius: 16px;
}
QFrame#RMSWorkspaceRail QScrollArea { background: transparent; border: 0; }
QWidget#RMSWorkspaceNav QListWidget {
  background: transparent; border: 0; border-radius: 0; padding: 0; outline: 0;
}
QWidget#RMSWorkspaceNav QListWidget::item { padding: 6px 10px; border: 0; border-radius: 8px; }
QWidget#RMSWorkspaceNav QListWidget::item:selected {
  background: $hover; color: $text; border: 0;
}
QPushButton#RMSWorkspaceTab {
  background: transparent; color: $muted; border: 0; border-radius: 12px;
  padding: 0 11px; font-size: $fs_sub; font-weight: 600;
}
QPushButton#RMSWorkspaceTab:hover { background: $hover; color: $text; }
QPushButton#RMSWorkspaceTab:checked {
  background: $card; color: $text; border: 0; border-radius: 12px;
}
QPushButton#headerButton:checked { background: $hover; border-radius: 999px; }
QLabel#RMSFooter {
  background: transparent; color: $muted; border-top: 1px solid $border;
  padding-left: $p_m; font-size: $fs_small;
}
"""


# ───────────────────────────── helpers ─────────────────────────────

def setup_logging() -> None:
    APP_HOME.mkdir(parents=True, exist_ok=True)
    if log.handlers:
        return
    handler = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(message)s", "%Y-%m-%dT%H:%M:%S"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)


def human_size(n: Any) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return "0 B"


def to_datetime(ts: Any) -> datetime | None:
    if ts in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OverflowError, OSError):
        try:
            return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        except ValueError:
            return None


def fmt_ts(ts: Any, fmt: str = "%b %d, %H:%M") -> str:
    dt = to_datetime(ts)
    return dt.strftime(fmt) if dt else "—"


def ago(ts: Any) -> str:
    dt = to_datetime(ts)
    if not dt:
        return "—"
    s = max(0, int((datetime.now() - dt).total_seconds()))
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def fmt_duration(sec: float) -> str:
    sec = int(max(0, sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m {sec % 60:02d}s"
    return f"{sec // 3600}h {(sec % 3600) // 60:02d}m"


def as_list(data: Any, *keys: str) -> list:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in keys:
            if isinstance(data.get(k), list):
                return data[k]
    return []


def to_int(v: Any, default: int = 0) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def to_float(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def clip(text: Any, n: int = 180) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def parse_json(raw: Any) -> Any:
    if raw in (None, ""):
        return {}
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def bar_text(p: Any, width: int = 10) -> str:
    if p is None:
        return "—"
    p = min(1.0, max(0.0, to_float(p)))
    n = round(p * width)
    return "█" * n + "░" * (width - n) + f" {p * 100:.0f}%"


def sha256_file(path: Path, cancel: threading.Event | None = None) -> str | None:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            if cancel is not None and cancel.is_set():
                return None
            h.update(block)
    return h.hexdigest()


def tail_lines(path: Path, n: int = 3000, max_bytes: int = 2_000_000) -> list[str]:
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            fh.seek(max(0, size - max_bytes))
            data = fh.read().decode("utf-8", "replace")
    except OSError as exc:
        return [f"({exc})"]
    return data.splitlines()[-n:]


# ───────────────────────────── config ─────────────────────────────

@dataclass
class AppConfig:
    backend_url: str = "http://127.0.0.1:8798"
    admin_key: str = os.environ.get("RAMA_ADMIN_KEY", "")
    data_root: str = str(Path(os.environ.get("RAMA_DATA_DIR", Path.cwd() / "rama_data")))
    config_path: str = str(next((p for p in (Path.cwd() / "config" / "config.json", Path.cwd() / "config.json") if p.is_file()), Path.cwd() / "config" / "config.json"))
    username: str = ""
    auto_refresh: bool = True
    refresh_seconds: int = 5
    max_workers: int = 8
    request_timeout: int = 120
    confirm_destructive: bool = True
    remember_session: bool = True
    backup_dir: str = str(APP_HOME / "backups")
    backup_every_hours: int = 0
    backup_keep: int = 10
    last_backup: float = 0.0
    last_page: str = "dashboard"
    geometry: str = ""
    chat_depth: str = "auto"
    ingest_max_mb: int = 512
    ingest_exclude: str = "*.tmp, ~$*, .DS_Store, Thumbs.db"
    search_history: list = field(default_factory=list)

    @property
    def data_path(self) -> Path:
        return Path(self.data_root).expanduser()

    @property
    def config_file(self) -> Path:
        return Path(self.config_path).expanduser()

    def validate(self) -> list[str]:
        errors = []
        if not self.backend_url.startswith(("http://", "https://")):
            errors.append("Backend URL must start with http:// or https://")
        if not self.data_root.strip():
            errors.append("Data root cannot be empty")
        if not 1 <= self.max_workers <= 32:
            errors.append("Worker count must be between 1 and 32")
        if not 2 <= self.refresh_seconds <= 300:
            errors.append("Refresh interval must be between 2 and 300 seconds")
        if not 5 <= self.request_timeout <= 3600:
            errors.append("Request timeout must be between 5 and 3600 seconds")
        if self.backup_keep < 1:
            errors.append("Backups to keep must be at least 1")
        return errors


class ConfigManager:
    def __init__(self):
        self.config = AppConfig()
        self._lock = threading.Lock()
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(SETTINGS_FILE.read_text("utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        defaults = AppConfig()
        for f in fields(AppConfig):
            if f.name not in raw:
                continue
            value, base = raw[f.name], getattr(defaults, f.name)
            try:
                if isinstance(base, bool):
                    if isinstance(value, str):
                        normalized = value.strip().lower()
                        if normalized not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                            continue
                        value = normalized in {"true", "1", "yes", "on"}
                    else:
                        value = bool(value)
                elif isinstance(base, int):
                    value = int(value)
                elif isinstance(base, float):
                    value = float(value)
                elif isinstance(base, str):
                    value = str(value)
                elif isinstance(base, list):
                    value = list(value)
            except (TypeError, ValueError):
                continue
            setattr(self.config, f.name, value)

    def save(self) -> None:
        with self._lock:
            APP_HOME.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(APP_HOME), suffix=".tmp")
            try:
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(asdict(self.config), indent=2))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, SETTINGS_FILE)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)

    def audit(self, action: str, detail: str = "", ok: bool = True) -> None:
        with self._lock:
            try:
                APP_HOME.mkdir(parents=True, exist_ok=True)
                with AUDIT_FILE.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "ts": datetime.now().isoformat(timespec="seconds"),
                        "action": action, "detail": detail, "ok": ok}) + "\n")
            except OSError:
                log.exception("audit write failed")


# ───────────────────────────── API client ─────────────────────────────

class ApiError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class API:
    RETRY_STATUS = {502, 503, 504}

    def __init__(self, base_url: str, timeout: int = 120, admin_key: str = ""):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.admin_key = admin_key
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json",
                                     "User-Agent": f"RamaMaster/{VERSION}"})
        self.csrf: str | None = None
        self.user: dict | None = None
        self.last_latency_ms: float | None = None
        self.on_auth_lost: Callable[[], None] | None = None
        self._cache: dict[str, tuple[Any, float]] = {}
        self._lock = threading.RLock()

    def _new_request_session(self) -> requests.Session:
        """Create an isolated Session per request while sharing authenticated cookies safely."""
        session = requests.Session()
        with self._lock:
            session.headers.update(dict(self.session.headers))
            for cookie in self.session.cookies:
                session.cookies.set_cookie(copy.copy(cookie))
        return session

    def _merge_request_cookies(self, session: requests.Session) -> None:
        with self._lock:
            for cookie in session.cookies:
                self.session.cookies.set_cookie(copy.copy(cookie))

    # ── session handling
    def set_base(self, url: str) -> None:
        self.base_url = url.rstrip("/")
        self.session.cookies.clear()
        self.csrf = None
        self.user = None
        self.invalidate()

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()

    def save_session(self) -> None:
        try:
            APP_HOME.mkdir(parents=True, exist_ok=True)
            payload = {"base_url": self.base_url, "csrf": self.csrf,
                       "cookies": requests.utils.dict_from_cookiejar(self.session.cookies)}
            fd = os.open(str(SESSION_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
        except OSError:
            log.exception("could not persist session")

    def load_session(self) -> bool:
        try:
            raw = json.loads(SESSION_FILE.read_text("utf-8"))
        except (OSError, ValueError):
            return False
        if raw.get("base_url", "").rstrip("/") != self.base_url:
            return False
        requests.utils.add_dict_to_cookiejar(self.session.cookies, raw.get("cookies") or {})
        self.csrf = raw.get("csrf")
        return True

    def clear_session(self) -> None:
        self.session.cookies.clear()
        self.csrf = None
        self.user = None
        self.invalidate()
        try:
            SESSION_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    # ── core request
    def req(self, method: str, path: str, body: Any = None, params: dict | None = None,
            files: dict | None = None, timeout: Any = None, stream: bool = False,
            cache: float = 0, retries: int | None = None):
        method = method.upper()
        if not path.startswith("/") or path.startswith("//"):
            raise ApiError("API path must be a local absolute path")
        key = f"{path}?{json.dumps(params or {}, sort_keys=True)}"
        if cache and method == "GET":
            with self._lock:
                hit = self._cache.get(key)
            if hit and hit[1] > time.monotonic():
                return hit[0]
        headers = {}
        if self.csrf and method not in ("GET", "HEAD"):
            headers["X-CSRF-Token"] = self.csrf
        if self.admin_key and path.startswith("/api/admin"):
            headers["X-Rama-Admin-Key"] = self.admin_key
        attempts = (2 if method == "GET" and not stream else 0) if retries is None else retries
        request_session = self._new_request_session()
        kwargs: dict[str, Any] = dict(params=params, headers=headers,
                                      timeout=timeout or self.timeout, stream=stream)
        if files:
            kwargs["files"] = files
        elif body is not None:
            kwargs["json"] = body
        response = None
        keep_session = False
        try:
            for attempt in range(attempts + 1):
                t0 = time.perf_counter()
                try:
                    response = request_session.request(method, self.base_url + path, **kwargs)
                except requests.RequestException as exc:
                    if attempt < attempts:
                        time.sleep(0.4 * (attempt + 1))
                        continue
                    raise ApiError(f"Backend unreachable: {exc}") from exc
                self.last_latency_ms = (time.perf_counter() - t0) * 1000
                self._merge_request_cookies(request_session)
                if response.status_code in self.RETRY_STATUS and attempt < attempts:
                    response.close()
                    time.sleep(0.4 * (attempt + 1))
                    continue
                break
            assert response is not None
            # 401 = session missing/expired → re-login. 403 = authenticated but
            # forbidden (e.g. admin endpoints without X-Rama-Admin-Key) — the
            # session is still valid, so don't kick the user back to login.
            if response.status_code == 401 and not path.startswith("/api/auth/login") and self.on_auth_lost:
                try:
                    self.on_auth_lost()
                except Exception:
                    log.exception("auth-lost callback failed")
            if stream:
                if response.status_code >= 400:
                    message = response.text[:300]
                    response.close()
                    raise ApiError(f"HTTP {response.status_code}: {message}", response.status_code)
                response._rama_request_session = request_session
                keep_session = True
                return response
            try:
                data = response.json() if response.content else {}
            except ValueError:
                data = {"text": response.text[:500]}
            if response.status_code >= 400:
                detail = data.get("detail") if isinstance(data, dict) else None
                if isinstance(detail, (list, dict)):
                    detail = json.dumps(detail)[:300]
                raise ApiError(str(detail or f"HTTP {response.status_code}"), response.status_code)
            if cache and method == "GET":
                with self._lock:
                    self._cache[key] = (data, time.monotonic() + cache)
            return data
        finally:
            if response is not None and not stream:
                response.close()
            if not keep_session:
                request_session.close()

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.req("POST", path, body=body if body is not None else {}, **kw)

    def delete(self, path, **kw):
        return self.req("DELETE", path, **kw)

    # ── auth / health
    def login(self, username, password):
        data = self.post("/api/auth/login", {"username": username, "password": password,
                                             "remember": True}, retries=0)
        self.user = data.get("user")
        self.csrf = data.get("csrf_token")
        self.invalidate()
        return data

    def dev_login(self):
        data = self.post("/api/auth/dev-login", {}, retries=0)
        self.user = data.get("user")
        self.csrf = data.get("csrf_token")
        self.invalidate()
        return data

    def register(self, *, username: str, email: str, password: str,
                 confirm_password: str, first_name: str = "", last_name: str = ""):
        data = self.post("/api/auth/register", {
            "username": username, "email": email, "password": password,
            "confirm_password": confirm_password, "first_name": first_name,
            "last_name": last_name,
        }, retries=0)
        self.user = data.get("user")
        self.csrf = data.get("csrf_token")
        self.invalidate()
        return data

    def logout(self):
        try:
            self.post("/api/auth/logout", retries=0, timeout=5)
        except ApiError:
            pass
        self.clear_session()

    def me(self):
        data = self.get("/api/auth/me", retries=0)
        self.user = data.get("user")
        self.csrf = data.get("csrf_token") or self.csrf
        return data

    def health(self):
        for path in ("/api/health", "/health"):
            try:
                data = self.get(path, timeout=4, retries=0)
            except ApiError as exc:
                if exc.status == 404:
                    continue
                if exc.status in (401, 403):
                    return {"status": "reachable", "auth": False,
                            "latency_ms": round(self.last_latency_ms or 0)}
                raise
            data = dict(data) if isinstance(data, dict) else {"status": "ok"}
            data["latency_ms"] = round(self.last_latency_ms or 0)
            return data
        return {"status": "ok", "latency_ms": round(self.last_latency_ms or 0)}

    # ── knowledge
    def collections(self, force=False):
        if force:
            self.invalidate()
        return as_list(self.get("/api/knowledge/collections", cache=5), "collections", "items")

    def create_collection(self, name, description=""):
        out = self.post("/api/knowledge/collections",
                        {"name": name, "description": description, "scope": "personal"})
        self.invalidate()
        return out

    def delete_collection(self, cid):
        out = self.delete(f"/api/knowledge/collections/{cid}")
        self.invalidate()
        return out

    def documents(self, cid, limit=None, offset=0):
        params = {"offset": max(0, int(offset))}
        if limit is not None:
            params["limit"] = max(1, int(limit))
        return as_list(self.get(f"/api/knowledge/collections/{cid}/documents",
                                params=params, cache=2),
                       "documents", "items")

    def document_status(self, document_ids):
        return as_list(self.post("/api/knowledge/documents/status",
                                 {"document_ids": list(document_ids)}),
                       "documents", "items")

    def formats(self):
        value = self.get("/api/knowledge/formats", cache=300)
        return value.get("extensions", []) if isinstance(value, dict) else []

    def upload(self, cid, path: Path):
        with open(path, "rb") as fh:
            out = self.post(f"/api/knowledge/collections/{cid}/documents",
                            files={"file": (path.name, fh, "application/octet-stream")},
                            timeout=600)
        self.invalidate()
        return out

    def preview(self, did):
        return self.get(f"/api/knowledge/documents/{did}/preview", cache=30)

    def delete_document(self, did):
        out = self.delete(f"/api/knowledge/documents/{did}")
        self.invalidate()
        return out

    def search(self, query, collection_ids=None, limit=8, candidate_k=None, diversity=0.12, metadata_filters=None):
        body = {"query": query, "collection_ids": collection_ids, "limit": limit,
                "diversity": float(diversity)}
        if candidate_k is not None:
            body["candidate_k"] = int(candidate_k)
        if metadata_filters:
            body["metadata_filters"] = metadata_filters
        return self.post("/api/knowledge/search", body)

    def stats(self):
        return self.get("/api/knowledge/stats", cache=10)

    # ── governance and evaluation support
    def admin_users(self):
        return as_list(self.get("/api/admin/users", cache=5), "users")

    def tasks(self, limit: int = 2000, status: str | None = None) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        return self.get("/api/v5/tasks", params=params)

    def task_cancel(self, job_id: str) -> dict:
        return self.post(f"/api/v5/tasks/{job_id}/cancel", {})

    def create_user(self, username: str, password: str):
        return self.post("/api/admin/users", {"username": username, "password": password, "remember": False})

    def audit_events(self, limit: int = 200):
        return as_list(self.get("/api/admin/audit", params={"limit": int(limit)}), "events")

    def collection_members(self, cid: str):
        return self.get(f"/api/knowledge/collections/{cid}/members")

    def upsert_collection_member(self, cid: str, username: str, role: str):
        return self.post(f"/api/knowledge/collections/{cid}/members", {"username": username, "role": role})

    def remove_collection_member(self, cid: str, member_user_id: str):
        return self.delete(f"/api/knowledge/collections/{cid}/members/{member_user_id}")

    # ── source intake
    def sources(self):
        return as_list(self.get("/api/v5/intake/sources", cache=3), "sources", "items")

    def register_source(self, kind, uri):
        out = self.post("/api/v5/intake/sources", {"kind": kind, "uri": uri, "visibility": "private"})
        self.invalidate()
        return out

    def upload_source(self, path: Path):
        with open(path, "rb") as fh:
            out = self.post("/api/v5/intake/sources/upload",
                            files={"file": (path.name, fh, "application/octet-stream")},
                            timeout=600)
        self.invalidate()
        return out

    def source_action(self, sid, action, body=None):
        out = self.post(f"/api/v5/intake/sources/{sid}/{action}", body or {}, timeout=600)
        self.invalidate()
        return out

    def delete_source(self, sid):
        out = self.delete(f"/api/v5/intake/sources/{sid}")
        self.invalidate()
        return out

    # ── conversations / chat
    def conversations(self):
        return as_list(self.get("/api/conversations"), "conversations", "items")

    def conversation(self, cid):
        return self.get(f"/api/conversations/{cid}")

    def delete_conversation(self, cid):
        return self.delete(f"/api/conversations/{cid}")

    def stream_chat(self, body, cancel: threading.Event | None = None):
        r = self.req("POST", "/api/chat/stream", body=body, stream=True,
                     timeout=(10, 300), retries=0)
        r.encoding = "utf-8"
        data_lines: list[str] = []
        try:
            for raw in r.iter_lines(decode_unicode=True):
                if cancel is not None and cancel.is_set():
                    break
                if raw is None:
                    continue
                line = str(raw)
                if line == "":
                    if not data_lines:
                        continue
                    payload = "\n".join(data_lines).strip()
                    data_lines.clear()
                    if payload == "[DONE]":
                        break
                    try:
                        event = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(event, dict):
                        yield event
                    continue
                if line.startswith(":"):
                    continue  # SSE comment / heartbeat.
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            if data_lines:
                payload = "\n".join(data_lines).strip()
                if payload and payload != "[DONE]":
                    try:
                        event = json.loads(payload)
                        if isinstance(event, dict):
                            yield event
                    except ValueError:
                        pass
        finally:
            r.close()
            session = getattr(r, "_rama_request_session", None)
            if session is not None:
                session.close()



def http_upload_all(api: API, cid: str, entries: list, workers: int = 3,
                    progress=None, cancel_event=None) -> dict:
    """Upload with bounded in-flight work and return per-file backend IDs."""
    total = len(entries)
    details: list[dict] = []

    def one(path: Path) -> dict:
        if cancel_event is not None and cancel_event.is_set():
            return {"file": str(path), "status": "cancelled", "reason": ""}
        try:
            response = api.upload(cid, path)
            return {"file": str(path), "status": "queued", "reason": "uploaded",
                    "document_id": response.get("document_id"),
                    "job_id": response.get("job_id"),
                    "ingestion": response.get("ingestion") or response.get("ingest_status")}
        except Exception as exc:
            return {"file": str(path), "status": "error", "reason": str(exc)}

    iterator = iter(entries)
    concurrency = max(1, workers)
    futures = set()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for _ in range(concurrency):
            if cancel_event is not None and cancel_event.is_set():
                break
            try:
                path, _rel = next(iterator)
            except StopIteration:
                break
            futures.add(pool.submit(one, path))
        while futures:
            done, futures = wait(futures, return_when=FIRST_COMPLETED)
            for future in done:
                d = future.result()
                details.append(d)
                if progress:
                    progress(len(details), total, Path(d["file"]).name)
            while len(futures) < concurrency and not (cancel_event and cancel_event.is_set()):
                try:
                    path, _rel = next(iterator)
                except StopIteration:
                    break
                futures.add(pool.submit(one, path))
        if cancel_event is not None and cancel_event.is_set():
            for path, _rel in iterator:
                details.append({"file": str(path), "status": "cancelled", "reason": ""})
                if progress:
                    progress(len(details), total, Path(path).name)
    return {"inserted": sum(d["status"] == "queued" for d in details),
            "skipped": 0, "errors": sum(d["status"] == "error" for d in details),
            "total": total, "details": details}


def api_delete_many(api: API, ids: list[str], progress=None, cancel_event=None) -> dict:
    deleted, errors = 0, []
    for i, did in enumerate(ids):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            api.delete_document(did)
            deleted += 1
        except ApiError as exc:
            errors.append(f"{did}: {exc}")
        if progress:
            progress(i + 1, len(ids), did)
    return {"deleted": deleted, "errors": errors}


# ───────────────────────────── file scanning ─────────────────────────────

def scan_files(roots: Iterable[Path], exclude: Iterable[str] = (),
               max_bytes: int | None = None, progress=None,
               cancel_event=None, include_tree: bool = True) -> dict:
    """Walk files/folders and classify each candidate (ok / excluded / too_large / ...)."""
    pats = [p.strip().lower() for p in exclude if p and p.strip()]
    out: list[dict] = []
    folders: set[Path] = set()
    seen: set[Path] = set()
    visited = 0
    last_report = time.monotonic()

    def report(path: str = "", force: bool = False) -> None:
        nonlocal last_report
        if progress is None:
            return
        now = time.monotonic()
        if force or visited % 128 == 0 or now - last_report >= 0.2:
            progress(visited, 0, path)
            last_report = now

    def excluded(name: str, rel: str) -> bool:
        return any(fnmatch.fnmatch(name.lower(), p) or fnmatch.fnmatch(rel.lower(), p) for p in pats)

    def add(p: Path, rel: str) -> None:
        try:
            rp = p.resolve()
            size = rp.stat().st_size
        except OSError:
            return
        if rp in seen:
            return
        seen.add(rp)
        ext = rp.suffix.lower()
        if excluded(rp.name, rel):
            status = "excluded"
        elif ext not in SUPPORTED:
            status = "unsupported"
        elif size == 0:
            status = "empty"
        elif max_bytes and size > max_bytes:
            status = "too_large"
        else:
            status = "ok"
        out.append({"path": rp, "rel": rel, "size": size, "ext": ext.lstrip("."), "status": status})

    for root in roots:
        if cancel_event is not None and cancel_event.is_set():
            break
        root = Path(root).expanduser()
        if root.is_file():
            visited += 1
            add(root, root.name)
            report(root.name)
        elif root.is_dir():
            pending_dirs = [root]
            folders.add(root.resolve())
            while pending_dirs and not (cancel_event and cancel_event.is_set()):
                directory = pending_dirs.pop()
                try:
                    with os.scandir(directory) as children:
                        for child in children:
                            if cancel_event is not None and cancel_event.is_set():
                                break
                            visited += 1
                            name = child.name
                            if name.startswith("."):
                                report(name)
                                continue
                            try:
                                if child.is_dir(follow_symlinks=False):
                                    if name not in SKIP_DIRS:
                                        child_dir = Path(child.path)
                                        pending_dirs.append(child_dir)
                                        folders.add(child_dir.resolve())
                                elif child.is_file(follow_symlinks=False):
                                    path = Path(child.path)
                                    add(path, str(path.relative_to(root)))
                            except OSError:
                                pass
                            report(name)
                except OSError:
                    continue
    report("Scan complete", True)
    folders = sorted(folders, key=lambda p: (len(p.parts), str(p).lower()))
    if include_tree:
        report("Preparing folder browser", True)
    result = {"entries": out, "folders": folders}
    if include_tree:
        result["entries_by_path"] = {str(entry["path"]): entry for entry in out}
        result.update(build_ingest_tree(out, folders))
    return result


def build_ingest_tree(entries: list[dict], folders: Iterable[Path]) -> dict:
    """Index files and folders for lazy tree expansion without touching Qt."""
    folder_paths = {str(Path(folder).resolve()) for folder in folders}
    children: dict[str, list[tuple[str, Any]]] = {path: [] for path in folder_paths}
    roots = []
    for folder_path in folder_paths:
        folder = Path(folder_path)
        parent = str(folder.parent)
        if parent in folder_paths:
            children[parent].append(("folder", folder))
        else:
            roots.append(folder)

    loose_files = []
    stats = {path: [0, 0, 0] for path in folder_paths}
    for entry in entries:
        path = Path(entry["path"])
        parent = path.parent
        parent_key = str(parent)
        if parent_key in children:
            children[parent_key].append(("file", entry))
            stat = stats[parent_key]
            stat[0] += 1
            stat[1] += int(entry["size"])
            stat[2] += int(entry["status"] == "ok")
        else:
            loose_files.append(entry)

    for folder_path in sorted(folder_paths, key=lambda path: path.count(os.sep), reverse=True):
        parent_key = str(Path(folder_path).parent)
        if parent_key in stats:
            stats[parent_key][0] += stats[folder_path][0]
            stats[parent_key][1] += stats[folder_path][1]
            stats[parent_key][2] += stats[folder_path][2]

    for items in children.values():
        items.sort(key=lambda child: (child[0] != "folder",
                                      (child[1].name if child[0] == "folder"
                                       else child[1]["path"].name).lower()))
    roots.sort(key=lambda path: str(path).lower())
    loose_files.sort(key=lambda entry: str(entry["path"]).lower())
    return {"tree_children": children, "tree_roots": roots,
            "tree_loose_files": loose_files, "folder_stats": stats}


# ───────────────────────────── local data store ─────────────────────────────

JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS sydney_jobs (
    job_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE, kind TEXT NOT NULL,
    payload TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3, priority INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL, updated_at REAL NOT NULL, lease_until REAL,
    heartbeat_at REAL, result TEXT, error TEXT, stage TEXT, progress REAL,
    cancel_requested INTEGER NOT NULL DEFAULT 0);
"""


class DataStore:
    def __init__(self, root: Path | str):
        self.root = Path(root).expanduser()
        self.jobs_db = self.root / "sydney_jobs.sqlite3"
        self.knowledge_db = self.root / "knowledge.sqlite3"

    # ── connections
    def path(self, which: str) -> Path:
        return self.jobs_db if which == "jobs" else self.knowledge_db

    def exists(self, which: str) -> bool:
        return self.path(which).is_file()

    def available(self) -> bool:
        return self.exists("jobs") or self.exists("knowledge")

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        c = sqlite3.connect(str(path), timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        return c

    @contextmanager
    def db(self, which: str, write: bool = False):
        path = self.path(which)
        if not path.is_file():
            raise FileNotFoundError(f"{which} database not found: {path}")
        conn = self._connect(path)
        if not write:
            conn.execute("PRAGMA query_only=ON")
        try:
            yield conn
            if write:
                conn.commit()
        except Exception:
            if write:
                conn.rollback()
            raise
        finally:
            conn.close()

    def columns(self, which: str, table: str) -> list[str]:
        try:
            with self.db(which) as c:
                return [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]
        except DB_ERRORS:
            return []

    @staticmethod
    def _pick(cols: list[str], candidates: tuple[str, ...]) -> str | None:
        return next((c for c in candidates if c in cols), None)

    # ── jobs
    def jobs(self, limit: int = 1000, status: str | None = None, **_) -> list[dict]:
        if not self.exists("jobs"):
            return []
        sql, args = "SELECT * FROM sydney_jobs", []
        if status:
            sql += " WHERE status=?"
            args.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        try:
            with self.db("jobs") as c:
                rows = [dict(r) for r in c.execute(sql, args)]
        except DB_ERRORS:
            return []
        out = []
        for r in rows:
            payload = parse_json(r.get("payload"))
            payload = payload if isinstance(payload, dict) else {}
            out.append({
                "job_id": r.get("job_id"), "kind": r.get("kind"), "status": r.get("status") or "",
                "stage": r.get("stage"), "progress": r.get("progress"),
                "attempts": r.get("attempts"), "max_attempts": r.get("max_attempts"),
                "error": r.get("error"), "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"), "lease_until": r.get("lease_until"),
                "cancel_requested": bool(r.get("cancel_requested")),
                "filename": payload.get("filename") or payload.get("name") or "",
                "collection_id": payload.get("collection_id") or "",
                "document_id": payload.get("document_id") or "",
                "payload": payload, "result": parse_json(r.get("result")),
            })
        return out

    def job_counts(self) -> dict:
        counts = {"queued": 0, "running": 0, "succeeded": 0, "failed": 0, "cancelled": 0}
        if not self.exists("jobs"):
            return counts
        try:
            with self.db("jobs") as c:
                for status, n in c.execute("SELECT status, COUNT(*) FROM sydney_jobs GROUP BY status"):
                    counts[str(status)] = int(n)
        except DB_ERRORS:
            pass
        return counts

    def throughput(self, hours: int = 24) -> list[int]:
        buckets = [0] * hours
        if not self.exists("jobs"):
            return buckets
        start = int(time.time() // 3600) - hours + 1
        try:
            with self.db("jobs") as c:
                for b, n in c.execute(
                        "SELECT CAST(updated_at/3600 AS INTEGER), COUNT(*) FROM sydney_jobs "
                        "WHERE status='succeeded' AND updated_at>=? GROUP BY 1", (start * 3600,)):
                    idx = int(b) - start
                    if 0 <= idx < hours:
                        buckets[idx] = int(n)
        except DB_ERRORS:
            pass
        return buckets

    def stale_count(self) -> int:
        if not self.exists("jobs"):
            return 0
        try:
            with self.db("jobs") as c:
                return int(c.execute("SELECT COUNT(*) FROM sydney_jobs WHERE status='running' "
                                     "AND lease_until IS NOT NULL AND lease_until<?",
                                     (time.time(),)).fetchone()[0])
        except DB_ERRORS:
            return 0

    def cancel_many(self, ids: list[str]) -> dict:
        res = {"cancelled": 0, "cancel_requested": 0, "unchanged": 0}
        now = time.time()
        with self.db("jobs", write=True) as c:
            for jid in ids:
                row = c.execute("SELECT status FROM sydney_jobs WHERE job_id=?", (jid,)).fetchone()
                if not row:
                    continue
                if row["status"] == "queued":
                    c.execute("UPDATE sydney_jobs SET status='cancelled', updated_at=? "
                              "WHERE job_id=? AND status='queued'", (now, jid))
                    res["cancelled"] += 1
                elif row["status"] == "running":
                    c.execute("UPDATE sydney_jobs SET cancel_requested=1, updated_at=? "
                              "WHERE job_id=? AND status='running'", (now, jid))
                    res["cancel_requested"] += 1
                else:
                    res["unchanged"] += 1
        return res

    def retry_many(self, ids: list[str]) -> dict:
        res = {"retried": 0, "unchanged": 0}
        with self.db("jobs", write=True) as c:
            for jid in ids:
                cur = c.execute(
                    "UPDATE sydney_jobs SET status='queued', attempts=0, error=NULL, "
                    "cancel_requested=0, lease_until=NULL, updated_at=? "
                    "WHERE job_id=? AND status IN ('failed','cancelled')", (time.time(), jid))
                res["retried" if cur.rowcount else "unchanged"] += 1
        return res

    def retry_failed(self) -> dict:
        with self.db("jobs", write=True) as c:
            n = c.execute(
                "UPDATE sydney_jobs SET status='queued', attempts=0, error=NULL, "
                "cancel_requested=0, lease_until=NULL, updated_at=? WHERE status='failed'",
                (time.time(),)).rowcount
        return {"retried": n}

    def cancel_queued(self) -> dict:
        with self.db("jobs", write=True) as c:
            n = c.execute("UPDATE sydney_jobs SET status='cancelled', updated_at=? "
                          "WHERE status='queued'", (time.time(),)).rowcount
        return {"cancelled": n}

    def purge_finished(self, days: int = 30) -> dict:
        cutoff = time.time() - days * 86400
        with self.db("jobs", write=True) as c:
            n = c.execute("DELETE FROM sydney_jobs WHERE status IN ('succeeded','cancelled') "
                          "AND updated_at<?", (cutoff,)).rowcount
        return {"purged": n, "older_than_days": days}

    def recover_stale(self) -> dict:
        with self.db("jobs", write=True) as c:
            n = c.execute("UPDATE sydney_jobs SET status='queued', lease_until=NULL, updated_at=? "
                          "WHERE status='running' AND lease_until IS NOT NULL AND lease_until<?",
                          (time.time(), time.time())).rowcount
        return {"recovered": n}

    # ── knowledge (read side, used for offline mode and diagnostics)
    def stats(self) -> dict:
        out = {"collections": 0, "documents": 0, "chunks": 0,
               "bytes": 0, "failed_documents": 0}
        if not self.exists("knowledge"):
            return out
        queries = {
            "collections": "SELECT COUNT(*) FROM collections",
            "documents": "SELECT COUNT(*) FROM documents",
            "chunks": "SELECT COUNT(*) FROM chunks",
            "bytes": "SELECT COALESCE(SUM(bytes),0) FROM documents",
            "failed_documents": "SELECT COUNT(*) FROM documents WHERE status='failed'",
        }
        try:
            with self.db("knowledge") as c:
                for key, sql in queries.items():
                    try:
                        out[key] = int(c.execute(sql).fetchone()[0] or 0)
                    except sqlite3.Error:
                        pass
        except DB_ERRORS:
            pass
        return out

    def collections(self) -> list[dict]:
        if not self.exists("knowledge"):
            return []
        try:
            with self.db("knowledge") as c:
                rows = c.execute(
                    "SELECT c.*, "
                    "(SELECT COUNT(*) FROM documents d WHERE d.collection_id=c.collection_id) AS documents, "
                    "(SELECT COUNT(*) FROM chunks k WHERE k.collection_id=c.collection_id) AS chunks, "
                    "(SELECT COALESCE(SUM(d.bytes),0) FROM documents d WHERE d.collection_id=c.collection_id) AS bytes "
                    "FROM collections c ORDER BY c.created_at").fetchall()
        except DB_ERRORS:
            return []
        out = []
        for r in rows:
            d = dict(r)
            d["scope"] = "personal" if d.get("owner_id") else "global"
            out.append(d)
        return out

    def local_documents(self, cid: str, limit: int | None = None,
                        offset: int = 0) -> list[dict]:
        try:
            with self.db("knowledge") as c:
                sql = ("SELECT d.*, (SELECT COUNT(*) FROM chunks k WHERE k.document_id=d.document_id) AS chunks "
                       "FROM documents d WHERE d.collection_id=? ORDER BY d.created_at DESC")
                args: tuple = (cid,)
                if limit is not None:
                    sql += " LIMIT ? OFFSET ?"
                    args += (max(1, int(limit)), max(0, int(offset)))
                rows = c.execute(sql, args).fetchall()
        except DB_ERRORS:
            return []
        return [dict(r) for r in rows]

    def local_chunks(self, document_id: str, limit: int = 300) -> list[dict]:
        cols = self.columns("knowledge", "chunks")
        text = self._pick(cols, ("text", "content", "chunk_text", "body"))
        if not text:
            return []
        order = self._pick(cols, ("chunk_index", "idx", "position", "ordinal", "seq")) or "rowid"
        try:
            with self.db("knowledge") as c:
                rows = c.execute(f'SELECT "{text}" AS t FROM chunks WHERE document_id=? '
                                 f'ORDER BY "{order}" LIMIT ?', (document_id, limit)).fetchall()
        except DB_ERRORS:
            return []
        return [{"n": i + 1, "text": r["t"] or ""} for i, r in enumerate(rows)]

    def local_search(self, query: str, cid: str | None = None, limit: int = 8) -> list[dict]:
        cols = self.columns("knowledge", "chunks")
        text = self._pick(cols, ("text", "content", "chunk_text", "body"))
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1][:8]
        if not text or not terms:
            return []
        where = " AND ".join(f"lower(k.\"{text}\") LIKE ? ESCAPE '!'" for _ in terms)
        args: list[Any] = ["%" + t.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
                           for t in terms]
        if cid:
            where += " AND k.collection_id=?"
            args.append(cid)
        args.append(max(50, limit * 6))
        try:
            with self.db("knowledge") as c:
                rows = c.execute(
                    f'SELECT k.document_id AS document_id, k."{text}" AS t, d.name AS name '
                    f"FROM chunks k LEFT JOIN documents d ON d.document_id=k.document_id "
                    f"WHERE {where} LIMIT ?", args).fetchall()
        except DB_ERRORS:
            return []
        scored = []
        for r in rows:
            body = r["t"] or ""
            low = body.lower()
            scored.append({"score": float(sum(low.count(t) for t in terms)),
                           "document_name": r["name"] or "", "document_id": r["document_id"],
                           "title": r["name"] or "Chunk", "text": body})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:limit]

    # ── ingest: direct durable enqueue
    def enqueue(self, files: list, collection_id: str, user_id: str | None = None,
                retry: bool = False, dedupe: bool = True, progress=None, cancel_event=None) -> dict:
        if not (self.exists("jobs") and self.exists("knowledge")):
            raise FileNotFoundError(f"Jobs or knowledge database not found under {self.root}")
        stats: dict[str, Any] = {"inserted": 0, "skipped": 0, "errors": 0,
                                 "total": len(files), "details": []}
        jobs = self._connect(self.jobs_db)
        knowledge = self._connect(self.knowledge_db)
        try:
            jobs.executescript(JOB_SCHEMA)
            for i, (path, rel) in enumerate(files):
                if cancel_event is not None and cancel_event.is_set():
                    break
                if progress:
                    progress(i, len(files), path.name)
                detail = {"file": str(path), "status": "error", "reason": ""}
                stats["details"].append(detail)
                try:
                    st = path.stat()
                    digest = sha256_file(path, cancel_event)
                    if digest is None:
                        detail["status"] = "cancelled"
                        break
                    did = "master_" + hashlib.sha256(str(path).encode()).hexdigest()[:12]
                    idem = f"sydney.parse_document:{did}:{st.st_mtime_ns}:{st.st_size}"
                    existing = jobs.execute("SELECT status FROM sydney_jobs WHERE idempotency_key=?",
                                            (idem,)).fetchone()
                    if existing and (existing["status"] in {"queued", "running", "succeeded"} or not retry):
                        detail.update(status="skipped", reason=f"job already {existing['status']}")
                        stats["skipped"] += 1
                        continue
                    row = knowledge.execute("SELECT status, sha256 FROM documents WHERE document_id=?",
                                            (did,)).fetchone()
                    if row and row["status"] == "ready" and row["sha256"] == digest:
                        detail.update(status="skipped", reason="unchanged since last ingest")
                        stats["skipped"] += 1
                        continue
                    if dedupe:
                        dup = knowledge.execute(
                            "SELECT name FROM documents WHERE collection_id=? AND sha256=? "
                            "AND status='ready' AND document_id<>? LIMIT 1",
                            (collection_id, digest, did)).fetchone()
                        if dup:
                            detail.update(status="skipped", reason=f"duplicate of “{dup['name']}”")
                            stats["skipped"] += 1
                            continue
                    if existing:
                        jobs.execute("DELETE FROM sydney_jobs WHERE idempotency_key=?", (idem,))
                    with knowledge:
                        knowledge.execute("DELETE FROM chunks WHERE document_id=?", (did,))
                        knowledge.execute("DELETE FROM documents WHERE document_id=?", (did,))
                        knowledge.execute(
                            "INSERT INTO documents(document_id,collection_id,name,kind,sha256,bytes,"
                            "status,created_at,created_by) VALUES (?,?,?,?,?,?,?,?,?)",
                            (did, collection_id, path.name[:255], path.suffix.lstrip(".").lower(),
                             digest, st.st_size, "processing", time.time(), user_id))
                    payload = {"target": "knowledge", "collection_id": collection_id,
                               "document_id": did, "file_path": str(path), "filename": path.name,
                               "user_id": user_id, "delete_after": False, "source_relpath": rel}
                    now = time.time()
                    with jobs:
                        jobs.execute(
                            "INSERT INTO sydney_jobs(job_id,idempotency_key,kind,payload,status,"
                            "attempts,max_attempts,priority,created_at,updated_at) "
                            "VALUES (?,?,?,?,'queued',0,3,0,?,?)",
                            (str(uuid.uuid4()), idem, "sydney.parse_document", json.dumps(payload), now, now))
                    detail.update(status="queued", reason="")
                    stats["inserted"] += 1
                except Exception as exc:
                    log.exception("enqueue failed for %s", path)
                    try:
                        jobs.rollback()
                    except sqlite3.Error:
                        pass
                    detail["reason"] = str(exc)
                    stats["errors"] += 1
        finally:
            jobs.close()
            knowledge.close()
        if progress:
            progress(len(files), len(files), "")
        return stats

    # ── maintenance
    def integrity(self) -> dict:
        out = {}
        for label in ("knowledge", "jobs"):
            path = self.path(label)
            if not path.is_file():
                out[label] = {"ok": False, "detail": "database missing"}
                continue
            try:
                with self.db(label) as c:
                    result = c.execute("PRAGMA integrity_check").fetchone()[0]
                out[label] = {"ok": result == "ok", "detail": result, "size": human_size(path.stat().st_size)}
            except DB_ERRORS as exc:
                out[label] = {"ok": False, "detail": str(exc)}
        return out

    def vacuum(self) -> dict:
        out = {}
        for label in ("knowledge", "jobs"):
            path = self.path(label)
            if not path.is_file():
                continue
            before = path.stat().st_size
            conn = sqlite3.connect(str(path), timeout=60, isolation_level=None)
            try:
                conn.execute("VACUUM")
            finally:
                conn.close()
            out[label] = {"before": human_size(before), "after": human_size(path.stat().st_size)}
        return out

    def optimize(self) -> dict:
        out = {}
        for label in ("knowledge", "jobs"):
            if not self.exists(label):
                continue
            with self.db(label, write=True) as c:
                c.execute("PRAGMA optimize")
                row = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            out[label] = {"wal_checkpoint": list(row) if row else None}
        return out

    def backup(self, destination: Path | str, keep: int = 10) -> dict:
        destination = Path(destination).expanduser()
        destination.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        written = []
        for label in ("knowledge", "jobs"):
            path = self.path(label)
            if not path.is_file():
                continue
            target = destination / f"{label}_{stamp}.sqlite3"
            src, dst = self._connect(path), sqlite3.connect(str(target))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            chk = sqlite3.connect(str(target))
            try:
                verified = chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            finally:
                chk.close()
            written.append({"file": str(target), "size": human_size(target.stat().st_size),
                            "verified": verified})
            for stale in sorted(destination.glob(f"{label}_*.sqlite3"))[: -max(1, keep)]:
                stale.unlink(missing_ok=True)
        return {"files": written, "destination": str(destination), "kept_per_store": keep}

    def orphans(self) -> dict:
        if not self.exists("knowledge"):
            return {"orphan_documents": 0, "orphan_chunks": 0}
        with self.db("knowledge") as c:
            docs = c.execute("SELECT COUNT(*) FROM documents d WHERE NOT EXISTS "
                             "(SELECT 1 FROM collections c WHERE c.collection_id=d.collection_id)").fetchone()[0]
            chunks = c.execute("SELECT COUNT(*) FROM chunks k WHERE NOT EXISTS "
                               "(SELECT 1 FROM documents d WHERE d.document_id=k.document_id)").fetchone()[0]
        return {"orphan_documents": int(docs), "orphan_chunks": int(chunks)}

    def cleanup(self) -> dict:
        if not self.exists("knowledge"):
            return {"documents": 0, "chunks": 0}
        with self.db("knowledge", write=True) as c:
            docs = c.execute("DELETE FROM documents WHERE NOT EXISTS "
                             "(SELECT 1 FROM collections c WHERE c.collection_id=documents.collection_id)").rowcount
            chunks = c.execute("DELETE FROM chunks WHERE NOT EXISTS "
                               "(SELECT 1 FROM documents d WHERE d.document_id=chunks.document_id)").rowcount
        return {"documents": docs, "chunks": chunks}

    def duplicates(self) -> list[dict]:
        if not self.exists("knowledge"):
            return []
        try:
            with self.db("knowledge") as c:
                rows = c.execute(
                    "SELECT collection_id, sha256, COUNT(*) AS copies, GROUP_CONCAT(name, ' | ') AS names "
                    "FROM documents WHERE sha256 IS NOT NULL GROUP BY collection_id, sha256 "
                    "HAVING copies>1 ORDER BY copies DESC LIMIT 200").fetchall()
        except DB_ERRORS:
            return []
        return [dict(r) for r in rows]

    def health_report(self) -> dict:
        return {"integrity": self.integrity(), "orphans": self.orphans(),
                "stale_jobs": self.stale_count(), "duplicate_groups": len(self.duplicates()),
                "job_counts": self.job_counts(), "stats": self.stats()}

    def manifest(self, destination: Path | str) -> Path:
        destination = Path(destination).expanduser()
        payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
                   "data_root": str(self.root), "stats": self.stats(),
                   "collections": self.collections(), "jobs": self.jobs(1000)}
        destination.write_text(json.dumps(payload, indent=2, default=str), "utf-8")
        return destination

    def inventory_csv(self, destination: Path | str) -> dict:
        destination = Path(destination).expanduser()
        with self.db("knowledge") as c:
            rows = c.execute(
                "SELECT d.document_id, c.name AS collection, d.name, d.kind, d.status, d.bytes, d.sha256, "
                "d.created_at, (SELECT COUNT(*) FROM chunks k WHERE k.document_id=d.document_id) AS chunks "
                "FROM documents d LEFT JOIN collections c ON c.collection_id=d.collection_id "
                "ORDER BY c.name, d.name").fetchall()
        with destination.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["document_id", "collection", "name", "kind", "status", "bytes",
                        "sha256", "created_at", "chunks"])
            for r in rows:
                w.writerow(list(r))
        return {"rows": len(rows), "file": str(destination)}

    # ── SQL console (read-only)
    def schema(self) -> list[dict]:
        out = []
        for label in ("knowledge", "jobs"):
            if not self.exists(label):
                continue
            try:
                with self.db(label) as c:
                    tables = [r[0] for r in c.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
                    for t in tables:
                        try:
                            n = c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                        except sqlite3.Error:
                            n = None
                        cols = [r["name"] for r in c.execute(f'PRAGMA table_info("{t}")')]
                        out.append({"db": label, "table": t, "rows": n, "columns": cols})
            except DB_ERRORS:
                continue
        return out

    def sql(self, which: str, query: str, limit: int = 1000) -> dict:
        q = query.strip().rstrip(";").strip()
        if not re.match(r"(?is)^(select|with|pragma|explain)\b", q):
            raise ValueError("Only read-only SELECT / WITH / PRAGMA / EXPLAIN statements are allowed.")
        if q.lower().startswith("pragma") and "=" in q:
            raise ValueError("Setting PRAGMAs is not allowed in the read-only console.")
        t0 = time.perf_counter()
        with self.db(which) as c:
            cur = c.execute(q)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(limit + 1)
        return {"columns": cols, "rows": [list(r) for r in rows[:limit]],
                "truncated": len(rows) > limit,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000)}

# ───────────────────────────── task runtime ─────────────────────────────

class Task(QObject):
    """Background job whose callbacks always run on the GUI thread."""
    result = Signal(object)
    error = Signal(str)
    progress = Signal(int, int, str)
    ev = Signal(object)
    finished = Signal()

    def __init__(self, fn, args, kwargs, on_result=None, on_error=None,
                 on_progress=None, on_event=None, on_done=None, long=False):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.on_result, self.on_error, self.on_progress = on_result, on_error, on_progress
        self.on_event, self.on_done = on_event, on_done
        self.long = long
        self.is_done = False
        self.cancel_event = threading.Event()
        try:
            params = inspect.signature(fn).parameters
        except (TypeError, ValueError):
            params = {}
        var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        self._inject = {n for n in ("cancel_event", "progress", "emit") if var_kw or n in params}
        self.result.connect(self._r)
        self.error.connect(self._e)
        self.progress.connect(self._p)
        self.ev.connect(self._ev)
        self.finished.connect(self._f)

    def cancel(self) -> None:
        self.cancel_event.set()

    @staticmethod
    def _call(cb, *a) -> None:
        if cb:
            try:
                cb(*a)
            except Exception:
                log.exception("task callback failed")

    @Slot(object)
    def _r(self, v):
        self._call(self.on_result, v)

    @Slot(str)
    def _e(self, m):
        self._call(self.on_error, m)

    @Slot(int, int, str)
    def _p(self, a, b, c):
        self._call(self.on_progress, a, b, c)

    @Slot(object)
    def _ev(self, v):
        self._call(self.on_event, v)

    @Slot()
    def _f(self):
        self.is_done = True
        self._call(self.on_done)

    def execute(self) -> None:  # runs on a pool thread
        try:
            kw = dict(self.kwargs)
            if "cancel_event" in self._inject:
                kw["cancel_event"] = self.cancel_event
            if "progress" in self._inject:
                kw["progress"] = self.progress.emit
            if "emit" in self._inject:
                kw["emit"] = self.ev.emit
            result = self.fn(*self.args, **kw)
        except Exception as exc:
            log.error("task %s failed\n%s", getattr(self.fn, "__name__", self.fn), traceback.format_exc())
            self.error.emit(str(exc) or exc.__class__.__name__)
        else:
            self.result.emit(result)
        finally:
            self.finished.emit()


class _Runnable(QRunnable):
    def __init__(self, task: Task):
        super().__init__()
        self.task = task

    def run(self) -> None:
        self.task.execute()


# ───────────────────────────── reusable widgets ─────────────────────────────

def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def set_badge(label: QLabel, text: str, kind: str = "info") -> None:
    label.setText(text)
    label.setProperty("badge", kind)
    repolish(label)


def btn(text, slot=None, kind="", tip=None, checkable=False) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if tip:
        b.setToolTip(tip)
    b.setCheckable(checkable)
    if slot:
        (b.toggled if checkable else b.clicked).connect(slot)
    return b


def make_card(title=None, margins=(16, 14, 16, 14), spacing=8):
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    if title:
        t = QLabel(title)
        t.setObjectName("SectionTitle")
        lay.addWidget(t)
    return f, lay


def header(title: str, subtitle: str):
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(8)
    text = QVBoxLayout()
    text.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("PageTitle")
    s = QLabel(subtitle)
    s.setObjectName("PageSubtitle")
    text.addWidget(t)
    text.addWidget(s)
    lay.addLayout(text)
    actions = QHBoxLayout()
    actions.setContentsMargins(0, 0, 0, 0)
    actions.setSpacing(8)
    actions.addStretch(1)
    lay.addLayout(actions)
    return w, actions


class NumItem(QTableWidgetItem):
    def __lt__(self, other):
        a, b = self.data(Qt.UserRole + 1), other.data(Qt.UserRole + 1)
        if a is not None and b is not None:
            try:
                return float(a) < float(b)
            except (TypeError, ValueError):
                pass
        return super().__lt__(other)


def make_item(text, sort=None, color=None, bold=False, tip=None, right=False) -> NumItem:
    it = NumItem(str(text))
    if sort is not None:
        it.setData(Qt.UserRole + 1, sort)
    if color:
        it.setForeground(QColor(color))
    if bold:
        f = it.font()
        f.setBold(True)
        it.setFont(f)
    if tip:
        it.setToolTip(tip)
    if right:
        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return it


def status_item(status, label=None) -> NumItem:
    key = str(status or "").lower()
    text = label or STATUS_LABELS.get(key) or (key.replace("_", " ").title() if key else "—")
    # Inherit the active Rashell palette so status rows remain legible across themes.
    return make_item(text, bold=True)


class DataTable(QTableWidget):
    """Sortable, filterable table that keeps selection/scroll across refreshes."""

    def __init__(self, headers, key=None, sortable=True, widths=(), on_drop=None, multi=True):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(list(headers))
        self.key_fn = key
        self._on_drop = on_drop
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideRight)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection if multi
                              else QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        hh = self.horizontalHeader()
        hh.setStretchLastSection(True)
        hh.setHighlightSections(False)
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for i, w in enumerate(widths):
            self.setColumnWidth(i, w)
        self.setSortingEnabled(sortable)
        hh.setSortIndicator(-1, Qt.AscendingOrder)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        if on_drop:
            self.setAcceptDrops(True)

    def set_rows(self, rows, build) -> None:
        keep = {self.key_fn(r) for r in self.selected_rows()} if self.key_fn else set()
        vbar = self.verticalScrollBar().value()
        sorting = self.isSortingEnabled()
        self.setSortingEnabled(False)
        self.setUpdatesEnabled(False)
        self.clearSelection()
        self.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, cell in enumerate(build(row)):
                if not isinstance(cell, QTableWidgetItem):
                    cell = make_item(cell)
                if j == 0:
                    cell.setData(Qt.UserRole, row)
                self.setItem(i, j, cell)
        if sorting:
            self.setSortingEnabled(True)
        if keep:
            sm = self.selectionModel()
            flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
            for r in range(self.rowCount()):
                it = self.item(r, 0)
                if it and self.key_fn(it.data(Qt.UserRole)) in keep:
                    sm.select(self.model().index(r, 0), flags)
        self.verticalScrollBar().setValue(vbar)
        self.setUpdatesEnabled(True)

    def append_rows(self, rows, build) -> None:
        """Append a small page of rows without rebuilding the existing table."""
        if not rows:
            return
        sorting = self.isSortingEnabled()
        self.setSortingEnabled(False)
        self.setUpdatesEnabled(False)
        start = self.rowCount()
        self.setRowCount(start + len(rows))
        for i, row in enumerate(rows, start):
            for j, cell in enumerate(build(row)):
                if not isinstance(cell, QTableWidgetItem):
                    cell = make_item(cell)
                if j == 0:
                    cell.setData(Qt.ItemDataRole.UserRole, row)
                self.setItem(i, j, cell)
        self.setSortingEnabled(sorting)
        self.setUpdatesEnabled(True)

    def selected_rows(self) -> list:
        rows = sorted({i.row() for i in self.selectedItems()})
        return [self.item(r, 0).data(Qt.UserRole) for r in rows if self.item(r, 0)]

    def current_row(self):
        rows = self.selected_rows()
        return rows[0] if rows else None

    def all_rows(self) -> list:
        return [self.item(r, 0).data(Qt.UserRole) for r in range(self.rowCount()) if self.item(r, 0)]

    def apply_filter(self, text="", column=None, predicate=None) -> int:
        needle = (text or "").lower().strip()
        shown = 0
        for r in range(self.rowCount()):
            hide = False
            if needle:
                cols = [column] if column is not None else range(self.columnCount())
                hide = not any(needle in (self.item(r, c).text().lower() if self.item(r, c) else "")
                               for c in cols)
            if not hide and predicate is not None:
                it = self.item(r, 0)
                hide = not predicate(it.data(Qt.UserRole)) if it else False
            self.setRowHidden(r, hide)
            shown += 0 if hide else 1
        return shown

    def copy_selection(self) -> None:
        rows = sorted({i.row() for i in self.selectedItems()})
        lines = ["\t".join((self.item(r, c).text() if self.item(r, c) else "")
                           for c in range(self.columnCount())) for r in rows]
        QGuiApplication.clipboard().setText("\n".join(lines))

    def export_csv(self, path: str) -> int:
        heads = [self.horizontalHeaderItem(c).text() if self.horizontalHeaderItem(c) else ""
                 for c in range(self.columnCount())]
        n = 0
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(heads)
            for r in range(self.rowCount()):
                if self.isRowHidden(r):
                    continue
                w.writerow([self.item(r, c).text() if self.item(r, c) else ""
                            for c in range(self.columnCount())])
                n += 1
        return n

    def export_dialog(self, default="export.csv") -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", default, "CSV (*.csv)")
        if path:
            n = self.export_csv(path)
            QApplication.activeWindow().statusBar().showMessage(f"Exported {n} rows → {path}", 6000) \
                if hasattr(QApplication.activeWindow(), "statusBar") else None

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Copy):
            self.copy_selection()
            return
        super().keyPressEvent(e)

    def _menu(self, pos) -> None:
        m = QMenu(self)
        a_cell = m.addAction("Copy cell")
        a_row = m.addAction("Copy row(s)")
        m.addSeparator()
        a_csv = m.addAction("Export visible rows to CSV…")
        act = m.exec(self.viewport().mapToGlobal(pos))
        if act == a_cell:
            it = self.itemAt(pos)
            if it:
                QGuiApplication.clipboard().setText(it.text())
        elif act == a_row:
            self.copy_selection()
        elif act == a_csv:
            self.export_dialog()

    def dragEnterEvent(self, e):
        if self._on_drop and e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._on_drop and e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        if self._on_drop and e.mimeData().hasUrls():
            self._on_drop([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])
            e.acceptProposedAction()
        else:
            super().dropEvent(e)


class StatCard(QFrame):
    def __init__(self, label: str, accent: str):
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(2)
        self.value = QLabel("—")
        self.value.setObjectName("StatValue")
        self.value.setStyleSheet(f"color:{accent};")
        name = QLabel(label.upper())
        name.setObjectName("StatLabel")
        self.hint = QLabel("")
        self.hint.setObjectName("Tiny")
        lay.addWidget(self.value)
        lay.addWidget(name)
        lay.addWidget(self.hint)

    def set(self, value, hint="") -> None:
        self.value.setText(str(value))
        self.hint.setText(hint)


class Sparkline(QWidget):
    def __init__(self, color="#5b7cfa"):
        super().__init__()
        self.values: list[float] = []
        self.color = QColor(color)
        self.setMinimumHeight(70)

    def set_values(self, values) -> None:
        self.values = list(values)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        vals = self.values
        if len(vals) < 2 or max(vals) <= 0:
            p.setPen(QColor("#3a465c"))
            p.drawText(self.rect(), Qt.AlignCenter, "No completed jobs in this window")
            return
        r = self.rect().adjusted(2, 8, -2, -6)
        top, n = max(vals), len(vals)
        pts = [QPointF(r.left() + i * r.width() / (n - 1), r.bottom() - (v / top) * r.height())
               for i, v in enumerate(vals)]
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        fill = QPainterPath(path)
        fill.lineTo(r.right(), r.bottom())
        fill.lineTo(r.left(), r.bottom())
        fill.closeSubpath()
        grad = QLinearGradient(0, r.top(), 0, r.bottom())
        c1, c2 = QColor(self.color), QColor(self.color)
        c1.setAlpha(110)
        c2.setAlpha(0)
        grad.setColorAt(0, c1)
        grad.setColorAt(1, c2)
        p.fillPath(fill, QBrush(grad))
        p.setPen(QPen(self.color, 2))
        p.drawPath(path)
        p.setPen(QColor("#5f6b80"))
        p.drawText(QPointF(r.left() + 2, r.top() + 2), f"peak {int(top)}/h")


class StackedBar(QWidget):
    def __init__(self):
        super().__init__()
        self.segments: list[tuple[str, int, str]] = []
        self.setMinimumHeight(44)

    def set_segments(self, segs) -> None:
        self.segments = list(segs)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(0, 0, self.width(), 12)
        clip = QPainterPath()
        clip.addRoundedRect(bar, 6, 6)
        p.setClipPath(clip)
        p.fillRect(bar, QColor("#0c111a"))
        total = sum(v for _, v, _ in self.segments)
        x = 0.0
        if total > 0:
            for _, v, color in self.segments:
                if v <= 0:
                    continue
                w = self.width() * v / total
                p.fillRect(QRectF(x, 0, w, 12), QColor(color))
                x += w
        p.setClipping(False)
        fm, x, y = p.fontMetrics(), 0, 20
        for label, v, color in self.segments:
            text = f"{label} {v:,}"
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QRectF(x, y + 4, 8, 8))
            p.setPen(QColor("#aab4c5"))
            p.drawText(QPointF(x + 13, y + 13), text)
            x += fm.horizontalAdvance(text) + 30


class BarList(QWidget):
    def __init__(self, color="#5b7cfa"):
        super().__init__()
        self.items: list[tuple[str, int]] = []
        self.color = QColor(color)
        self.setMinimumHeight(60)

    def set_items(self, items) -> None:
        self.items = list(items)
        self.setMinimumHeight(max(60, 28 * len(self.items)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.items:
            p.setPen(QColor("#3a465c"))
            p.drawText(self.rect(), Qt.AlignCenter, "No data")
            return
        top = max(v for _, v in self.items) or 1
        fm = p.fontMetrics()
        label_w = min(160, self.width() // 3)
        for i, (label, value) in enumerate(self.items):
            y = i * 28
            p.setPen(QColor("#aab4c5"))
            p.drawText(QRectF(0, y, label_w - 8, 22), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(label, Qt.ElideRight, label_w - 8))
            val = f"{value:,}"
            vw = fm.horizontalAdvance(val) + 8
            track = QRectF(label_w, y + 6, max(10, self.width() - label_w - vw), 10)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#0c111a"))
            p.drawRoundedRect(track, 5, 5)
            p.setBrush(self.color)
            p.drawRoundedRect(QRectF(track.left(), track.top(),
                                     max(4, track.width() * value / top), track.height()), 5, 5)
            p.setPen(QColor("#dbe2ef"))
            p.drawText(QRectF(self.width() - vw, y, vw, 22), Qt.AlignVCenter | Qt.AlignRight, val)


class AlertList(QWidget):
    COLORS = {"ok": "#4ade80", "warn": "#fbbf24", "err": "#fb7185", "info": "#60a5fa"}

    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(7)

    def set_alerts(self, alerts) -> None:
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for kind, text in alerts:
            lab = QLabel(f'<span style="color:{self.COLORS.get(kind, "#94a3b8")}">●</span>'
                         f"&nbsp; {html.escape(text)}")
            lab.setWordWrap(True)
            self.lay.addWidget(lab)
        self.lay.addStretch()


class DropZone(QFrame):
    def __init__(self, on_files):
        super().__init__()
        self.on_files = on_files
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(96)
        lay = QHBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        icon = QLabel("⇪")
        icon.setStyleSheet("font-size:32px;color:#5b7cfa;")
        col = QVBoxLayout()
        title = QLabel("Drop files or folders here")
        title.setStyleSheet("font-size:15px;font-weight:750;")
        sub = QLabel("PDF · DOCX · Markdown · text · HTML · CSV · JSON · EPUB · XLSX — folders are scanned recursively")
        sub.setObjectName("Muted")
        col.addWidget(title)
        col.addWidget(sub)
        lay.addWidget(icon)
        lay.addSpacing(12)
        lay.addLayout(col)

    def _active(self, on: bool) -> None:
        self.setProperty("dragActive", on)
        repolish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            self._active(True)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._active(False)

    def dropEvent(self, e):
        self._active(False)
        self.on_files([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()])
        e.acceptProposedAction()


class JsonDialog(QDialog):
    def __init__(self, parent, title, data):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 540)
        lay = QVBoxLayout(self)
        edit = QPlainTextEdit()
        edit.setObjectName("Mono")
        edit.setReadOnly(True)
        edit.setPlainText(data if isinstance(data, str)
                          else json.dumps(data, indent=2, default=str, ensure_ascii=False))
        lay.addWidget(edit, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn("Copy", lambda: QGuiApplication.clipboard().setText(edit.toPlainText())))
        row.addWidget(btn("Close", self.accept, "Primary"))
        lay.addLayout(row)


class CollectionDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("New collection")
        self.resize(460, 280)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(8)
        lay.addWidget(QLabel("Name"))
        self.name = QLineEdit()
        lay.addWidget(self.name)
        lay.addWidget(QLabel("Description (optional)"))
        self.desc = QPlainTextEdit()
        lay.addWidget(self.desc, 1)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn("Cancel", self.reject, "Ghost"))
        row.addWidget(btn("Create", self._ok, "Primary"))
        lay.addLayout(row)

    def _ok(self) -> None:
        if self.name.text().strip():
            self.accept()

    def values(self):
        return self.name.text().strip(), self.desc.toPlainText().strip()


def fill_collection_combo(combo: QComboBox, collections: list, with_all=True, as_dict=False) -> None:
    cur = combo.currentData()
    cur_id = cur.get("collection_id") if isinstance(cur, dict) else cur
    combo.blockSignals(True)
    combo.clear()
    if with_all:
        combo.addItem("All collections", None)
    for c in collections:
        combo.addItem(c.get("name", "Untitled"), c if as_dict else c.get("collection_id"))
    if cur_id is not None:
        for i in range(combo.count()):
            d = combo.itemData(i)
            if (d.get("collection_id") if isinstance(d, dict) else d) == cur_id:
                combo.setCurrentIndex(i)
                break
    combo.blockSignals(False)


class Page(QWidget):
    title = ""
    subtitle = ""
    auto_every = 0.0  # multiple of refresh_seconds; 0 disables auto-refresh

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self._loading = False
        # Every page scrolls: content lives in a resizable widget inside a
        # scroll area, so tall pages (Settings, Logs, SQL) never squeeze.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.root = QVBoxLayout(body)
        self.root.setContentsMargins(26, 22, 26, 22)
        self.root.setSpacing(14)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)
        head, self.actions = header(self.title, self.subtitle)
        self.root.addWidget(head)
        self.timer = None
        if self.auto_every:
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            ctx.settings_changed.connect(self._retime)
            self._retime()

    def _retime(self) -> None:
        if self.timer:
            self.timer.start(max(1000, int(self.ctx.cfg.refresh_seconds * 1000 * self.auto_every)))

    def _tick(self) -> None:
        if self.isVisible() and self.ctx.cfg.auto_refresh and not self._loading:
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        pass

    def action(self, text, slot, kind="", tip=None) -> QPushButton:
        b = btn(text, slot, kind, tip)
        self.actions.addWidget(b)
        return b

    def fetch(self, fn, *args, on_result=None, on_error=None, **kw) -> None:
        """Guarded background load: one at a time per page, failures are logged not toasted."""
        if self._loading:
            return
        self._loading = True

        def done():
            self._loading = False

        self.ctx.run(fn, *args, on_result=on_result, on_done=done,
                     on_error=on_error or (lambda e: log.warning("%s refresh failed: %s", self.title, e)), **kw)


# ───────────────────────────── Dashboard ─────────────────────────────

class Dashboard(Page):
    title = "Command Center"
    subtitle = "Live health, corpus scale, and pipeline activity across Rama."
    auto_every = 1.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.action("Refresh", self.refresh)
        self.action("Respawn all", self.respawn_all, "Danger",
                    "Restart the Rama backend and rerank service")

        hero = QFrame()
        hero.setObjectName("Hero")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(20, 16, 20, 16)
        left = QVBoxLayout()
        self.health = QLabel("Connecting to Rama…")
        self.health.setStyleSheet("font-size:17px;font-weight:750;")
        self.health_sub = QLabel("Checking backend and local stores.")
        self.health_sub.setObjectName("Muted")
        left.addWidget(self.health)
        left.addWidget(self.health_sub)
        hl.addLayout(left)
        hl.addStretch()
        self.store_badge = QLabel()
        self.badge = QLabel()
        set_badge(self.store_badge, "LOCAL STORE …", "info")
        set_badge(self.badge, "CHECKING", "warn")
        hl.addWidget(self.store_badge)
        hl.addWidget(self.badge)
        self.root.addWidget(hero)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards: dict[str, StatCard] = {}
        for i, (key, label, color) in enumerate([
            ("collections", "Collections", "#8b9cff"), ("documents", "Documents", "#60a5fa"),
            ("chunks", "Indexed chunks", "#4ade80"),
            ("storage", "Corpus size", "#38bdf8"), ("active", "Jobs active", "#fbbf24"),
            ("failed", "Failed jobs", "#fb7185"), ("faildocs", "Failed documents", "#f97316"),
        ]):
            c = StatCard(label, color)
            self.cards[key] = c
            grid.addWidget(c, i // 4, i % 4)
        self.root.addLayout(grid)

        row1 = QHBoxLayout()
        row1.setSpacing(12)
        tp, tl = make_card("Pipeline throughput · last 24 h")
        self.spark = Sparkline()
        self.status_bar = StackedBar()
        tl.addWidget(self.spark)
        tl.addWidget(self.status_bar)
        cb, cl = make_card("Largest collections")
        self.bars = BarList("#8b9cff")
        cl.addWidget(self.bars)
        cl.addStretch()
        row1.addWidget(tp, 3)
        row1.addWidget(cb, 2)
        self.root.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(12)
        ac, al = make_card("Attention")
        self.alerts = AlertList()
        al.addWidget(self.alerts)
        rc, rl = make_card("Recent pipeline jobs")
        self.jobs_table = DataTable(["FILE", "STAGE", "STATUS", "PROGRESS", "UPDATED"],
                                    key=lambda j: j["job_id"], widths=[260, 120, 100, 130])
        rl.addWidget(self.jobs_table)
        row2.addWidget(ac, 2)
        row2.addWidget(rc, 3)
        self.root.addLayout(row2, 1)

    def refresh(self) -> None:
        self.fetch(self.collect, on_result=self.apply)

    def respawn_all(self) -> None:
        if not self.ctx.confirm("Respawn all",
                                "Restart the Rama backend and rerank service? "
                                "In-flight requests will drop; ingestion resumes automatically."):
            return
        self.ctx.audit("dashboard.respawn_all")
        root = Path(__file__).resolve().parents[2]

        def do() -> str:
            notes = []
            r = subprocess.run(["launchctl", "kickstart", "-k",
                                f"gui/{os.getuid()}/com.rama.backend"],
                               capture_output=True, text=True, timeout=30)
            notes.append("backend restarted" if r.returncode == 0
                         else f"backend kickstart failed: {(r.stderr or r.stdout).strip()[:160]}")
            r = subprocess.run(["sh", str(root / "rama-intelligence" / "rms" / "sidecars" / "start_sidecars.sh")],
                               capture_output=True, text=True, timeout=180, cwd=str(root))
            tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
            notes.append("sidecars ok" if r.returncode == 0
                         else f"sidecars failed: {(tail[-1] if tail else 'unknown')[:160]}")
            return " · ".join(notes)

        self.ctx.run(do, on_result=lambda msg: (self.ctx.notify(msg), self.refresh()))

    def collect(self, **_) -> dict:
        api, data = self.ctx.api, self.ctx.data
        out: dict[str, Any] = {"api": False, "auth": False, "latency": None, "error": ""}
        api_stats, api_cols = {}, []
        try:
            h = api.health()
            out["api"], out["latency"] = True, h.get("latency_ms")
            api_cols = api.collections()
            out["auth"] = True
            api_stats = api.stats()
        except Exception as exc:
            out["error"] = str(exc)
        if out["auth"]:
            try:
                t = api.tasks(limit=50)
                out["counts"] = {k: int((t.get("counts") or {}).get(k, 0))
                                 for k in ("queued", "running", "succeeded", "failed", "cancelled")}
                out["jobs"] = [task_row_to_job(x) for x in (t.get("tasks") or [])[:12]]
                out["remote_jobs"] = True
            except ApiError:
                pass
        local = data.stats()
        out["stats"] = {**local, **(api_stats if isinstance(api_stats, dict) else {})}
        out["collections"] = api_cols or data.collections()
        if "counts" not in out:
            out["counts"] = data.job_counts()
            out["jobs"] = data.jobs(12)
        out["throughput"] = data.throughput(24)
        out["orphans"] = data.orphans() if data.exists("knowledge") else {}
        out["stale"] = data.stale_count()
        out["local"] = data.available()
        return out

    def apply(self, d: dict) -> None:
        ok_api, ok_auth = d["api"], d["auth"]
        user = (self.ctx.api.user or {}).get("username", "guest")
        if ok_api and ok_auth:
            self.health.setText("Rama backend online")
            self.health_sub.setText(f"{self.ctx.api.base_url} · {user} · {d['latency']} ms")
            set_badge(self.badge, "ONLINE", "ok")
        elif ok_api:
            self.health.setText("Backend reachable — not signed in")
            self.health_sub.setText(f"{self.ctx.api.base_url} · sign in from Settings to unlock live data")
            set_badge(self.badge, "SIGNED OUT", "warn")
        else:
            self.health.setText("Backend unreachable — offline mode")
            self.health_sub.setText(f"Reading local stores from {self.ctx.cfg.data_path}")
            set_badge(self.badge, "OFFLINE", "err")
        set_badge(self.store_badge, "LOCAL STORE OK" if d["local"] else "NO LOCAL STORE",
                  "info" if d["local"] else "warn")

        s, cols, counts = d["stats"], d["collections"], d["counts"]
        chunks = to_int(s.get("chunks"))
        self.cards["collections"].set(s.get("collections") or len(cols))
        self.cards["documents"].set(f"{to_int(s.get('documents')):,}")
        self.cards["chunks"].set(f"{chunks:,}")
        self.cards["storage"].set(human_size(s.get("bytes")))
        self.cards["active"].set(counts.get("queued", 0) + counts.get("running", 0),
                                 f"{counts.get('running', 0)} running")
        self.cards["failed"].set(counts.get("failed", 0))
        self.cards["faildocs"].set(to_int(s.get("failed_documents")))

        self.spark.set_values(d["throughput"])
        self.status_bar.set_segments([
            ("queued", counts.get("queued", 0), "#fbbf24"), ("running", counts.get("running", 0), "#60a5fa"),
            ("done", counts.get("succeeded", 0), "#4ade80"), ("failed", counts.get("failed", 0), "#fb7185"),
            ("cancelled", counts.get("cancelled", 0), "#94a3b8")])
        top = sorted(cols, key=lambda c: to_int(c.get("chunks")) or to_int(c.get("documents")), reverse=True)[:6]
        self.bars.set_items([(c.get("name", "Untitled"),
                              to_int(c.get("chunks")) or to_int(c.get("documents"))) for c in top])

        alerts = []
        if not ok_api:
            alerts.append(("err", f"Backend unreachable. {clip(d['error'], 120)}"))
        elif not ok_auth:
            alerts.append(("warn", "Not signed in — live collections and search are unavailable."))
        if not d["local"]:
            if ok_api and ok_auth:
                alerts.append(("info", "Job queue runs on the Rama backend (sydney_jobs); local store not needed."))
            else:
                alerts.append(("info", f"No local stores in {self.ctx.cfg.data_path}; queue tools are disabled."))
        if counts.get("failed"):
            alerts.append(("warn", f"{counts['failed']} failed job(s) — open Jobs to retry."))
        if to_int(s.get("failed_documents")):
            alerts.append(("warn", f"{s['failed_documents']} document(s) failed processing."))
        orphans = d["orphans"]
        if orphans and (orphans.get("orphan_documents") or orphans.get("orphan_chunks")):
            alerts.append(("warn", f"Orphans: {orphans['orphan_documents']} docs, {orphans['orphan_chunks']} chunks."))
        if d["stale"]:
            alerts.append(("warn", f"{d['stale']} running job(s) have expired leases — recover them in Maintenance."))
        if not alerts:
            alerts.append(("ok", "All systems nominal."))
        self.alerts.set_alerts(alerts)

        self.jobs_table.set_rows(d["jobs"], lambda j: [
            j["filename"] or j["kind"], str(j["stage"] or "—"), status_item(j["status"]),
            bar_text(j["progress"], 8), fmt_ts(j["updated_at"] or j["created_at"])])


# ───────────────────────────── Library ─────────────────────────────

class Library(Page):
    title = "Knowledge Library"
    subtitle = "Collections, documents, chunks and embeddings — live API with an offline local-store fallback."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.current: dict | None = None
        self.offline = False
        self._token = 0
        self._docs_offset = 0
        self._docs_total = 0
        self._docs_has_more = False
        self._docs_loading = False
        self._rendered_docs: list[dict] = []
        self._docs_batch_size = 100
        self.action("New collection", self.new_collection)
        self.action("Export inventory", lambda: self.docs.export_dialog("inventory.csv"))
        self.action("Upload documents", self.upload, "Primary")

        split = QSplitter(Qt.Horizontal)
        left, ll = make_card("Collections", (12, 12, 12, 12))
        self.source_badge = QLabel()
        set_badge(self.source_badge, "…", "info")
        ll.addWidget(self.source_badge, 0, Qt.AlignLeft)
        self.col_filter = QLineEdit()
        self.col_filter.setPlaceholderText("Filter collections…")
        self.col_filter.textChanged.connect(self.filter_collections)
        ll.addWidget(self.col_filter)
        self.collections = QListWidget()
        self.collections.currentItemChanged.connect(self._collection_changed)
        ll.addWidget(self.collections, 1)
        split.addWidget(left)

        right, rl = make_card(None, (12, 12, 12, 12))
        top = QHBoxLayout()
        self.doc_title = QLabel("Select a collection")
        self.doc_title.setObjectName("SectionTitle")
        self.doc_meta = QLabel("")
        self.doc_meta.setObjectName("Muted")
        top.addWidget(self.doc_title)
        top.addStretch()
        top.addWidget(self.doc_meta)
        rl.addLayout(top)
        frow = QHBoxLayout()
        self.doc_filter = QLineEdit()
        self.doc_filter.setPlaceholderText("Filter documents…  (drop files here to upload)")
        self.doc_filter.textChanged.connect(self.apply_doc_filter)
        self.status_filter = QComboBox()
        self.status_filter.addItems(["All statuses", "Ready", "Processing", "Failed"])
        self.status_filter.currentTextChanged.connect(self.apply_doc_filter)
        frow.addWidget(self.doc_filter, 1)
        frow.addWidget(self.status_filter)
        rl.addLayout(frow)

        paging = QHBoxLayout()
        self.docs_page_meta = QLabel("Showing 0 documents")
        self.docs_page_meta.setObjectName("Muted")
        paging.addWidget(self.docs_page_meta)
        paging.addStretch()
        self.docs_batch = QComboBox()
        self.docs_batch.addItem("100 per batch", 100)
        self.docs_batch.addItem("250 per batch", 250)
        self.docs_batch.addItem("500 per batch", 500)
        self.docs_batch.currentIndexChanged.connect(self._batch_size_changed)
        paging.addWidget(self.docs_batch)
        self.view_more = btn("View 100 more", self._view_more_documents, "Ghost")
        self.view_more.hide()
        paging.addWidget(self.view_more)
        rl.addLayout(paging)

        vsplit = QSplitter(Qt.Vertical)
        self.docs = DataTable(["NAME", "KIND", "STATUS", "CHUNKS", "SIZE", "ADDED"],
                              key=lambda d: d.get("document_id"), widths=[320, 70, 100, 80, 90],
                              on_drop=self.upload_paths)
        self.docs.itemSelectionChanged.connect(self.docs_selected)
        vsplit.addWidget(self.docs)
        tabs = QTabWidget()
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Select a document to preview extracted text…")
        self.chunks = DataTable(["#", "CHARS", "TEXT"], widths=[50, 70], multi=False)
        self.chunks.itemDoubleClicked.connect(self.show_chunk)
        self.details = QPlainTextEdit()
        self.details.setObjectName("Mono")
        self.details.setReadOnly(True)
        tabs.addTab(self.preview, "Preview")
        tabs.addTab(self.chunks, "Chunks (local store)")
        tabs.addTab(self.details, "Details")
        vsplit.addWidget(tabs)
        vsplit.setSizes([360, 300])
        rl.addWidget(vsplit, 1)

        row = QHBoxLayout()
        row.addWidget(btn("Delete selected documents", self.delete_documents, "Danger"))
        row.addWidget(btn("Delete collection", self.delete_collection, "Danger"))
        row.addStretch()
        rl.addLayout(row)
        split.addWidget(right)
        split.setSizes([300, 900])
        self.root.addWidget(split, 1)

    # ── collections
    def refresh(self) -> None:
        self.ctx.run(self.ctx.collections_any, True, on_result=self._fill_collections,
                     on_error=lambda e: log.warning("library refresh failed: %s", e))

    def _fill_collections(self, res) -> None:
        cols, source = res
        self.offline = source == "local"
        set_badge(self.source_badge, "LOCAL STORE · OFFLINE" if self.offline else "LIVE API",
                  "warn" if self.offline else "ok")
        keep = self.current.get("collection_id") if self.current else None
        self.collections.blockSignals(True)
        self.collections.clear()
        for c in cols:
            item = QListWidgetItem(f"{c.get('name', 'Untitled')}\n"
                                   f"{c.get('documents', 0)} docs · {c.get('chunks', 0)} chunks")
            item.setData(Qt.UserRole, c)
            self.collections.addItem(item)
            if keep and c.get("collection_id") == keep:
                self.collections.setCurrentItem(item)
        # A freshly opened Library should be usable immediately. If there is
        # no previously selected collection (or it was removed), select the
        # first available collection instead of leaving the document pane in
        # its empty "Select a collection" state.
        if self.collections.currentItem() is None and self.collections.count():
            self.collections.setCurrentRow(0)
        self.collections.blockSignals(False)
        self.filter_collections(self.col_filter.text())
        cur = self.collections.currentItem()
        if cur:
            self.current = cur.data(Qt.UserRole)
            self.load_docs()
        else:
            self.current = None
            self.docs.setRowCount(0)
            self.doc_title.setText("Select a collection")
            self.doc_meta.clear()
            self.docs_page_meta.setText("Showing 0 documents")

    def filter_collections(self, text="") -> None:
        needle = (text or "").lower()
        for i in range(self.collections.count()):
            it = self.collections.item(i)
            it.setHidden(bool(needle) and needle not in it.text().lower())

    def _collection_changed(self, current, _prev) -> None:
        if not current:
            return
        self.current = current.data(Qt.UserRole)
        self.doc_title.setText(self.current.get("name", "Collection"))
        self.load_docs()

    # ── documents
    def load_docs(self, reset: bool = True) -> None:
        if not self.current:
            return
        cid = self.current["collection_id"]
        if self._docs_loading:
            return
        if reset:
            self._docs_offset = 0
            self._rendered_docs.clear()
            self.docs.setRowCount(0)
            self._docs_has_more = False
        self._docs_loading = True
        offset = self._docs_offset
        batch = self._docs_batch_size
        total = int(self.current.get("documents", 0) or 0)
        self.view_more.setEnabled(False)
        self.ctx.run(self._load_docs, cid, batch, offset, total,
                     on_result=lambda result: self._fill_docs(result, batch, offset),
                     on_error=self._docs_load_failed)

    def _load_docs(self, cid, limit, offset, total, **_):
        def page(docs):
            # Older already-running backends ignore unknown pagination query
            # parameters and return the full list. Keep the UI paging usable
            # until the shared backend is restarted with the new route.
            if total and len(docs) == total and (offset > 0 or len(docs) > limit + 1):
                return docs[offset:offset + limit + 1]
            return docs
        if self.offline:
            docs = page(self.ctx.data.local_documents(cid, limit=limit + 1, offset=offset))
            return cid, docs, total or len(docs)
        try:
            docs = page(self.ctx.api.documents(cid, limit=limit + 1, offset=offset))
            return cid, docs, total or len(docs)
        except ApiError:
            docs = page(self.ctx.data.local_documents(cid, limit=limit + 1, offset=offset))
            return cid, docs, total or len(docs)

    def _docs_load_failed(self, error) -> None:
        self._docs_loading = False
        self.view_more.setEnabled(True)
        self.ctx.notify(str(error), True)

    def _fill_docs(self, res, batch, offset) -> None:
        self._docs_loading = False
        cid, docs, total = res
        if not self.current or cid != self.current["collection_id"]:
            return
        page = docs[:batch]
        self._rendered_docs.extend(page)
        self._docs_offset = offset + len(page)
        self._docs_total = max(int(total or 0), self._docs_offset)
        self._docs_has_more = len(docs) > batch
        build = lambda d: [
            d.get("name", ""), str(d.get("kind", "")), status_item(d.get("status", "")),
            make_item(to_int(d.get("chunks")), sort=to_int(d.get("chunks")), right=True),
            make_item(human_size(d.get("bytes")), sort=to_int(d.get("bytes")), right=True),
            fmt_ts(d.get("created_at"))]
        if offset == 0:
            self.docs.set_rows(page, build)
        else:
            self.docs.append_rows(page, build)
        self.apply_doc_filter()
        total_bytes = sum(to_int(d.get("bytes")) for d in self._rendered_docs)
        proc = sum(1 for d in self._rendered_docs if str(d.get("status")).lower() == "processing")
        failed = sum(1 for d in self._rendered_docs if str(d.get("status")).lower() == "failed")
        self.doc_meta.setText(f"{self._docs_total} docs · {human_size(total_bytes)} loaded"
                              + (f" · {proc} processing" if proc else "")
                              + (f" · {failed} failed" if failed else ""))
        self.docs_page_meta.setText(
            f"Showing {self._docs_offset:,} of {self._docs_total:,} documents")
        self.view_more.setText(f"View {min(batch, max(0, self._docs_total - self._docs_offset)):,} more")
        self.view_more.setVisible(self._docs_has_more)
        self.view_more.setEnabled(True)
        if proc:
            QTimer.singleShot(3000, lambda c=cid: self._poll(c))

    def _view_more_documents(self) -> None:
        if self._docs_has_more and not self._docs_loading:
            self.load_docs(reset=False)

    def _batch_size_changed(self, index: int) -> None:
        self._docs_batch_size = int(self.docs_batch.itemData(index) or 100)
        self.view_more.setText(f"View {self._docs_batch_size} more")
        if self.current:
            self.load_docs()

    def _poll(self, cid) -> None:
        if self.isVisible() and self.current and self.current["collection_id"] == cid:
            self.load_docs()

    def apply_doc_filter(self, *_) -> None:
        want = self.status_filter.currentText().lower()
        self.docs.apply_filter(self.doc_filter.text(), predicate=lambda d: want == "all statuses"
                               or str(d.get("status", "")).lower() == want)

    def docs_selected(self) -> None:
        rows = self.docs.selected_rows()
        if len(rows) != 1:
            return
        d = rows[0]
        self._token += 1
        self.preview.setPlainText("Loading preview…")
        self.details.setPlainText(json.dumps(d, indent=2, default=str))
        self.ctx.run(self._load_preview, d["document_id"], self._token, on_result=self._show_preview,
                     on_error=lambda e: self.preview.setPlainText(e))

    def _load_preview(self, did, token, **_):
        text, chunks = "", []
        if not self.offline:
            try:
                text = (self.ctx.api.preview(did) or {}).get("text", "")
            except ApiError:
                text = ""
        if self.ctx.data.exists("knowledge"):
            chunks = self.ctx.data.local_chunks(did, 400)
        if not text and chunks:
            text = "\n\n".join(c["text"] for c in chunks[:60])
        return token, text, chunks

    def _show_preview(self, res) -> None:
        token, text, chunks = res
        if token != self._token:
            return
        self.preview.setPlainText(text or "(no extracted text available)")
        self.chunks.set_rows(chunks, lambda c: [
            make_item(c["n"], sort=c["n"], right=True),
            make_item(len(c["text"]), sort=len(c["text"]), right=True), clip(c["text"], 240)])

    def show_chunk(self, item) -> None:
        row = self.chunks.item(item.row(), 0).data(Qt.UserRole)
        JsonDialog(self, f"Chunk #{row['n']}", row["text"]).exec()

    # ── actions
    def new_collection(self) -> None:
        dlg = CollectionDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, desc = dlg.values()
        self.ctx.audit("collection.create", name)
        self.ctx.run(self.ctx.api.create_collection, name, desc,
                     on_result=lambda _: (self.ctx.notify(f"Created “{name}”."), self.refresh()))

    def upload(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Upload documents", "", FILE_FILTER)
        if paths:
            self.upload_paths([Path(p) for p in paths])

    def upload_paths(self, paths) -> None:
        if not self.current:
            self.ctx.notify("Select a collection first.", True)
            return
        if self.offline:
            self.ctx.notify("Backend is offline — use Bulk Ingest → direct queue instead.", True)
            return
        scan = scan_files(paths, include_tree=False)
        files = [(e["path"], e["rel"]) for e in scan["entries"] if e["status"] == "ok"]
        if not files:
            self.ctx.notify("No supported files found.", True)
            return
        cid = self.current["collection_id"]
        self.ctx.audit("documents.upload", f"{len(files)} files → {cid}")
        self.ctx.run(http_upload_all, self.ctx.api, cid, files, 3, long=True,
                     on_progress=lambda a, b, n: self.ctx.status(f"Uploading {a}/{b} · {n}"),
                     on_result=lambda r: (self.ctx.notify(
                         f"Uploaded {r['inserted']} of {r['total']} file(s), {r['errors']} error(s)."),
                         self.load_docs()))

    def delete_documents(self) -> None:
        rows = self.docs.selected_rows()
        if not rows:
            return
        names = ", ".join(d.get("name", "") for d in rows[:3]) + ("…" if len(rows) > 3 else "")
        if not self.ctx.confirm("Delete documents", f"Delete {len(rows)} document(s) ({names}) and all their chunks?"):
            return
        ids = [d["document_id"] for d in rows]
        self.ctx.audit("documents.delete", f"{len(ids)} documents")
        self.ctx.run(api_delete_many, self.ctx.api, ids, long=True,
                     on_result=lambda r: (self.ctx.notify(f"Deleted {r['deleted']} document(s)."
                                                          + (f" {len(r['errors'])} failed." if r["errors"] else ""),
                                                          bool(r["errors"])), self.refresh()))

    def delete_collection(self) -> None:
        if not self.current:
            return
        c = self.current
        if not self.ctx.confirm_typed("Delete collection",
                                      f"This permanently deletes every document and chunk in “{c['name']}”.",
                                      c["name"]):
            return
        self.ctx.audit("collection.delete", c["name"])
        self.current = None
        self.ctx.run(self.ctx.api.delete_collection, c["collection_id"],
                     on_result=lambda _: (self.docs.setRowCount(0), self.refresh()))

# ───────────────────────────── Ingest ─────────────────────────────

class Ingest(Page):
    title = "Bulk Ingest"
    subtitle = ("Ready files are selected by default. Uncheck files or folders to leave them out; "
                "then upload and follow parsing/indexing status.")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.roots: list[Path] = []
        self.entries: list[dict] = []
        self._loaded_folders: list[Path] = []
        self._entries_by_path: dict[str, dict] = {}
        self._removed_paths: set[Path] = set()
        self.results: dict[str, tuple[str, str]] = {}
        self.task: Task | None = None
        self.scan_task: Task | None = None
        self._scan_token = 0
        self._render_token = 0
        self._render_rows: list[tuple[str, Any]] = []
        self._render_index = 0
        self._tree_items: dict[str, QTreeWidgetItem] = {}
        self._tree_children: dict[str, list[tuple[str, Any]]] = {}
        self._tree_roots: list[Path] = []
        self._tree_loose_files: list[dict] = []
        self._folder_stats: dict[str, list[int]] = {}
        self._filter_visible_files: set[str] | None = None
        self._filter_allowed_files: set[str] = set()
        self._filter_allowed_folders: set[str] = set()
        self._filter_visible_folders: set[str] = set()
        self._filter_full_folders: set[str] = set()
        self._filter_signature: tuple[str, str] | None = None
        self._expand_queue: list[dict] = []
        self._undo_entries: list[dict] | None = None
        self._undo_folders: list[Path] | None = None
        self._undo_roots: list[Path] | None = None
        self._undo_selection_overrides: dict[str, bool] | None = None
        self._summary_base = "No files selected"
        self._selection_overrides: dict[str, bool] = {}
        self._selection_guard = False
        self._collections_loaded = False
        self._pending_ingests: dict[str, dict] = {}
        self._status_poll_busy = False
        self.t0 = 0.0
        self.watch_dir: Path | None = None
        self.watch_seen: set = set()
        self.watch_prime = False
        self.watch_busy = False
        self.watch_upload_busy = False
        self.action("Add files", self.add_files)
        self.action("Add folder", self.add_folder)
        self.action("Clear", self.clear)

        self.root.addWidget(DropZone(self.add_paths))

        opts, g = make_card(None)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.collection = QComboBox()
        self.max_mb = QSpinBox()
        self.max_mb.setRange(0, 100000)
        self.max_mb.setSuffix(" MB")
        self.max_mb.setSpecialValueText("No limit")
        self.max_mb.setValue(ctx.cfg.ingest_max_mb)
        self.exclude = QLineEdit(ctx.cfg.ingest_exclude)
        self.exclude.setPlaceholderText("Exclude globs, comma-separated")
        self.exclude.editingFinished.connect(self.rescan)
        self.max_mb.editingFinished.connect(self.rescan)
        grid.addWidget(QLabel("Target collection"), 0, 0)
        grid.addWidget(self.collection, 0, 1)
        grid.addWidget(QLabel("Max file size"), 0, 2)
        grid.addWidget(self.max_mb, 0, 3)
        grid.addWidget(QLabel("Exclude"), 1, 0)
        grid.addWidget(self.exclude, 1, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        g.addLayout(grid)
        orow = QHBoxLayout()
        self.watch_btn = btn("Watch folder…", self.toggle_watch, tip="Auto-ingest new files from a folder",
                             checkable=True)
        orow.addStretch()
        orow.addWidget(self.watch_btn)
        g.addLayout(orow)
        self.root.addWidget(opts)

        fc, fl = make_card(None)
        browser_head = QHBoxLayout()
        self.summary = QLabel("No files selected")
        self.summary.setObjectName("SectionTitle")
        browser_head.addWidget(self.summary, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names or paths…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(300)
        browser_head.addWidget(self.search)
        fl.addLayout(browser_head)
        self.filter = QComboBox()
        self.filter.addItem("All items", "all")
        self.filter.addItem("Ready to ingest", "ok")
        self.filter.addItem("Filtered items", "filtered")
        self.filter.addItem("Upload or indexing issues", "issues")
        self.tree = QTreeWidget()
        self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["NAME / PATH", "ITEMS", "SIZE", "TYPE", "STATUS", "DETAIL"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setExpandsOnDoubleClick(True)
        self.tree.setColumnWidth(0, 400)
        self.tree.setColumnWidth(1, 70)
        self.tree.setColumnWidth(2, 90)
        self.tree.setColumnWidth(3, 75)
        self.tree.setColumnWidth(4, 100)
        self.tree.header().setStretchLastSection(True)
        self._folder_icon = self.style().standardIcon(QStyle.SP_DirIcon)
        self._file_icon = self.style().standardIcon(QStyle.SP_FileIcon)
        fl.addWidget(self.tree, 1)
        controls = QHBoxLayout()
        self.select_all_btn = btn("Include visible files", self.select_visible)
        self.remove_btn = btn("Remove from ingest", self.remove_selected)
        self.undo_btn = btn("Undo removal", self.undo_remove)
        self.undo_btn.setEnabled(False)
        controls.addWidget(self.filter)
        controls.addWidget(self.select_all_btn)
        controls.addWidget(self.remove_btn)
        controls.addWidget(self.undo_btn)
        controls.addWidget(btn("Export report", self.export_report))
        controls.addStretch()
        fl.addLayout(controls)
        self.root.addWidget(fc, 1)

        bottom = QHBoxLayout()
        self.progress = QProgressBar()
        bottom.addWidget(self.progress, 1)
        self.cancel_btn = btn("Cancel", self.cancel_ingest, "Danger")
        self.cancel_btn.setEnabled(False)
        self.start_btn = btn("Start ingest", self.run_ingest, "Primary")
        bottom.addWidget(self.cancel_btn)
        bottom.addWidget(self.start_btn)
        self.root.addLayout(bottom)

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._render_next_batch)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(120)
        self._filter_timer.timeout.connect(self.apply_tree_filter)
        self._expand_timer = QTimer(self)
        self._expand_timer.setSingleShot(True)
        self._expand_timer.setInterval(2)
        self._expand_timer.timeout.connect(self._expand_next_batch)
        self.ingest_status_timer = QTimer(self)
        self.ingest_status_timer.setInterval(2500)
        self.ingest_status_timer.timeout.connect(self.poll_ingest_status)

        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(10000)
        self.watch_timer.timeout.connect(self.watch_tick)
        self.search.textChanged.connect(lambda _text: self._filter_timer.start())
        self.filter.currentIndexChanged.connect(lambda _index: self._filter_timer.start())
        self.tree.itemExpanded.connect(self._expand_folder_item)
        self.tree.itemChanged.connect(self._tree_item_changed)
        self.collection.currentIndexChanged.connect(self._update_start_button)

    def refresh(self) -> None:
        self._collections_loaded = False
        if not self.collection.currentData():
            self.collection.setEnabled(False)
        self._update_start_button()
        self.ctx.fetch_collections(self._collections_loaded_result)
        self.ctx.run(self.ctx.api.formats, on_result=self._formats_loaded,
                     on_error=lambda error: log.info("using built-in file format list: %s", error))

    def _collections_loaded_result(self, collections, _source) -> None:
        collections = collections or []
        fill_collection_combo(self.collection, collections, False, True)
        if not collections:
            self.collection.addItem("No collections available · create one in Library", None)
            self.collection.setEnabled(False)
        else:
            self.collection.setEnabled(True)
            if self.collection.currentIndex() < 0 or self.collection.currentData() is None:
                self.collection.setCurrentIndex(0)
        self._collections_loaded = True
        self._update_start_button()

    def _formats_loaded(self, extensions) -> None:
        global FILE_FILTER
        if not isinstance(extensions, list) or not extensions:
            return
        normalized = {str(ext).lower() if str(ext).startswith(".") else f".{str(ext).lower()}"
                      for ext in extensions}
        SUPPORTED.clear()
        SUPPORTED.update(normalized)
        FILE_FILTER = "Documents (" + " ".join(f"*{ext}" for ext in sorted(SUPPORTED)) + ")"
        if self.roots:
            self.rescan()

    # ── scanning
    def opts(self):
        excl = [p for p in self.exclude.text().split(",") if p.strip()]
        mb = self.max_mb.value()
        self.ctx.cfg.ingest_exclude, self.ctx.cfg.ingest_max_mb = self.exclude.text(), mb
        return excl, (mb * 1048576 if mb else None)

    def add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", "", FILE_FILTER)
        self.add_paths([Path(p) for p in paths])

    def add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Add folder")
        if folder:
            self.add_paths([Path(folder)])

    def add_paths(self, paths) -> None:
        self._undo_entries = None
        self.undo_btn.setEnabled(False)
        for p in paths:
            if p not in self.roots:
                self.roots.append(p)
            resolved = p.resolve()
            self._removed_paths = {old for old in self._removed_paths
                                   if old != resolved and old not in resolved.parents
                                   and resolved not in old.parents}
        self.rescan()

    def rescan(self) -> None:
        if not self.roots:
            return self.set_entries([])
        if self.scan_task and not self.scan_task.is_done:
            self.scan_task.cancel()
        self._scan_error = None
        self._scan_token += 1
        token = self._scan_token
        excl, maxb = self.opts()
        self.start_btn.setEnabled(False)
        self.summary.setText("Scanning folder in background…")
        self.progress.setRange(0, 0)
        self.progress.setFormat("Scanning · 0 files visited")
        self.scan_task = self.ctx.run(
            scan_files, list(self.roots), excl, maxb,
            on_progress=lambda count, _total, name: self._scan_progress(token, count, name),
            on_result=lambda entries: self._scan_done(token, entries),
            on_error=lambda error: self._scan_failed(token, error),
            on_done=lambda: self._scan_finished(token))

    def _scan_progress(self, token: int, count: int, name: str) -> None:
        if token != self._scan_token:
            return
        self.progress.setRange(0, 0)
        suffix = f" · {name}" if name else ""
        self.progress.setFormat(f"Scanning · {count:,} files visited{suffix}")

    def _scan_done(self, token: int, result) -> None:
        if token == self._scan_token:
            entries = result.get("entries", [])
            self._loaded_folders = result.get("folders", [])
            entry_map = result.get("entries_by_path", {})
            if self._removed_paths:
                entries = [entry for entry in entries
                           if not any(Path(entry["path"]) == removed
                                      or removed in Path(entry["path"]).parents
                                      for removed in self._removed_paths)]
                self._loaded_folders = [Path(folder) for folder in self._loaded_folders
                                        if not any(Path(folder) == removed
                                                   or removed in Path(folder).parents
                                                   for removed in self._removed_paths)]
                entry_map = {str(entry["path"]): entry for entry in entries}
                result.update(build_ingest_tree(entries, self._loaded_folders))
            self._tree_children = result.get("tree_children", {})
            self._tree_roots = result.get("tree_roots", [])
            self._tree_loose_files = result.get("tree_loose_files", [])
            self._folder_stats = result.get("folder_stats", {})
            self.set_entries(entries, entry_map)

    def _scan_failed(self, token: int, error: str) -> None:
        if token != self._scan_token:
            return
        self._scan_error = error
        self.summary.setText(f"Folder scan failed: {error}")
        self._update_start_button()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)

    def _scan_finished(self, token: int) -> None:
        if token != self._scan_token:
            return
        if getattr(self, "_scan_error", None):
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.setFormat("Folder scan failed")
            self._update_start_button()
            return
        cancelled = bool(self.scan_task and self.scan_task.cancel_event.is_set())
        if cancelled:
            self.summary.setText(f"Scan cancelled · {len(self.entries):,} files found so far")
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.progress.setFormat("Folder scan cancelled" if cancelled else "Folder scan complete")

    def set_entries(self, entries, entry_map=None) -> None:
        self.entries = entries
        self._entries_by_path = entry_map or {str(entry["path"]): entry for entry in entries}
        self._filter_signature = None
        self.fill()

    def fill(self) -> None:
        self._render_token += 1
        self._render_timer.stop()
        self._render_index = 0
        self._expand_queue.clear()
        self._expand_timer.stop()
        self._tree_items.clear()
        self.tree.clear()
        self._refresh_summary_base()
        self._render_rows = [("folder", folder) for folder in self._tree_roots]
        self._render_rows.extend(("file", entry) for entry in self._tree_loose_files)
        self.progress.setRange(0, max(1, len(self._render_rows)))
        self.progress.setValue(0)
        self.progress.setFormat("Preparing folder view…")
        if self._render_rows:
            self._render_timer.start(0)
        else:
            self._finish_render()

    def _insert_tree_entry(self, entry, parent=None):
        path = Path(entry["path"])
        name = path.name
        status, detail = self.results.get(str(path), (entry["status"], ""))
        item = QTreeWidgetItem([name, "", human_size(entry["size"]), entry["ext"], status, detail])
        item.setData(0, Qt.UserRole, str(path))
        item.setData(0, Qt.UserRole + 1, entry["size"])
        flags = item.flags() | Qt.ItemIsSelectable | Qt.ItemIsEnabled
        if self._ready_for_ingest(entry):
            flags |= Qt.ItemIsUserCheckable
        item.setFlags(flags)
        self._selection_guard = True
        item.setCheckState(0, Qt.Checked if self._is_ingest_selected(entry) else Qt.Unchecked)
        self._selection_guard = False
        item.setIcon(0, self._file_icon)
        item.setToolTip(0, str(path))
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self._tree_items[str(path)] = item
        return item

    def _insert_tree_folder(self, path: Path, parent=None):
        key = str(path)
        stats = self._folder_stats.get(key, [0, 0, 0])
        item = QTreeWidgetItem([path.name or str(path), f"{stats[0]:,} files",
                                human_size(stats[1]), "Folder", "", key])
        item.setData(0, Qt.UserRole + 5, key)
        item.setData(0, Qt.UserRole + 1, stats[0])
        item.setData(0, Qt.UserRole + 2, stats[1])
        flags = item.flags()
        if stats[2] > 0:
            flags |= Qt.ItemIsUserCheckable
        item.setFlags(flags)
        self._selection_guard = True
        item.setCheckState(0, self._folder_selection_state(key))
        self._selection_guard = False
        item.setIcon(0, self._folder_icon)
        item.setToolTip(0, key)
        children = self._tree_children.get(key, [])
        item.setData(0, Qt.UserRole + 7, not bool(children))
        if children:
            placeholder = QTreeWidgetItem(["Expand to load contents…"])
            placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled)
            placeholder.setData(0, Qt.UserRole + 6, True)
            item.addChild(placeholder)
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self._tree_items[key] = item
        return item

    def _nearest_selection_override(self, path: Path, include_self=True):
        current = path if include_self else path.parent
        while True:
            value = self._selection_overrides.get(str(current))
            if value is not None:
                return value
            if current.parent == current:
                return True
            current = current.parent

    def _is_ingest_selected(self, entry) -> bool:
        if not self._ready_for_ingest(entry):
            return False
        return bool(self._nearest_selection_override(Path(entry["path"]).resolve()))

    def _folder_selection_state(self, path: str):
        stats = self._folder_stats.get(path, [0, 0, 0])
        if stats[2] <= 0:
            return Qt.Unchecked
        folder = Path(path)
        base = bool(self._nearest_selection_override(folder))
        for key, selected in self._selection_overrides.items():
            if key != path and folder in Path(key).parents and bool(selected) != base:
                return Qt.PartiallyChecked
        return Qt.Checked if base else Qt.Unchecked

    def _tree_item_changed(self, item, column):
        if self._selection_guard or column != 0:
            return
        state = item.checkState(0)
        if state == Qt.PartiallyChecked:
            return
        folder_path = item.data(0, Qt.UserRole + 5)
        file_path = item.data(0, Qt.UserRole)
        if folder_path:
            path = Path(str(folder_path))
            selected = state == Qt.Checked
            inherited = bool(self._nearest_selection_override(path, include_self=False))
            if selected == inherited:
                self._selection_overrides.pop(str(path), None)
            else:
                self._selection_overrides[str(path)] = selected
            for key in list(self._selection_overrides):
                if key != str(path) and path in Path(key).parents:
                    self._selection_overrides.pop(key, None)
            self._set_loaded_folder_selection(item, selected)
            self._update_parent_folder_checks(path.parent)
        elif file_path:
            path = Path(str(file_path))
            selected = state == Qt.Checked
            inherited = bool(self._nearest_selection_override(path, include_self=False))
            if selected == inherited:
                self._selection_overrides.pop(str(path), None)
            else:
                self._selection_overrides[str(path)] = selected
            self._update_parent_folder_checks(path.parent)
        self._refresh_summary_base()
        self.summary.setText(self._summary_text())
        self._update_start_button()

    def _set_ingest_result(self, path: str, status: str, reason: str) -> None:
        entry = self._entries_by_path.get(str(path))
        was_ready = self._ready_for_ingest(entry) if entry else False
        self.results[str(path)] = (status, reason)
        is_ready = self._ready_for_ingest(entry) if entry else False
        if entry and was_ready != is_ready:
            parent = Path(path).parent
            while str(parent) in self._folder_stats:
                stats = self._folder_stats[str(parent)]
                stats[2] = max(0, stats[2] + (1 if is_ready else -1))
                parent = parent.parent

    def _set_loaded_folder_selection(self, item, selected):
        self._selection_guard = True
        stack = [item]
        while stack:
            current = stack.pop()
            file_path = current.data(0, Qt.UserRole)
            folder_path = current.data(0, Qt.UserRole + 5)
            if file_path:
                entry = self._entries_by_path.get(str(file_path))
                checked = selected and bool(entry and self._ready_for_ingest(entry))
                current.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
            elif folder_path and self._folder_stats.get(str(folder_path), [0, 0, 0])[2] > 0:
                current.setCheckState(0, Qt.Checked if selected else Qt.Unchecked)
            stack.extend(current.child(i) for i in range(current.childCount())
                         if not current.child(i).data(0, Qt.UserRole + 6))
        self._selection_guard = False

    def _update_parent_folder_checks(self, path: Path):
        self._selection_guard = True
        while True:
            item = self._tree_items.get(str(path))
            if item is not None and item.data(0, Qt.UserRole + 5):
                item.setCheckState(0, self._folder_selection_state(str(path)))
            if path.parent == path:
                break
            path = path.parent
        self._selection_guard = False

    def _update_all_folder_checks(self):
        self._selection_guard = True
        for path, item in self._tree_items.items():
            if item.data(0, Qt.UserRole + 5):
                item.setCheckState(0, self._folder_selection_state(path))
        self._selection_guard = False

    def _expand_folder_item(self, item):
        folder_path = item.data(0, Qt.UserRole + 5)
        if not folder_path or item.data(0, Qt.UserRole + 7):
            return
        item.setData(0, Qt.UserRole + 7, True)
        item.takeChildren()
        records = self._tree_children.get(str(folder_path), [])
        self._expand_queue.append({"parent": item, "records": records, "index": 0})
        if not self._expand_timer.isActive():
            self._expand_timer.start()

    def _tree_record_visible(self, record, parent_path):
        kind, value = record
        if kind == "file":
            path = str(value["path"])
            return (self._filter_visible_files is None or path in self._filter_visible_files
                    or (self._path_has_full_match(parent_path)
                        and path in self._filter_allowed_files))
        key = str(value)
        return (self._filter_visible_files is None or key in self._filter_visible_folders
                or (self._path_has_full_match(parent_path)
                    and key in self._filter_allowed_folders))

    def _path_has_full_match(self, path):
        current = Path(path)
        while True:
            if str(current) in self._filter_full_folders:
                return True
            if current.parent == current:
                return False
            current = current.parent

    def _expand_next_batch(self):
        while self._expand_queue:
            batch = self._expand_queue[0]
            parent = batch["parent"]
            records = batch["records"]
            start = batch["index"]
            end = min(start + 100, len(records))
            self.tree.setUpdatesEnabled(False)
            for kind, value in records[start:end]:
                if not self._tree_record_visible((kind, value), str(parent.data(0, Qt.UserRole + 5))):
                    continue
                if kind == "folder":
                    child = self._insert_tree_folder(value, parent)
                else:
                    child = self._insert_tree_entry(value, parent)
                child.setHidden(not self._tree_matches(child, self.search.text().strip().lower(),
                                                       self.filter.currentData()))
            self.tree.setUpdatesEnabled(True)
            batch["index"] = end
            if end < len(records):
                self._expand_timer.start()
                return
            folder_path = parent.data(0, Qt.UserRole + 5)
            if folder_path:
                self._update_parent_folder_checks(Path(str(folder_path)))
            self._expand_queue.pop(0)
            if self._expand_queue:
                self._expand_timer.start()
            break

    def _render_next_batch(self) -> None:
        token = self._render_token
        end = min(self._render_index + 200, len(self._render_rows))
        for kind, item in self._render_rows[self._render_index:end]:
            if kind == "folder":
                self._insert_tree_folder(item)
            else:
                self._insert_tree_entry(item)
        self._render_index = end
        self.progress.setValue(end)
        self.progress.setFormat(f"Building folder view · {end:,} / {len(self._render_rows):,}")
        self.summary.setText(self._summary_text(rendered=end, total=len(self._render_rows)))
        if token == self._render_token and end < len(self._render_rows):
            self._render_timer.start(0)
        else:
            self._finish_render()

    def _tree_matches(self, item, query: str, mode: str) -> bool:
        if item.data(0, Qt.UserRole + 6):
            parent = item.parent()
            parent_path = parent.data(0, Qt.UserRole + 5) if parent else None
            if self._filter_visible_files is None:
                return True
            return bool(parent_path and (
                str(parent_path) in self._filter_visible_folders
                or self._path_has_full_match(str(parent_path))))
        file_path = item.data(0, Qt.UserRole)
        if file_path:
            entry = self._entries_by_path.get(file_path)
            if not entry:
                return False
            status = self.results.get(file_path, (entry["status"], ""))[0]
            if mode == "ok" and not self._ready_for_ingest(entry):
                return False
            if mode == "filtered" and self._ready_for_ingest(entry):
                return False
            if mode == "issues" and status not in {"error", "failed"}:
                return False
            return (self._filter_visible_files is None or file_path in self._filter_visible_files
                    or (self._path_has_full_match(str(Path(file_path).parent))
                        and file_path in self._filter_allowed_files))
        folder_path = item.data(0, Qt.UserRole + 5)
        if folder_path:
            return (self._filter_visible_files is None
                    or str(folder_path) in self._filter_visible_folders)
        return True

    def apply_tree_filter(self, *_):
        query = self.search.text().strip().lower()
        mode = self.filter.currentData()
        signature = (query, mode)
        if signature != self._filter_signature:
            previous_signature = self._filter_signature
            self._filter_signature = signature
            self._filter_visible_files = None if not query and mode == "all" else set()
            self._filter_allowed_files.clear()
            self._filter_allowed_folders.clear()
            self._filter_visible_folders.clear()
            self._filter_full_folders.clear()
            if query or mode != "all":
                folder_paths = set(self._tree_children)
                if mode == "all":
                    self._filter_allowed_folders.update(folder_paths)
                for entry in self.entries:
                    status = self.results.get(str(entry["path"]), (entry["status"], ""))[0]
                    if mode == "ok" and not self._ready_for_ingest(entry):
                        continue
                    if mode == "filtered" and self._ready_for_ingest(entry):
                        continue
                    if mode == "issues" and status not in {"error", "failed"}:
                        continue
                    path = str(entry["path"])
                    self._filter_allowed_files.add(path)
                    parent = Path(path).parent
                    while str(parent) in folder_paths:
                        self._filter_allowed_folders.add(str(parent))
                        parent = parent.parent
                    haystack = (path + " " + entry["path"].name + " " + status).lower()
                    if query and query not in haystack:
                        continue
                    self._filter_visible_files.add(path)
                    parent = Path(path).parent
                    while str(parent) in folder_paths:
                        self._filter_visible_folders.add(str(parent))
                        parent = parent.parent
                if query:
                    for folder_path in folder_paths:
                        if query in folder_path.lower() or query in Path(folder_path).name.lower():
                            self._filter_full_folders.add(folder_path)
                            current = Path(folder_path)
                            while str(current) in folder_paths:
                                self._filter_visible_folders.add(str(current))
                                current = current.parent
            # Rebuild only the small top level. Descendants remain lazy and are
            # filtered as each folder is opened.
            if previous_signature is not None and self._tree_items:
                self.fill()
                return
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            item.setHidden(not self._tree_matches(item, query, mode))
            stack.extend(item.child(i) for i in range(item.childCount()))

    def select_visible(self):
        self._selection_guard = True
        for path, item in self._tree_items.items():
            if item.data(0, Qt.UserRole + 5) or item.isHidden():
                continue
            entry = self._entries_by_path.get(path)
            if entry and self._ready_for_ingest(entry):
                item.setCheckState(0, Qt.Checked)
                inherited = bool(self._nearest_selection_override(Path(path), include_self=False))
                if inherited:
                    self._selection_overrides.pop(path, None)
                else:
                    self._selection_overrides[path] = True
        self._selection_guard = False
        self._update_all_folder_checks()
        self._refresh_summary_base()
        self.summary.setText(self._summary_text())
        self._update_start_button()

    def _ready_for_ingest(self, entry) -> bool:
        status = self.results.get(str(entry["path"]), (entry["status"], ""))[0]
        return entry["status"] == "ok" and status in {"ok", "error", "failed", "cancelled"}

    def _update_start_button(self, *_):
        ready = any(self._is_ingest_selected(entry) for entry in self.entries)
        scanning = bool(self.scan_task and not self.scan_task.is_done)
        rendering = bool(self._render_rows and self._render_index < len(self._render_rows))
        uploading = bool(self.task and not self.task.is_done)
        self.start_btn.setEnabled(bool(self.collection.currentData()) and self._collections_loaded and ready
                                  and not scanning and not rendering and not uploading)

    def export_report(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export ingestion report", "ingest_report.csv",
                                              "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(["path", "name", "type", "bytes", "status", "detail"])
            for entry in self.entries:
                status, detail = self.results.get(
                    str(entry["path"]), (entry["status"], ""))
                writer.writerow([str(entry["path"]), entry["path"].name, entry["ext"],
                                 entry["size"], status, detail])
        self.ctx.notify(f"Report saved to {path}.")

    def _refresh_summary_base(self):
        ready_count = selected_count = bytes_total = unsupported = 0
        for entry in self.entries:
            if self._ready_for_ingest(entry):
                ready_count += 1
                if self._is_ingest_selected(entry):
                    selected_count += 1
                    bytes_total += entry["size"]
            if entry["status"] == "unsupported":
                unsupported += 1
        excluded_count = ready_count - selected_count
        base = (f"{selected_count:,} selected · {excluded_count:,} excluded · "
                f"{len(self.entries) - ready_count:,} filtered · {human_size(bytes_total)} to ingest"
                if self.entries else "No files selected")
        if unsupported:
            base = f"{base} · {unsupported:,} unsupported skipped" if self.entries else \
                f"No supported files · {unsupported:,} unsupported skipped"
        self._summary_base = base

    def _summary_text(self, rendered=None, total=None):
        if rendered is not None and rendered < (len(self.entries) if total is None else total):
            count = len(self.entries) if total is None else total
            return f"Building folder view · {rendered:,} / {count:,} items · {self._summary_base}"
        return self._summary_base

    def _finish_render(self) -> None:
        self.apply_tree_filter()
        self.summary.setText(self._summary_text())
        self._update_start_button()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        self.progress.setFormat("File list ready")

    def remove_selected(self) -> None:
        selected = self.tree.selectedItems()
        if not selected:
            return self.ctx.notify("Select files or folders to remove.", True)
        selected_paths: set[Path] = set()
        for item in selected:
            raw = item.data(0, Qt.UserRole) or item.text(5)
            if raw:
                selected_paths.add(Path(str(raw)))
        selected_paths = {path.resolve() for path in selected_paths}
        if not selected_paths:
            return
        folder_paths = {Path(str(item.text(5))).resolve() for item in selected
                        if not item.data(0, Qt.UserRole) and item.text(5)}
        removes_nonempty_folder = any(
            any(Path(entry["path"]).resolve() != path and self._is_under(entry["path"], path)
                for entry in self.entries) for path in folder_paths)
        if removes_nonempty_folder or len(selected) > 1:
            count = sum(1 for entry in self.entries
                        if any(self._is_under(entry["path"], path) for path in selected_paths))
            answer = QMessageBox.question(
                self, "Remove selected items",
                f"Remove {len(selected_paths)} selected item(s) and {count:,} file(s) from this ingest list?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self._undo_entries = list(self.entries)
        self._undo_folders = list(self._loaded_folders)
        self._undo_roots = list(self.roots)
        self._undo_selection_overrides = dict(self._selection_overrides)
        self._undo_removed_paths = set(self._removed_paths)
        self._undo_results = dict(self.results)
        removed_files = {str(entry["path"]) for entry in self.entries
                         if any(self._is_under(entry["path"], path) for path in selected_paths)}
        self._removed_paths.update(selected_paths)
        self.entries = [entry for entry in self.entries if str(entry["path"]) not in removed_files]
        self._loaded_folders = [folder for folder in self._loaded_folders
                                if not any(folder == path or path in folder.parents
                                           for path in folder_paths)]
        self.roots = [root for root in self.roots
                      if not any(root.resolve() == path or path in root.resolve().parents
                                 for path in selected_paths)]
        for path in removed_files:
            self.results.pop(path, None)
        for key in list(self._selection_overrides):
            if any(Path(key) == path or path in Path(key).parents for path in selected_paths):
                self._selection_overrides.pop(key, None)
        self._entries_by_path = {str(entry["path"]): entry for entry in self.entries}
        tree = build_ingest_tree(self.entries, self._loaded_folders)
        self._tree_children = tree["tree_children"]
        self._tree_roots = tree["tree_roots"]
        self._tree_loose_files = tree["tree_loose_files"]
        self._folder_stats = tree["folder_stats"]
        self._filter_signature = None
        self.undo_btn.setEnabled(True)
        self.fill()

    @staticmethod
    def _is_under(candidate, directory: Path) -> bool:
        path = Path(candidate).resolve()
        return path == directory or directory in path.parents

    def undo_remove(self) -> None:
        if self._undo_entries is None:
            return
        self.entries = self._undo_entries
        self._loaded_folders = self._undo_folders or []
        self.roots = self._undo_roots or []
        self._removed_paths = self._undo_removed_paths
        self._selection_overrides = self._undo_selection_overrides or {}
        self.results = self._undo_results
        self._entries_by_path = {str(entry["path"]): entry for entry in self.entries}
        tree = build_ingest_tree(self.entries, self._loaded_folders)
        self._tree_children = tree["tree_children"]
        self._tree_roots = tree["tree_roots"]
        self._tree_loose_files = tree["tree_loose_files"]
        self._folder_stats = tree["folder_stats"]
        self._filter_signature = None
        self._undo_entries = None
        self.undo_btn.setEnabled(False)
        self.fill()

    def clear(self) -> None:
        self._scan_token += 1
        if self.scan_task and not self.scan_task.is_done:
            self.scan_task.cancel()
        self.roots.clear()
        self.entries.clear()
        self._loaded_folders.clear()
        self._entries_by_path.clear()
        self._tree_children.clear()
        self._tree_roots.clear()
        self._tree_loose_files.clear()
        self._folder_stats.clear()
        self._removed_paths.clear()
        self._selection_overrides.clear()
        self.results.clear()
        self._undo_entries = None
        self.undo_btn.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setFormat("")
        self.fill()

    # ── ingest
    def run_ingest(self) -> None:
        c = self.collection.currentData()
        if not c:
            return self.ctx.notify("Create or select a collection first.", True)
        files = [(e["path"], e["rel"]) for e in self.entries if self._is_ingest_selected(e)]
        if not files:
            return self.ctx.notify("Nothing ready to ingest.", True)
        cid = c["collection_id"]
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress.setValue(0)
        self.t0 = time.perf_counter()
        self.ctx.audit("ingest.start", f"{len(files)} files → {c.get('name')}")
        self.progress.setRange(0, len(files))
        self.progress.setFormat("Uploading to backend…")
        self.task = self.ctx.run(http_upload_all, self.ctx.api, cid, files, 3, long=True,
                                 on_progress=self.on_progress, on_result=self.done,
                                 on_error=lambda error: self.ctx.notify(f"Upload failed: {error}", True),
                                 on_done=self.finished)

    def on_progress(self, cur, total, name) -> None:
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(cur)
        eta = (time.perf_counter() - self.t0) / cur * (total - cur) if cur else 0
        self.progress.setFormat((f"{cur}/{total} · {name} · ETA {fmt_duration(eta)}").replace("%", "%%"))

    def done(self, r) -> None:
        for d in r.get("details", []):
            path = d["file"]
            status = d["status"]
            reason = d.get("reason", "")
            self._set_ingest_result(path, status, reason)
            document_id = d.get("document_id")
            if status == "queued" and document_id:
                self._pending_ingests[document_id] = {
                    "path": path, "job_id": d.get("job_id"),
                }
        self._update_visible_statuses()
        self._refresh_summary_base()
        self.summary.setText(self._summary_text())
        if self._pending_ingests:
            self.ingest_status_timer.start()
            QTimer.singleShot(0, self.poll_ingest_status)
        msg = (f"Upload accepted: {r.get('inserted', 0)} queued, {r.get('skipped', 0)} skipped, "
               f"{r.get('errors', 0)} errors.")
        self.ctx.notify(msg, bool(r.get("errors")))
        self.ctx.audit("ingest.done", msg, not r.get("errors"))

    def poll_ingest_status(self) -> None:
        if self._status_poll_busy or not self._pending_ingests:
            return
        self._status_poll_busy = True
        ids = list(self._pending_ingests)[:200]
        self.ctx.run(self.ctx.api.document_status, ids,
                     on_result=self._ingest_status_received,
                     on_error=lambda error: log.info("ingest status poll failed: %s", error),
                     on_done=lambda: setattr(self, "_status_poll_busy", False))

    def _ingest_status_received(self, documents) -> None:
        changed_paths = []
        for document in documents or []:
            document_id = str(document.get("document_id") or "")
            pending = self._pending_ingests.get(document_id)
            if not pending:
                continue
            job = document.get("job") or {}
            job_status = str(job.get("status") or job.get("state") or "").lower()
            document_status = str(document.get("status") or "").lower()
            if job_status == "succeeded" or document_status == "ready":
                status = "indexed"
                result = job.get("result") or {}
                chunks = result.get("chunks") or result.get("chunk_count")
                reason = f"Indexed · {chunks} chunks" if chunks is not None else "Indexed"
                self._pending_ingests.pop(document_id, None)
            elif job_status in {"failed", "cancelled"} or document_status == "failed":
                status = "failed"
                reason = job.get("error") or document.get("error") or job_status or "Indexing failed"
                self._pending_ingests.pop(document_id, None)
            else:
                status = job_status or document_status or "queued"
                reason = job.get("stage") or "Waiting for backend indexing"
            self._set_ingest_result(pending["path"], status, str(reason))
            changed_paths.append(pending["path"])
        self._update_visible_statuses(changed_paths)
        self._refresh_summary_base()
        self.summary.setText(self._summary_text())
        self._update_start_button()
        if not self._pending_ingests:
            self.ingest_status_timer.stop()

    def _update_visible_statuses(self, paths=None) -> None:
        targets = paths if paths is not None else self.results.keys()
        for path in targets:
            item = self._tree_items.get(str(path))
            if item is None:
                continue
            result = self.results.get(path)
            if result is None:
                continue
            status, reason = result
            item.setText(4, status)
            item.setText(5, reason)
            self._selection_guard = True
            flags = item.flags()
            entry = self._entries_by_path.get(str(path))
            if entry and self._ready_for_ingest(entry):
                item.setFlags(flags | Qt.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Checked if self._is_ingest_selected(entry) else Qt.Unchecked)
            else:
                item.setFlags(flags & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.Unchecked)
            self._selection_guard = False
        self._update_all_folder_checks()
        query, mode = self.search.text().strip().lower(), self.filter.currentData()
        if query or mode != "all":
            self._filter_signature = None
            self._filter_timer.start()
        self._update_start_button()

    def finished(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.task = None
        self._update_start_button()

    def cancel_ingest(self) -> None:
        if self.task:
            self.task.cancel()
            self.ctx.notify("Cancellation requested.")

    # ── watch folder
    def toggle_watch(self, on: bool) -> None:
        if not on:
            self.watch_timer.stop()
            self.watch_btn.setText("Watch folder…")
            return self.ctx.notify("Folder watch stopped.")
        folder = QFileDialog.getExistingDirectory(self, "Folder to watch")
        if not folder or not self.collection.currentData():
            self.watch_btn.setChecked(False)
            if folder:
                self.ctx.notify("Pick a target collection first.", True)
            return
        self.watch_dir, self.watch_seen = Path(folder), set()
        existing = QMessageBox.question(self, "Watch folder", "Also ingest files already in this folder?",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        self.watch_prime = not existing
        self.watch_btn.setText(f"Watching: {self.watch_dir.name}")
        self.watch_timer.start()
        self.watch_tick()

    def watch_scan(self, folder, excl, maxb, seen, **_):
        new = []
        scan = scan_files([folder], excl, maxb, include_tree=False)
        for e in scan["entries"]:
            if e["status"] != "ok":
                continue
            st = e["path"].stat()
            if time.time() - st.st_mtime < 3:
                continue
            sig = (str(e["path"]), st.st_size, st.st_mtime_ns)
            if sig not in seen:
                new.append((e["path"], sig))
        return new

    def watch_tick(self) -> None:
        if self.watch_busy or self.watch_upload_busy or not self.watch_dir:
            return
        self.watch_busy = True
        excl, maxb = self.opts()
        self.ctx.run(self.watch_scan, self.watch_dir, excl, maxb, set(self.watch_seen),
                     on_result=self.watch_found, on_done=lambda: setattr(self, "watch_busy", False))

    def watch_found(self, new) -> None:
        if not new:
            self.watch_prime = False
            return
        sigs = {s for _, s in new}
        if self.watch_prime:
            self.watch_seen |= sigs
            self.watch_prime = False
            return
        c = self.collection.currentData()
        if not c:
            return
        files = [(p, p.name) for p, _ in new]
        signature_by_path = {str(p): signature for p, signature in new}
        self.watch_upload_busy = True
        self.ctx.run(http_upload_all, self.ctx.api, c["collection_id"], files, 2,
                     on_result=lambda result: self._watch_upload_done(result, signature_by_path),
                     on_error=lambda error: self.ctx.notify(f"Folder watch upload failed: {error}", True),
                     on_done=lambda: setattr(self, "watch_upload_busy", False))

    def _watch_upload_done(self, result, signature_by_path) -> None:
        for item in result.get("details", []):
            signature = signature_by_path.get(str(item.get("file")))
            if signature and item.get("status") == "queued":
                self.watch_seen.add(signature)
        self.ctx.notify(f"Folder watch uploaded {result.get('inserted', 0)} file(s); "
                        f"{result.get('errors', 0)} failed.", bool(result.get("errors")))


# ───────────────────────────── Retrieval Lab ─────────────────────────────

def highlight_html(text: str, query: str) -> str:
    terms = sorted({t for t in re.findall(r"\w{2,}", query)}, key=len, reverse=True)[:10]
    if terms:
        pattern = re.compile("(" + "|".join(re.escape(t) for t in terms) + ")", re.I)
        parts = pattern.split(text)
        body = "".join(f'<span style="background:#3d5bd9;color:#fff;">{html.escape(p)}</span>' if i % 2
                       else html.escape(p) for i, p in enumerate(parts))
    else:
        body = html.escape(text)
    return f'<pre style="white-space:pre-wrap;font-family:inherit;margin:0;">{body}</pre>'


class Search(Page):
    title = "Retrieval Lab"
    subtitle = "Run hybrid retrieval, inspect the exact chunks Rama grounds on, and export results."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.records: list[dict] = []
        self.last_query = ""
        self.action("Export results", self.export)

        bar, bl = make_card(None, (14, 12, 14, 12))
        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText("Ask a question or search for a concept…")
        self.query.returnPressed.connect(self.run_search)
        self.completer = QCompleter(QStringListModel(ctx.cfg.search_history), self.query)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.query.setCompleter(self.completer)
        self.collection = QComboBox()
        self.collection.addItem("All collections", None)
        self.limit = QComboBox()
        self.limit.addItems(["4", "8", "12", "20", "50"])
        self.limit.setCurrentText("8")
        self.candidates = QComboBox()
        self.candidates.addItems(["30", "60", "100", "160", "250"])
        self.candidates.setCurrentText("60")
        self.diversity = QComboBox()
        self.diversity.addItems(["0.00", "0.12", "0.20", "0.30", "0.45"])
        self.diversity.setCurrentText("0.12")
        self.candidates.setToolTip("Candidate pool size before fusion and reranking")
        self.diversity.setToolTip("Diversity strength: lower values prioritize relevance; higher values reduce repetition")
        row.addWidget(self.query, 1)
        row.addWidget(self.collection)
        row.addWidget(QLabel("Top"))
        row.addWidget(self.limit)
        row.addWidget(QLabel("Pool"))
        row.addWidget(self.candidates)
        row.addWidget(QLabel("Diversity"))
        row.addWidget(self.diversity)
        row.addWidget(btn("Search", self.run_search, "Primary"))
        bl.addLayout(row)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        bl.addWidget(self.status)
        self.root.addWidget(bar)

        split = QSplitter(Qt.Horizontal)
        self.results = DataTable(["SCORE", "DOCUMENT", "SNIPPET"], key=lambda r: r["_i"],
                                 widths=[70, 220], multi=False)
        self.results.itemSelectionChanged.connect(self.show_result)
        split.addWidget(self.results)
        detail, dl = make_card(None, (14, 12, 14, 12))
        self.meta = QLabel("Select a result")
        self.meta.setObjectName("SectionTitle")
        self.meta.setWordWrap(True)
        dl.addWidget(self.meta)
        self.text = QTextBrowser()
        dl.addWidget(self.text, 1)
        drow = QHBoxLayout()
        drow.addWidget(btn("Copy chunk", lambda: QGuiApplication.clipboard().setText(self.text.toPlainText())))
        drow.addWidget(btn("Ask in Chat", lambda: self.ctx.window.open_chat(self.last_query)))
        drow.addStretch()
        dl.addLayout(drow)
        split.addWidget(detail)
        split.setSizes([650, 500])
        self.root.addWidget(split, 1)

    def refresh(self) -> None:
        self.ctx.fetch_collections(lambda cols, _s: fill_collection_combo(self.collection, cols))

    def run_search(self) -> None:
        q = self.query.text().strip()
        if not q:
            return
        hist = [h for h in self.ctx.cfg.search_history if h != q]
        self.ctx.cfg.search_history = ([q] + hist)[:30]
        self.completer.setModel(QStringListModel(self.ctx.cfg.search_history, self.query))
        self.status.setText("Searching…")
        self.results.setRowCount(0)
        self.ctx.run(self.do_search, q, self.collection.currentData(), int(self.limit.currentText()),
                     int(self.candidates.currentText()), float(self.diversity.currentText()),
                     on_result=self.show_results,
                     on_error=lambda e: (self.status.setText(f"Search failed: {e}"), self.text.setPlainText(e)))

    def do_search(self, q, cid, limit, candidate_k=60, diversity=0.12, **_):
        t0 = time.perf_counter()
        try:
            records = as_list(self.ctx.api.search(q, [cid] if cid else None, limit,
                                                  candidate_k, diversity), "results")
            source = "live API"
        except ApiError as exc:
            if exc.status in (400, 401, 403, 404, 422) or not self.ctx.data.exists("knowledge"):
                raise
            records = self.ctx.data.local_search(q, cid, limit)
            source = "local lexical fallback (backend unavailable)"
        return {"q": q, "records": records, "source": source,
                "ms": round((time.perf_counter() - t0) * 1000)}

    def show_results(self, d) -> None:
        self.last_query = d["q"]
        self.records = d["records"]
        for i, r in enumerate(self.records):
            r["_i"] = i
        self.results.set_rows(self.records, lambda r: [
            make_item(f"{to_float(r.get('score') or r.get('rrf_score') or r.get('similarity')):.3f}",
                      sort=to_float(r.get("score") or r.get("rrf_score") or r.get("similarity"))),
            str(r.get("document_name") or r.get("title") or "Record"), clip(r.get("text"), 200)])
        self.status.setText(f"{len(self.records)} result(s) · {d['ms']} ms · {d['source']}")
        self.meta.setText("Select a result")
        self.text.setHtml("" if self.records else "<i>No results.</i>")
        if self.records:
            self.results.selectRow(0)

    def show_result(self) -> None:
        r = self.results.current_row()
        if not r:
            return
        self.meta.setText(f"{r.get('document_name') or r.get('title') or 'Record'} · "
                          f"{r.get('record_id') or r.get('document_id') or ''}")
        self.text.setHtml(highlight_html(str(r.get("text") or json.dumps(r, indent=2, default=str)[:30000]),
                                         self.last_query))

    def export(self) -> None:
        if not self.records:
            return self.ctx.notify("Nothing to export.", True)
        path, flt = QFileDialog.getSaveFileName(self, "Export results", "results.json",
                                                "JSON (*.json);;CSV (*.csv);;Markdown (*.md)")
        if not path:
            return
        recs = [{k: v for k, v in r.items() if k != "_i"} for r in self.records]
        try:
            if path.endswith(".csv") or "CSV" in flt:
                with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                    w = csv.writer(fh)
                    w.writerow(["score", "document", "text"])
                    for r in recs:
                        w.writerow([r.get("score") or r.get("rrf_score") or "",
                                    r.get("document_name") or r.get("title") or "", r.get("text", "")])
            elif path.endswith(".md") or "Markdown" in flt:
                lines = [f"# Search: {self.last_query}\n"]
                for i, r in enumerate(recs, 1):
                    lines.append(f"## {i}. {r.get('document_name') or r.get('title') or 'Record'}\n\n{r.get('text', '')}\n")
                Path(path).write_text("\n".join(lines), "utf-8")
            else:
                Path(path).write_text(json.dumps({"query": self.last_query, "results": recs}, indent=2,
                                                 default=str, ensure_ascii=False), "utf-8")
            self.ctx.notify(f"Exported {len(recs)} result(s).")
        except OSError as exc:
            self.ctx.notify(str(exc), True)


# ───────────────────────────── Chat ─────────────────────────────

class ChatInput(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.submitted.emit()
            return
        super().keyPressEvent(e)


class Chat(Page):
    title = "Rama Chat"
    subtitle = "Streaming grounded answers with live citations, persistent conversations and export."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.conversation_id: str | None = None
        self.task: Task | None = None
        self.messages: list[dict] = []
        self.citations: list[dict] = []
        self.last_question = ""
        self._dirty = False
        self._t0 = 0.0
        self.action("New chat", self.new_chat)
        self.action("Regenerate", self.regenerate)
        self.action("Copy answer", self.copy_answer)
        self.action("Export", self.export)

        split = QSplitter(Qt.Horizontal)
        left, ll = make_card("Conversations", (12, 12, 12, 12))
        self.conv_filter = QLineEdit()
        self.conv_filter.setPlaceholderText("Filter…")
        self.conv_filter.textChanged.connect(self.filter_conversations)
        self.conversations = QListWidget()
        self.conversations.itemClicked.connect(self.open_conversation)
        self.conversations.setContextMenuPolicy(Qt.CustomContextMenu)
        self.conversations.customContextMenuRequested.connect(self.conv_menu)
        ll.addWidget(self.conv_filter)
        ll.addWidget(self.conversations, 1)
        split.addWidget(left)

        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        opts, ol = make_card(None, (14, 10, 14, 10))
        orow = QHBoxLayout()
        self.collection = QComboBox()
        self.collection.addItem("All collections", None)
        self.depth = QComboBox()
        self.depth.addItems(["auto", "brief", "standard", "detailed", "comprehensive"])
        self.depth.setCurrentText(ctx.cfg.chat_depth)
        self.depth.currentTextChanged.connect(lambda t: setattr(ctx.cfg, "chat_depth", t))
        self.top_k = QComboBox()
        self.top_k.addItems(["3", "5", "8", "12", "20", "30"])
        self.top_k.setCurrentText("8")
        self.diversity = QComboBox()
        self.diversity.addItems(["0.00", "0.12", "0.20", "0.30", "0.45"])
        self.diversity.setCurrentText("0.12")
        self.use_knowledge = QCheckBox("Use knowledge")
        self.use_knowledge.setChecked(True)
        orow.addWidget(QLabel("Scope"))
        orow.addWidget(self.collection, 1)
        orow.addWidget(QLabel("Depth"))
        orow.addWidget(self.depth)
        orow.addWidget(QLabel("Sources"))
        orow.addWidget(self.top_k)
        orow.addWidget(QLabel("Diversity"))
        orow.addWidget(self.diversity)
        orow.addWidget(self.use_knowledge)
        ol.addLayout(orow)
        cl.addWidget(opts)
        self.transcript = QTextBrowser()
        self.transcript.setOpenExternalLinks(True)
        self.transcript.setPlaceholderText("Ask Rama about your corpus…")
        cl.addWidget(self.transcript, 1)
        irow = QHBoxLayout()
        self.input = ChatInput()
        self.input.setMaximumHeight(96)
        self.input.setPlaceholderText("Message Rama…   Enter to send · Shift+Enter for newline")
        self.input.submitted.connect(lambda: self.send())
        irow.addWidget(self.input, 1)
        col = QVBoxLayout()
        self.send_btn = btn("Send", lambda: self.send(), "Primary")
        self.stop_btn = btn("Stop", self.stop, "Danger")
        self.stop_btn.setEnabled(False)
        col.addWidget(self.send_btn)
        col.addWidget(self.stop_btn)
        irow.addLayout(col)
        cl.addLayout(irow)
        self.info = QLabel("")
        self.info.setObjectName("Tiny")
        cl.addWidget(self.info)
        split.addWidget(center)

        right, rl = make_card("Sources", (12, 12, 12, 12))
        self.source_list = QListWidget()
        self.source_list.currentRowChanged.connect(self.show_source)
        self.source_text = QPlainTextEdit()
        self.source_text.setReadOnly(True)
        rl.addWidget(self.source_list, 1)
        rl.addWidget(self.source_text, 1)
        split.addWidget(right)
        split.setSizes([240, 760, 320])
        split.setStretchFactor(1, 1)
        self.root.addWidget(split, 1)

        self.render_timer = QTimer(self)
        self.render_timer.setInterval(80)
        self.render_timer.timeout.connect(self.flush)

    def refresh(self) -> None:
        self.ctx.fetch_collections(lambda cols, _s: fill_collection_combo(self.collection, cols))
        self.ctx.run(self.ctx.api.conversations, on_result=self.fill_conversations,
                     on_error=lambda e: log.info("conversations unavailable: %s", e))

    # ── conversation list
    def fill_conversations(self, convs) -> None:
        self.conversations.clear()
        for c in convs:
            title = c.get("title") or c.get("name") or clip(c.get("first_message") or "Untitled", 48)
            it = QListWidgetItem(f"{title}\n{ago(c.get('updated_at') or c.get('created_at'))}")
            it.setData(Qt.UserRole, c)
            self.conversations.addItem(it)
        self.filter_conversations(self.conv_filter.text())

    def filter_conversations(self, text="") -> None:
        needle = (text or "").lower()
        for i in range(self.conversations.count()):
            it = self.conversations.item(i)
            it.setHidden(bool(needle) and needle not in it.text().lower())

    @staticmethod
    def conv_id(c: dict):
        return c.get("conversation_id") or c.get("id")

    def open_conversation(self, item) -> None:
        if self.task:
            return
        c = item.data(Qt.UserRole)
        self.ctx.run(self.ctx.api.conversation, self.conv_id(c), on_result=self.load_conversation)

    def load_conversation(self, data) -> None:
        data = data.get("conversation", data) if isinstance(data, dict) else {}
        self.conversation_id = self.conv_id(data) or self.conversation_id
        self.messages = [{"role": "user" if m.get("role") == "user" else "assistant",
                          "text": str(m.get("content") or m.get("text") or "")}
                         for m in as_list(data, "messages")]
        cites = []
        for m in as_list(data, "messages"):
            if m.get("role") != "user" and m.get("citations"):
                cites = m["citations"]
        self.citations = as_list(cites)
        self.fill_sources()
        self.flush(True)

    def conv_menu(self, pos) -> None:
        item = self.conversations.itemAt(pos)
        if not item:
            return
        m = QMenu(self)
        act = m.addAction("Delete conversation")
        if m.exec(self.conversations.viewport().mapToGlobal(pos)) == act:
            cid = self.conv_id(item.data(Qt.UserRole))
            if self.ctx.confirm("Delete conversation", "Delete this conversation permanently?"):
                self.ctx.run(self.ctx.api.delete_conversation, cid, on_result=lambda _: self.refresh())

    # ── sending / streaming
    def new_chat(self) -> None:
        if self.task:
            return
        self.conversation_id, self.messages, self.citations = None, [], []
        self.fill_sources()
        self.flush(True)
        self.input.clear()

    def regenerate(self) -> None:
        if self.task or not self.last_question:
            return
        if len(self.messages) >= 2:
            self.messages = self.messages[:-2]
        self.send(self.last_question)

    def send(self, text=None) -> None:
        if self.task:
            return
        text = (text or self.input.toPlainText()).strip()
        if not text:
            return
        self.input.clear()
        self.last_question = text
        self.messages += [{"role": "user", "text": text}, {"role": "assistant", "text": ""}]
        self.citations = []
        self.fill_sources()
        self.flush(True)
        cid = self.collection.currentData()
        body = {"question": text, "conversation_id": self.conversation_id,
                "collection_ids": [cid] if cid else None, "use_knowledge": self.use_knowledge.isChecked(),
                "depth": self.depth.currentText(), "top_k": int(self.top_k.currentText()),
                "diversity": float(self.diversity.currentText()), "save": True}
        self._t0 = time.perf_counter()
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.info.setText("Thinking…")
        self.render_timer.start()
        self.task = self.ctx.run(self.stream, body, long=True, on_event=self.on_event,
                                 on_error=self.on_error, on_done=self.on_done)

    def stream(self, body, emit=None, cancel_event=None, **_):
        for event in self.ctx.api.stream_chat(body, cancel_event):
            emit(event)

    def on_event(self, e) -> None:
        if not isinstance(e, dict) or (self.task and self.task.cancel_event.is_set()):
            return
        kind = e.get("type")
        if kind == "token":
            self.messages[-1]["text"] += str(e.get("text") or "")
            self._dirty = True
        elif kind in ("citations", "sources", "retrieval"):
            self.citations = as_list(e.get("citations") or e.get("sources") or e.get("records") or e.get("results") or [])
            self.fill_sources()
        elif kind == "saved":
            self.conversation_id = e.get("conversation_id") or self.conversation_id
        elif kind == "done":
            self.conversation_id = e.get("conversation_id") or self.conversation_id
            if e.get("answer") is not None:
                # Replace the streamed draft with the backend's final citation-validated text.
                self.messages[-1]["text"] = str(e["answer"])
                self._dirty = True
            extra = as_list(e.get("citations") or e.get("sources") or [])
            if extra:
                self.citations = extra
                self.fill_sources()
        elif kind == "error":
            self.on_error(str(e.get("message") or "Chat failed"))

    def on_error(self, message) -> None:
        if self.messages:
            self.messages[-1]["text"] += f"\n\n⚠ **{message}**"
            self._dirty = True
        self.ctx.notify(message, True)

    def on_done(self) -> None:
        secs = time.perf_counter() - self._t0
        chars = len(self.messages[-1]["text"]) if self.messages else 0
        self.info.setText(f"Answered in {secs:.1f}s · {chars:,} chars · {len(self.citations)} source(s)")
        self.task = None
        self.render_timer.stop()
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.flush(True)
        self.refresh()

    def stop(self) -> None:
        if self.task:
            self.task.cancel()
            self.stop_btn.setEnabled(False)
            self.ctx.notify("Stopping stream…")

    # ── rendering
    def markdown(self) -> str:
        return "\n\n---\n\n".join(f"**{'You' if m['role'] == 'user' else 'Rama'}**\n\n{m['text'] or '…'}"
                                  for m in self.messages)

    def flush(self, force=False) -> None:
        if not (self._dirty or force):
            return
        now = time.perf_counter()
        if not force and now - getattr(self, "_last_render", 0.0) < 0.25:
            return  # throttle: markdown rebuild is O(entire transcript)
        self._last_render = now
        self._dirty = False
        bar = self.transcript.verticalScrollBar()
        stick = bar.value() >= bar.maximum() - 30
        self.transcript.setMarkdown(self.markdown() if self.messages else "")
        if stick:
            bar.setValue(bar.maximum())

    def fill_sources(self) -> None:
        self.source_list.clear()
        self.source_text.clear()
        for i, c in enumerate(self.citations, 1):
            if isinstance(c, dict):
                title = c.get("title") or c.get("document_name") or c.get("name") or "Source"
                self.source_list.addItem(f"[{i}] {title}")
            else:
                self.source_list.addItem(f"[{i}] {clip(c, 60)}")

    def show_source(self, row) -> None:
        if 0 <= row < len(self.citations):
            c = self.citations[row]
            self.source_text.setPlainText(
                str(c.get("text") or c.get("snippet") or c.get("quote") or json.dumps(c, indent=2, default=str))
                if isinstance(c, dict) else str(c))

    def copy_answer(self) -> None:
        for m in reversed(self.messages):
            if m["role"] != "user":
                QGuiApplication.clipboard().setText(m["text"])
                return self.ctx.notify("Answer copied.")

    def export(self) -> None:
        if not self.messages:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export conversation", "conversation.md", "Markdown (*.md)")
        if path:
            Path(path).write_text(self.markdown(), "utf-8")
            self.ctx.notify("Conversation exported.")


# ───────────────────────────── Evaluation Lab ─────────────────────────────

class EvaluationLab(Page):
    title = "RAG Evaluation Lab"
    subtitle = "Benchmark retrieval against labeled queries; compare precision, recall, MRR and nDCG."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.dataset_path: Path | None = None
        self.last_report: dict | None = None
        self.action("Load dataset", self.pick_dataset)
        self.action("Run evaluation", self.run_evaluation, "Primary")
        self.action("Export report", self.export_report)

        card, lay = make_card("Evaluation configuration")
        row = QHBoxLayout()
        self.file_label = QLabel("No dataset loaded · JSONL with query and relevant_document_ids")
        self.file_label.setObjectName("Muted")
        self.collection = QComboBox()
        self.collection.addItem("All accessible collections", None)
        self.top_k = QComboBox()
        self.top_k.addItems(["5", "10", "20", "30", "50"])
        self.top_k.setCurrentText("10")
        self.candidates = QComboBox()
        self.candidates.addItems(["30", "60", "100", "160", "250"])
        self.candidates.setCurrentText("100")
        self.diversity = QComboBox()
        self.diversity.addItems(["0.00", "0.12", "0.20", "0.30"])
        self.diversity.setCurrentText("0.12")
        row.addWidget(self.file_label, 1)
        row.addWidget(self.collection)
        row.addWidget(QLabel("Top K"))
        row.addWidget(self.top_k)
        row.addWidget(QLabel("Candidate pool"))
        row.addWidget(self.candidates)
        row.addWidget(QLabel("Diversity"))
        row.addWidget(self.diversity)
        lay.addLayout(row)
        self.status = QLabel("Load a labeled JSONL dataset to begin.")
        self.status.setObjectName("Muted")
        lay.addWidget(self.status)
        self.root.addWidget(card)

        summary, sl = make_card("Aggregate metrics")
        self.summary = QLabel("—")
        self.summary.setObjectName("StatValue")
        self.summary.setWordWrap(True)
        sl.addWidget(self.summary)
        self.root.addWidget(summary)

        detail, dl = make_card("Per-query results")
        self.table = DataTable(["QUERY", "RETRIEVED DOCUMENTS", "RELEVANT DOCUMENTS", "MRR", "P@K", "R@K", "NDCG@K"],
                               key=lambda r: r["query"], widths=[300, 250, 220, 70, 70, 70])
        dl.addWidget(self.table, 1)
        self.root.addWidget(detail, 1)

    def refresh(self) -> None:
        self.ctx.fetch_collections(lambda cols, _s: fill_collection_combo(self.collection, cols))

    def pick_dataset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose retrieval evaluation dataset", "",
                                              "JSON Lines (*.jsonl *.ndjson);;JSON (*.json)")
        if not path:
            return
        try:
            raw = Path(path).read_text("utf-8")
            if path.lower().endswith(".json"):
                data = json.loads(raw)
                cases = data if isinstance(data, list) else data.get("cases", [])
            else:
                cases = [json.loads(line) for line in raw.splitlines() if line.strip()]
            if not isinstance(cases, list) or not cases:
                raise ValueError("Dataset must contain at least one case.")
            for i, case in enumerate(cases, 1):
                if not isinstance(case, dict) or not str(case.get("query") or "").strip():
                    raise ValueError(f"Case {i} is missing a non-empty query.")
                if not isinstance(case.get("relevant_document_ids", []), list):
                    raise ValueError(f"Case {i}: relevant_document_ids must be a list.")
            self.dataset_path = Path(path)
            self.cases = cases
            self.file_label.setText(f"{self.dataset_path.name} · {len(cases):,} cases")
            self.status.setText("Dataset loaded. Run evaluation to measure current retrieval quality.")
        except (OSError, ValueError, TypeError) as exc:
            self.ctx.notify(f"Could not load evaluation dataset: {exc}", True)

    def run_evaluation(self) -> None:
        if not getattr(self, "cases", None):
            return self.ctx.notify("Load a labeled JSONL dataset first.", True)
        collection_id = self.collection.currentData()
        self.status.setText("Evaluating retrieval…")
        self.ctx.run(self.evaluate, self.cases, collection_id, int(self.top_k.currentText()),
                     int(self.candidates.currentText()), float(self.diversity.currentText()),
                     on_result=self.show_report,
                     on_error=lambda e: self.status.setText(f"Evaluation failed: {e}"), long=True)

    def evaluate(self, cases, collection_id, top_k, candidate_k, diversity, **_):
        from evaluation import evaluate_rankings
        def search_fn(query):
            response = self.ctx.api.search(query, [collection_id] if collection_id else None,
                                            top_k, candidate_k, diversity)
            return as_list(response, "results")
        report = evaluate_rankings(cases, search_fn, k_values=(1, 3, 5, 10, top_k))
        report["configuration"] = {"collection_id": collection_id, "top_k": top_k,
                                    "candidate_k": candidate_k, "diversity": diversity,
                                    "dataset": str(self.dataset_path) if self.dataset_path else None}
        return report

    def show_report(self, report: dict) -> None:
        self.last_report = report
        metrics = report.get("metrics", {})
        k = int(self.top_k.currentText())
        self.summary.setText(
            f"{report.get('cases', 0)} queries  ·  MRR {metrics.get('mrr', 0):.3f}  ·  "
            f"Precision@{k} {metrics.get(f'precision@{k}', 0):.3f}  ·  "
            f"Recall@{k} {metrics.get(f'recall@{k}', 0):.3f}  ·  "
            f"nDCG@{k} {metrics.get(f'ndcg@{k}', 0):.3f}")
        rows = report.get("results", [])
        self.table.set_rows(rows, lambda r: [
            clip(r.get("query"), 180), clip(", ".join(r.get("retrieved", [])), 180),
            clip(", ".join(r.get("relevant", [])), 160),
            make_item(f"{r.get('mrr', 0):.3f}", sort=r.get("mrr", 0)),
            make_item(f"{r.get(f'precision@{k}', 0):.3f}", sort=r.get(f"precision@{k}", 0)),
            make_item(f"{r.get(f'recall@{k}', 0):.3f}", sort=r.get(f"recall@{k}", 0)),
            make_item(f"{r.get(f'ndcg@{k}', 0):.3f}", sort=r.get(f"ndcg@{k}", 0)),
        ])
        self.status.setText(f"Evaluation completed · {len(rows)} cases · top K={k}")

    def export_report(self) -> None:
        if not self.last_report:
            return self.ctx.notify("No evaluation report to export.", True)
        path, _ = QFileDialog.getSaveFileName(self, "Export evaluation report", "rama-rag-evaluation.json",
                                              "JSON (*.json)")
        if path:
            try:
                Path(path).write_text(json.dumps(self.last_report, indent=2, ensure_ascii=False), "utf-8")
                self.ctx.notify("Evaluation report exported.")
            except OSError as exc:
                self.ctx.notify(str(exc), True)


# ───────────────────────────── Governance ─────────────────────────────

class Governance(Page):
    title = "Governance & Access"
    subtitle = "Provision accounts, manage collection collaborators, and inspect the administrator audit trail."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.members: list[dict] = []
        self.users: list[dict] = []
        self.audit: list[dict] = []
        self.action("Refresh", self.refresh)

        tabs = QTabWidget()
        access = QWidget()
        al = QVBoxLayout(access)
        access_card, acl = make_card("Collection access")
        row = QHBoxLayout()
        self.collection = QComboBox()
        self.collection.currentIndexChanged.connect(self.load_members)
        row.addWidget(QLabel("Collection"))
        row.addWidget(self.collection, 1)
        row.addWidget(btn("Load access", self.load_members))
        acl.addLayout(row)
        self.member_table = DataTable(["USERNAME", "ROLE", "USER ID", "ADDED"],
                                      key=lambda x: x.get("user_id"), widths=[180, 100, 260])
        acl.addWidget(self.member_table, 1)
        form = QHBoxLayout()
        self.member_username = QLineEdit()
        self.member_username.setPlaceholderText("Existing username")
        self.member_role = QComboBox()
        self.member_role.addItems(["viewer", "editor"])
        form.addWidget(self.member_username, 1)
        form.addWidget(self.member_role)
        form.addWidget(btn("Add / update member", self.add_member, "Primary"))
        form.addWidget(btn("Remove selected", self.remove_member, "Danger"))
        acl.addLayout(form)
        al.addWidget(access_card, 1)
        tabs.addTab(access, "Collection access")

        admin = QWidget()
        ul = QVBoxLayout(admin)
        user_card, ucl = make_card("User provisioning")
        urow = QHBoxLayout()
        self.new_username = QLineEdit()
        self.new_username.setPlaceholderText("Username")
        self.new_password = QLineEdit()
        self.new_password.setEchoMode(QLineEdit.Password)
        self.new_password.setPlaceholderText("Temporary password · at least 12 characters")
        urow.addWidget(self.new_username, 1)
        urow.addWidget(self.new_password, 2)
        urow.addWidget(btn("Create user", self.create_user, "Primary"))
        ucl.addLayout(urow)
        self.user_table = DataTable(["USERNAME", "ROLE", "STATUS", "USER ID", "CREATED"],
                                    key=lambda x: x.get("user_id"), widths=[180, 90, 90, 270])
        ucl.addWidget(self.user_table, 1)
        ul.addWidget(user_card, 1)
        tabs.addTab(admin, "Users & audit")

        audit_card, acl2 = make_card("Recent audit events")
        self.audit_table = DataTable(["TIME", "USER ID", "ACTION", "DETAIL", "REQUEST ID"],
                                     key=lambda x: x.get("event_id"), widths=[150, 220, 160, 300])
        acl2.addWidget(self.audit_table, 1)
        ul.addWidget(audit_card, 1)
        self.root.addWidget(tabs, 1)
        self.tabs = tabs
        self.admin_tab_index = 1

    def refresh(self) -> None:
        self.ctx.fetch_collections(lambda cols, _s: self._collections_loaded(cols))
        if not bool((self.ctx.api.user or {}).get("is_admin")):
            self.tabs.setTabEnabled(self.admin_tab_index, False)
            self.tabs.setTabToolTip(self.admin_tab_index, "Administrator access is required")
            self.user_table.setRowCount(0)
            self.audit_table.setRowCount(0)
        else:
            self.tabs.setTabEnabled(self.admin_tab_index, True)
            self.ctx.run(self.load_admin, on_result=self.show_admin,
                         on_error=lambda e: self.ctx.notify(f"Governance refresh: {e}", True))

    def _collections_loaded(self, cols):
        fill_collection_combo(self.collection, cols, with_all=False, as_dict=True)
        self.load_members()

    def load_members(self, *_):
        item = self.collection.currentData()
        cid = item.get("collection_id") if isinstance(item, dict) else item
        if not cid:
            self.member_table.setRowCount(0)
            return
        self.ctx.run(self.ctx.api.collection_members, cid, on_result=self.show_members,
                     on_error=lambda e: (self.member_table.setRowCount(0), self.ctx.notify(str(e), True)))

    def show_members(self, result):
        self.members = as_list(result, "members")
        self.member_table.set_rows(self.members, lambda m: [
            m.get("username", ""), m.get("role", ""), m.get("user_id", ""), fmt_ts(m.get("created_at"))])

    def add_member(self):
        item = self.collection.currentData()
        cid = item.get("collection_id") if isinstance(item, dict) else item
        username = self.member_username.text().strip()
        if not cid or not username:
            return self.ctx.notify("Choose a collection and enter an existing username.", True)
        self.ctx.run(self.ctx.api.upsert_collection_member, cid, username, self.member_role.currentText(),
                     on_result=lambda _: (self.member_username.clear(), self.load_members(),
                                          self.ctx.notify("Collection access updated.")),
                     on_error=lambda e: self.ctx.notify(str(e), True))

    def remove_member(self):
        row = self.member_table.current_row()
        item = self.collection.currentData()
        cid = item.get("collection_id") if isinstance(item, dict) else item
        if not row or not cid:
            return self.ctx.notify("Select a collection member to remove.", True)
        if not self.ctx.confirm("Remove access", f"Remove {row.get('username')} from this collection?"):
            return
        self.ctx.run(self.ctx.api.remove_collection_member, cid, row["user_id"],
                     on_result=lambda _: (self.load_members(), self.ctx.notify("Member access removed.")),
                     on_error=lambda e: self.ctx.notify(str(e), True))

    def load_admin(self, **_):
        return self.ctx.api.admin_users(), self.ctx.api.audit_events(300)

    def show_admin(self, result):
        self.users, self.audit = result
        self.user_table.set_rows(self.users, lambda u: [
            u.get("username", ""), "Administrator" if u.get("is_admin") else "User",
            "Active" if u.get("is_active") else "Disabled", u.get("user_id", ""),
            fmt_ts(u.get("created_at"))])
        self.audit_table.set_rows(self.audit, lambda a: [
            fmt_ts(a.get("created_at")), a.get("user_id") or "system", a.get("action", ""),
            clip(a.get("detail"), 180), a.get("request_id") or "—"])

    def create_user(self):
        username, password = self.new_username.text().strip(), self.new_password.text()
        if not username or len(password) < 12:
            return self.ctx.notify("Enter a username and a temporary password of at least 12 characters.", True)
        self.ctx.run(self.ctx.api.create_user, username, password,
                     on_result=lambda _: (self.new_username.clear(), self.new_password.clear(),
                                          self.refresh(), self.ctx.notify("User account created.")),
                     on_error=lambda e: self.ctx.notify(str(e), True))


# ───────────────────────────── Jobs ─────────────────────────────

def task_row_to_job(t: dict) -> dict:
    """Normalize a /api/v5/tasks row into the GUI's job dict shape."""
    t = dict(t)
    payload = t.get("payload")
    if isinstance(payload, str):
        payload = parse_json(payload)
    payload = payload if isinstance(payload, dict) else {}
    result = t.get("result")
    if isinstance(result, str):
        result = parse_json(result)
    return {
        "job_id": t.get("job_id"), "kind": t.get("kind"), "status": t.get("status") or t.get("state") or "",
        "stage": t.get("stage"), "progress": t.get("progress"),
        "attempts": t.get("attempts"), "max_attempts": t.get("max_attempts"),
        "error": t.get("error"), "created_at": t.get("created_at"),
        "updated_at": t.get("updated_at"), "lease_until": t.get("lease_until"),
        "cancel_requested": bool(t.get("cancel_requested")),
        "filename": payload.get("filename") or payload.get("name") or t.get("filename") or "",
        "collection_id": payload.get("collection_id") or "",
        "document_id": payload.get("document_id") or "",
        "payload": payload, "result": result,
    }


class Jobs(Page):
    title = "Job Runtime"
    subtitle = "Monitor the durable Sydney queue, inspect failures, and run bulk recovery operations."
    auto_every = 0.6

    def __init__(self, ctx):
        super().__init__(ctx)
        self.all_jobs: list[dict] = []
        self.action("Refresh", self.refresh)
        self.action("Retry selected", self.retry)
        self.action("Cancel selected", self.cancel, "Danger")
        bulk = btn("Bulk actions ▾")
        menu = QMenu(bulk)
        menu.addAction("Retry all failed", lambda: self.bulk(self.ctx.data.retry_failed, "Retry all failed jobs?"))
        menu.addAction("Cancel all queued", lambda: self.bulk(self.ctx.data.cancel_queued, "Cancel every queued job?"))
        menu.addAction("Recover stuck jobs", lambda: self.bulk(self.ctx.data.recover_stale, None))
        menu.addAction("Purge finished (30 days+)", lambda: self.bulk(lambda **_: self.ctx.data.purge_finished(30),
                                                                      "Delete finished jobs older than 30 days?"))
        bulk.setMenu(menu)
        self.actions.addWidget(bulk)

        bar = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setObjectName("Muted")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by file, stage, error…")
        self.search.setMaximumWidth(300)
        self.search.textChanged.connect(self.apply_filter)
        self.filter = QComboBox()
        self.filter.addItems(["All statuses", "Queued", "Running", "Succeeded", "Failed", "Cancelled"])
        self.filter.currentTextChanged.connect(self.apply_filter)
        bar.addWidget(self.summary)
        bar.addStretch()
        bar.addWidget(self.search)
        bar.addWidget(self.filter)
        self.root.addLayout(bar)

        split = QSplitter(Qt.Vertical)
        self.table = DataTable(["FILE", "KIND", "STAGE", "STATUS", "PROGRESS", "TRIES", "UPDATED", "ERROR"],
                               key=lambda j: j["job_id"], widths=[280, 150, 110, 100, 140, 60, 120])
        self.table.itemSelectionChanged.connect(self.show_detail)
        split.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setObjectName("Mono")
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a job to inspect payload, result and error…")
        split.addWidget(self.detail)
        split.setSizes([520, 180])
        self.root.addWidget(split, 1)

    def refresh(self) -> None:
        self.fetch(self.snapshot, on_result=self.fill)

    def snapshot(self, **_):
        api = self.ctx.api
        if api.user:
            try:
                data = api.tasks(limit=2000)
                jobs = [task_row_to_job(t) for t in (data.get("tasks") or [])]
                counts = {k: int((data.get("counts") or {}).get(k, 0))
                          for k in ("queued", "running", "succeeded", "failed", "cancelled")}
                return jobs, counts, True
            except ApiError:
                pass
        return self.ctx.data.jobs(2000), self.ctx.data.job_counts(), False

    def fill(self, res) -> None:
        self.all_jobs, counts, self._remote = res
        self.summary.setText("   ·   ".join(f"{k.title()}: {v}" for k, v in counts.items())
                             if self._remote or self.ctx.data.exists("jobs")
                             else "Job database not found — check Settings → Data root")

        def build(j):
            status = "cancel_requested" if j["cancel_requested"] and j["status"] == "running" else j["status"]
            return [j["filename"] or "—", j["kind"], str(j["stage"] or "—"), status_item(status),
                    make_item(bar_text(j["progress"], 8), sort=to_float(j["progress"])),
                    make_item(f"{j['attempts'] or 0}/{j['max_attempts'] or '?'}", sort=to_int(j["attempts"])),
                    make_item(fmt_ts(j["updated_at"] or j["created_at"]), sort=to_float(j["updated_at"])),
                    clip(j["error"], 160)]
        self.table.set_rows(self.all_jobs, build)
        self.apply_filter()
        self.show_detail()

    def apply_filter(self, *_) -> None:
        want = self.filter.currentText().lower()
        self.table.apply_filter(self.search.text(), predicate=lambda j: want == "all statuses"
                                or j["status"].lower() == want)

    def show_detail(self) -> None:
        j = self.table.current_row()
        if not j:
            return
        view = {k: v for k, v in j.items() if k not in ("filename",)}
        view["created_at"], view["updated_at"] = fmt_ts(j["created_at"], "%Y-%m-%d %H:%M:%S"), fmt_ts(j["updated_at"], "%Y-%m-%d %H:%M:%S")
        view["lease_until"] = fmt_ts(j["lease_until"], "%Y-%m-%d %H:%M:%S")
        self.detail.setPlainText(json.dumps(view, indent=2, default=str, ensure_ascii=False))

    def _ids(self):
        ids = [j["job_id"] for j in self.table.selected_rows()]
        if not ids:
            self.ctx.notify("Select one or more jobs first.", True)
        return ids

    def _after(self, label):
        return lambda r: (self.ctx.notify(f"{label}: {r}"), self.refresh())

    def cancel(self) -> None:
        ids = self._ids()
        if not ids:
            return
        self.ctx.audit("jobs.cancel", f"{len(ids)} jobs")
        if getattr(self, "_remote", False):
            def remote_cancel():
                done = 0
                for jid in ids:
                    try:
                        self.ctx.api.task_cancel(jid)
                        done += 1
                    except ApiError as exc:
                        self.ctx.notify(f"Cancel {jid}: {exc}", True)
                return {"cancelled": done}
            self.ctx.run(remote_cancel, on_result=self._after("Cancel"))
        else:
            self.ctx.run(self.ctx.data.cancel_many, ids, on_result=self._after("Cancel"))

    def retry(self) -> None:
        ids = self._ids()
        if ids and getattr(self, "_remote", False):
            self.ctx.notify("Retry is only available on the backend job store; use Re-ingest instead.", True)
        elif ids:
            self.ctx.audit("jobs.retry", f"{len(ids)} jobs")
            self.ctx.run(self.ctx.data.retry_many, ids, on_result=self._after("Retry"))

    def bulk(self, fn, question) -> None:
        if getattr(self, "_remote", False):
            self.ctx.notify("Bulk job actions require the local job store; the backend queue is read/cancel only here.", True)
            return
        if question and not self.ctx.confirm("Bulk action", question):
            return
        self.ctx.audit("jobs.bulk", getattr(fn, "__name__", "action"))
        self.ctx.run(fn, on_result=self._after("Done"))


# ───────────────────────────── Sources ─────────────────────────────

class Sources(Page):
    title = "Source Intake"
    subtitle = "Register URLs and local documents, then browse, inspect, capture, import, and index."
    auto_every = 2.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.action("Upload source", self.upload)
        self.action("Register source", self.register, "Primary")
        frow = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter sources…")
        self.filter.textChanged.connect(lambda t: self.table.apply_filter(t))
        frow.addWidget(self.filter)
        self.root.addLayout(frow)
        self.table = DataTable(["NAME", "KIND", "STATUS", "URI", "CREATED"], key=lambda s: s.get("source_id"),
                               widths=[260, 90, 100, 360])
        self.notice = QLabel("")
        self.notice.setObjectName("Muted")
        self.notice.setWordWrap(True)
        self.root.addWidget(self.notice)
        self.root.addWidget(self.table, 1)
        row = QHBoxLayout()
        for label, action in [("Browse", "browse"), ("Inspect", "inspect"), ("Capture", "capture"),
                              ("Import", "import"), ("Index", "index")]:
            row.addWidget(btn(label, lambda a=action: self.run_action(a)))
        row.addWidget(btn("Delete source(s)", self.delete, "Danger"))
        row.addStretch()
        self.root.addLayout(row)

    def refresh(self) -> None:
        self.fetch(self.ctx.api.sources, on_result=self.fill, on_error=self._load_error)

    def _load_error(self, error) -> None:
        log.warning("sources refresh failed: %s", error)
        status = getattr(error, "status", None)
        if status == 404:
            self.notice.setText("Source intake is disabled on this backend "
                                "(v5.source_intake flag is off). Enable it in the server config "
                                "to use this page.")
        else:
            self.notice.setText("")

    def fill(self, sources) -> None:
        self.notice.setText("")
        self.table.set_rows(sources, lambda s: [
            str(s.get("name") or "Untitled"), str(s.get("kind", "")), status_item(s.get("status", "")),
            str(s.get("uri", "")), fmt_ts(s.get("created_at"))])
        self.table.apply_filter(self.filter.text())

    def selected(self):
        rows = self.table.selected_rows()
        if not rows:
            self.ctx.notify("Select a source first.", True)
        return rows

    def register(self) -> None:
        uri, ok = QInputDialog.getText(self, "Register source", "URL, local path, or API endpoint:")
        if not ok or not uri.strip():
            return
        kind = "url" if uri.strip().startswith(("http://", "https://")) else "local_doc"
        self.ctx.run(self.ctx.api.register_source, kind, uri.strip(), on_result=lambda _: self.refresh())

    def upload(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Upload source", "", FILE_FILTER)
        if path:
            self.ctx.run(self.ctx.api.upload_source, Path(path), long=True,
                         on_result=lambda _: (self.ctx.notify("Source uploaded."), self.refresh()))

    def run_action(self, action: str) -> None:
        rows = self.selected()
        if not rows:
            return
        if action == "import":
            self.ctx.fetch_collections(lambda cols, _s: self._import(rows, cols))
        else:
            self._dispatch(rows, action, {})

    def _import(self, rows, cols) -> None:
        c = self.ctx.pick_collection(cols, "Import source")
        if c:
            self._dispatch(rows, "import", {"collection_id": c["collection_id"]})

    def _dispatch(self, rows, action, body) -> None:
        def work(**_):
            return [self.ctx.api.source_action(s["source_id"], action, body) for s in rows]

        def show(results):
            if len(results) == 1:
                JsonDialog(self, f"{action.title()} · {rows[0].get('name')}", results[0]).exec()
            else:
                self.ctx.notify(f"{action.title()} completed for {len(results)} sources.")
            self.refresh()
        self.ctx.audit(f"source.{action}", f"{len(rows)} sources")
        self.ctx.run(work, long=True, on_result=show)

    def delete(self) -> None:
        rows = self.selected()
        if not rows or not self.ctx.confirm("Delete sources", f"Delete {len(rows)} source(s) and their snapshots?"):
            return
        self.ctx.audit("source.delete", f"{len(rows)} sources")
        self.ctx.run(lambda **_: [self.ctx.api.delete_source(s["source_id"]) for s in rows],
                     on_result=lambda _: self.refresh())


# ───────────────────────────── Maintenance ─────────────────────────────

class Maintenance(Page):
    title = "Maintenance & Recovery"
    subtitle = "Verify integrity, reclaim space, back up stores, recover stuck work, and clean orphaned records."

    def __init__(self, ctx):
        super().__init__(ctx)
        ops = [
            ("Full health check", "Integrity, orphans, stale jobs, duplicates and counts.",
             lambda: self.op("Full health check", self.ctx.data.health_report)),
            ("Integrity check", "Run SQLite integrity_check on both stores.",
             lambda: self.op("Integrity check", self.ctx.data.integrity)),
            ("Optimize & checkpoint", "PRAGMA optimize and WAL checkpoint.",
             lambda: self.op("Optimize", self.ctx.data.optimize)),
            ("Vacuum databases", "Reclaim free pages (can be slow).",
             lambda: self.op("Vacuum", self.ctx.data.vacuum, danger=True)),
            ("Backup now", "Verified online backup with rotation to the configured folder.",
             lambda: self.op("Backup", lambda **_: self.ctx.data.backup(self.ctx.cfg.backup_dir, self.ctx.cfg.backup_keep))),
            ("Orphan report", "Count records with missing parents.",
             lambda: self.op("Orphan report", self.ctx.data.orphans)),
            ("Clean orphans", "Delete orphaned chunks and documents.",
             lambda: self.op("Clean orphans", self.ctx.data.cleanup, danger=True)),
            ("Duplicate documents", "Find identical content within a collection.",
             lambda: self.op("Duplicate documents", self.ctx.data.duplicates)),
            ("Recover stuck jobs", "Re-queue running jobs whose lease expired.",
             lambda: self.op("Recover stuck jobs", self.ctx.data.recover_stale)),
            ("Purge old finished jobs", "Delete succeeded/cancelled jobs older than 30 days.",
             lambda: self.op("Purge finished jobs", lambda **_: self.ctx.data.purge_finished(30), danger=True)),
            ("Export manifest", "Write a JSON inventory of stats, collections and jobs.", self.manifest),
            ("Export inventory CSV", "One row per document across all collections.", self.inventory),
        ]
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, (title, body, slot) in enumerate(ops):
            f, lay = make_card(title, (14, 12, 14, 12), 6)
            d = QLabel(body)
            d.setObjectName("Muted")
            d.setWordWrap(True)
            lay.addWidget(d)
            lay.addStretch()
            lay.addWidget(btn("Run", slot))
            # Keep the cards inside Rashell's narrower three-pane center;
            # four fixed columns spilled underneath the inspector drawer.
            grid.addWidget(f, i // 3, i % 3)
        self.root.addLayout(grid)

        out, ol = make_card(None)
        row = QHBoxLayout()
        t = QLabel("Operation log")
        t.setObjectName("SectionTitle")
        row.addWidget(t)
        row.addStretch()
        row.addWidget(btn("Copy", lambda: QGuiApplication.clipboard().setText(self.output.toPlainText())))
        row.addWidget(btn("Clear", lambda: self.output.clear()))
        ol.addLayout(row)
        self.output = QPlainTextEdit()
        self.output.setObjectName("Mono")
        self.output.setReadOnly(True)
        ol.addWidget(self.output)
        self.root.addWidget(out, 1)

    def log_line(self, text: str) -> None:
        self.output.appendPlainText(f"[{datetime.now():%H:%M:%S}] {text}")

    def op(self, label, fn, danger=False) -> None:
        if not bool((self.ctx.api.user or {}).get("is_admin")):
            return self.ctx.notify("Administrator sign-in is required for maintenance operations.", True)
        if danger and not self.ctx.confirm(label, f"Run “{label}” now?"):
            return
        self.log_line(f"▶ {label}")
        self.ctx.audit(f"maintenance.{label}", "started")

        def ok(r):
            self.log_line(f"✔ {label}\n" + json.dumps(r, indent=2, default=str, ensure_ascii=False))
            self.ctx.audit(f"maintenance.{label}", "ok")
            if label == "Backup":
                self.ctx.cfg.last_backup = time.time()
                self.ctx.config.save()

        def fail(e):
            self.log_line(f"✘ {label}: {e}")
            self.ctx.audit(f"maintenance.{label}", str(e), False)
        self.ctx.run(fn, long=True, on_result=ok, on_error=fail)

    def manifest(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export manifest", "rama_manifest.json", "JSON (*.json)")
        if path:
            self.op("Export manifest", lambda **_: str(self.ctx.data.manifest(Path(path))))

    def inventory(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export inventory", "rama_inventory.csv", "CSV (*.csv)")
        if path:
            self.op("Export inventory", lambda **_: self.ctx.data.inventory_csv(Path(path)))


# ───────────────────────────── SQL Console ─────────────────────────────

class SqlConsole(Page):
    title = "SQL Console"
    subtitle = "Read-only queries against the local knowledge and job stores. Ctrl+Enter to run."

    def __init__(self, ctx):
        super().__init__(ctx)
        self.export_button = self.action("Export results", lambda: self.result.export_dialog("query.csv"))
        self.run_button = self.action("Run", self.run_query, "Primary")
        split = QSplitter(Qt.Horizontal)
        left, ll = make_card("Schema", (12, 12, 12, 12))
        self.schema_list = QListWidget()
        self.schema_list.itemClicked.connect(self.pick_table)
        ll.addWidget(self.schema_list, 1)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.db = QComboBox()
        self.db.addItem("Knowledge store", "knowledge")
        self.db.addItem("Jobs store", "jobs")
        self.limit = QSpinBox()
        self.limit.setRange(10, 20000)
        self.limit.setValue(1000)
        self.limit.setPrefix("limit ")
        top.addWidget(self.db)
        top.addWidget(self.limit)
        top.addStretch()
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        top.addWidget(self.status)
        rl.addLayout(top)
        vs = QSplitter(Qt.Vertical)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("Mono")
        self.editor.setPlainText("SELECT status, COUNT(*) AS n FROM documents GROUP BY status;")
        sc = QShortcut(QKeySequence("Ctrl+Return"), self.editor)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self.run_query)
        vs.addWidget(self.editor)
        self.result = DataTable(["—"])
        vs.addWidget(self.result)
        vs.setSizes([160, 460])
        rl.addWidget(vs, 1)
        split.addWidget(right)
        split.setSizes([280, 900])
        self.root.addWidget(split, 1)

    def refresh(self) -> None:
        is_admin = bool((self.ctx.api.user or {}).get("is_admin"))
        self.schema_list.setEnabled(is_admin)
        self.editor.setReadOnly(not is_admin)
        self.run_button.setEnabled(is_admin)
        self.export_button.setEnabled(is_admin)
        if not is_admin:
            self.schema_list.clear()
            self.result.setRowCount(0)
            self.status.setText("Administrator sign-in required for local database inspection.")
            return
        self.fetch(self.ctx.data.schema, on_result=self.fill_schema)

    def fill_schema(self, tables) -> None:
        self.schema_list.clear()
        for t in tables:
            it = QListWidgetItem(f"{t['db']}.{t['table']}  ({t['rows'] if t['rows'] is not None else '?'})")
            it.setToolTip(", ".join(t["columns"]))
            it.setData(Qt.UserRole, t)
            self.schema_list.addItem(it)

    def pick_table(self, item) -> None:
        t = item.data(Qt.UserRole)
        self.db.setCurrentIndex(self.db.findData(t["db"]))
        self.editor.setPlainText(f'SELECT * FROM "{t["table"]}" LIMIT 100;')

    def run_query(self) -> None:
        if not bool((self.ctx.api.user or {}).get("is_admin")):
            return self.ctx.notify("Administrator sign-in is required for the SQL Console.", True)
        q, which = self.editor.toPlainText(), self.db.currentData()
        self.status.setText("Running…")
        self.ctx.run(self.ctx.data.sql, which, q, self.limit.value(), on_result=self.show,
                     on_error=lambda e: self.status.setText(f"Error: {e}"))

    @staticmethod
    def cell(v) -> str:
        if v is None:
            return "NULL"
        if isinstance(v, (bytes, bytearray)):
            return f"<blob {len(v)} bytes>"
        return str(v)[:500]

    def show(self, d) -> None:
        cols = d["columns"] or ["(no columns)"]
        self.result.setSortingEnabled(False)
        self.result.setColumnCount(len(cols))
        self.result.setHorizontalHeaderLabels(cols)
        self.result.setSortingEnabled(True)
        self.result.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.result.set_rows(d["rows"], lambda r: [self.cell(v) for v in r])
        self.status.setText(f"{len(d['rows'])} row(s) · {d['elapsed_ms']} ms"
                            + (" · truncated" if d["truncated"] else ""))


# ───────────────────────────── Settings ─────────────────────────────

class SettingsPage(Page):
    title = "Settings & Diagnostics"
    subtitle = "Connection, local data paths, authentication, backups and raw backend configuration."

    def __init__(self, ctx):
        super().__init__(ctx)
        cfg = ctx.cfg
        conn, cl = make_card(None)
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(8)
        self.url = QLineEdit(cfg.backend_url)
        self.admin_key = QLineEdit(cfg.admin_key)
        self.admin_key.setEchoMode(QLineEdit.Password)
        self.admin_key.setPlaceholderText("Optional — for /api/admin/* routes")
        self.data_root = QLineEdit(str(cfg.data_path))
        self.config_path = QLineEdit(str(cfg.config_file))
        self.backup_dir = QLineEdit(cfg.backup_dir)
        self.workers = QSpinBox()
        self.workers.setRange(1, 32)
        self.workers.setValue(cfg.max_workers)
        self.refresh_s = QSpinBox()
        self.refresh_s.setRange(2, 300)
        self.refresh_s.setSuffix(" s")
        self.refresh_s.setValue(cfg.refresh_seconds)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 3600)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(cfg.request_timeout)
        self.backup_hours = QSpinBox()
        self.backup_hours.setRange(0, 720)
        self.backup_hours.setSuffix(" h")
        self.backup_hours.setSpecialValueText("Off")
        self.backup_hours.setValue(cfg.backup_every_hours)
        self.backup_keep = QSpinBox()
        self.backup_keep.setRange(1, 200)
        self.backup_keep.setValue(cfg.backup_keep)
        rows = [("Backend URL", self.url), ("Admin key", self.admin_key), ("Data root", self.data_root), ("Backend config", self.config_path),
                ("Backup folder", self.backup_dir), ("Worker threads", self.workers),
                ("Refresh interval", self.refresh_s), ("Request timeout", self.timeout),
                ("Auto-backup every", self.backup_hours), ("Backups to keep", self.backup_keep)]
        for i, (label, w) in enumerate(rows):
            g.addWidget(QLabel(label), i, 0)
            g.addWidget(w, i, 1)
        g.setColumnStretch(1, 1)
        cl.addLayout(g)
        self.auto = QCheckBox("Auto-refresh dashboard, jobs and status")
        self.auto.setChecked(cfg.auto_refresh)
        self.confirm = QCheckBox("Confirm destructive actions")
        self.confirm.setChecked(cfg.confirm_destructive)
        self.remember = QCheckBox("Remember sign-in session on this machine")
        self.remember.setChecked(cfg.remember_session)
        for w in (self.auto, self.confirm, self.remember):
            cl.addWidget(w)
        row = QHBoxLayout()
        row.addWidget(btn("Save settings", self.save, "Primary"))
        row.addWidget(btn("Test connection", self.test))
        row.addWidget(btn("Open data folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.cfg.data_path)))))
        row.addStretch()
        self.test_label = QLabel("")
        self.test_label.setObjectName("Muted")
        row.addWidget(self.test_label)
        cl.addLayout(row)
        self.root.addWidget(conn)

        raw, rl = make_card("Raw backend config")
        self.raw = QPlainTextEdit()
        self.raw.setObjectName("Mono")
        rl.addWidget(self.raw, 1)
        brow = QHBoxLayout()
        brow.addWidget(btn("Load", self.load_config))
        brow.addWidget(btn("Format JSON", self.format_config))
        brow.addWidget(btn("Save (with backup)", self.save_config, "Primary"))
        brow.addStretch()
        rl.addLayout(brow)
        self.root.addWidget(raw, 1)

    def save(self) -> None:
        c = self.ctx.cfg
        c.backend_url, c.data_root = self.url.text().strip(), self.data_root.text().strip()
        c.admin_key = self.admin_key.text().strip()
        c.config_path, c.backup_dir = self.config_path.text().strip(), self.backup_dir.text().strip()
        c.max_workers, c.refresh_seconds, c.request_timeout = self.workers.value(), self.refresh_s.value(), self.timeout.value()
        c.backup_every_hours, c.backup_keep = self.backup_hours.value(), self.backup_keep.value()
        c.auto_refresh, c.confirm_destructive = self.auto.isChecked(), self.confirm.isChecked()
        c.remember_session = self.remember.isChecked()
        errors = c.validate()
        if errors:
            return QMessageBox.warning(self, "Invalid settings", "\n".join(errors)) and None
        self.ctx.config.save()
        if c.backend_url.rstrip("/") != self.ctx.api.base_url:
            self.ctx.api.set_base(c.backend_url)
        self.ctx.api.admin_key = c.admin_key
        self.ctx.api.timeout = c.request_timeout
        self.ctx.data = DataStore(c.data_path)
        self.ctx.pool.setMaxThreadCount(c.max_workers)
        if not c.remember_session:
            SESSION_FILE.unlink(missing_ok=True)
        self.ctx.audit("settings.save", c.backend_url)
        self.ctx.settings_changed.emit()
        self.ctx.notify("Settings saved.")

    def test(self) -> None:
        url = self.url.text().strip()
        self.test_label.setText("Testing…")
        self.ctx.run(lambda **_: API(url, 6).health(), on_result=lambda r: self.test_label.setText(
            f"✔ online · {r.get('latency_ms')} ms"), on_error=lambda e: self.test_label.setText(f"✘ {clip(e, 90)}"))

    def load_config(self) -> None:
        try:
            self.raw.setPlainText(Path(self.config_path.text()).expanduser().read_text("utf-8"))
        except OSError as exc:
            self.ctx.notify(str(exc), True)

    def format_config(self) -> None:
        try:
            self.raw.setPlainText(json.dumps(json.loads(self.raw.toPlainText()), indent=2, ensure_ascii=False))
        except ValueError as exc:
            self.ctx.notify(f"Invalid JSON: {exc}", True)

    def save_config(self) -> None:
        path = Path(self.config_path.text()).expanduser()
        try:
            data = json.loads(self.raw.toPlainText())
        except ValueError as exc:
            return self.ctx.notify(f"Invalid JSON: {exc}", True)
        try:
            if path.exists():
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                path.with_name(f"{path.name}.{stamp}.bak").write_text(path.read_text("utf-8"), "utf-8")
                for old in sorted(path.parent.glob(path.name + ".*.bak"))[:-5]:
                    old.unlink(missing_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(data, indent=2, ensure_ascii=False))
            os.replace(tmp, path)
        except OSError as exc:
            return self.ctx.notify(str(exc), True)
        self.ctx.audit("backend_config.save", str(path))
        self.ctx.notify("Backend config saved (timestamped backup kept).")


# ───────────────────────────── Logs ─────────────────────────────

class Logs(Page):
    title = "Logs & Audit Trail"
    subtitle = "Application log with level/text filtering, plus the local audit history."
    auto_every = 4.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.action("Open folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(APP_HOME))))
        self.action("Copy", lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        self.action("Clear log", self.clear_log, "Danger")
        self.action("Refresh", self.refresh)
        bar = QHBoxLayout()
        self.source = QComboBox()
        self.source.addItems(["Application log", "Audit trail"])
        self.source.currentIndexChanged.connect(self.refresh)
        self.level = QComboBox()
        self.level.addItems(["All levels", "ERROR", "WARNING", "INFO"])
        self.level.currentIndexChanged.connect(self.refresh)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter text…")
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(300)
        self._filter_timer.timeout.connect(self.refresh)
        self.filter.textChanged.connect(lambda _t: self._filter_timer.start())
        self.follow = QCheckBox("Follow")
        self.follow.setChecked(True)
        for w in (self.source, self.level):
            bar.addWidget(w)
        bar.addWidget(self.filter, 1)
        bar.addWidget(self.follow)
        self.root.addLayout(bar)
        self.text = QPlainTextEdit()
        self.text.setObjectName("Mono")
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.root.addWidget(self.text, 1)

    def refresh(self, *_) -> None:
        audit = self.source.currentIndex() == 1
        lines = tail_lines(AUDIT_FILE if audit else LOG_FILE)
        if audit:
            out = []
            for row in lines:
                try:
                    d = json.loads(row)
                    out.append(f"{d.get('ts')} | {'OK ' if d.get('ok') else 'ERR'} | {d.get('action')} | {d.get('detail')}")
                except ValueError:
                    out.append(row)
            lines = out
        lvl, needle = self.level.currentText(), self.filter.text().lower()
        if lvl != "All levels":
            lines = [ln for ln in lines if f"| {lvl}" in ln]
        if needle:
            lines = [ln for ln in lines if needle in ln.lower()]
        bar = self.text.verticalScrollBar()
        pos = bar.value()
        self.text.setPlainText("\n".join(lines))
        bar.setValue(bar.maximum() if self.follow.isChecked() else pos)

    def clear_log(self) -> None:
        audit = self.source.currentIndex() == 1
        target = AUDIT_FILE if audit else LOG_FILE
        label = "audit trail" if audit else "application log"
        if not self.ctx.confirm("Clear log", f"Delete all entries in the {label}? This cannot be undone."):
            return
        try:
            target.write_text("", encoding="utf-8")
            self.ctx.notify(f"{label} cleared")
        except OSError as exc:
            self.ctx.notify(f"Could not clear log: {exc}", True)
        self.refresh()


# ───────────────────────────── dialogs ─────────────────────────────

class LoginDialog(QDialog):
    def __init__(self, ctx):
        super().__init__(ctx.window)
        self.ctx = ctx
        self.setWindowTitle("Sign in to Rama")
        self.setModal(True)
        self.resize(430, 260)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 22, 22, 22)
        title = QLabel("Connect to Rama")
        title.setStyleSheet("font-size:20px;font-weight:800;")
        sub = QLabel(f"{ctx.api.base_url}\nAuthenticate to unlock collections, search, chat and admin operations.")
        sub.setObjectName("Muted")
        sub.setWordWrap(True)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(8)
        self.url = QLineEdit(ctx.api.base_url)
        self.url.setPlaceholderText("Server URL")
        self.username = QLineEdit(ctx.cfg.username)
        self.username.setPlaceholderText("Username")
        self.password = QLineEdit()
        self.password.setPlaceholderText("Password")
        self.password.setEchoMode(QLineEdit.Password)
        self.password.returnPressed.connect(self.login)
        lay.addWidget(self.url)
        lay.addWidget(self.username)
        lay.addWidget(self.password)
        row = QHBoxLayout()
        row.addWidget(btn("Continue offline", self.reject, "Ghost"))
        dev = btn("Dev", self.dev_login, "Ghost")
        dev.setToolTip("Sign in without a password (localhost only)")
        row.addWidget(dev)
        row.addStretch()
        self.go = btn("Sign in", self.login, "Primary")
        row.addWidget(self.go)
        lay.addLayout(row)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        (self.password if self.username.text() else self.username).setFocus()

    def login(self) -> None:
        self.go.setEnabled(False)
        self.status.setText("Signing in…")
        self.ctx.sign_in(self.url.text().strip() or self.ctx.api.base_url,
                         self.username.text().strip(), self.password.text(),
                         on_ok=self.accept,
                         on_fail=lambda e: (self.status.setText(e), self.go.setEnabled(True)), quiet=True)

    def dev_login(self) -> None:
        self.go.setEnabled(False)
        self.status.setText("Dev sign-in…")
        self.ctx.sign_in_dev(self.url.text().strip() or self.ctx.api.base_url,
                             on_ok=self.accept,
                             on_fail=lambda e: (self.status.setText(e), self.go.setEnabled(True)), quiet=True)


class BackendLoginPage(QWidget):
    """In-shell sign-in/register screen styled after Rama's web AuthPage."""

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self.ctx = shell._rms_main.ctx
        self.mode = "login"
        self._show_password = False
        self._registration_open: bool | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.addStretch(1)
        center = QHBoxLayout()
        center.addStretch(1)
        self.card = QFrame()
        self.card.setObjectName("RMSLoginCard")
        self.card.setMaximumWidth(470)
        self.card.setMinimumWidth(340)
        form = QVBoxLayout(self.card)
        form.setContentsMargins(28, 26, 28, 26)
        form.setSpacing(11)
        brand = QLabel("◈  Rama")
        brand.setObjectName("RMSLoginBrand")
        form.addWidget(brand)
        self.title = QLabel("Sign in to Rama")
        self.title.setObjectName("RMSLoginTitle")
        form.addWidget(self.title)
        self.subtitle = QLabel("Your conversations, knowledge and projects live on this Rama server.")
        self.subtitle.setObjectName("Muted")
        self.subtitle.setWordWrap(True)
        form.addWidget(self.subtitle)

        self.names_row = QWidget()
        names = QHBoxLayout(self.names_row)
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(8)
        self.first_name = self._field("First name", "Given name")
        self.last_name = self._field("Last name", "Family name")
        names.addWidget(self.first_name)
        names.addWidget(self.last_name)
        form.addWidget(self.names_row)
        self.username = self._field("Username or email", "Username or email")
        form.addWidget(self.username)
        self.email = self._field("Email", "Email")
        form.addWidget(self.email)
        self.password = self._field("Password", "Password")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        pwrow = QHBoxLayout()
        pwrow.setSpacing(6)
        pwrow.addWidget(self.password, 1)
        self.reveal = QPushButton("Show")
        self.reveal.setObjectName("RMSLoginReveal")
        self.reveal.clicked.connect(self._toggle_password)
        pwrow.addWidget(self.reveal)
        form.addLayout(pwrow)
        self.confirm = self._field("Confirm password", "Confirm password")
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        form.addWidget(self.confirm)
        self.url = self._field("Backend", "Backend URL")
        self.url.setText(self.ctx.api.base_url)
        form.addWidget(self.url)
        self.error = QLabel("")
        self.error.setObjectName("RMSLoginError")
        self.error.setWordWrap(True)
        form.addWidget(self.error)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        form.addWidget(self.status)
        self.submit = QPushButton("Sign in")
        self.submit.setObjectName("RMSLoginSubmit")
        self.submit.clicked.connect(self._submit)
        form.addWidget(self.submit)
        self.dev = QPushButton("Dev")
        self.dev.setObjectName("RMSLoginDev")
        self.dev.setToolTip("Passwordless development login, supported by the local backend")
        self.dev.clicked.connect(self._dev_login)
        form.addWidget(self.dev)
        self.switch = QPushButton("Need an account? Register")
        self.switch.setObjectName("RMSLoginSwitch")
        self.switch.clicked.connect(self._switch_mode)
        form.addWidget(self.switch)
        center.addWidget(self.card)
        center.addStretch(1)
        outer.addLayout(center)
        outer.addStretch(1)
        self._refresh_mode()
        self._load_auth_config()

    def _field(self, placeholder: str, accessible: str) -> QLineEdit:
        field = QLineEdit()
        field.setPlaceholderText(placeholder)
        field.setAccessibleName(accessible)
        return field

    def _load_auth_config(self) -> None:
        api = self.ctx.api
        url = self.url.text().strip() or api.base_url
        def work():
            if url.rstrip("/") != api.base_url:
                probe = API(url, self.ctx.cfg.timeout_seconds)
                return probe.get("/api/auth/config", retries=0)
            return api.get("/api/auth/config", retries=0)
        self.ctx.run(work, on_result=self._apply_auth_config,
                     on_error=lambda _e: self._apply_auth_config({"registration_open": False}))

    def _apply_auth_config(self, config) -> None:
        self._registration_open = bool((config or {}).get("registration_open"))
        self.switch.setVisible(self._registration_open or self.mode == "register")
        if not self._registration_open and self.mode == "register":
            self.mode = "login"
        self._refresh_mode()
        self.shell._style_login_page()

    def _refresh_mode(self) -> None:
        register = self.mode == "register"
        self.title.setText("Create your Rama account" if register else "Sign in to Rama")
        self.subtitle.setText(
            "Registration creates an account on this Rama server." if register else
            "Your conversations, knowledge and projects live on this Rama server.")
        self.names_row.setVisible(register)
        self.email.setVisible(register)
        self.confirm.setVisible(register)
        self.submit.setText("Create account" if register else "Sign in")
        self.dev.setVisible(not register)
        self.switch.setText("Have an account? Sign in" if register else "Need an account? Register")

    def _switch_mode(self) -> None:
        if self._registration_open is False and self.mode != "register":
            return
        self.mode = "login" if self.mode == "register" else "register"
        self.error.clear()
        self._refresh_mode()
        self.shell._style_login_page()

    def _toggle_password(self) -> None:
        self._show_password = not self._show_password
        mode = QLineEdit.EchoMode.Normal if self._show_password else QLineEdit.EchoMode.Password
        self.password.setEchoMode(mode)
        self.confirm.setEchoMode(mode)
        self.reveal.setText("Hide" if self._show_password else "Show")

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.submit.setEnabled(not busy)
        self.dev.setEnabled(not busy)
        self.switch.setEnabled(not busy)
        self.status.setText(message)

    def _submit(self) -> None:
        username = self.username.text().strip()
        password = self.password.text()
        base_url = self.url.text().strip() or self.ctx.api.base_url
        self.error.clear()
        if not username or not password:
            self.error.setText("Enter your username and password.")
            return
        self._set_busy(True, "Creating account…" if self.mode == "register" else "Signing in…")
        def success():
            self._set_busy(False, "Signed in successfully.")
            self.password.clear()
            self.confirm.clear()
            self.shell.navigate_workspace("dashboard")
            self.shell._rms_main.refresh_status()
            self.shell._sync_auth_inspector()
        def failure(message):
            self._set_busy(False)
            self.error.setText(str(message))
        if self.mode == "register":
            if not self.email.text().strip():
                return failure("Enter your email address.")
            if password != self.confirm.text():
                return failure("Passwords do not match.")
            self.ctx.register_account(
                base_url, username=username, email=self.email.text().strip(),
                password=password, confirm_password=self.confirm.text(),
                first_name=self.first_name.text().strip(),
                last_name=self.last_name.text().strip(),
                on_ok=success, on_fail=failure)
        else:
            self.ctx.sign_in(base_url, username, password, on_ok=success,
                             on_fail=failure, quiet=True)

    def _dev_login(self) -> None:
        self.error.clear()
        self._set_busy(True, "Development sign-in…")
        self.ctx.sign_in_dev(
            self.url.text().strip() or self.ctx.api.base_url,
            on_ok=lambda: (self._set_busy(False, "Signed in successfully."),
                           self.shell.navigate_workspace("dashboard"),
                           self.shell._rms_main.refresh_status(),
                           self.shell._sync_auth_inspector()),
            on_fail=lambda message: (self._set_busy(False), self.error.setText(str(message))),
            quiet=True)


class CommandPalette(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("Command Palette")
        self.setModal(True)
        self.resize(580, 440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type a command or page name…")
        self.search.textChanged.connect(self.filter)
        self.search.installEventFilter(self)
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.itemActivated.connect(self.run_item)
        self.list.itemClicked.connect(self.run_item)
        lay.addWidget(self.list)
        self.commands = window.palette_commands()
        self.filter("")
        self.search.setFocus()

    @staticmethod
    def score(needle: str, hay: str) -> int:
        n, h = needle.lower(), hay.lower()
        if not n:
            return 1
        if n in h:
            return 100 - h.index(n)
        it = iter(h)
        return 10 if all(ch in it for ch in n) else 0

    def filter(self, text: str) -> None:
        scored = [(self.score(text.strip(), f"{label} {hint}"), label, hint, fn)
                  for label, hint, fn in self.commands]
        self.list.clear()
        for s, label, hint, fn in sorted((x for x in scored if x[0] > 0), key=lambda x: -x[0]):
            it = QListWidgetItem(f"{label}    ·    {hint}" if hint else label)
            it.setData(Qt.UserRole, fn)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def eventFilter(self, obj, ev):
        if obj is self.search and ev.type() == ev.Type.KeyPress:
            key = ev.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                row = self.list.currentRow() + (1 if key == Qt.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter) and self.list.currentItem():
                self.run_item(self.list.currentItem())
                return True
        return super().eventFilter(obj, ev)

    def run_item(self, item) -> None:
        fn = item.data(Qt.UserRole)
        self.accept()
        if fn:
            QTimer.singleShot(0, fn)


class ToastHost(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        self.lay.setAlignment(Qt.AlignTop)
        self.items: list[QLabel] = []

    def push(self, text: str, error: bool = False) -> None:
        lab = QLabel(clip(text, 400))
        lab.setWordWrap(True)
        lab.setMaximumWidth(380)
        lab.setStyleSheet(
            "background:#2a1720;border:1px solid #5c2637;border-radius:8px;padding:9px 14px;color:#ffb3c4;font-weight:600;"
            if error else
            "background:#10251a;border:1px solid #1f5134;border-radius:8px;padding:9px 14px;color:#86efac;font-weight:600;")
        self.lay.addWidget(lab, 0, Qt.AlignRight)
        self.items.append(lab)
        while len(self.items) > 4:
            self._drop(self.items[0])
        self.raise_()
        QTimer.singleShot(7000 if error else 4500, lambda l=lab: self._drop(l))

    def _drop(self, lab: QLabel) -> None:
        if lab in self.items:
            self.items.remove(lab)
            self.lay.removeWidget(lab)
            lab.deleteLater()


# ───────────────────────────── application context ─────────────────────────────

class AppContext(QObject):
    auth_lost = Signal()
    auth_changed = Signal()
    settings_changed = Signal()

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.config = ConfigManager()
        cfg = self.config.config
        self.api = API(cfg.backend_url, cfg.request_timeout, cfg.admin_key)
        self.api.on_auth_lost = self.auth_lost.emit
        if cfg.remember_session:
            self.api.load_session()
        self.data = DataStore(cfg.data_path)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(cfg.max_workers)
        self.long_pool = QThreadPool(self)
        self.long_pool.setMaxThreadCount(4)
        self._live: set[Task] = set()

    @property
    def cfg(self) -> AppConfig:
        return self.config.config

    # ── tasks
    def run(self, fn, *args, on_result=None, on_error=None, on_progress=None, on_event=None,
            on_done=None, long=False, **kwargs) -> Task:
        task = Task(fn, args, kwargs, on_result, on_error if on_error is not None else self._default_error,
                    on_progress, on_event, on_done, long)
        task.finished.connect(self._reap)
        self._live.add(task)
        (self.long_pool if long else self.pool).start(_Runnable(task))
        return task

    def _default_error(self, message: str) -> None:
        self.notify(message, True)

    @Slot()
    def _reap(self) -> None:
        for t in [t for t in self._live if t.is_done]:
            self._live.discard(t)
            t.deleteLater()

    def busy_long_tasks(self) -> list[Task]:
        return [t for t in self._live if t.long and not t.is_done]

    def shutdown(self) -> None:
        for t in list(self._live):
            t.cancel()
        self.pool.waitForDone(1500)
        self.long_pool.waitForDone(1500)

    # ── feedback
    def notify(self, message: str, error: bool = False) -> None:
        log.log(logging.ERROR if error else logging.INFO, message)
        toast = getattr(self.window, "toast", None)
        if toast is not None:
            toast(message, error)
        bar = getattr(self.window, "statusBar", None)
        if bar is not None:
            bar().showMessage(clip(message, 160), 6000)

    def status(self, message: str) -> None:
        self.window.statusBar().showMessage(message, 4000)

    def audit(self, action: str, detail: str = "", ok: bool = True) -> None:
        self.config.audit(action, detail, ok)

    def confirm(self, title: str, text: str) -> bool:
        if not self.cfg.confirm_destructive:
            return True
        return QMessageBox.question(self.window, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def confirm_typed(self, title: str, text: str, expected: str) -> bool:
        if not self.cfg.confirm_destructive:
            return True
        val, ok = QInputDialog.getText(self.window, title, f"{text}\n\nType “{expected}” to confirm:")
        return bool(ok) and val.strip() == expected

    # ── collections
    def collections_any(self, force: bool = False):
        try:
            return self.api.collections(force), "api"
        except ApiError as exc:
            log.info("collections via local store: %s", exc)
            return self.data.collections(), "local"

    def fetch_collections(self, cb, force: bool = False) -> None:
        self.run(self.collections_any, force, on_result=lambda r: cb(r[0], r[1]),
                 on_error=lambda e: log.info("collections unavailable: %s", e))

    def pick_collection(self, cols: list, title: str):
        if not cols:
            self.notify("No collections available.", True)
            return None
        labels = [f"{c.get('name', 'Untitled')}  [{str(c.get('collection_id'))[:8]}]" for c in cols]
        choice, ok = QInputDialog.getItem(self.window, title, "Target collection:", labels, 0, False)
        return cols[labels.index(choice)] if ok else None

    # ── auth
    def sign_in(self, base_url: str, username: str, password: str, on_ok=None, on_fail=None,
                quiet: bool = False) -> None:
        def job(**_):
            if base_url.rstrip("/") != self.api.base_url:
                self.api.set_base(base_url)
            return self.api.login(username, password)

        def ok(data):
            self.cfg.username, self.cfg.backend_url = username, self.api.base_url
            self.config.save()
            if self.cfg.remember_session:
                self.api.save_session()
            self.audit("auth.login", username)
            self.auth_changed.emit()
            self.notify(f"Signed in as {(data.get('user') or {}).get('username', username)}.")
            if on_ok:
                on_ok()

        def fail(msg):
            self.audit("auth.login", f"{username}: {msg}", False)
            if on_fail:
                on_fail(msg)
            if not quiet:
                self.notify(msg, True)
        self.run(job, on_result=ok, on_error=fail)

    def sign_in_dev(self, base_url: str, on_ok=None, on_fail=None, quiet: bool = False) -> None:
        """Passwordless dev sign-in via /api/auth/dev-login (loopback only)."""
        def job(**_):
            if base_url.rstrip("/") != self.api.base_url:
                self.api.set_base(base_url)
            return self.api.dev_login()

        def ok(data):
            self.cfg.backend_url = self.api.base_url
            self.config.save()
            if self.cfg.remember_session:
                self.api.save_session()
            self.audit("auth.dev_login", (data.get("user") or {}).get("username", ""))
            self.auth_changed.emit()
            self.notify(f"Dev signed in as {(data.get('user') or {}).get('username', 'admin')}.")
            if on_ok:
                on_ok()

        def fail(msg):
            self.audit("auth.dev_login", msg, False)
            if on_fail:
                on_fail(msg)
            if not quiet:
                self.notify(msg, True)
        self.run(job, on_result=ok, on_error=fail)

    def register_account(self, base_url: str, *, username: str, email: str,
                         password: str, confirm_password: str,
                         first_name: str = "", last_name: str = "",
                         on_ok=None, on_fail=None) -> None:
        """Register through the same backend auth endpoint used by the web UI."""
        def job(**_):
            if base_url.rstrip("/") != self.api.base_url:
                self.api.set_base(base_url)
            return self.api.register(
                username=username, email=email, password=password,
                confirm_password=confirm_password,
                first_name=first_name, last_name=last_name)

        def ok(data):
            self.cfg.username = username
            self.cfg.backend_url = self.api.base_url
            self.config.save()
            if self.cfg.remember_session:
                self.api.save_session()
            self.audit("auth.register", username)
            self.auth_changed.emit()
            self.notify(f"Account created · signed in as {(data.get('user') or {}).get('username', username)}.")
            if on_ok:
                on_ok()

        def fail(message):
            self.audit("auth.register", f"{username}: {message}", False)
            if on_fail:
                on_fail(message)
            else:
                self.notify(message, True)
        self.run(job, on_result=ok, on_error=fail)


# ───────────────────────────── Systems ─────────────────────────────

REPO_ROOT = Path(__file__).resolve().parents[3]
SIDECAR_DIR = REPO_ROOT / "archive" / "rama-intelligence" / "rms" / "sidecars"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _sidecar_pid(name: str) -> int | None:
    try:
        return int((SIDECAR_DIR / "logs" / f"{name}.pid").read_text().strip())
    except (OSError, ValueError):
        return None


class Systems(Page):
    title = "Systems"
    subtitle = "Backend services, sidecars and the ingestion worker — status, throughput and control."
    auto_every = 2.0

    def __init__(self, ctx):
        super().__init__(ctx)
        self.action("Refresh", self.refresh)
        self.action("Restart all", self.restart_all, "Danger")
        self.action("Reset corpus", self.reset_corpus, "Danger",
                    "Wipe indexed documents and conversations")

        row = QHBoxLayout()
        row.setSpacing(12)
        self.cards: dict[str, StatCard] = {}
        for key, label, color in [("backend", "Backend :8798", "#6cc7ff"),
                                  ("rerank", "Rerank :8800", "#c084fc"),
                                  ("worker", "Ingest worker", "#fbbf24"),
                                  ("queue", "Queue depth", "#fb7185")]:
            c = StatCard(label, color)
            self.cards[key] = c
            row.addWidget(c)
        self.root.addLayout(row)

        ctl, cl = make_card("Service control")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.svc_rows: dict[str, dict[str, Any]] = {}
        services = [("backend", "Rama backend", "launchd"),
                    ("rerank", "Rerank service", "sidecar"),
                    ("worker", "Ingestion worker", "in-process")]
        for i, (key, label, kind) in enumerate(services):
            name_l = QLabel(label); name_l.setStyleSheet("font-weight:600;")
            state_l = QLabel("—"); state_l.setObjectName("Muted")
            lat_l = QLabel("—"); lat_l.setObjectName("Muted")
            btns = QHBoxLayout()
            pause_b = btn("Pause", lambda _=False, k=key: self.service_action(k, "pause"))
            resume_b = btn("Resume", lambda _=False, k=key: self.service_action(k, "resume"))
            kill_b = btn("Kill", lambda _=False, k=key: self.service_action(k, "kill"), "Danger")
            respawn_b = btn("Respawn", lambda _=False, k=key: self.service_action(k, "respawn"), "Primary")
            for b in (pause_b, resume_b, kill_b, respawn_b):
                btns.addWidget(b)
            btns.addStretch()
            grid.addWidget(name_l, i, 0)
            grid.addWidget(state_l, i, 1)
            grid.addWidget(lat_l, i, 2)
            grid.addLayout(btns, i, 3)
            self.svc_rows[key] = {"state": state_l, "latency": lat_l, "kind": kind,
                                  "pause": pause_b, "resume": resume_b,
                                  "kill": kill_b, "respawn": respawn_b}
        # backend "kill" is launchctl kickstart -k — a restart, not a stop.
        self.svc_rows["backend"]["kill"].setText("Restart")
        grid.setColumnStretch(3, 1)
        cl.addLayout(grid)
        cl.addStretch()
        self.root.addWidget(ctl)

        jc, jl = make_card("Ingestion queue")
        self.jobs_table = DataTable(["JOB", "STATUS", "STAGE", "PROGRESS", "UPDATED"],
                                    key=lambda j: j["job_id"], widths=[300, 100, 140, 120, 140])
        jl.addWidget(self.jobs_table)
        self.root.addWidget(jc, 1)

    # ── probes ──────────────────────────────────────────────────────────
    def collect(self, **_) -> dict:
        out: dict[str, Any] = {"api": False}
        api = self.ctx.api
        try:
            h = api.health()
            out["api"] = True
            out["backend"] = {"ok": True, "latency": h.get("latency_ms")}
        except Exception as exc:
            out["backend"] = {"ok": False, "error": str(exc)}
        for key, url in (("rerank", "http://127.0.0.1:8800/health"),):
            t0 = time.perf_counter()
            try:
                r = requests.get(url, timeout=3)
                out[key] = {"ok": r.ok, "latency": round((time.perf_counter() - t0) * 1000)}
            except Exception:
                out[key] = {"ok": False, "latency": None}
        if api.user:
            try:
                out["systems"] = api.get("/api/admin/systems")
            except ApiError:
                out["systems"] = None
            try:
                t = api.tasks(limit=30)
                out["jobs"] = [task_row_to_job(x) for x in (t.get("tasks") or [])]
                out["counts"] = t.get("counts") or {}
            except ApiError:
                out["jobs"], out["counts"] = [], {}
        else:
            out["systems"], out["jobs"], out["counts"] = None, [], {}
        return out

    def refresh(self) -> None:
        self.fetch(self.collect, on_result=self.apply)

    # ── render ──────────────────────────────────────────────────────────
    def apply(self, d: dict) -> None:
        def card(key, text, sub=""):
            self.cards[key].set(text, sub)
        b = d.get("backend") or {}
        card("backend", "ONLINE" if b.get("ok") else "DOWN",
             f"{b.get('latency')} ms" if b.get("latency") is not None else clip(b.get("error", ""), 60))
        for key, label in (("rerank", "Rerank"),):
            s = d.get(key) or {}
            card(key, "ONLINE" if s.get("ok") else "DOWN",
                 f"{s.get('latency')} ms" if s.get("latency") is not None else "unreachable")
        systems = d.get("systems")
        systems_ok = isinstance(systems, dict) and bool(systems)
        w = (systems or {}).get("ingest_worker") or {}
        if systems_ok:
            card("worker", ("PAUSED" if w.get("paused") else "RUNNING") if w.get("alive") else "DOWN",
                 "durable queue worker" if w.get("alive") else "not mounted")
        else:
            # /api/admin/systems needs the admin key — show unknown, not a false DOWN.
            card("worker", "—", "admin key required")
        counts = d.get("counts") or {}
        queued = sum(int(counts.get(k, 0) or 0) for k in ("queued", "running"))
        card("queue", str(queued),
             f"{counts.get('running', 0)} running · {counts.get('failed', 0)} failed")

        for key, row in self.svc_rows.items():
            kind = row["kind"]
            if kind == "launchd":
                state = "ONLINE" if b.get("ok") else "DOWN"
                lat = f"{b.get('latency')} ms" if b.get("latency") is not None else "—"
            elif kind == "sidecar":
                s = d.get(key) or {}
                state = "ONLINE" if s.get("ok") else "DOWN"
                lat = f"{s.get('latency')} ms" if s.get("latency") is not None else "—"
            else:
                state = ("PAUSED" if w.get("paused") else "RUNNING") if w.get("alive") else "DOWN"
                lat = "in-process"
            row["state"].setText(state)
            row["state"].setStyleSheet(f"color:{'#4ade80' if state == 'ONLINE' or state == 'RUNNING' else '#fb7185' if state == 'DOWN' else '#fbbf24'};")
            row["latency"].setText(lat)
            # Only the in-process worker supports pause/resume. Sidecars are
            # SIGSTOP/SIGCONT'd, which freezes them mid-query — kill/respawn only.
            can_pause = kind == "in-process" and state in ("ONLINE", "RUNNING", "PAUSED")
            # worker pause/resume hits /api/admin/* which needs X-Rama-Admin-Key
            admin_ok = bool(getattr(self.ctx.api, "admin_key", "")) or kind != "in-process"
            row["pause"].setEnabled(can_pause and state != "PAUSED" and admin_ok)
            row["resume"].setEnabled(can_pause and state == "PAUSED" and admin_ok)
            # in-process services (the ingest worker) only support pause/resume —
            # kill/respawn has no supervisor path and always errors.
            row["kill"].setEnabled(kind != "in-process" and state in ("ONLINE", "RUNNING", "PAUSED"))
            row["respawn"].setEnabled(kind != "in-process")

        jobs = d.get("jobs") or []
        self.jobs_table.set_rows(jobs[:30], lambda j: [
            j["filename"] or j["kind"], j["status"], str(j["stage"] or "—"),
            bar_text(j["progress"], 8), fmt_ts(j["updated_at"] or j["created_at"])])

    # ── actions ─────────────────────────────────────────────────────────
    def service_action(self, key: str, action: str) -> None:
        row = self.svc_rows[key]
        if action == "pause" and not self.ctx.confirm("Pause", f"Pause {key}?"):
            return
        if action == "kill" and not self.ctx.confirm("Kill", f"Kill {key}? It will be respawned by its supervisor."):
            return
        if action == "respawn" and not self.ctx.confirm("Respawn", f"Restart {key}?"):
            return
        self.ctx.audit(f"systems.{key}.{action}")
        self.ctx.run(lambda: self._svc_action(key, action),
                     on_result=lambda r: (self.ctx.notify(r), self.refresh()),
                     on_error=lambda e: self.ctx.notify(str(e), True))

    def _svc_action(self, key: str, action: str) -> str:
        if key == "backend":
            if action in ("kill", "respawn"):
                subprocess.run(["launchctl", "kickstart", "-k",
                                f"gui/{os.getuid()}/com.rama.backend"],
                               capture_output=True, timeout=30)
                return "backend restarted"
            raise ApiError("Backend pause/resume is not supported; use the ingest worker controls.")
        if key == "worker":
            path = "/api/admin/ingest/pause" if action == "pause" else "/api/admin/ingest/resume"
            if action in ("pause", "resume"):
                self.ctx.api.post(path, {})
                return f"worker {action}d"
            raise ApiError("Worker kill/respawn: use Restart all or the backend controls.")
        # sidecars: SIGSTOP/SIGCONT/SIGKILL on the recorded pid; watchdog revives kills
        pid = _sidecar_pid(key)
        if pid is None or not _pid_alive(pid):
            if action == "respawn":
                subprocess.run(["sh", str(SIDECAR_DIR / "start_sidecars.sh")],
                               capture_output=True, timeout=120, cwd=str(SIDECAR_DIR))
                return f"{key} respawn requested"
            raise ApiError(f"{key} is not running")
        sig = {"pause": signal.SIGSTOP, "resume": signal.SIGCONT, "kill": signal.SIGKILL,
               "respawn": signal.SIGKILL}[action]
        os.kill(pid, sig)
        if action == "respawn":
            time.sleep(1)
            subprocess.run(["sh", str(SIDECAR_DIR / "start_sidecars.sh")],
                           capture_output=True, timeout=120, cwd=str(SIDECAR_DIR))
        return f"{key} {action}d"

    def restart_all(self) -> None:
        dash = getattr(getattr(self.ctx, "window", None), "pages", {}).get("dashboard")
        if dash is not None:
            dash.respawn_all()
        else:
            self.ctx.notify("Dashboard page not available for restart-all.", True)

    def reset_corpus(self) -> None:
        if not self.ctx.api.user:
            self.ctx.notify("Sign in first — corpus reset requires an admin session.", True)
            return
        typed = self.ctx.confirm_typed(
            "Reset knowledge corpus",
            "This deletes ALL documents, chunks, sources and conversations; collections and accounts "
            "are kept. External vector files are not managed here. Refresh and regenerate them in "
            "Rama Vector Store Manager after the reset. Type RESET to confirm.",
            "RESET")
        if not typed:
            return
        self.ctx.audit("systems.reset_corpus")

        def do():
            return self.ctx.api.post("/api/admin/rag/reset", {})
        self.ctx.run(do, on_result=lambda r: (self.ctx.notify(f"Corpus reset: {r}"), self.refresh()),
                     on_error=lambda e: self.ctx.notify(str(e), True))


# ───────────────────────────── main window ─────────────────────────────

class MainWindow(QMainWindow):
    SECTIONS = [
        ("Overview", [("dashboard", "Dashboard", "◈", Dashboard)]),
        ("Data", [("library", "Library", "▤", Library), ("ingest", "Ingest", "⇪", Ingest),
                  ("sources", "Sources", "◎", Sources)]),
        ("Retrieval", [("search", "Search", "⌕", Search), ("chat", "Chat", "✦", Chat),
                       ("evaluation", "Evaluation Lab", "◉", EvaluationLab)]),
        ("Operations", [("jobs", "Jobs", "⚙", Jobs), ("maintenance", "Maintenance", "⛨", Maintenance),
                        ("sql", "SQL Console", "⌸", SqlConsole)]),
        ("System", [("systems", "Systems", "◉", Systems), ("governance", "Governance", "♙", Governance),
                     ("settings", "Settings", "⚒", SettingsPage), ("logs", "Logs", "≡", Logs)]),
    ]

    def __init__(self, ctx: "AppContext | None" = None):
        super().__init__()
        self.setWindowTitle(f"RMS {VERSION} — Data & RAG Control Plane")
        self.resize(1520, 960)
        self.ctx = ctx if ctx is not None else AppContext(self)
        if ctx is not None:
            ctx.window = self
            ctx.setParent(self)
        self.pages: dict[str, Page] = {}
        self.classes = {k: cls for _, items in self.SECTIONS for k, _l, _i, cls in items}
        self.labels = {k: label for _, items in self.SECTIONS for k, label, _i, _c in items}
        self.nav: dict[str, tuple[QPushButton, str]] = {}
        self._online, self._latency, self._polling, self._login_open = False, None, False, False
        self._build()
        self._shortcuts()
        if self.ctx.cfg.geometry:
            self.restoreGeometry(QByteArray.fromBase64(self.ctx.cfg.geometry.encode()))
        self.navigate(self.ctx.cfg.last_page if self.ctx.cfg.last_page in self.classes else "dashboard")
        self.ctx.auth_lost.connect(self.on_auth_lost)
        self.ctx.auth_changed.connect(self.refresh_status)
        self.ctx.settings_changed.connect(self._retime)
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll)
        self.backup_timer = QTimer(self)
        self.backup_timer.timeout.connect(self.auto_backup)
        self.backup_timer.start(300_000)
        self._retime()
        QTimer.singleShot(400, self.check_auth)
        QTimer.singleShot(1200, self.poll)

    # ── layout
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(232)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(14, 18, 14, 14)
        sl.setSpacing(3)
        brand = QLabel("RAMA")
        brand.setObjectName("Brand")
        sub = QLabel("MASTER CONTROL")
        sub.setObjectName("BrandSub")
        sl.addWidget(brand)
        sl.addWidget(sub)
        self.stack = QStackedWidget()
        for section, items in self.SECTIONS:
            lab = QLabel(section.upper())
            lab.setObjectName("NavSection")
            sl.addWidget(lab)
            for key, label, icon, _cls in items:
                b = QPushButton(f"  {icon}   {label}")
                b.setObjectName("Nav")
                b.setCheckable(True)
                b.clicked.connect(lambda _=False, k=key: self.navigate(k))
                sl.addWidget(b)
                self.nav[key] = (b, f"  {icon}   {label}")
        sl.addStretch()
        self.backend_label = QLabel("Checking backend…")
        self.backend_label.setObjectName("Muted")
        self.backend_label.setWordWrap(True)
        sl.addWidget(self.backend_label)
        self.version_label = QLabel(f"v{VERSION} · {platform.system()}")
        self.version_label.setObjectName("Tiny")
        sl.addWidget(self.version_label)
        layout.addWidget(sidebar)

        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        topbar = QFrame()
        topbar.setObjectName("Topbar")
        topbar.setFixedHeight(50)
        tl = QHBoxLayout(topbar)
        tl.setContentsMargins(22, 0, 22, 0)
        self.crumb = QLabel("Dashboard")
        self.crumb.setStyleSheet("font-weight:750;color:#c7d2e5;")
        tl.addWidget(self.crumb)
        tl.addStretch()
        tl.addWidget(btn("Ctrl+K  Command", self.command_palette, "Ghost"))
        self.user_label = QLabel("Guest")
        self.user_label.setObjectName("Muted")
        tl.addWidget(self.user_label)
        ml.addWidget(topbar)
        ml.addWidget(self.stack, 1)
        layout.addWidget(main, 1)
        self.toasts = ToastHost(self)
        self.statusBar().showMessage("Ready")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.toasts.setGeometry(self.width() - 404, 62, 380, max(100, self.height() - 90))

    def toast(self, text: str, error: bool = False) -> None:
        self.toasts.push(text, error)

    def _shortcuts(self) -> None:
        for seq, slot in [("Ctrl+K", self.command_palette), ("Ctrl+R", self.refresh_current),
                          ("F5", self.refresh_current), ("Ctrl+Q", self.close)]:
            QShortcut(QKeySequence(seq), self).activated.connect(slot)
        keys = [k for _, items in self.SECTIONS for k, *_ in items]
        for i, key in enumerate(keys[:9], start=1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self).activated.connect(lambda k=key: self.navigate(k))

    # ── navigation
    def navigate(self, name: str) -> None:
        if name not in self.classes:
            return
        page = self.pages.get(name)
        if page is None:
            page = self.classes[name](self.ctx)
            self.pages[name] = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        for key, (button, _t) in self.nav.items():
            button.setChecked(key == name)
        self.crumb.setText(self.labels[name])
        self.ctx.cfg.last_page = name

    def open_chat(self, question: str = "") -> None:
        self.navigate("chat")
        if question:
            self.pages["chat"].input.setPlainText(question)

    def refresh_current(self) -> None:
        page = self.stack.currentWidget()
        if page is not None:
            page.refresh()
            self.ctx.notify("Page refreshed.")

    def command_palette(self) -> None:
        CommandPalette(self).exec()

    def palette_commands(self):
        cmds = [(self.labels[k], "go to page", lambda k=k: self.navigate(k)) for k in self.classes]
        lib, ing = lambda: self.navigate("library"), lambda: self.navigate("ingest")
        cmds += [
            ("Refresh current page", "F5", self.refresh_current),
            ("Test backend connection", "diagnostics", self.test_connection),
            ("New collection", "library", lambda: (lib(), self.pages["library"].new_collection())),
            ("Upload documents", "library", lambda: (lib(), self.pages["library"].upload())),
            ("Add folder to ingest", "ingest", lambda: (ing(), self.pages["ingest"].add_folder())),
            ("Run full health check", "maintenance", lambda: (self.navigate("maintenance"),
                                                              self.pages["maintenance"].op("Full health check",
                                                                                           self.ctx.data.health_report))),
            ("Back up databases now", "maintenance", lambda: (self.navigate("maintenance"),
                                                              self.pages["maintenance"].op(
                                                                  "Backup", lambda **_: self.ctx.data.backup(
                                                                      self.ctx.cfg.backup_dir, self.ctx.cfg.backup_keep)))),
            ("New chat", "chat", lambda: (self.navigate("chat"), self.pages["chat"].new_chat())),
            ("Sign in…", "auth", self.show_login),
            ("Toggle auto-refresh", "settings", self.toggle_auto),
        ]
        return cmds

    def toggle_auto(self) -> None:
        self.ctx.cfg.auto_refresh = not self.ctx.cfg.auto_refresh
        self.ctx.config.save()
        self.ctx.notify(f"Auto-refresh {'on' if self.ctx.cfg.auto_refresh else 'off'}.")

    def test_connection(self) -> None:
        self.ctx.run(self.ctx.api.health, on_result=lambda r: self.ctx.notify(
            f"Backend online · {r.get('latency_ms')} ms"))

    # ── auth / status
    def check_auth(self) -> None:
        def failed(msg):
            self.refresh_status()
            if "unreachable" in msg.lower():
                return self.ctx.notify("Backend unreachable — running in offline mode.", True)
            if not self.ctx.api.user:
                self.show_login()
        self.ctx.run(self.ctx.api.me, on_result=lambda _: self.refresh_status(), on_error=failed)

    def show_login(self) -> None:
        if self._login_open:
            return
        shell = getattr(self.window, "_rashell_shell", None)
        if shell is not None:
            self._login_open = True
            try:
                shell.navigate_workspace("login")
            finally:
                self._login_open = False
            return
        self._login_open = True
        try:
            LoginDialog(self.ctx).exec()
        finally:
            self._login_open = False
        self.refresh_status()

    def on_auth_lost(self) -> None:
        if self.ctx.api.user is None and not self._login_open:
            return
        self.ctx.api.user = None
        self.refresh_status()
        self.ctx.notify("Session expired — please sign in again.", True)
        QTimer.singleShot(0, self.show_login)

    def _retime(self) -> None:
        self.poll_timer.start(max(3000, self.ctx.cfg.refresh_seconds * 1000))

    def poll(self) -> None:
        if self._polling or not self.ctx.cfg.auto_refresh and self._latency is not None:
            return
        self._polling = True

        def job(**_):
            out = {"online": False, "latency": None, "counts": self.ctx.data.job_counts()}
            try:
                out["latency"] = self.ctx.api.health().get("latency_ms")
                out["online"] = True
            except ApiError:
                pass
            return out

        def apply(r):
            self._online, self._latency = r["online"], r["latency"] if r["online"] else None
            failed = r["counts"].get("failed", 0)
            button, base = self.nav["jobs"]
            button.setText(base + (f"   ● {failed}" if failed else ""))
            self.refresh_status()
        self.ctx.run(job, on_result=apply, on_done=lambda: setattr(self, "_polling", False),
                     on_error=lambda e: log.warning("status poll failed: %s", e))

    def refresh_status(self) -> None:
        user = self.ctx.api.user
        if user:
            role = "admin" if user.get("is_admin") else "member"
            self.user_label.setText(f"{user.get('username', 'user')} · {role}")
        else:
            self.user_label.setText("Guest / offline")
        lat = f" · {self._latency} ms" if self._latency is not None else ""
        if self._online and user:
            self.backend_label.setText(f"● Online{lat}\n{self.ctx.api.base_url}")
            self.backend_label.setStyleSheet("color:#4ade80;")
        elif self._online:
            self.backend_label.setText(f"◐ Signed out{lat}\n{self.ctx.api.base_url}")
            self.backend_label.setStyleSheet("color:#fbbf24;")
        else:
            self.backend_label.setText(f"○ Offline\n{self.ctx.api.base_url}")
            self.backend_label.setStyleSheet("color:#fb7185;")

    # ── scheduled backup
    def auto_backup(self) -> None:
        c = self.ctx.cfg
        if c.backup_every_hours <= 0 or not self.ctx.data.available():
            return
        if time.time() - c.last_backup < c.backup_every_hours * 3600:
            return
        c.last_backup = time.time()
        self.ctx.run(self.ctx.data.backup, c.backup_dir, c.backup_keep, long=True,
                     on_result=lambda r: (self.ctx.config.save(), self.ctx.audit("backup.auto", r["destination"]),
                                          self.ctx.notify("Scheduled backup completed.")),
                     on_error=lambda e: self.ctx.notify(f"Scheduled backup failed: {e}", True))

    # ── lifecycle
    def closeEvent(self, event):
        busy = self.ctx.busy_long_tasks()
        if busy and QMessageBox.question(
                self, "Quit", f"{len(busy)} long-running task(s) are still active. Quit anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            event.ignore()
            return
        self.ctx.cfg.geometry = bytes(self.saveGeometry().toBase64()).decode()
        try:
            self.ctx.config.save()
        except OSError:
            log.exception("could not save settings on exit")
        for t in (self.poll_timer, self.backup_timer):
            t.stop()
        self.ctx.shutdown()
        event.accept()


def _mix(a: str, b: str, t: float) -> str:
    """Blend colour ``a`` toward ``b`` by ``t`` (0..1) and return ``#rrggbb``."""
    ca, cb = QColor(a), QColor(b)

    def ch(x: int, y: int) -> int:
        return max(0, min(255, round(x + (y - x) * t)))

    return QColor(ch(ca.red(), cb.red()), ch(ca.green(), cb.green()),
                  ch(ca.blue(), cb.blue())).name()


def _tok(colors, name: str, fallback: str) -> str:
    """Theme colour ``name`` or ``fallback`` when the theme lacks the token."""
    try:
        return colors[name]
    except (KeyError, TypeError):
        return fallback


class _RailScroll(QScrollArea):
    """Horizontal scroller whose size hint hugs its content.

    A stock QScrollArea caps its hint at roughly 36 text-heights, which would
    stretch or clip the workspace capsule; this one reports the full tab strip
    width, and can still shrink (the strip then scrolls) in a narrow window.
    """

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        content = self.widget()
        if content is None:
            return hint
        return QSize(content.sizeHint().width() + 2 * self.frameWidth(), hint.height())

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self.sizeHint().width(), 96), super().minimumSizeHint().height())


class RMSShell(AppShell):
    """RMS workspaces hosted in Rashell's top rail and three-pane canvas."""

    app_name = "RMS"
    org = "Rama AI"
    title_bar_visible = True
    rail_width = 0
    # Rashell's drawer toggle lives in the title rail even when its icon rail
    # is suppressed, so keep its compact control size nonzero.
    rail_button_size = 26
    rail_top_gap = 0
    edge_inset_all = True
    # Launchpad-style frame (see Rashell AppShell opt-in metrics): a grey frame
    # with a white panel inset 12 px on the left, right and bottom, flush under
    # a 52 px title bar that holds the lights, drawer button and pill rail.
    edge_px = 12
    panel_top_gap = 0
    panel_radius = 14
    title_bar_height = 52
    title_margin_x = 24
    side_button_inset = 3
    toggle_glyph_scale = 0.65   # size of the two drawer-button glyphs
    show_palette_button = False  # True restores the "⌘K" title-bar button (Ctrl+K always works)
    WORKSPACES = [(key, label, icon) for _, entries in MainWindow.SECTIONS
                  for key, label, icon, _page in entries]
    # Settings is a first-class RMS workspace in both navigation controls.
    TOP_WORKSPACES = [*WORKSPACES, ("settings", "Settings", "⚒"), ("login", "Login", "↪")]
    defaults = {"theme": "daylight", "drawer_expanded": True,
                "side_panel_expanded": True}

    def __init__(self, ctx=None, *, rms_context=None):
        shell_ctx = ctx
        self._rashell_context = shell_ctx
        self._preauthenticated_context = rms_context or getattr(shell_ctx, "rms_context", None)
        self._rms_main = None
        self._rms_canvas = None
        self._rms_navigate = None
        self._workspace_routes = {}
        self._settings_workspace = None
        self._login_workspace = None
        self._nav = None
        self._top_tabs = {}
        self._watched_pages = set()
        super().__init__(shell_ctx) if shell_ctx is not None else super().__init__()
        # RMS uses Rashell's own chrome as the window frame. Keep the native
        # frame out of the way so the title rail and the three-pane canvas
        # share one continuous surface.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.setObjectName("RMSShell")
        if getattr(self, "title_bar", None) is not None:
            self.title_bar._draggable = True
        if getattr(self, "rail", None) is not None:
            self.rail.hide()
            self.rail.setFixedWidth(0)
        if self.ui is not None:
            self.ui.add_qss(QSS_TEMPLATE)
            self.ui.add_qss(RMS_CANVAS_QSS)
            self.ui.set_scope(self)
        # The panel is inset from the frame on all sides, bottom included.
        self._rms_plain_rounded = False

    def build_drawer_body(self):
        from PySide6.QtWidgets import QScrollArea
        from rashell import SectionedNav
        nav = SectionedNav()
        nav.setObjectName("RMSWorkspaceNav")
        for section, items in MainWindow.SECTIONS:
            nav.add_section(section, [(k, label, icon) for k, label, icon, _c in items])
        nav.finish()
        nav.navigated.connect(self.navigate_workspace)
        self._nav = nav
        body = QWidget()
        body.setObjectName("RMSWorkspaceDrawer")
        layout = QVBoxLayout(body)
        scale = self.ui.s if getattr(self, "ui", None) is not None else lambda n: n
        layout.setContentsMargins(scale(8), scale(6), scale(8), scale(6))
        layout.setSpacing(scale(6))
        self._nav_filter = QLineEdit()
        self._nav_filter.setPlaceholderText("⌕  Filter workspaces")
        self._nav_filter.textChanged.connect(self._filter_navigation)
        layout.addWidget(self._nav_filter)
        nav_scroll = QScrollArea()
        nav_scroll.setObjectName("RMSNavigationScroll")
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_scroll.setWidget(nav)
        layout.addWidget(nav_scroll, 1)
        self._size_nav_sections()
        return body

    def build_main_page(self):
        from rashell.core.compat import adopt_main_window
        ctx = self._ensure_shell_rms_context()
        ctx.setParent(None)
        self._rms_main = MainWindow(ctx=ctx)
        self._rms_main._rashell_shell = self
        self._rms_main.ctx.api.on_auth_lost = self._rms_main.on_auth_lost
        settings_page = self._rms_main.classes["settings"](ctx)
        self._settings_workspace = settings_page
        self._login_workspace = BackendLoginPage(self)
        self.add_page("login", self._login_workspace, "Login")
        self.rms_context = ctx
        self._rms_main.setWindowFlags(Qt.WindowType.Widget)
        self._rms_main.menuBar().hide()
        self._rms_main.statusBar().hide()
        self._rms_main.setMinimumSize(0, 0)
        self._rms_main.setMaximumSize(16777215, 16777215)
        page = adopt_main_window(self._rms_main)
        # Keep the RMS page stack and its services, but remove the old
        # standalone frame: Rashell provides the sole navigation and header.
        root = self._rms_main.centralWidget()
        root_layout = root.layout() if root is not None else None
        if root_layout is not None and root_layout.count() >= 2:
            old_sidebar = root_layout.itemAt(0).widget()
            if old_sidebar is not None:
                old_sidebar.hide()
                old_sidebar.setFixedWidth(0)
            main = root_layout.itemAt(1).widget()
            main_layout = main.layout() if main is not None else None
            if main_layout is not None and main_layout.count() >= 2:
                old_topbar = main_layout.itemAt(0).widget()
                if old_topbar is not None:
                    old_topbar.hide()

        canvas = QWidget()
        canvas.setObjectName("RMSCanvas")
        self._rms_canvas = canvas
        layout = QVBoxLayout(canvas)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        page.setObjectName("RMSPageStack")
        page.setStyleSheet("background: transparent;")
        layout.addWidget(page, 1)
        return canvas

    def on_ready(self):
        from PySide6.QtWidgets import QLineEdit, QPushButton
        from rashell.shell.traffic_lights import TrafficLights
        s = self.ui.s if self.ui is not None else (lambda n: n)
        # Mac-style controls sit in the custom frameless title rail.
        lights = TrafficLights()
        lights.bind(self, zoom="maximize")
        self._title_layout.insertWidget(0, lights)
        # The stock title bar reserves a large spacer before its header extras.
        # RMS uses the whole rail for workspace tabs, so remove that spacer.
        for index in reversed(range(self._title_layout.count())):
            if self._title_layout.itemAt(index).spacerItem() is not None:
                self._title_layout.takeAt(index)
        self._title_layout.insertSpacing(1, s(12))

        # Drawer buttons: left (workspace drawer) sits beside the traffic
        # lights, right (inspector drawer) floats in the panel's top-right
        # corner. Both are small, quiet glyphs.
        self.toggle_button.setToolTip("Toggle workspace drawer (⌘B)")
        self.toggle_button.setAccessibleName("Toggle workspace drawer")
        for name in ("toggle_button", "side_toggle", "side_expand"):
            button = getattr(self, name, None)
            if button is None:
                continue
            button.scale = self.toggle_glyph_scale
            button.rescale()
            button.setFixedSize(s(self.rail_button_size), s(self.rail_button_size))
        self.toggle_button.show()
        self.back_button.hide()
        self.page_title.hide()
        self.set_drawer_title("Workspace")

        # Centred workspace rail: a light capsule that hugs its tabs, with the
        # active tab as a darker pill nested inside it.
        scroller = _RailScroll()
        scroller.setObjectName("RMSWorkspaceScroller")
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setStyleSheet("background: transparent; border: 0;")
        scroller.viewport().setStyleSheet("background: transparent; border: 0;")
        scroller.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        tabs = QWidget()
        tabs.setObjectName("RMSWorkspaceTabs")
        tabs.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        tabs.setStyleSheet("background: transparent; border: 0;")
        layout = QHBoxLayout(tabs)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._workspace_tabs_layout = layout
        compact_labels = {
            "dashboard": "Home", "library": "Lib", "ingest": "Ingest",
            "sources": "Src", "search": "Search", "chat": "Chat",
            "evaluation": "Eval", "jobs": "Jobs", "maintenance": "Maint",
            "sql": "SQL", "systems": "Sys", "governance": "Gov",
            "settings": "Prefs", "logs": "Logs",
            "login": "Login",
        }
        # RMS's backend/configuration settings are a workspace page in the
        # shared Rashell canvas, not the shell appearance preferences screen.
        self.add_page("settings", self._settings_workspace, "Settings")
        for key, label, _icon in self.TOP_WORKSPACES:
            tab = QPushButton(compact_labels.get(key, label))
            tab.setObjectName("RMSWorkspaceTab")
            tab.setToolTip(label)
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            tab.clicked.connect(lambda _=False, route=key: self.navigate_workspace(route))
            layout.addWidget(tab)
            self._top_tabs[key] = tab
        scroller.setWidget(tabs)
        self._rail_scroller = scroller
        rail = QFrame()
        rail.setObjectName("RMSWorkspaceRail")
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rail.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._workspace_rail = rail
        rail_layout = QHBoxLayout(rail)
        rail_layout.setSpacing(0)
        rail_layout.addWidget(scroller)
        center = QWidget()
        center.setObjectName("RMSWorkspaceRailCenter")
        center_layout = QHBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.addStretch(1)
        center_layout.addWidget(rail, 0)
        center_layout.addStretch(1)
        center.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._title_layout.insertWidget(self._title_layout.count() - 1, center, 1)
        self._title_layout.setStretchFactor(center, 1)
        # Right-hand twin of the left cluster (lights + drawer button) so the
        # capsule is centred on the window, not on the leftover space.
        self._title_balance = QWidget()
        self._title_balance.setFixedWidth(0)
        self.add_header_widget(self._title_balance)

        if self.show_palette_button:
            self.add_header_action("⌘K", self._open_palette, "Open command palette")

        self._rms_navigate = self._rms_main.navigate
        self._rms_main.navigate = self._navigate_from_rms
        self._rms_command_palette = self._rms_main.command_palette
        self._rms_main.command_palette = self._open_palette
        self._rms_main.statusBar().hide()
        self._rms_main.setStatusBar(None)
        self._rms_main.toasts.hide()
        self._rms_main.poll_timer.timeout.connect(self._sync_inspector)
        self.ui.changed.connect(self._style_chrome)
        self._style_chrome()
        self.ui.changed.connect(self._style_login_page)
        self._style_login_page()
        initial = self._rms_main.ctx.cfg.last_page
        self.navigate_workspace(initial if initial in self._rms_main.classes else "dashboard")
        if getattr(self, "_preauth_probe", None) is not None:
            self._preauth_probe.deleteLater()
            self._preauth_probe = None

    def _filter_navigation(self, text):
        if self._nav is None:
            return
        query = text.strip().lower()
        for _section, listing in self._nav._lists:
            for i in range(listing.count()):
                item = listing.item(i)
                item.setHidden(bool(query) and query not in item.text().lower())
        self._size_nav_sections()

    def _size_nav_sections(self):
        if self._nav is None:
            return
        scale = self.ui.s if self.ui is not None else lambda n: n
        for _section, listing in self._nav._lists:
            visible = sum(not listing.item(i).isHidden() for i in range(listing.count()))
            row_height = max(scale(30), listing.sizeHintForRow(0))
            listing.setFixedHeight(max(1, visible) * row_height + scale(4))

    def _open_palette(self):
        if self._rms_command_palette is not None:
            self._rms_command_palette()

    # -- Launchpad-style look ------------------------------------------------
    def _chrome_palette(self) -> dict:
        """Colours for the frame, rail and drawer.

        Daylight reproduces the reference design exactly; every other theme
        derives the same nested-greys structure from its own tokens.
        """
        c = self.ui.colors
        if self.ui.theme_key == "daylight":
            return {
                "frame": "#f2f2f5", "frame_border": "#d9d9df",
                "panel": "#ffffff", "panel_border": "",
                "rail": "#e6e6ea", "pill": "#d4d4da", "rail_hover": "#dcdce1",
                "ink": "#1c1c1e", "muted": "#8a8a93",
                "nav_sel": "#efeff0", "nav_hover": "#f6f6f8",
                "field_bg": "#ffffff", "field_border": "#d4d4db",
                "accent": _tok(c, "accent", "#5b7cfa"),
            }
        frame = _tok(c, "sidebar", c["window"])
        ink = c["text"]
        return {
            "frame": frame, "frame_border": c["border"],
            "panel": None, "panel_border": c["border"],
            "rail": _mix(frame, ink, 0.06), "pill": _mix(frame, ink, 0.13),
            "rail_hover": _mix(frame, ink, 0.095),
            "ink": ink, "muted": c["muted"],
            "nav_sel": c["hover"], "nav_hover": _mix(c["hover"], c["window"], 0.5),
            "field_bg": _tok(c, "input", c["card"]), "field_border": c["border"],
            "accent": _tok(c, "accent", "#5b7cfa"),
        }

    def _style_chrome(self):
        """Re-apply the whole Launchpad-style look (theme or zoom changed)."""
        self._refresh_surfaces()
        self._style_workspace_tabs()
        self._style_drawer()
        QTimer.singleShot(0, self._balance_title_rail)

    def _style_workspace_tabs(self):
        """Nested pill rail: light capsule, darker pill for the active tab."""
        if self.ui is None or not hasattr(self, "_workspace_rail"):
            return
        p = self._chrome_palette()
        s = self.ui.s
        pad, pill_h, gap = 4, 24, 2           # logical px; capsule = 4 + 24 + 4
        capsule_h = 2 * s(pad) + s(pill_h)
        margins = s(pad)
        self._workspace_rail.layout().setContentsMargins(margins, margins, margins, margins)
        self._workspace_rail.setFixedHeight(capsule_h)
        self._workspace_rail.setStyleSheet(
            f"QFrame#RMSWorkspaceRail {{ background: {p['rail']}; "
            f"border: 0; border-radius: {capsule_h // 2}px; }}")
        self._workspace_tabs_layout.setSpacing(s(gap))
        self._rail_scroller.setFixedHeight(s(pill_h))
        radius = s(pill_h) // 2
        for button in self._top_tabs.values():
            # One weight for every state so selecting a tab never reflows the rail.
            button.setFixedHeight(s(pill_h))
            button.setStyleSheet(
                "QPushButton#RMSWorkspaceTab { background: transparent; "
                f"color: {p['muted']}; border: 0; border-radius: {radius}px; "
                f"padding: 0 {s(11)}px; font-size: {s(12)}px; font-weight: 600; }} "
                "QPushButton#RMSWorkspaceTab:hover { "
                f"background: {p['rail_hover']}; color: {p['ink']}; border: 0; }} "
                "QPushButton#RMSWorkspaceTab:checked, "
                "QPushButton#RMSWorkspaceTab:checked:hover { "
                f"background: {p['pill']}; color: {p['ink']}; border: 0; "
                f"border-radius: {radius}px; }}")
        self._workspace_tabs_layout.invalidate()
        self._rail_scroller.updateGeometry()
        self._workspace_rail.updateGeometry()

    def _style_drawer(self):
        """Left drawer: soft grey rounded selection, quiet filter field."""
        if self.ui is None:
            return
        p = self._chrome_palette()
        s = self.ui.s
        if self._nav is not None:
            self._nav.setStyleSheet(
                "QListWidget { background: transparent; border: 0; outline: 0; padding: 0; } "
                f"QListWidget::item {{ padding: {s(6)}px {s(10)}px; border: 0; "
                f"border-radius: {s(8)}px; }} "
                f"QListWidget::item:hover {{ background: {p['nav_hover']}; }} "
                f"QListWidget::item:selected {{ background: {p['nav_sel']}; "
                f"color: {p['ink']}; border: 0; }}")
        if getattr(self, "_nav_filter", None) is not None:
            self._nav_filter.setStyleSheet(
                f"QLineEdit {{ background: {p['field_bg']}; color: {p['ink']}; "
                f"border: 1px solid {p['field_border']}; border-radius: {s(9)}px; "
                f"padding: {s(5)}px {s(10)}px; }} "
                f"QLineEdit:focus {{ border-color: {p['accent']}; }}")
        self._size_nav_sections()

    def _refresh_surfaces(self):
        """Grey frame around a white (Daylight) or themed inset panel."""
        if self.ui is None:
            return
        p = self._chrome_palette()
        pure_white = p["panel"] is not None
        root = self.centralWidget()
        panel = getattr(self, "panel", None)
        if root is not None:
            root.setProperty("rmsWhiteSurface", False)   # the frame is never white now
            root.setProperty("rmsFrameColor", p["frame"])
            root.setProperty("rmsFrameBorder", p["frame_border"])
            root.setStyleSheet("")
        if panel is not None:
            panel.setProperty("rmsFrameColor", p["frame"])
            panel.setProperty("rmsPanelBorder", p["panel_border"])
        white = p["panel"] or "#ffffff"
        surfaces = [
            (panel, f"QFrame#panel {{ background: {white}; }}"),
            (getattr(self, "drawer", None), f"QFrame#drawer {{ background: {white}; }}"),
            (getattr(self, "side_panel", None), f"QFrame#sidePanel {{ background: {white}; }}"),
            (getattr(self, "_rms_canvas", None), f"QWidget#RMSCanvas {{ background: {white}; }}"),
        ]
        for widget, white_style in surfaces:
            if widget is None:
                continue
            widget.setProperty("rmsWhiteSurface", pure_white)
            widget.setStyleSheet(white_style if pure_white else "")
            style = widget.style()
            style.unpolish(widget)
            style.polish(widget)
            widget.update()
        edge = getattr(panel, "_edge", None)
        if edge is not None:
            edge.update()
        if root is not None:
            root.update()

    def _balance_title_rail(self):
        """Size the right-hand spacer to mirror the left cluster so the rail
        capsule is centred on the window."""
        balance = getattr(self, "_title_balance", None)
        if balance is None or getattr(self, "toggle_button", None) is None:
            return
        left = self.toggle_button.geometry().right() + 1
        if left <= 1:      # not laid out yet; showEvent / resizeEvent retry
            return
        extras = 0
        for i in range(self.header_extras.count()):
            widget = self.header_extras.itemAt(i).widget()
            if widget is not None and widget is not balance and widget.isVisible():
                extras += widget.width() + self.header_extras.spacing()
        right_margin = self._title_layout.contentsMargins().right()
        balance.setFixedWidth(max(0, left - right_margin - extras))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._balance_title_rail()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._balance_title_rail)

    def navigate_workspace(self, key):
        if key == "settings":
            self.show_page("settings")
            if self._nav is not None:
                self._nav.set_current("settings")
            for route, tab in self._top_tabs.items():
                tab.setChecked(route == key)
            self.set_side_panel_title("Settings Inspector")
            self._sync_inspector()
            scroller = getattr(self, "_rail_scroller", None)
            if scroller is not None:
                scroller.ensureWidgetVisible(self._top_tabs[key], self.ui.s(24), 0)
            return
        if key == "login":
            self.show_page("login")
            if self._nav is not None:
                self._nav.set_current("login")
            for route, tab in self._top_tabs.items():
                tab.setChecked(route == key)
            self.set_side_panel_title("Backend Login Inspector")
            self._sync_auth_inspector()
            scroller = getattr(self, "_rail_scroller", None)
            if scroller is not None:
                scroller.ensureWidgetVisible(self._top_tabs[key], self.ui.s(24), 0)
            return
        if self._rms_main is None or key not in self._rms_main.classes:
            return
        self._rms_navigate(key)
        self.show_page("main")
        self._watch_active_page()
        if self._nav is not None:
            self._nav.set_current(key)
        for route, tab in self._top_tabs.items():
            tab.setChecked(route == key)
        scroller = getattr(self, "_rail_scroller", None)
        if scroller is not None and key in self._top_tabs:
            scroller.ensureWidgetVisible(self._top_tabs[key], self.ui.s(24), 0)
        self.set_side_panel_title(f"{self._rms_main.labels[key]} Inspector")
        self._sync_inspector()

    def _navigate_from_rms(self, key):
        """Keep RMS commands, shortcuts and in-page links on the top rail."""
        if key == "settings":
            return self.navigate_workspace("settings")
        if key == "login":
            return self.navigate_workspace("login")
        if key == "settings":
            return self.navigate_workspace("settings")
        self._rms_navigate(key)
        self.show_page("main")
        if self._nav is not None:
            self._nav.set_current(key)
        for route, tab in self._top_tabs.items():
            tab.setChecked(route == key)
        self.set_side_panel_title(f"{self._rms_main.labels[key]} Inspector")
        self._watch_active_page()
        self._sync_inspector()

    def _watch_active_page(self):
        page = self._rms_main.stack.currentWidget() if self._rms_main is not None else None
        if page is None or id(page) in self._watched_pages:
            return
        self._watched_pages.add(id(page))
        for name in ("results", "docs", "table", "chunks", "conversations", "source_list"):
            widget = getattr(page, name, None)
            signal = getattr(widget, "itemSelectionChanged", None)
            if signal is None:
                signal = getattr(widget, "currentRowChanged", None)
            if signal is not None:
                signal.connect(lambda *_: self._sync_inspector())

    def _ensure_inspector(self):
        if getattr(self, "_inspector_content", None) is not None:
            return
        from PySide6.QtWidgets import QPlainTextEdit
        host = QWidget()
        layout = QVBoxLayout(host)
        scale = self.ui.s if self.ui is not None else lambda n: n
        layout.setContentsMargins(scale(10), scale(12), scale(10), scale(10))
        self._inspector_title = QLabel("RMS Inspector")
        self._inspector_title.setObjectName("SectionTitle")
        self._inspector_body = QPlainTextEdit()
        self._inspector_body.setReadOnly(True)
        self._inspector_body.setObjectName("Mono")
        layout.addWidget(self._inspector_title)
        layout.addWidget(self._inspector_body, 1)
        self._inspector_content = host
        self.set_side_panel_body(host)

    def _sync_inspector(self):
        if self._rms_main is None:
            return
        if self.current_page == "login":
            return self._sync_auth_inspector()
        if self.current_page == "settings":
            return self._sync_auth_inspector()
        from PySide6.QtWidgets import QPlainTextEdit
        self._ensure_inspector()
        key = self._rms_main.ctx.cfg.last_page
        details = [f"Workspace: {self._rms_main.labels.get(key, key)}",
                   f"Backend: {self._rms_main.ctx.api.base_url}",
                   f"Status: {'online' if self._rms_main._online else 'offline'}",
                   f"User: {(self._rms_main.ctx.api.user or {}).get('username', 'signed out')}"]
        page = self._rms_main.stack.currentWidget()
        if isinstance(page, Page):
            details.append(f"Page: {page.title}")
            selected = getattr(page, "list", None)
            item = selected.currentItem() if selected is not None else None
            if item is not None:
                details.extend(["", "Selection:", item.text(),
                                str(item.data(Qt.ItemDataRole.UserRole) or "")])
            for name in ("results", "docs", "table", "chunks"):
                widget = getattr(page, name, None)
                row = widget.current_row() if widget is not None and hasattr(widget, "current_row") else None
                if isinstance(row, dict):
                    details.extend(["", "Selected record:"])
                    for label, field in (("Document", "document_name"), ("Collection", "collection_name"),
                                         ("Score", "score"), ("Rerank score", "rrf_score"),
                                         ("Similarity", "similarity"), ("Chunk", "chunk_id"),
                                         ("Document ID", "document_id"), ("Status", "status")):
                        if row.get(field) not in (None, ""):
                            details.append(f"{label}: {row[field]}")
                    text = row.get("text") or row.get("snippet")
                    if text:
                        details.extend(["", "Chunk text:", str(text)[:5000]])
                    break
            if isinstance(page, Chat) and page.source_list.currentRow() >= 0:
                idx = page.source_list.currentRow()
                citation = page.citations[idx] if idx < len(page.citations) else None
                if citation:
                    details.extend(["", "Selected source:", json.dumps(citation, indent=2, default=str)[:2500]])
                source_text = page.source_text.toPlainText().strip()
                if source_text:
                    details.extend(["", "Source excerpt:", source_text[:5000]])
            for name in ("detail", "details", "output", "text", "preview"):
                widget = getattr(page, name, None)
                if isinstance(widget, (QPlainTextEdit, QTextBrowser)) and widget.toPlainText().strip():
                    details.extend(["", f"{name.title()} preview:", widget.toPlainText()[:5000]])
                    break
        tasks = self._rms_main.ctx.busy_long_tasks()
        details.extend(["", f"Long-running tasks: {len(tasks)}"])
        self._inspector_body.setPlainText("\n".join(details))

    def _sync_auth_inspector(self):
        if getattr(self, "_rms_main", None) is None:
            return
        self._ensure_inspector()
        api = self._rms_main.ctx.api
        user = api.user or {}
        self._inspector_title.setText("Backend session")
        self._inspector_body.setPlainText(
            f"Backend: {api.base_url}\n"
            f"Status: {'signed in' if user else 'signed out'}\n"
            f"User: {user.get('username', '—')}\n\n"
            "Authentication uses the shared Rama backend session."
        )

    def _style_login_page(self):
        page = getattr(self, "_login_workspace", None)
        if page is None or self.ui is None:
            return
        p = self._chrome_palette()
        s = self.ui.s
        page.card.setStyleSheet(
            f"QFrame#RMSLoginCard {{ background: {p['panel'] or self.ui.colors['card']}; "
            f"border: 1px solid {p['field_border']}; border-radius: {s(18)}px; }}")
        page.title.setStyleSheet(
            f"font-size: {s(20)}px; font-weight: 750; color: {p['ink']};")
        page.findChild(QLabel, "RMSLoginBrand").setStyleSheet(
            f"font-size: {s(17)}px; font-weight: 700; color: {p['ink']};")
        page.subtitle.setStyleSheet(
            f"font-size: {s(13)}px; color: {p['muted']};")
        for field in (page.first_name, page.last_name, page.username, page.email,
                      page.password, page.confirm, page.url):
            field.setStyleSheet(
                f"QLineEdit {{ background: {p['field_bg']}; color: {p['ink']}; "
                f"border: 1px solid {p['field_border']}; border-radius: {s(9)}px; "
                f"padding: {s(9)}px {s(11)}px; }} "
                f"QLineEdit:focus {{ border-color: {p['accent']}; }}")
        page.submit.setStyleSheet(
            f"QPushButton {{ background: {p['accent']}; color: white; border: 0; "
            f"border-radius: {s(9)}px; padding: {s(10)}px; font-weight: 700; }} "
            f"QPushButton:disabled {{ color: {p['muted']}; }}")
        for button in (page.dev, page.switch, page.reveal):
            button.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {p['muted']}; "
                f"border: 0; padding: {s(7)}px; }} "
                f"QPushButton:hover {{ color: {p['ink']}; background: {p['rail_hover']}; "
                f"border-radius: {s(7)}px; }}")
        page.error.setStyleSheet(f"color: {self.ui.colors.get('danger', '#b33')};")

    def closeEvent(self, event):
        if self._rms_main is not None:
            self._rms_main.ctx.cfg.geometry = bytes(self.saveGeometry().toBase64()).decode()
            self._rms_main.ctx.config.save()
            self._rms_main.poll_timer.stop()
            self._rms_main.backup_timer.stop()
            self._rms_main.ctx.shutdown()
        super().closeEvent(event)

    def _ensure_auth_context(self) -> AppContext:
        """Pre-auth gate: restore any saved session, else show the login
        dialog BEFORE the main window (and its pages) are built. Rejecting
        the dialog continues offline, matching the old check_auth flow."""
        if self._preauthenticated_context is not None:
            return self._preauthenticated_context
        probe = QMainWindow()
        probe.setWindowTitle(f"RMS {VERSION}")
        self._preauth_probe = probe
        ctx = AppContext(probe)
        try:
            ctx.api.me()
        except Exception:  # noqa: BLE001 - backend down or no session → login
            pass
        if ctx.api.user is None:
            LoginDialog(ctx).exec()
        return ctx

    def setup(self):
        self.rms_context = self._preauthenticated_context
        self.prefs.register("rms_canvas_layout_initialized", False)
        if not self.prefs["rms_canvas_layout_initialized"]:
            # Migrate old shell defaults once, then preserve future user
            # changes to the retractable inspector and navigation width.
            self.prefs.set("side_panel_expanded", True)
            self.prefs.set("drawer_width", 280)
            self.prefs.set("rms_canvas_layout_initialized", True)

    def _ensure_shell_rms_context(self):
        if self._preauthenticated_context is None:
            probe = QMainWindow()
            probe.setWindowTitle(f"RMS {VERSION} — Sign in")
            context = AppContext(probe)
            try:
                context.api.me()
            except Exception:
                pass
            if context.api.user is None:
                login = LoginDialog(context)
                if login.exec() != QDialog.DialogCode.Accepted:
                    context.shutdown()
                    raise SystemExit(0)
            context.setParent(None)
            probe.deleteLater()
            self._preauthenticated_context = context
            self.rms_context = context
        return self._preauthenticated_context

def main() -> int:
    setup_logging()

    def hook(et, ev, tb):
        log.error("Unhandled exception\n%s", "".join(traceback.format_exception(et, ev, tb)))
        sys.__excepthook__(et, ev, tb)
    sys.excepthook = hook

    try:
        from rashell.app.application import make_shell
        app = QApplication.instance() or QApplication(sys.argv)
        # Authentication is a gate before Rashell constructs or shows the
        # application shell. The UI never appears in an unauthenticated state.
        probe = QMainWindow()
        probe.setWindowTitle(f"RMS {VERSION} — Sign in")
        auth_ctx = AppContext(probe)
        try:
            auth_ctx.api.me()
        except Exception:
            pass
        if auth_ctx.api.user is None:
            login = LoginDialog(auth_ctx)
            if login.exec() != QDialog.DialogCode.Accepted:
                auth_ctx.shutdown()
                return 0
        probe.deleteLater()
        win = make_shell(RMSShell, rms_context=auth_ctx)
        # Keep the rounded frame inside the usable display area; the previous
        # fixed size could exceed a Retina display's logical geometry and make
        # both the frame corners and trailing workspace tabs appear clipped.
        screen = app.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is not None:
            width = min(1520, max(900, available.width() - 40))
            height = min(960, max(620, available.height() - 40))
            win.resize(width, height)
            win.move(available.center().x() - width // 2,
                     available.center().y() - height // 2)
        else:
            win.resize(1200, 760)
        win.show()
        log.info("RMS %s started (home=%s)", VERSION, APP_HOME)
        return app.exec()
    except Exception:
        log.exception("Rashell failed to start; refusing to show the legacy RMS window")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
