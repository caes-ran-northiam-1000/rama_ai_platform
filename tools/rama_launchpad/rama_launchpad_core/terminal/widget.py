from __future__ import annotations
import csv
import json
import sys
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCursor, QTextCharFormat, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox,
    QPushButton, QPlainTextEdit, QFileDialog, QCheckBox, QMessageBox,
)
from .store import LogStore
from .engine import LogEngine
from .file_tailer import LogFileTailer

LEVEL_COLORS = {
    "TRACE": "#8792a8", "DEBUG": "#8792a8", "INFO": "#d7deed",
    "SUCCESS": "#45d6a5", "WARNING": "#ffbd69",
    "ERROR": "#ff7187", "CRITICAL": "#ff4264",
}

class OperationsTerminal(QWidget):
    """Reusable multi-source log workspace with persistent searchable history."""
    def __init__(self, parent=None, database_path=None, retention=100000):
        super().__init__(parent)
        self.setObjectName("ramaOperationsTerminal")
        self.store = LogStore(database_path or Path.home() / ".rama_launchpad/logs/operations.sqlite3")
        try:
            self.store.prune(retention)
        except Exception:
            pass
        self.engine = LogEngine(self.store, self)
        self.engine.event_added.connect(self._on_event)
        self._paused = False
        self._follow = True
        self._render_limit = 2500
        self.tailer = None
        self._build_ui()
        self._load_history()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 3, 4, 3)
        root.setSpacing(3)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Rama Operations Terminal")
        title.setStyleSheet("font-size:13px;font-weight:700;")
        self.count_label = QLabel("Persistent event history")
        self.count_label.setStyleSheet("color:#8d96ad;font-size:10px;")
        header.addWidget(title); header.addStretch(1); header.addWidget(self.count_label)
        root.addLayout(header)

        filters = QHBoxLayout()
        filters.setContentsMargins(0, 0, 0, 0); filters.setSpacing(5)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search messages, applications or correlation IDs…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._load_history)
        self.search.setStyleSheet("font-size:10px;padding:2px 6px;")
        self.command = QLineEdit()
        self.command.setPlaceholderText("Command: help, clear, pause, resume, refresh")
        self.command.setFixedHeight(27)
        self.command.setStyleSheet("font-size:10px;padding:2px 6px;")
        self.command.returnPressed.connect(self._run_builtin)
        self.level_filter = QComboBox()
        self.level_filter.addItems(["ALL", "TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"])
        self.source_filter = QComboBox(); self.source_filter.addItem("ALL")
        for combo in (self.level_filter, self.source_filter):
            combo.setStyleSheet("font-size:10px;padding:1px 4px;")
        self.search.setFixedHeight(27)
        self.level_filter.setFixedHeight(27); self.source_filter.setFixedHeight(27)
        self.level_filter.currentTextChanged.connect(self._load_history)
        self.source_filter.currentTextChanged.connect(self._load_history)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.command, 1)
        filters.addWidget(self.level_filter); filters.addWidget(self.source_filter)
        root.addLayout(filters)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0); actions.setSpacing(4)
        self.pause_button = QPushButton("Pause view")
        self.pause_button.clicked.connect(self._toggle_pause)
        self.follow_check = QCheckBox("Follow newest")
        self.follow_check.setChecked(True)
        self.follow_check.toggled.connect(lambda value: setattr(self, "_follow", value))
        clear_button = QPushButton("Clear history…"); clear_button.clicked.connect(self._confirm_clear)
        export_button = QPushButton("Export…"); export_button.clicked.connect(self.export_dialog)
        refresh_button = QPushButton("Refresh"); refresh_button.clicked.connect(self._load_history)
        prompt = QLabel("rama $")
        prompt.setStyleSheet("color:#45d6a5;font-weight:700;font-size:10px;")
        actions.addWidget(prompt)
        actions.addWidget(self.pause_button); actions.addWidget(self.follow_check)
        actions.addStretch(1); actions.addWidget(refresh_button); actions.addWidget(export_button); actions.addWidget(clear_button)
        for button in (self.pause_button, clear_button, export_button, refresh_button):
            button.setFixedHeight(25)
            button.setStyleSheet("padding:2px 7px;font-size:10px;")
        self.follow_check.setStyleSheet("spacing:4px;font-size:10px;")
        root.addLayout(actions)

        self.output = QPlainTextEdit()
        self.output.setObjectName("ramaTerminalOutput")
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(self._render_limit)
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.output.setFont(QFont("Menlo" if sys.platform == "darwin" else "Monospace", 10))
        self.output.setSizePolicy(self.output.sizePolicy().Policy.Expanding,
                                  self.output.sizePolicy().Policy.Expanding)
        self.output.setStyleSheet(
            "QPlainTextEdit{background:#000;color:#d7deed;"
            "border:1px solid rgba(130,150,190,0.20);border-radius:8px;padding:5px;}")
        root.addWidget(self.output, 1)

    def _format_line(self, item):
        return (f"{item.get('timestamp','')}  [{item.get('source','launchpad').upper():<12}] "
                f"[{item.get('level','INFO').upper():<8}] {item.get('message','')}")

    def _append_rendered(self, item):
        # insertPlainText avoids pathological per-glyph CoreText shaping seen
        # on some macOS Python/Qt builds; color remains available in filters.
        self.output.appendPlainText(self._format_line(item))
        if self._follow:
            self.output.ensureCursorVisible()

    def _load_history(self, *_):
        if self._paused:
            return
        items = self.store.query(text=self.search.text().strip(),
                                 level=self.level_filter.currentText(),
                                 source=self.source_filter.currentText(),
                                 limit=self._render_limit)
        self.output.clear()
        for item in items:
            self._append_rendered(item)
        self.count_label.setText(f"{len(items):,} events shown")
        current = self.source_filter.currentText()
        sources = ["ALL"] + self.store.sources()
        if current not in sources:
            current = "ALL"
        self.source_filter.blockSignals(True)
        self.source_filter.clear(); self.source_filter.addItems(sources)
        self.source_filter.setCurrentText(current)
        self.source_filter.blockSignals(False)

    def _on_event(self, event):
        if self._paused:
            return
        if self._matches(event):
            self._append_rendered(event)
        known = {self.source_filter.itemText(i) for i in range(self.source_filter.count())}
        if event.get("source") not in known:
            self.source_filter.blockSignals(True)
            self.source_filter.addItem(event.get("source", "launchpad"))
            self.source_filter.blockSignals(False)

    def _matches(self, event) -> bool:
        text = self.search.text().strip().lower()
        if text and not any(text in str(event.get(k, "")).lower()
                            for k in ("message", "application", "correlation_id")):
            return False
        level = self.level_filter.currentText()
        if level != "ALL" and event.get("level") != level:
            return False
        source = self.source_filter.currentText()
        return source == "ALL" or event.get("source") == source

    def append_message(self, message, *, source="launchpad", level="INFO",
                       application="", pid=None, event="log", details=None):
        return self.engine.publish(message, source=source, level=level,
                                   application=application, pid=pid,
                                   event=event, details=details)

    def start_file_tailing(self, directory):
        self.stop_file_tailing()
        self.tailer = LogFileTailer(directory, self)
        self.tailer.line_received.connect(
            lambda source, level, line: self.append_message(
                line, source=source, level=level, event="file_log"))
        self.tailer.start()

    def stop_file_tailing(self):
        if self.tailer is not None:
            self.tailer.stop()

    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause_button.setText("Resume view" if self._paused else "Pause view")
        if not self._paused:
            self._load_history()

    def _confirm_clear(self):
        answer = QMessageBox.question(
            self, "Clear operational history",
            "Delete all persisted terminal events? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.clear()

    def clear(self):
        self.store.clear(); self.output.clear()
        self.count_label.setText("0 events shown")

    def toPlainText(self):
        return self.output.toPlainText()

    def export_dialog(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export operations history", "rama-operations-log.json",
            "JSON (*.json);;CSV (*.csv);;Text (*.log *.txt)")
        if not path:
            return
        items = self.store.query(text=self.search.text().strip(),
                                 level=self.level_filter.currentText(),
                                 source=self.source_filter.currentText(), limit=10000)
        suffix = Path(path).suffix.lower()
        if suffix == ".csv":
            fields = ["timestamp", "level", "source", "application", "pid",
                      "event", "correlation_id", "message", "details"]
            with open(path, "w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
                for item in items:
                    item["details"] = json.dumps(item.get("details", {}), ensure_ascii=False)
                    writer.writerow({k: item.get(k, "") for k in fields})
        elif suffix == ".json":
            Path(path).write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            Path(path).write_text("\n".join(self._format_line(x) for x in items), encoding="utf-8")
        self.append_message(f"Exported {len(items)} events to {path}", level="SUCCESS", event="export")
        self.count_label.setText(f"Exported {len(items):,} events")

    def _run_builtin(self):
        command = self.command.text().strip().lower()
        self.command.clear()
        if command == "help":
            self.append_message("Built-ins: help | clear | pause | resume | refresh", source="terminal")
        elif command == "clear":
            self.clear()
        elif command == "pause":
            if not self._paused: self._toggle_pause()
        elif command == "resume":
            if self._paused: self._toggle_pause()
        elif command == "refresh":
            self._load_history()
        elif command:
            self.append_message(
                f"Unknown built-in '{command}'. Arbitrary shell execution is disabled.",
                source="terminal", level="WARNING")
