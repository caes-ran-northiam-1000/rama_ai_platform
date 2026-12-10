"""Bounded, model/view log viewer suitable for large application logs."""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal, QObject, QSortFilterProxyModel
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableView, QVBoxLayout, QWidget)
from rashell.diagnostics import debug_exception
from rashell.i18n import tr


@dataclass(frozen=True)
class LogEntry:
    timestamp: datetime
    level: str
    logger: str
    message: str


class LogModel(QAbstractTableModel):
    HEADERS = ("Time", "Level", "Source", "Message")

    def __init__(self, max_entries: int = 10000, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: deque[LogEntry] = deque(maxlen=max(100, max_entries))
        self._lock = RLock()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        entry = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return (entry.timestamp.strftime("%H:%M:%S.%f")[:-3], entry.level,
                    entry.logger, entry.message)[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{entry.timestamp.isoformat()} · {entry.level} · {entry.logger}\n{entry.message}"
        if role == Qt.ItemDataRole.UserRole:
            return entry
        return None

    def append_entry(self, entry: LogEntry) -> None:
        with self._lock:
            old_count = len(self._rows)
            # deque(maxlen) drops its oldest row when full; reset avoids invalid indexes.
            if old_count == self._rows.maxlen:
                self.beginResetModel()
                self._rows.append(entry)
                self.endResetModel()
            else:
                self.beginInsertRows(QModelIndex(), old_count, old_count)
                self._rows.append(entry)
                self.endInsertRows()

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()

    def entries(self) -> tuple[LogEntry, ...]:
        return tuple(self._rows)


class _LogEmitter(QObject):
    entry = Signal(object)


class QtLogHandler(logging.Handler):
    """Thread-safe logging handler; Qt queues worker-thread records to the model."""

    def __init__(self, model: LogModel) -> None:
        super().__init__()
        self._emitter = _LogEmitter(model)
        self._emitter.entry.connect(model.append_entry)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = LogEntry(datetime.fromtimestamp(record.created), record.levelname,
                             record.name, self.format(record))
            self._emitter.entry.emit(entry)
        except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
            debug_exception("formatting a log viewer record", exc)
            self.handleError(record)

    def close(self) -> None:
        try:
            self._emitter.entry.disconnect()
        except (RuntimeError, TypeError):
            pass
        super().close()


class LogFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.query = ""
        self.levels: set[str] = set()

    def set_level(self, level: str) -> None:
        self.levels = set() if level == tr("All levels") else {level.upper()}
        self.invalidateFilter()

    def set_query(self, query: str) -> None:
        self.query = query.casefold().strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if model is None:
            return True
        entry = model.index(source_row, 0, source_parent).data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return False
        if self.levels and entry.level not in self.levels:
            return False
        haystack = f"{entry.level} {entry.logger} {entry.message}".casefold()
        return not self.query or self.query in haystack


class LogViewer(QWidget):
    def __init__(self, *, max_entries: int = 10000, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = LogModel(max_entries, self)
        self.proxy = LogFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.handler = QtLogHandler(self.model)
        self._loggers: set[logging.Logger] = set()
        self.destroyed.connect(lambda *_args: self.uninstall())
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setPlaceholderText(tr("Filter logs…"))
        self.search.textChanged.connect(self.proxy.set_query)
        self.level_filter = QComboBox(self)
        self.level_filter.addItems((tr("All levels"), "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"))
        self.level_filter.currentTextChanged.connect(self.proxy.set_level)
        self.pause_button = QPushButton(tr("Pause"), self)
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(lambda paused: self.set_following(not paused))
        self.clear_button = QPushButton(tr("Clear"), self)
        self.clear_button.clicked.connect(self.model.clear)
        self.export_button = QPushButton(tr("Export…"), self)
        self.export_button.clicked.connect(self._export_dialog)
        self.state = QLabel(tr("Following"), self)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.level_filter)
        bar.addWidget(self.pause_button)
        bar.addWidget(self.clear_button)
        bar.addWidget(self.export_button)
        bar.addWidget(self.state)
        root.addLayout(bar)
        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        root.addWidget(self.table, 1)
        self._following = True
        self.model.rowsInserted.connect(self._follow_tail)

    def install(self, logger: logging.Logger | None = None, *, level: int = logging.DEBUG) -> None:
        target = logger or logging.getLogger()
        self.handler.setLevel(level)
        target.addHandler(self.handler)
        self._loggers.add(target)

    def uninstall(self, logger: logging.Logger | None = None) -> None:
        targets = {logger} if logger is not None else set(self._loggers)
        for target in targets:
            target.removeHandler(self.handler)
            self._loggers.discard(target)

    def set_following(self, enabled: bool) -> None:
        self._following = bool(enabled)
        self.state.setText(tr("Following") if enabled else tr("Paused"))
        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(not enabled)
        self.pause_button.setText(tr("Resume") if not enabled else tr("Pause"))
        self.pause_button.blockSignals(False)

    def _export_dialog(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, tr("Export logs"), "rama-logs.txt", tr("Text files (*.txt)")
        )
        if path:
            self.export_text(path)

    def _follow_tail(self, *_args: Any) -> None:
        if self._following:
            self.table.scrollToBottom()

    def export_text(self, path: str | Path) -> None:
        target = Path(path)
        target.write_text("\n".join(
            f"{e.timestamp.isoformat()}\t{e.level}\t{e.logger}\t{e.message}"
            for e in self.model.entries()
        ), encoding="utf-8")
