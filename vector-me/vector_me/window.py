"""Main window and user workflows for Rama Vector Store Manager."""
from __future__ import annotations

import itertools
import csv
import json
import os
import re
import shlex
import shutil
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QEvent, QObject, QProcess, QRunnable, QSettings, Qt, QThreadPool, QTimer,
    QUrl, Signal,
)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
    QStatusBar, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from .api import ApiClient, load_token, store_token
from .core import (DEFAULT_DATA_ROOT, EXPORTER, GENERATOR, OWNER_TEST_TEMPLATE,
                   TESTS_FILENAME, VectorStoreService, extract_results, human_size,
                   filter_results_min_score, parse_progress_line, python_executable, resolve_model_path,
                   validate_model_name)
from .theme import apply_theme, detect_system_theme
from .widgets import (ButtonRow, FormSection, ModernCard, ScrollableCardContainer,
                      SectionHeader, StatusIndicator)
from .workers import Job, ProcessRunner

class VectorStoreWindow(QMainWindow):
    job_finished = Signal(int, bool, object)
    MAX_LOG_LINES = 20000

    def __init__(self):
        super().__init__()
        self.settings = QSettings("Rama", "VectorStoreGUI")
        self.pool = QThreadPool.globalInstance()
        self._job_ids = itertools.count(1)
        self._jobs: dict[int, tuple] = {}
        self.job_finished.connect(self._dispatch_job)

        self.api = ApiClient()
        self.service = VectorStoreService(self.settings.value(
            "data_root", str(DEFAULT_DATA_ROOT)))
        self.log_lines: list[str] = []
        self._pipeline_busy = False
        self._gen_mode = "new"
        self._gen_model = ""
        self._gen_started = 0.0
        self._gen_done = 0
        self._gen_total = 0
        self._gen_samples: list[tuple[float, int]] = []
        self._pending_model_start: tuple[str, list[str]] | None = None
        self._gen_paused = False
        self._loading_model = False
        self._embedding_health_state = "unknown"
        self._health_attempts = 0
        self._health_inflight = False
        self._pinned_ids: list[str] = []
        self._last_search_ids: list[str] = []
        self._resume_supported: bool | None = None
        self._export_after_generation = False
        self._export_tmp: Path | None = None
        self._activity_log: list[dict] = []  # Track recent activities
        self._search_history: list[str] = []
        self._search_presets: dict[str, dict] = {}
        self._last_search_rows: list[dict] = []
        self._last_health_check: datetime | None = None
        self._last_stale_check = 0.0
        self._stale_check_inflight = False
        self._trash_session_id = uuid.uuid4().hex
        self._last_deleted: list[tuple[str, str]] = []
        self._overwritten_trash_entry: str | None = None
        self._skip_confirmations = False

        self.gen_runner = ProcessRunner(self)
        self.gen_runner.output.connect(self._on_generate_line)
        self.gen_runner.finished.connect(self.generation_finished)
        self.gen_runner.failed.connect(lambda msg: self._process_failed("Generator", msg))

        self.export_runner = ProcessRunner(self)
        self.export_runner.output.connect(self.append_log)
        self.export_runner.finished.connect(self.knowledge_export_finished)
        self.export_runner.failed.connect(lambda msg: self._process_failed("Exporter", msg))

        self.model_runner = ProcessRunner(self)
        self.model_runner.output.connect(self.append_log)
        self.model_runner.finished.connect(self.model_process_finished)
        self.model_runner.failed.connect(lambda msg: self._process_failed("llama-server", msg))

        self.health_timer = QTimer(self)
        self.health_timer.setInterval(500)
        self.health_timer.timeout.connect(self.check_model_health)

        self.setWindowTitle("Rama Vector Store Manager")
        self.resize(1180, 820)
        self.setMinimumSize(900, 650)
        self.build_ui()
        self.build_menu()
        self.restore_settings()
        self.save_settings()
        self.refresh_status()
        self.update_buttons()
        if not self.settings.value("first_run_done", False, type=bool):
            self.settings.setValue("first_run_done", True)
            QTimer.singleShot(400, self.run_preflight)

    # ---------------------------------------------------------------- async
    def run_async(self, fn, on_ok=None, on_err=None, error_title: str | None = None):
        job_id = next(self._job_ids)
        self._jobs[job_id] = (on_ok, on_err, error_title)
        self.pool.start(Job(job_id, fn, self.job_finished))

    def _dispatch_job(self, job_id: int, ok: bool, payload):
        on_ok, on_err, title = self._jobs.pop(job_id, (None, None, None))
        if ok:
            if on_ok:
                on_ok(payload)
            return
        message = str(payload)
        self.append_log(f"ERROR: {message}")
        self.status_bar.showMessage(f"Error: {message}"[:200])
        if on_err:
            on_err(message)
        elif title:
            QMessageBox.critical(self, title, message)

    # ------------------------------------------------------------------- UI
    def build_ui(self):
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(12, 10, 12, 8)
        outer.setSpacing(8)

        # Modern header with better typography
        heading = QLabel("Vector Store Manager")
        heading.setObjectName("mainHeading")
        subheading = QLabel(
            "Generate, activate, inspect, and test Rama file-backed vector stores.")
        subheading.setObjectName("mainSubheading")
        outer.addWidget(heading)
        outer.addWidget(subheading)

        # Modern tab widget
        self.tabs = QTabWidget()
        self.tabs.addTab(self.build_tab_dashboard(), "Dashboard")
        self.tabs.addTab(self.build_tab_build(), "Build")
        self.tabs.addTab(self.build_tab_stores(), "Stores")
        self.tabs.addTab(self.build_tab_search(), "Search")
        self.tabs.addTab(self.build_log_panel(), "Log")
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        self.tabs.tabBar().setExpanding(False)

        outer.addWidget(self.tabs, 1)

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.setCentralWidget(central)

    def build_tab_dashboard(self) -> QWidget:
        """Dashboard tab with overview stats, activity timeline, and health indicators."""
        tab = QWidget()
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(8)
        
        # Scrollable container
        scroll = ScrollableCardContainer(tab)
        
        # Stats Cards Row
        stats_row = ModernCard("")
        stats_layout = QHBoxLayout()
        stats_layout.setSpacing(6)
        
        # Individual stat cards
        self.stat_total_stores = self._create_stat_card("Total Stores", "—")
        self.stat_active_store = self._create_stat_card("Active Store", "—")
        self.stat_total_chunks = self._create_stat_card("Total Chunks", "—")
        self.stat_disk_usage = self._create_stat_card("Disk Usage", "—")
        
        stats_layout.addWidget(self.stat_total_stores)
        stats_layout.addWidget(self.stat_active_store)
        stats_layout.addWidget(self.stat_total_chunks)
        stats_layout.addWidget(self.stat_disk_usage)
        stats_layout.addStretch()
        
        stats_row.add_layout(stats_layout)
        scroll.add_card(stats_row)
        
        # Health Indicators Card
        health_card = ModernCard("System Health")
        health_layout = QHBoxLayout()
        health_layout.setSpacing(8)
        
        self.health_embedding = self._create_health_indicator("Embedding Server", "unknown")
        self.health_rama = self._create_health_indicator("Rama Server", "unknown")
        self.health_data_root = self._create_health_indicator("Data Root", "unknown")
        
        health_layout.addWidget(self.health_embedding)
        health_layout.addWidget(self.health_rama)
        health_layout.addWidget(self.health_data_root)
        health_layout.addStretch()
        
        health_card.add_layout(health_layout)
        health_actions = QHBoxLayout()
        self.run_preflight_button = QPushButton("Run preflight")
        self.run_preflight_button.clicked.connect(self.run_preflight)
        self.health_checked_label = QLabel("Last checked: —")
        health_actions.addWidget(self.run_preflight_button)
        health_actions.addWidget(self.health_checked_label)
        health_actions.addStretch()
        health_card.add_layout(health_actions)
        scroll.add_card(health_card)
        
        # Quick Actions Card
        actions_card = ModernCard("Quick Actions")
        actions_row = ButtonRow()
        
        quick_refresh = QPushButton("Refresh Status")
        quick_refresh.setProperty("primary", True)
        quick_refresh.clicked.connect(self.refresh_status)
        
        quick_sync = QPushButton("Sync Knowledge")
        quick_sync.clicked.connect(lambda: self.sync_knowledge())
        
        quick_search = QPushButton("Quick Search")
        quick_search.clicked.connect(lambda: self.tabs.setCurrentIndex(3))
        
        quick_tests = QPushButton("Run Tests")
        quick_tests.clicked.connect(self.run_saved_tests)
        quick_edit_tests = QPushButton("Edit test cases")
        quick_edit_tests.clicked.connect(self.edit_saved_tests)
        
        actions_row.add_button(quick_refresh)
        actions_row.add_button(quick_sync)
        actions_row.add_button(quick_search)
        actions_row.add_button(quick_tests)
        actions_row.add_button(quick_edit_tests)
        actions_row.add_stretch()
        
        actions_card.add_widget(actions_row)
        scroll.add_card(actions_card)
        
        # Activity Timeline Card
        activity_card = ModernCard("Recent Activity")
        self.activity_list = QLabel("No recent activity")
        self.activity_list.setStyleSheet("""
            QLabel {
                font-family: 'SF Mono', 'Monaco', 'Menlo', 'Consolas', monospace;
                font-size: 12px;
                color: palette(text-secondary);
            }
        """)
        self.activity_list.setWordWrap(True)
        activity_card.add_widget(self.activity_list)
        scroll.add_card(activity_card)
        
        # Running Operations Card
        ops_card = ModernCard("Running Operations")
        self.ops_status = QLabel("No operations running")
        self.ops_status.setStyleSheet("""
            QLabel {
                font-size: 13px;
                color: palette(text-secondary);
            }
        """)
        ops_card.add_widget(self.ops_status)
        scroll.add_card(ops_card)
        
        main_layout.addWidget(scroll)
        
        # Initialize dashboard data
        QTimer.singleShot(500, self.refresh_dashboard)
        
        return tab
    
    def _create_stat_card(self, title: str, value: str) -> QWidget:
        """Create a stat card widget."""
        card = QFrame()
        card.setStyleSheet("""
            QFrame {
                background: palette(card);
                border: 1px solid palette(border);
                border-radius: 12px;
                padding: 10px;
            }
        """)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(4)
        
        label = QLabel(title)
        label.setStyleSheet("""
            QLabel {
                font-size: 12px;
                font-weight: 500;
                color: palette(text-secondary);
            }
        """)
        
        value_label = QLabel(value)
        value_label.setStyleSheet("""
            QLabel {
                font-size: 24px;
                font-weight: 700;
                color: palette(text);
            }
        """)
        value_label.setObjectName(f"stat_{title.lower().replace(' ', '_')}")
        
        layout.addWidget(label)
        layout.addWidget(value_label)
        
        return card
    
    def _create_health_indicator(self, title: str, status: str) -> QWidget:
        """Create a health indicator widget."""
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        
        indicator = StatusIndicator(status)
        indicator.setObjectName(f"health_{title.lower().replace(' ', '_')}")
        
        label = QLabel(title)
        label.setStyleSheet("""
            QLabel {
                font-size: 13px;
                font-weight: 500;
                color: palette(text);
            }
        """)
        
        status_label = QLabel(status.capitalize())
        status_label.setStyleSheet("""
            QLabel {
                font-size: 12px;
                color: palette(text-secondary);
            }
        """)
        status_label.setObjectName(f"health_text_{title.lower().replace(' ', '_')}")
        widget.setToolTip(
            "Unknown means this component has not been checked or its state is unavailable. "
            "Error means the latest check found a problem.")
        
        layout.addWidget(indicator)
        layout.addWidget(label)
        layout.addWidget(status_label)
        layout.addStretch()
        
        return widget
    
    def refresh_dashboard(self):
        """Refresh dashboard data."""
        self._last_health_check = datetime.now()
        
        # Update stats
        status = self.service.load_status()
        models = status.get("models", [])
        active = status.get("active_model")
        
        # Update stat cards
        self._update_stat_value("stat_total_stores", str(len(models)))
        self._update_stat_value("stat_active_store", active or "None")
        
        total_chunks = sum(m.get("count", 0) for m in models if m.get("count"))
        self._update_stat_value("stat_total_chunks", str(total_chunks or 0))
        
        total_size = sum(m.get("size", 0) for m in models if m.get("size"))
        self._update_stat_value("stat_disk_usage", human_size(total_size))
        
        # Update health indicators
        self._update_health_indicator(
            "health_embedding_server", self._embedding_health_state)
        self._update_health_indicator(
            "health_rama_server", "neutral" if self.api.base_url else "unknown")
        self._update_health_indicator("health_data_root", "success" if self.service.data_root.exists() else "error")
        self.health_checked_label.setText(
            f"Last checked: {self._last_health_check.strftime('%H:%M:%S')}")
        
        # Update activity timeline
        if self._activity_log:
            recent = self._activity_log[-5:]
            lines = []
            for activity in reversed(recent):
                timestamp = activity.get("timestamp", "")
                action = activity.get("action", "")
                lines.append(f"[{timestamp}] {action}")
            self.activity_list.setText("\n".join(lines))
        else:
            self.activity_list.setText("No recent activity")
        
        # Update operations status
        if self._busy():
            if self.gen_runner.is_running():
                self.ops_status.setText(f"Generating vectors: {self._gen_done}/{self._gen_total}")
            elif self.export_runner.is_running():
                self.ops_status.setText("Syncing knowledge export...")
            elif self.model_runner.is_running():
                self.ops_status.setText("Loading embedding model...")
        else:
            self.ops_status.setText("No operations running")
    
    def _update_stat_value(self, object_name: str, value: str):
        """Update a stat card value."""
        widget = self.findChild(QLabel, object_name)
        if widget:
            widget.setText(value)
    
    def _update_health_indicator(self, object_name: str, status: str):
        """Update a health indicator."""
        checked = (self._last_health_check.strftime("%Y-%m-%d %H:%M:%S")
                   if self._last_health_check else "never")
        meaning = {
            "unknown": "Unknown means this component has not been checked or its state is unavailable.",
            "error": "Error means the latest check found a problem.",
            "success": "The latest check found this component available.",
            "neutral": "The component is configured, but availability has not been verified.",
        }.get(status, "The component state is unavailable.")
        tooltip = f"{meaning}\nLast checked: {checked}"
        indicator = self.findChild(StatusIndicator, object_name)
        if indicator:
            indicator.set_status(status)
            indicator.setToolTip(tooltip)
        
        # Update text label
        text_label = self.findChild(QLabel, object_name.replace("health_", "health_text_"))
        if text_label:
            text_label.setText("Unknown" if status == "neutral" else status.capitalize())
            text_label.setToolTip(tooltip)
    
    def log_activity(self, action: str):
        """Log an activity to the dashboard timeline."""
        from datetime import datetime
        timestamp = datetime.now().strftime("%H:%M:%S")
        self._activity_log.append({"timestamp": timestamp, "action": action})
        if len(self._activity_log) > 20:
            self._activity_log = self._activity_log[-20:]
        self.refresh_dashboard()

    def build_tab_build(self) -> QWidget:
        """Build tab with modern card-based layout."""
        tab = QWidget()
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(8)
        
        # Scrollable container for cards
        scroll = ScrollableCardContainer(tab)
        
        # Data Configuration Card
        data_card = FormSection("Data Configuration")
        self.data_root_edit = QLineEdit(str(self.service.data_root))
        self.data_root_edit.editingFinished.connect(self.refresh_status)
        self.data_root_browse_button = QPushButton("Browse...")
        self.data_root_browse_button.clicked.connect(self.browse_data_root)
        data_card.add_row("Data root", self._row(self.data_root_edit, self.data_root_browse_button))

        self.knowledge_folder = QComboBox()
        self.knowledge_folder.setEditable(False)
        self.knowledge_browse_button = QPushButton("Browse...")
        self.knowledge_browse_button.clicked.connect(self.browse_knowledge_folder)
        data_card.add_row("Knowledge export",
                         self._row(self.knowledge_folder, self.knowledge_browse_button))

        self.sync_before_generate = QCheckBox(
            "Refresh indexed RMS chunks before generating vectors")
        self.sync_before_generate.setChecked(True)
        data_card.add_row("", self.sync_before_generate)
        scroll.add_card(data_card)
        
        # Model Configuration Card
        model_card = FormSection("Embedding Model")
        self.model_path = QLineEdit()
        self.model_path.setPlaceholderText("GGUF / safetensors / bin file or folder")
        self.model_file_button = QPushButton("File...")
        self.model_file_button.clicked.connect(self.browse_model_file)
        self.model_folder_button = QPushButton("Folder...")
        self.model_folder_button.clicked.connect(self.browse_model_folder)
        model_card.add_row("Model file/folder", self._row(
            self.model_path, self.model_file_button, self.model_folder_button))

        self.model_name = QLineEdit()
        self.model_name.setPlaceholderText("Name for the NEW vector store / llama alias")
        model_card.add_row("New store / model name", self.model_name)
        self.rebuild_changed_only = QCheckBox(
            "Rebuild only changed chunks (requires an existing complete store)")
        model_card.add_row("", self.rebuild_changed_only)

        self.store_combo = QComboBox()
        self.store_combo.setEditable(False)
        model_card.add_row("Existing store (activate)", self.store_combo)

        self.dimensions = QSpinBox()
        self.dimensions.setRange(1, 8192)
        self.dimensions.setValue(640)
        self.detect_dims_button = QPushButton("Detect")
        self.detect_dims_button.setToolTip("Ask the running embedding server for its dimension")
        self.detect_dims_button.clicked.connect(self.detect_dimensions)
        model_card.add_row("Dimensions", self._row(self.dimensions, self.detect_dims_button))

        self.batch_size = QSpinBox()
        self.batch_size.setRange(1, 128)
        self.batch_size.setValue(8)
        model_card.add_row("Batch size", self.batch_size)

        self.embedding_url = QLineEdit(
            str(os.environ.get("RAMA_EMBEDDING_URL", "http://127.0.0.1:8081")))
        model_card.add_row("Embedding server", self.embedding_url)
        scroll.add_card(model_card)
        
        # Server Configuration Card
        server_card = FormSection("Server Configuration")
        self.llama_ctx = QSpinBox()
        self.llama_ctx.setRange(128, 131072)
        self.llama_ctx.setValue(2048)
        self.llama_ngl = QSpinBox()
        self.llama_ngl.setRange(0, 999)
        self.llama_ngl.setValue(99)
        self.llama_parallel = QSpinBox()
        self.llama_parallel.setRange(1, 64)
        self.llama_parallel.setValue(1)
        self.llama_extra = QLineEdit()
        self.llama_extra.setPlaceholderText("extra llama-server args, e.g. --pooling mean")
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("Advanced")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setArrowType(Qt.RightArrow)
        self.advanced_settings = QWidget()
        advanced_form = QFormLayout(self.advanced_settings)
        advanced_form.setContentsMargins(0, 0, 0, 0)
        advanced_form.addRow("Context / GPU layers / parallel slots", self._row(
            self.llama_ctx, self.llama_ngl, self.llama_parallel))
        advanced_form.addRow("Extra llama-server args", self.llama_extra)
        self.advanced_settings.hide()
        self.advanced_toggle.toggled.connect(
            lambda checked: self._toggle_advanced_settings(checked))
        server_card.add_widget(self.advanced_toggle)
        server_card.add_widget(self.advanced_settings)

        self.base_url_edit = QLineEdit("http://127.0.0.1:8798")
        server_card.add_row("Rama server", self.base_url_edit)

        self.dev_mode_check = QCheckBox("Dev mode (use /api/auth/dev-login; dev servers only)")
        server_card.add_row("", self.dev_mode_check)
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.Password)
        self.token_edit.setPlaceholderText("API bearer token (stored only in system keyring)")
        server_card.add_row("API token", self.token_edit)
        self.server_command_preview = QLineEdit()
        self.server_command_preview.setReadOnly(True)
        self.server_command_preview.setPlaceholderText("Select a model to preview the launch command")
        server_card.add_row("Command preview", self.server_command_preview)
        for field in (self.model_path, self.model_name, self.embedding_url,
                      self.llama_ctx, self.llama_ngl, self.llama_parallel, self.llama_extra):
            if isinstance(field, QLineEdit):
                field.textChanged.connect(self.update_command_preview)
            else:
                field.valueChanged.connect(self.update_command_preview)
        self.update_command_preview()
        scroll.add_card(server_card)
        
        # Actions Card
        actions_card = ModernCard("Actions")
        
        # Primary actions row
        primary_row = ButtonRow()
        self.refresh_button = QPushButton("Refresh")
        self.sync_button = QPushButton("Sync indexed chunks")
        self.load_button = QPushButton("Load model")
        self.stop_model_button = QPushButton("Stop model")
        self.generate_button = QPushButton("Generate vectors")
        self.generate_button.setProperty("primary", True)
        self.cancel_gen_button = QPushButton("Cancel generation")
        self.cancel_gen_button.setProperty("danger", True)
        self.pause_gen_button = QPushButton("Pause")
        self.resume_gen_button = QPushButton("Resume")
        self.resume_gen_button.setProperty("primary", True)
        self.activate_button = QPushButton("Activate store")
        self.activate_button.setProperty("primary", True)
        self.test_button = QPushButton("Run saved tests")
        self.open_folder_button = QPushButton("Open vector folder")
        
        self.refresh_button.clicked.connect(self.refresh_status)
        self.sync_button.clicked.connect(lambda: self.sync_knowledge())
        self.load_button.clicked.connect(self.load_model)
        self.stop_model_button.clicked.connect(self.stop_model)
        self.generate_button.clicked.connect(self.generate_vectors)
        self.cancel_gen_button.clicked.connect(self.cancel_generation)
        self.pause_gen_button.clicked.connect(self.pause_generation)
        self.resume_gen_button.clicked.connect(self.resume_generation)
        self.activate_button.clicked.connect(
            lambda: self.activate_model(self.store_combo.currentData() or ""))
        self.test_button.clicked.connect(self.run_saved_tests)
        self.open_folder_button.clicked.connect(self.open_vector_folder)
        
        for button in (self.refresh_button, self.sync_button, self.load_button,
                       self.stop_model_button, self.generate_button,
                       self.cancel_gen_button, self.pause_gen_button, self.resume_gen_button,
                       self.activate_button, self.test_button, self.open_folder_button):
            primary_row.add_button(button)
        primary_row.add_stretch()
        actions_card.add_widget(primary_row)
        
        # Progress bar
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        actions_card.add_widget(self.progress)
        
        # Generation statistics
        self.gen_stats_label = QLabel("Generation: 0/0 chunks | Speed: 0 chunks/s | ETA: --")
        self.gen_stats_label.setStyleSheet("""
            font-size: 13px;
            color: palette(text-secondary);
            padding: 4px 0;
        """)
        actions_card.add_widget(self.gen_stats_label)
        
        # Status label
        self.status_label = QLabel("Status: loading")
        self.status_label.setStyleSheet("""
            font-size: 14px;
            font-weight: 600;
            padding: 4px 0;
        """)
        actions_card.add_widget(self.status_label)
        
        scroll.add_card(actions_card)
        
        main_layout.addWidget(scroll)
        return tab

    def build_tab_stores(self) -> QWidget:
        """Stores tab with modern card-based layout."""
        tab = QWidget()
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(8)
        
        # Scrollable container
        scroll = ScrollableCardContainer(tab)
        
        # Store Table Card
        table_card = ModernCard("Vector Stores")
        self.store_table = QTableWidget(0, 8)
        self.store_table.setHorizontalHeaderLabels(
            ["Active", "Model", "Status", "Chunks", "Dims", "Size", "Created", "Stale IDs"])
        self.store_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.store_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.store_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.store_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.store_table.setSortingEnabled(True)
        self.store_table.setMinimumHeight(220)
        self.store_filter = QLineEdit()
        self.store_filter.setPlaceholderText("Filter stores by model, status, or metadata")
        self.store_filter.textChanged.connect(self.filter_stores)
        table_card.add_widget(self.store_filter)
        table_card.add_widget(self.store_table)
        scroll.add_card(table_card)
        
        # Actions Card
        actions_card = ModernCard("Store Actions")
        actions_row = ButtonRow()
        self.t_activate = QPushButton("Activate")
        self.t_activate.setProperty("primary", True)
        self.t_deactivate = QPushButton("Deactivate")
        self.t_delete = QPushButton("Delete")
        self.t_delete.setProperty("danger", True)
        self.t_duplicate = QPushButton("Duplicate")
        self.t_compare = QPushButton("Compare (select 2)")
        self.t_stale = QPushButton("Check stale IDs")
        self.t_batch_delete = QPushButton("Batch Delete")
        self.t_batch_delete.setProperty("danger", True)
        self.undo_delete_button = QPushButton("Undo last delete")
        self.undo_delete_button.setEnabled(False)
        self.undo_delete_button.clicked.connect(self.undo_delete)
        self.t_batch_duplicate = QPushButton("Batch Duplicate")
        self.t_export_metadata = QPushButton("Export Metadata")
        
        self.t_activate.clicked.connect(
            lambda: self._with_selected(1, lambda m: self.activate_model(m[0])))
        self.t_deactivate.clicked.connect(self.deactivate_active)
        self.t_delete.clicked.connect(
            lambda: self._with_selected(1, lambda m: self.delete_store(m[0])))
        self.t_duplicate.clicked.connect(
            lambda: self._with_selected(1, lambda m: self.duplicate_store(m[0])))
        self.t_compare.clicked.connect(
            lambda: self._with_selected(2, lambda m: self.compare_stores(m[0], m[1])))
        self.t_stale.clicked.connect(lambda: self.check_stale(force=True))
        self.t_batch_delete.clicked.connect(self.batch_delete_stores)
        self.t_batch_duplicate.clicked.connect(self.batch_duplicate_stores)
        self.t_export_metadata.clicked.connect(self.export_store_metadata)
        
        for button in (self.t_activate, self.t_deactivate, self.t_delete,
                       self.t_duplicate, self.t_compare, self.t_stale,
                       self.t_batch_delete, self.t_batch_duplicate, self.t_export_metadata):
            actions_row.add_button(button)
        actions_row.add_button(self.undo_delete_button)
        actions_row.add_stretch()
        actions_card.add_widget(actions_row)
        scroll.add_card(actions_card)
        
        main_layout.addWidget(scroll)
        return tab

    def build_tab_search(self) -> QWidget:
        """Search tab with modern card-based layout and advanced filters."""
        tab = QWidget()
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(8)
        
        # Scrollable container
        scroll = ScrollableCardContainer(tab)
        
        # Search Input Card
        search_card = ModernCard("Search Query")
        
        # Main input row
        input_row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Free-text retrieval query")
        self.query_edit.returnPressed.connect(self.run_search)
        self.top_k = QSpinBox()
        self.top_k.setRange(1, 100)
        self.top_k.setValue(10)
        self.top_k.setFixedWidth(80)
        self.search_button = QPushButton("Search")
        self.search_button.setProperty("primary", True)
        self.search_button.clicked.connect(self.run_search)
        self.pin_button = QPushButton("Pin results")
        self.pin_button.clicked.connect(self.pin_results)
        
        input_row.addWidget(self.query_edit, 1)
        input_row.addWidget(QLabel("Top-k"))
        input_row.addWidget(self.top_k)
        input_row.addWidget(self.search_button)
        input_row.addWidget(self.pin_button)
        search_card.add_layout(input_row)
        
        # Recent query chips
        history_row = QHBoxLayout()
        history_label = QLabel("History:")
        self.search_history_container = QWidget()
        self.search_history_layout = QHBoxLayout(self.search_history_container)
        self.search_history_layout.setContentsMargins(0, 0, 0, 0)
        self.search_history_layout.setSpacing(6)
        history_row.addWidget(history_label)
        history_row.addWidget(self.search_history_container, 1)
        history_row.addStretch()
        search_card.add_layout(history_row)
        
        scroll.add_card(search_card)
        
        # Advanced Filters Card
        filters_card = ModernCard("Advanced Filters")
        filters_layout = QFormLayout()
        
        # Minimum score threshold
        self.min_score = QSpinBox()
        self.min_score.setRange(0, 100)
        self.min_score.setValue(0)
        self.min_score.setSuffix("%")
        self.min_score.setToolTip("Minimum similarity score (0-100%)")
        filters_layout.addRow("Min Score:", self.min_score)
        
        # Exclude pinned checkbox
        self.exclude_pinned = QCheckBox("Exclude pinned results from current search")
        filters_layout.addRow("", self.exclude_pinned)
        
        # Preset management
        preset_row = QHBoxLayout()
        self.preset_name = QLineEdit()
        self.preset_name.setPlaceholderText("Preset name")
        save_preset_btn = QPushButton("Save Preset")
        save_preset_btn.clicked.connect(self.save_search_preset)
        load_preset_btn = QPushButton("Load Preset")
        load_preset_btn.clicked.connect(self.load_search_preset)
        delete_preset_btn = QPushButton("Delete Preset")
        delete_preset_btn.clicked.connect(self.delete_search_preset)
        
        preset_row.addWidget(self.preset_name, 1)
        preset_row.addWidget(save_preset_btn)
        preset_row.addWidget(load_preset_btn)
        preset_row.addWidget(delete_preset_btn)
        filters_layout.addRow("Presets:", preset_row)
        
        filters_card.add_layout(filters_layout)
        scroll.add_card(filters_card)
        
        # Results Card
        results_card = ModernCard("Search Results")
        self.dimension_warning = QLabel()
        self.dimension_warning.setWordWrap(True)
        self.dimension_warning.setObjectName("dimensionWarning")
        self.dimension_warning.hide()
        fix_dimensions = QPushButton("Fix in Build")
        fix_dimensions.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        dimension_row = QHBoxLayout()
        dimension_row.addWidget(self.dimension_warning, 1)
        dimension_row.addWidget(fix_dimensions)
        results_card.add_layout(dimension_row)
        self.search_info = QLabel("")
        self.search_info.setStyleSheet("""
            font-size: 13px;
            color: palette(text-secondary);
            padding: 4px 0;
        """)
        results_card.add_widget(self.search_info)
        
        self.result_table = QTableWidget(0, 4)
        self.result_table.setHorizontalHeaderLabels(["Rank", "Score", "Record ID", "Snippet"])
        self.result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result_table.setMinimumHeight(220)
        self.result_table.currentCellChanged.connect(self._show_result_detail)
        header = self.result_table.horizontalHeader()
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        results_card.add_widget(self.result_table)
        self.result_detail = QPlainTextEdit()
        self.result_detail.setReadOnly(True)
        self.result_detail.setPlaceholderText("Select a result to inspect its full snippet.")
        self.result_detail.setMaximumHeight(110)
        detail_actions = QHBoxLayout()
        copy_record_id = QPushButton("Copy record ID")
        copy_record_id.clicked.connect(self.copy_selected_record_id)
        export_results = QPushButton("Export results...")
        export_results.clicked.connect(self.export_search_results)
        detail_actions.addWidget(copy_record_id)
        detail_actions.addWidget(export_results)
        detail_actions.addStretch()
        results_card.add_widget(self.result_detail)
        results_card.add_layout(detail_actions)
        scroll.add_card(results_card)
        
        # Hint Card
        hint_card = ModernCard("")
        hint = QLabel("Pin results, switch the active store, search again: the overlap "
                      "with the pinned run shows how two models compare.")
        hint.setStyleSheet("""
            font-size: 13px;
            color: palette(text-secondary);
            line-height: 1.5;
        """)
        hint.setWordWrap(True)
        hint_card.add_widget(hint)
        scroll.add_card(hint_card)
        
        main_layout.addWidget(scroll)
        return tab
    
    def _refresh_search_chips(self):
        if not hasattr(self, "search_history_layout"):
            return
        while self.search_history_layout.count():
            item = self.search_history_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for query in self._search_history[:5]:
            chip = QPushButton(query)
            chip.setToolTip(query)
            chip.clicked.connect(lambda _checked=False, value=query:
                                 self.query_edit.setText(value))
            self.search_history_layout.addWidget(chip)
        self.search_history_layout.addStretch()
    
    def save_search_preset(self):
        """Save current search settings as a preset."""
        name = self.preset_name.text().strip()
        if not name:
            QMessageBox.warning(self, "Save Preset", "Enter a preset name.")
            return
        
        self._search_presets[name] = {
            "query": self.query_edit.text(),
            "top_k": self.top_k.value(),
            "min_score": self.min_score.value(),
            "exclude_pinned": self.exclude_pinned.isChecked(),
        }
        self.status_bar.showMessage(f"Saved preset: {name}")
        self.log_activity(f"Saved search preset: {name}")
    
    def load_search_preset(self):
        """Load a search preset."""
        if not self._search_presets:
            QMessageBox.information(self, "Load Preset", "No presets saved.")
            return
        
        # Simple dialog to select preset
        from PySide6.QtWidgets import QInputDialog
        items = list(self._search_presets.keys())
        item, ok = QInputDialog.getItem(
            self, "Load Preset", "Select preset:", items, 0, False)
        if ok and item:
            preset = self._search_presets[item]
            self.query_edit.setText(preset["query"])
            self.top_k.setValue(preset["top_k"])
            self.min_score.setValue(preset["min_score"])
            self.exclude_pinned.setChecked(preset["exclude_pinned"])
            self.preset_name.setText(item)
            self.status_bar.showMessage(f"Loaded preset: {item}")
    
    def delete_search_preset(self):
        """Delete a search preset."""
        if not self._search_presets:
            QMessageBox.information(self, "Delete Preset", "No presets saved.")
            return
        
        from PySide6.QtWidgets import QInputDialog
        items = list(self._search_presets.keys())
        item, ok = QInputDialog.getItem(
            self, "Delete Preset", "Select preset to delete:", items, 0, False)
        if ok and item:
            del self._search_presets[item]
            self.status_bar.showMessage(f"Deleted preset: {item}")
            self.log_activity(f"Deleted search preset: {item}")

    def build_log_panel(self) -> QWidget:
        """Log panel with modern styling as a tab."""
        tab = QWidget()
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(8)
        
        # Scrollable container
        scroll = ScrollableCardContainer(tab)
        
        # Log Controls Card
        controls_card = ModernCard("Log Controls")
        header_row = ButtonRow()
        self.log_filter = QLineEdit()
        self.log_filter.setPlaceholderText("Find in log (Ctrl+F)")
        self.log_filter.textChanged.connect(self.render_log)
        self.log_errors_only = QCheckBox("Errors only")
        self.log_errors_only.toggled.connect(self.render_log)
        save_btn = QPushButton("Save log...")
        copy_btn = QPushButton("Copy")
        clear_btn = QPushButton("Clear")
        
        save_btn.clicked.connect(self.save_log)
        copy_btn.clicked.connect(
            lambda: QApplication.clipboard().setText("\n".join(self.log_lines)))
        clear_btn.clicked.connect(self.clear_log)
        
        header_row.layout.addWidget(self.log_filter, 1)
        header_row.add_button(self.log_errors_only)
        header_row.add_button(save_btn)
        header_row.add_button(copy_btn)
        header_row.add_button(clear_btn)
        header_row.add_stretch()
        controls_card.add_widget(header_row)
        scroll.add_card(controls_card)
        
        # Log Output Card
        output_card = ModernCard("Log Output")
        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(self.MAX_LOG_LINES)
        self.log_output.setMinimumHeight(300)
        self.log_output.setStyleSheet("""
            QPlainTextEdit {
                font-family: 'SF Mono', 'Monaco', 'Menlo', 'Consolas', monospace;
                font-size: 12px;
                line-height: 1.4;
            }
        """)
        output_card.add_widget(self.log_output)
        scroll.add_card(output_card)
        
        main_layout.addWidget(scroll)
        return tab

    def build_menu(self):
        def action(text, slot, shortcut=None):
            act = QAction(text, self)
            if shortcut:
                act.setShortcut(QKeySequence(shortcut))
            act.triggered.connect(slot)
            self.addAction(act)
            return act

        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(action("Save log...", self.save_log, "Ctrl+S"))
        file_menu.addAction(action("Quit", self.close, "Ctrl+Q"))
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(action("Refresh status", self.refresh_status, "Ctrl+R"))
        self.theme_action = action("Dark mode", self.toggle_theme)
        self.theme_action.setCheckable(True)
        view_menu.addAction(self.theme_action)
        view_menu.addAction(action("Focus log filter", self.log_filter.setFocus, "Ctrl+F"))
        tools = self.menuBar().addMenu("&Tools")
        tools.addAction(action("Run preflight", self.run_preflight, "Ctrl+P"))
        tools.addAction(action("Generate vectors", self.generate_vectors, "Ctrl+G"))
        tools.addAction(action("Sync indexed chunks",
                               lambda: self.sync_knowledge(), "Ctrl+Shift+S"))
        tools.addAction(action("Load model", self.load_model, "Ctrl+L"))
        tools.addAction(action("Run search", self.run_search, "Ctrl+Return"))
        tools.addAction(action("Create / open saved tests file", self.open_tests_file))
        tools.addAction(action("Edit saved test cases", self.edit_saved_tests))

    @staticmethod
    def _row(*widgets) -> QWidget:
        holder = QWidget()
        box = QHBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        for widget in widgets:
            box.addWidget(widget, 1 if isinstance(widget, (QLineEdit, QComboBox)) else 0)
        return holder

    def _toggle_advanced_settings(self, expanded: bool):
        self.advanced_settings.setVisible(expanded)
        self.advanced_toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)

    def _build_llama_command(self) -> tuple[str, list[str]]:
        model_file = resolve_model_path(self.model_path.text())
        if model_file is None:
            raise ValueError("Select a GGUF, safetensors, or bin model file.")
        server = shutil.which("llama-server") or "llama-server"
        alias = self.model_name.text().strip() or model_file.stem
        alias = validate_model_name(alias)
        url = urllib.parse.urlparse(self.embedding_url.text().strip())
        args = [
            "-m", str(model_file), "--alias", alias,
            "--host", url.hostname or "127.0.0.1", "--port", str(url.port or 8081),
            "-c", str(self.llama_ctx.value()), "-np", str(self.llama_parallel.value()),
            "-ngl", str(self.llama_ngl.value()), "--embedding",
        ]
        args.extend(shlex.split(self.llama_extra.text()))
        return server, args

    def update_command_preview(self):
        try:
            program, args = self._build_llama_command()
        except ValueError as exc:
            self.server_command_preview.setText(str(exc))
            return
        self.server_command_preview.setText(shlex.join([program, *args]))

    def confirm_destructive_action(self, title: str, text: str) -> bool:
        if self._skip_confirmations:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(title)
        box.setText(text)
        checkbox = QCheckBox("Don't ask again for this session")
        box.setCheckBox(checkbox)
        proceed = box.addButton("Continue", QMessageBox.DestructiveRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if checkbox.isChecked() and box.clickedButton() is proceed:
            self._skip_confirmations = True
        return box.clickedButton() is proceed

    # ------------------------------------------------------------- settings
    def restore_settings(self):
        s = self.settings
        self.base_url_edit.setText(str(s.value("base_url", "http://127.0.0.1:8798")))
        self.embedding_url.setText(str(s.value("embedding_url", self.embedding_url.text())))
        self.model_path.setText(str(s.value("model_path", "")))
        self.model_name.setText(str(s.value("model_name", "")))
        self.dimensions.setValue(s.value("dimensions", 640, type=int))
        self.batch_size.setValue(s.value("batch_size", 8, type=int))
        self.llama_ctx.setValue(s.value("llama_ctx", 2048, type=int))
        self.llama_ngl.setValue(s.value("llama_ngl", 99, type=int))
        self.llama_parallel.setValue(s.value("llama_parallel", 1, type=int))
        self.llama_extra.setText(str(s.value("llama_extra", "")))
        self.sync_before_generate.setChecked(s.value("sync_before", True, type=bool))
        self.rebuild_changed_only.setChecked(
            s.value("rebuild_changed_only", False, type=bool))
        self.dev_mode_check.setChecked(s.value("dev_mode", False, type=bool))
        self.top_k.setValue(s.value("top_k", 10, type=int))
        try:
            token = load_token()
        except RuntimeError as exc:
            token = ""
            QMessageBox.warning(self, "API token storage", str(exc))
        self.token_edit.setText(token)
        self._token_storage_attempted = token
        try:
            history = json.loads(str(s.value("search_history_json", "[]")))
            self._search_history = [str(value) for value in history
                                    if isinstance(value, str)][:10]
        except (TypeError, json.JSONDecodeError):
            self._search_history = []
        try:
            presets = json.loads(str(s.value("search_presets_json", "{}")))
            self._search_presets = presets if isinstance(presets, dict) else {}
        except (TypeError, json.JSONDecodeError):
            self._search_presets = {}
        self._refresh_search_chips()
        
        # Use system theme detection or saved preference
        saved_theme = s.value("dark_theme")
        if saved_theme is None:
            # First run: detect system theme
            dark = detect_system_theme()
        else:
            dark = s.value("dark_theme", True, type=bool)
        self.theme_action.setChecked(dark)
        apply_theme(QApplication.instance(), dark)
        geometry = s.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def save_settings(self):
        s = self.settings
        self.service = VectorStoreService(self.data_root_edit.text().strip() or DEFAULT_DATA_ROOT)
        self.api.configure(self.base_url_edit.text().strip(),
                           self.dev_mode_check.isChecked(), self.token_edit.text())
        s.setValue("data_root", str(self.service.data_root))
        s.setValue("base_url", self.base_url_edit.text().strip())
        s.setValue("embedding_url", self.embedding_url.text().strip())
        s.setValue("model_path", self.model_path.text().strip())
        s.setValue("model_name", self.model_name.text().strip())
        s.setValue("dimensions", self.dimensions.value())
        s.setValue("batch_size", self.batch_size.value())
        s.setValue("llama_ctx", self.llama_ctx.value())
        s.setValue("llama_ngl", self.llama_ngl.value())
        s.setValue("llama_parallel", self.llama_parallel.value())
        s.setValue("llama_extra", self.llama_extra.text())
        s.setValue("sync_before", self.sync_before_generate.isChecked())
        s.setValue("rebuild_changed_only", self.rebuild_changed_only.isChecked())
        s.setValue("dev_mode", self.dev_mode_check.isChecked())
        s.setValue("top_k", self.top_k.value())
        s.setValue("search_history_json", json.dumps(self._search_history))
        s.setValue("search_presets_json", json.dumps(self._search_presets))
        token = self.token_edit.text()
        if token != getattr(self, "_token_storage_attempted", None):
            try:
                store_token(token)
            except RuntimeError as exc:
                self.status_bar.showMessage(str(exc), 10000)
                QMessageBox.warning(self, "API token storage", str(exc))
            self._token_storage_attempted = token

    def toggle_theme(self):
        dark = self.theme_action.isChecked()
        apply_theme(QApplication.instance(), dark)
        self.settings.setValue("dark_theme", dark)

    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        try:
            self.save_settings()
        except Exception:  # noqa: BLE001
            pass
        for runner in (self.gen_runner, self.export_runner, self.model_runner):
            if runner.is_running():
                runner.proc.terminate()
                runner.proc.waitForFinished(2000)
                if runner.is_running():
                    runner.proc.kill()
        self.service.cleanup_trash(self._trash_session_id)
        super().closeEvent(event)

    # ------------------------------------------------------------------ log
    def append_log(self, text: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        for line in str(text).splitlines() or [""]:
            if not line.strip():
                continue
            entry = f"[{stamp}] {line.rstrip()}"
            self.log_lines.append(entry)
            if self._log_matches(entry):
                self.log_output.appendPlainText(entry)
        if len(self.log_lines) > self.MAX_LOG_LINES:
            del self.log_lines[: len(self.log_lines) - self.MAX_LOG_LINES]

    def _log_matches(self, entry: str) -> bool:
        needle = self.log_filter.text().strip().lower()
        if needle and needle not in entry.lower():
            return False
        if self.log_errors_only.isChecked():
            upper = entry.upper()
            return "ERROR:" in upper or "FAIL" in upper
        return True

    def render_log(self):
        self.log_output.setPlainText(
            "\n".join(e for e in self.log_lines if self._log_matches(e)))
        bar = self.log_output.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_log(self):
        self.log_lines.clear()
        self.log_output.clear()

    def save_log(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save log", str(Path.home() / "vector-me.log"), "Log files (*.log *.txt)")
        if path:
            try:
                Path(path).write_text("\n".join(self.log_lines) + "\n", encoding="utf-8")
                self.status_bar.showMessage(f"Log saved to {path}")
            except OSError as exc:
                QMessageBox.critical(self, "Save log", str(exc))

    # ------------------------------------------------------------- buttons
    def _busy(self) -> bool:
        return (self._pipeline_busy or self.gen_runner.is_running()
                or self.export_runner.is_running())

    def update_buttons(self):
        busy = self._busy()
        gen_running = self.gen_runner.is_running()
        self.sync_button.setEnabled(not busy)
        self.generate_button.setEnabled(not busy)
        self.cancel_gen_button.setEnabled(gen_running)
        self.pause_gen_button.setEnabled(gen_running and not self._gen_paused)
        self.resume_gen_button.setEnabled(gen_running and self._gen_paused)
        if sys.platform == "win32":
            self.pause_gen_button.setEnabled(False)
            self.pause_gen_button.setToolTip(
                "Process pause/resume is not supported on Windows; use Cancel instead.")
        self.activate_button.setEnabled(not gen_running)
        self.t_activate.setEnabled(not gen_running)
        self.t_delete.setEnabled(not gen_running)
        self.t_batch_delete.setEnabled(not gen_running)
        self.load_button.setEnabled(not self._loading_model)
        self.stop_model_button.setEnabled(
            self.model_runner.is_running() or self._loading_model)

    def _end_pipeline(self):
        self._pipeline_busy = False
        self.update_buttons()

    def _fail_pipeline(self, title: str):
        def handler(message: str):
            self._end_pipeline()
            QMessageBox.critical(self, title, message)
        return handler

    def _process_failed(self, name: str, message: str):
        self.append_log(f"{name} could not be started: {message}")
        self._loading_model = False
        if name == "llama-server":
            self._embedding_health_state = "error"
        self.health_timer.stop()
        self._end_pipeline()
        self.refresh_dashboard()
        if name == "Generator" and self._overwritten_trash_entry:
            self._last_deleted = [(self._gen_model, self._overwritten_trash_entry)]
            self._overwritten_trash_entry = None
            self.undo_delete_button.setEnabled(True)
        QMessageBox.critical(self, f"{name} failed to start", message)

    # ------------------------------------------------------------- browsing
    def browse_data_root(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select Rama data root", str(self.service.data_root))
        if folder:
            self.data_root_edit.setText(folder)
            self.refresh_status()

    def browse_knowledge_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select knowledge folder", str(self.service.data_root))
        if not folder:
            return
        if not (Path(folder) / "chunks.jsonl").is_file():
            QMessageBox.warning(self, "Knowledge folder",
                                "The selected folder must contain chunks.jsonl.")
            return
        index = self.knowledge_folder.findText(folder)
        if index < 0:
            self.knowledge_folder.addItem(folder)
            index = self.knowledge_folder.findText(folder)
        self.knowledge_folder.setCurrentIndex(index)

    def _apply_model_selection(self, selected: Path):
        self.model_path.setText(str(selected))
        if not self.model_name.text().strip():
            stem = re.sub(r"[^A-Za-z0-9._\-]+", "-", selected.stem).strip("-.")
            self.model_name.setText(stem[:128])

    def browse_model_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select embedding model", str(Path.home()),
            "Model files (*.gguf *.safetensors *.bin);;All files (*)")
        if path:
            self._apply_model_selection(Path(path))

    def browse_model_folder(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Select model folder", str(Path.home()))
        if not folder:
            return
        resolved = resolve_model_path(folder)
        if resolved is None:
            QMessageBox.warning(self, "Embedding model",
                                "No .gguf, .safetensors or .bin file found in that folder.")
            return
        self._apply_model_selection(resolved)

    def open_vector_folder(self):
        self.save_settings()
        folder = self.service.vector_root
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    # --------------------------------------------------------------- status
    def refresh_status(self):
        self.save_settings()
        service = self.service
        self.run_async(service.load_status, self.apply_status)

    def apply_status(self, status: dict):
        current_k = self.knowledge_folder.currentText()
        self.knowledge_folder.blockSignals(True)
        self.knowledge_folder.clear()
        self.knowledge_folder.addItems(status["knowledge_folders"])
        index = self.knowledge_folder.findText(current_k)
        self.knowledge_folder.setCurrentIndex(max(index, 0))
        self.knowledge_folder.blockSignals(False)

        active = status["active_model"]
        current_store = self.store_combo.currentData()
        self.store_combo.blockSignals(True)
        self.store_combo.clear()
        for item in status["models"]:
            self.store_combo.addItem(f"{item['model']} · {item['status']}", item["model"])
        index = self.store_combo.findData(current_store) if current_store else -1
        if index < 0 and active:
            index = self.store_combo.findData(active)
        self.store_combo.setCurrentIndex(max(index, 0))
        self.store_combo.blockSignals(False)

        self.fill_store_table(status["models"], active)
        complete = sum(1 for m in status["models"] if m["status"] == "complete")
        self.status_label.setText(
            f"Active model: {active or 'none'}  |  Complete stores: {complete}")
        self.status_bar.showMessage(f"{len(status['models'])} model store(s) discovered")
        self.refresh_dashboard()

    def fill_store_table(self, models: list[dict], active: str | None,
                         stale: dict | None = None):
        stale = stale or {}
        self.store_table.setSortingEnabled(False)
        self.store_table.setRowCount(len(models))
        for row, item in enumerate(models):
            stale_value = stale.get(item["model"], "-") if stale else "-"
            values = [
                "●" if item["model"] == active else "",
                item["model"], item["status"],
                "-" if item.get("count") is None else str(item["count"]),
                "-" if item.get("dimensions") is None else str(item["dimensions"]),
                human_size(item.get("size")), item.get("created", ""),
                "?" if stale_value is None else (f"{stale_value} stale" if stale_value else "0"),
            ]
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if col == 0:
                    cell.setTextAlignment(Qt.AlignCenter)
                if col == 7 and isinstance(stale_value, int) and stale_value:
                    cell.setForeground(QColor("#ef4444"))
                    cell.setToolTip("Store contains records no longer present in chunks.jsonl.")
                self.store_table.setItem(row, col, cell)
        self.store_table.setSortingEnabled(True)
        self._last_models = models
        self._last_active = active
        self.filter_stores(self.store_filter.text())

    def filter_stores(self, query: str):
        needle = query.strip().casefold()
        for row in range(self.store_table.rowCount()):
            values = [self.store_table.item(row, column).text()
                      for column in range(self.store_table.columnCount())
                      if self.store_table.item(row, column)]
            self.store_table.setRowHidden(
                row, bool(needle) and not any(needle in value.casefold() for value in values))

    def _with_selected(self, count: int, fn):
        rows = sorted({i.row() for i in self.store_table.selectedIndexes()})
        models = [self.store_table.item(r, 1).text() for r in rows]
        if count > 0 and len(models) != count:
            QMessageBox.information(
                self, "Select stores",
                f"Select exactly {count} store row{'s' if count > 1 else ''} first.")
            return
        fn(models)
    
    def batch_delete_stores(self):
        """Delete multiple selected stores."""
        rows = sorted({i.row() for i in self.store_table.selectedIndexes()})
        models = [self.store_table.item(r, 1).text() for r in rows]
        
        if not models:
            QMessageBox.information(self, "Batch Delete", "Select stores to delete first.")
            return
        
        active = self.service.active_model()
        if active in models:
            QMessageBox.warning(self, "Batch Delete", 
                            f"Cannot delete active store '{active}'. Deactivate it first.")
            return
        
        if self.confirm_destructive_action(
                "Batch Delete",
                f"Move {len(models)} store(s) to session trash?\n\n{', '.join(models)}"):
            deleted = []
            failed = []
            
            for model in models:
                try:
                    entry = self.service.delete_store(model, self._trash_session_id)
                    deleted.append((model, entry))
                except Exception as e:
                    failed.append((model, str(e)))
            
            if deleted:
                self._last_deleted = deleted
                self.undo_delete_button.setEnabled(True)
                self.append_log(f"Batch deleted: {', '.join(m for m, _ in deleted)}")
                self.log_activity(f"Batch deleted {len(deleted)} stores")
            if failed:
                self.append_log(f"Batch delete failures: {', '.join(f[0] for f in failed)}")
            
            self.refresh_status()
            self.refresh_dashboard()
            
            QMessageBox.information(
                self, "Batch Delete Results",
                f"Moved to session trash: {len(deleted)}\nFailed: {len(failed)}")

    def undo_delete(self):
        if not self._last_deleted:
            return
        deleted = list(self._last_deleted)
        service = self.service

        def restore():
            restored = []
            for model, entry in deleted:
                service.restore_deleted_store(model, self._trash_session_id, entry)
                restored.append(model)
            return restored

        def done(restored):
            self._last_deleted = []
            self.undo_delete_button.setEnabled(False)
            self.append_log(f"Restored deleted store(s): {', '.join(restored)}")
            self.refresh_status()
            self.status_bar.showMessage(f"Restored {len(restored)} store(s)")

        self.run_async(restore, done, error_title="Undo delete failed")
    
    def batch_duplicate_stores(self):
        """Duplicate multiple selected stores with naming pattern."""
        rows = sorted({i.row() for i in self.store_table.selectedIndexes()})
        models = [self.store_table.item(r, 1).text() for r in rows]
        
        if not models:
            QMessageBox.information(self, "Batch Duplicate", "Select stores to duplicate first.")
            return
        
        # Get naming pattern
        from PySide6.QtWidgets import QInputDialog
        pattern, ok = QInputDialog.getText(
            self, "Batch Duplicate", 
            "Naming pattern (use {n} for number):", text="{name}-copy-{n}")
        
        if not ok or not pattern:
            return
        
        service = self.service
        duplicated = []
        failed = []
        
        for i, model in enumerate(models, 1):
            try:
                new_name = pattern.format(name=model, n=i)
                new_name = validate_model_name(new_name)
                service.duplicate_store(model, new_name)
                duplicated.append(new_name)
            except Exception as e:
                failed.append((model, str(e)))
        
        if duplicated:
            self.append_log(f"Batch duplicated: {', '.join(duplicated)}")
            self.log_activity(f"Batch duplicated {len(duplicated)} stores")
        if failed:
            self.append_log(f"Batch duplicate failures: {', '.join(f[0] for f in failed)}")
        
        self.refresh_status()
        self.refresh_dashboard()
        
        QMessageBox.information(
            self, "Batch Duplicate Results",
            f"Duplicated: {len(duplicated)}\nFailed: {len(failed)}")
    
    def export_store_metadata(self):
        """Export metadata for selected stores as CSV."""
        rows = sorted({i.row() for i in self.store_table.selectedIndexes()})
        models = [self.store_table.item(r, 1).text() for r in rows]
        
        if not models:
            QMessageBox.information(self, "Export Metadata", "Select stores first.")
            return
        
        from datetime import datetime
        filename = f"store_metadata_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Metadata", str(Path.home() / filename), "CSV files (*.csv)")
        
        if path:
            try:
                import csv
                with open(path, 'w', newline='', encoding='utf-8') as f:
                    writer = csv.writer(f)
                    writer.writerow(["Model", "Status", "Chunks", "Dimensions", "Size", "Created"])
                    
                    for model in models:
                        stores = self.service.list_stores(with_size=False)
                        store = next((s for s in stores if s["model"] == model), None)
                        if store:
                            writer.writerow([
                                store["model"],
                                store["status"],
                                store.get("count", ""),
                                store.get("dimensions", ""),
                                human_size(store.get("size")),
                                store.get("created", "")
                            ])
                
                self.status_bar.showMessage(f"Metadata exported to {path}")
                self.log_activity(f"Exported metadata for {len(models)} stores")
            except Exception as e:
                QMessageBox.critical(self, "Export Failed", str(e))

    def check_stale(self, force: bool = False):
        now = time.monotonic()
        if self._stale_check_inflight or (
                not force and now - self._last_stale_check < 30):
            return
        self._last_stale_check = now
        self._stale_check_inflight = True
        self.save_settings()
        service = self.service
        knowledge_root = self.current_knowledge_root() or service.knowledge_root
        self.status_bar.showMessage("Checking stale chunk IDs...")

        def done(stale):
            self._stale_check_inflight = False
            self.fill_store_table(getattr(self, "_last_models", []),
                                  getattr(self, "_last_active", None), stale)
            stale_models = [name for name, count in (stale or {}).items() if count]
            self.status_bar.showMessage(
                f"Out of date stores: {', '.join(stale_models)}" if stale_models
                else "Stale ID check complete: all stores are current")

        def failed(message: str):
            self._stale_check_inflight = False
            QMessageBox.warning(self, "Stale check failed", message)
        self.run_async(lambda: service.stale_counts(knowledge_root), done, failed)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowActivate and self.isActiveWindow():
            self.check_stale()

    # --------------------------------------------------------------- stores
    def validated_model_name(self) -> str:
        return validate_model_name(self.model_name.text())

    def activate_model(self, model: str):
        if not model:
            QMessageBox.warning(self, "Activate", "No store selected.")
            return
        self.save_settings()
        service, api = self.service, self.api
        knowledge_root = self.current_knowledge_root()

        def work():
            validate_model_name(model)
            manifest = service.vector_root / model / "manifest.json"
            if not manifest.is_file():
                raise ValueError(f"No manifest exists for {model}.")
            value = json.loads(manifest.read_text(encoding="utf-8"))
            if value.get("status") != "complete":
                raise ValueError(f"{model} is not complete: {value.get('status', 'unknown')}")
            missing = service.missing_vector_ids(
                model, knowledge_root=knowledge_root or service.knowledge_root)
            if missing:
                raise ValueError(
                    f"{model} references {len(missing)} chunk(s) no longer present in the "
                    "indexed knowledge export. Sync and regenerate this store first.")
            return api.request("/api/knowledge/vector-store/activate", {"model": model})

        def done(result):
            self.append_log(json.dumps(result, indent=2))
            self.status_bar.showMessage(f"Activated {model}")
            self.log_activity(f"Activated store: {model}")
            QMessageBox.information(self, "Activated", f"Active vector model: {model}")
            self.refresh_status()
            self.refresh_dashboard()
        def failed(message: str):
            if "no longer present" not in message:
                QMessageBox.critical(self, "Cannot activate", message)
                return
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Store is out of date")
            box.setText(message)
            sync_button = box.addButton("Sync & regenerate", QMessageBox.AcceptRole)
            box.addButton("Close", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is sync_button:
                self._sync_and_regenerate(model)
        self.run_async(work, done, failed)

    def _sync_and_regenerate(self, model: str):
        self.model_name.setText(model)
        self._gen_model = model
        self._gen_mode = "overwrite"
        self._pipeline_busy = True
        self.sync_knowledge(after_generation=True)

    @staticmethod
    def _deactivate_everywhere(service: VectorStoreService, api: ApiClient) -> list[str]:
        notes = []
        try:
            api.request("/api/knowledge/vector-store/deactivate", {})
            notes.append("Server notified of deactivation.")
        except ApiError as exc:
            notes.append(f"Server deactivate unavailable ({exc}); updating local state only.")
        if service.deactivate_local():
            notes.append("Removed local active.json.")
        return notes

    def deactivate_active(self):
        active = self.service.active_model()
        if not active:
            QMessageBox.information(self, "Deactivate", "There is no active local store.")
            return
        if not self.confirm_destructive_action(
                "Deactivate store", f"Deactivate the active store '{active}'?"):
            return
        self.save_settings()
        service, api = self.service, self.api

        def done(notes):
            for note in notes:
                self.append_log(note)
            self.status_bar.showMessage("Active store deactivated")
            self.log_activity("Deactivated active store")
            self.refresh_status()
            self.refresh_dashboard()
        self.run_async(lambda: self._deactivate_everywhere(service, api), done,
                       error_title="Deactivate failed")

    def delete_store(self, model: str):
        if not self.confirm_destructive_action(
                "Delete store",
                f"Move vector store '{model}' to session trash? You can undo this until the app closes."):
            return
        service = self.service
        def done(entry):
            self._last_deleted = [(model, entry)]
            self.undo_delete_button.setEnabled(True)
            self.append_log(f"Moved store {model} to session trash")
            self.log_activity(f"Deleted store: {model}")
            self.refresh_status()
            self.refresh_dashboard()
            self.status_bar.showMessage(f"Deleted {model}; use Undo last delete to restore it")
        self.run_async(lambda: service.delete_store(model, self._trash_session_id), done,
                       error_title="Delete failed")

    def duplicate_store(self, model: str):
        name, ok = QInputDialog.getText(self, "Duplicate store",
                                        f"New name for copy of '{model}':", text=f"{model}-copy")
        if not ok:
            return
        try:
            name = validate_model_name(name)
        except ValueError as exc:
            QMessageBox.warning(self, "Duplicate store", str(exc))
            return
        service = self.service
        self.run_async(lambda: service.duplicate_store(model, name),
                       lambda _: (self.append_log(f"Duplicated {model} -> {name}"),
                                  self.refresh_status()),
                       error_title="Duplicate failed")

    def compare_stores(self, a: str, b: str):
        service = self.service

        def done(r):
            self.show_comparison_dialog(r)
        self.run_async(lambda: service.compare_stores(a, b), done,
                       error_title="Compare failed")
    
    def show_comparison_dialog(self, r: dict):
        """Show enhanced comparison dialog with visualization."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Store Comparison")
        dialog.setMinimumSize(600, 500)
        
        layout = QVBoxLayout(dialog)
        layout.setSpacing(16)
        
        # Header with store names
        header = QLabel(f"Comparing: {r['a']} vs {r['b']}")
        header.setObjectName("comparisonHeading")
        layout.addWidget(header)
        
        # Jaccard score with color coding
        jaccard = r['jaccard']
        if jaccard > 0.8:
            color = "#10b981"  # green
            label = "High similarity"
        elif jaccard > 0.5:
            color = "#f59e0b"  # yellow
            label = "Medium similarity"
        else:
            color = "#ef4444"  # red
            label = "Low similarity"
        
        jaccard_card = ModernCard("Jaccard Similarity")
        jaccard_label = QLabel(f"{jaccard:.3f} ({label})")
        jaccard_label.setStyleSheet(f"""
            QLabel {{
                font-size: 28px;
                font-weight: 700;
                color: {color};
            }}
        """)
        jaccard_label.setAlignment(Qt.AlignCenter)
        jaccard_card.add_widget(jaccard_label)
        layout.addWidget(jaccard_card)
        
        # Venn diagram representation (text-based)
        venn_card = ModernCard("ID Overlap")
        venn_text = QLabel(f"""
┌─────────────────┐
│  Only in {r['a'][:10]}    │  {r['only_a']}
├──────┬──────────┤
│ {r['shared']} │  Shared   │
├──────┴──────────┤
│  Only in {r['b'][:10]}    │  {r['only_b']}
└─────────────────┘
        """.strip())
        venn_text.setStyleSheet("""
            QLabel {
                font-family: 'SF Mono', 'Monaco', 'Menlo', 'Consolas', monospace;
                font-size: 13px;
                color: palette(text);
            }
        """)
        venn_text.setAlignment(Qt.AlignCenter)
        venn_card.add_widget(venn_text)
        layout.addWidget(venn_card)
        
        # Metadata comparison
        meta_card = ModernCard("Metadata Comparison")
        meta_layout = QFormLayout()
        
        meta_layout.addRow("Store A:", QLabel(r['a']))
        meta_layout.addRow("  - ID Count:", QLabel(str(r['count_a'])))
        meta_layout.addRow("  - Dimensions:", QLabel(str(r['dims_a'])))
        
        meta_layout.addRow("Store B:", QLabel(r['b']))
        meta_layout.addRow("  - ID Count:", QLabel(str(r['count_b'])))
        meta_layout.addRow("  - Dimensions:", QLabel(str(r['dims_b'])))
        
        meta_layout.addRow("Shared IDs:", QLabel(str(r['shared'])))
        meta_layout.addRow("Union Size:", QLabel(str(r['count_a'] + r['count_b'] - r['shared'])))
        
        meta_card.add_layout(meta_layout)
        layout.addWidget(meta_card)
        
        # Export button
        export_btn = QPushButton("Export Comparison Report")
        export_btn.setProperty("primary", True)
        export_btn.clicked.connect(lambda: self.export_comparison(r))
        layout.addWidget(export_btn)
        compare_tests_btn = QPushButton("Compare saved tests")
        compare_tests_btn.clicked.connect(
            lambda: self.compare_saved_tests(r["a"], r["b"]))
        layout.addWidget(compare_tests_btn)
        
        # Close button
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn)
        
        dialog.exec()
    
    def export_comparison(self, r: dict):
        """Export comparison report as JSON."""
        from datetime import datetime
        filename = f"comparison_{r['a']}_vs_{r['b']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        path, selected_filter = QFileDialog.getSaveFileName(
            self, "Export Comparison", str(Path.home() / filename),
            "JSON files (*.json);;CSV files (*.csv)")
        if path:
            is_csv = selected_filter.startswith("CSV")
            destination = Path(path).with_suffix(".csv" if is_csv else ".json")
            try:
                if is_csv:
                    comparisons = r.get("comparisons")
                    with destination.open("w", newline="", encoding="utf-8") as stream:
                        if isinstance(comparisons, list):
                            fields = ["query", "expected_ids", "results_a", "results_b",
                                      "wins_a", "wins_b", "shared_expected", "missed_expected"]
                            writer = csv.DictWriter(stream, fieldnames=fields)
                            writer.writeheader()
                            for item in comparisons:
                                writer.writerow({
                                    key: ", ".join(item.get(key, []))
                                    if isinstance(item.get(key), list) else item.get(key, "")
                                    for key in fields
                                })
                        else:
                            writer = csv.DictWriter(stream, fieldnames=list(r))
                            writer.writeheader()
                            writer.writerow(r)
                else:
                    destination.write_text(json.dumps(r, indent=2), encoding="utf-8")
                self.status_bar.showMessage(f"Comparison exported to {destination}")
                self.log_activity(f"Exported comparison: {r['a']} vs {r['b']}")
            except OSError as exc:
                QMessageBox.critical(self, "Export failed", str(exc))

    def compare_saved_tests(self, store_a: str, store_b: str):
        path = self.tests_path()
        if not path.is_file():
            QMessageBox.warning(self, "Compare saved tests", "No saved test set was found.")
            return
        knowledge_root = self.current_knowledge_root()
        if knowledge_root is None:
            QMessageBox.warning(self, "Compare saved tests", "Choose a knowledge export first.")
            return
        embedding_url = self.embedding_url.text().rstrip("/") + "/v1/embeddings"
        embedding_model = self.model_name.text().strip() or "default"
        data_root = self.service.vector_root

        def work():
            import numpy as np

            cases = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cases, list) or not cases:
                raise ValueError("Test file must contain a non-empty JSON list.")
            mappings: dict[str, str] = {}
            with (knowledge_root / "chunks.jsonl").open(encoding="utf-8") as chunks:
                for line in chunks:
                    if line.strip():
                        item = json.loads(line)
                        chunk_id = str(item.get("chunk_id") or "")
                        if chunk_id:
                            mappings[chunk_id] = str(item.get("record_id") or chunk_id)

            store_data = {}
            for name in (store_a, store_b):
                folder = data_root / name
                manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
                ids = json.loads((folder / "ids.json").read_text(encoding="utf-8"))
                vectors = np.load(folder / "vectors.npy", mmap_mode="r", allow_pickle=False)
                if vectors.shape[0] != len(ids):
                    raise ValueError(f"{name}: vectors and IDs have different lengths.")
                store_data[name] = (int(manifest.get("dimensions") or 0), ids, vectors)

            comparisons = []
            for index, case in enumerate(cases, 1):
                query = str(case.get("query") or "").strip()
                if not query:
                    raise ValueError(f"Test case #{index} needs a query.")
                body = json.dumps({"input": query, "model": embedding_model}).encode()
                request = urllib.request.Request(
                    embedding_url, data=body,
                    headers={"Content-Type": "application/json"}, method="POST")
                with urllib.request.urlopen(request, timeout=30) as response:
                    payload = json.loads(response.read())
                vector = np.asarray(payload["data"][0]["embedding"], dtype=np.float32)
                expected = {str(value) for value in case.get("expected_ids", [])}
                limit = int(case.get("limit", 10))
                hits: dict[str, set[str]] = {}
                for name, (dimensions, ids, matrix) in store_data.items():
                    if vector.shape != (dimensions,) or matrix.shape[1] != dimensions:
                        raise ValueError(
                            f"Embedding dimension mismatch for {name}: expected {dimensions}, "
                            f"received {vector.size}.")
                    normalized = vector / (np.linalg.norm(vector) + 1e-9)
                    scores = matrix @ normalized
                    positions = np.argsort(-scores)[:limit]
                    ranked = []
                    for position in positions:
                        record_id = mappings.get(str(ids[int(position)]), str(ids[int(position)]))
                        if record_id not in ranked:
                            ranked.append(record_id)
                    hits[name] = set(ranked)
                a_wins = sorted((hits[store_a] & expected) - hits[store_b])
                b_wins = sorted((hits[store_b] & expected) - hits[store_a])
                comparisons.append({
                    "query": query,
                    "expected_ids": sorted(expected),
                    "results_a": sorted(hits[store_a]),
                    "results_b": sorted(hits[store_b]),
                    "wins_a": a_wins,
                    "wins_b": b_wins,
                    "shared_expected": sorted(hits[store_a] & hits[store_b] & expected),
                    "missed_expected": sorted(expected - hits[store_a] - hits[store_b]),
                })
            return {"a": store_a, "b": store_b, "comparisons": comparisons}

        def done(report):
            dialog = QDialog(self)
            dialog.setWindowTitle(f"Saved-test comparison: {store_a} vs {store_b}")
            dialog.resize(900, 480)
            layout = QVBoxLayout(dialog)
            table = QTableWidget(len(report["comparisons"]), 4, dialog)
            table.setHorizontalHeaderLabels(
                ["Query", f"{store_a} wins", f"{store_b} wins", "Shared expected"])
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            for row, item in enumerate(report["comparisons"]):
                for column, key in enumerate(("query", "wins_a", "wins_b", "shared_expected")):
                    value = item[key]
                    table.setItem(row, column, QTableWidgetItem(
                        value if isinstance(value, str) else ", ".join(value) or "—"))
            layout.addWidget(table)
            export = QPushButton("Export report...")
            export.clicked.connect(lambda: self.export_comparison(report))
            layout.addWidget(export)
            dialog.exec()

        self.run_async(work, done, error_title="Saved-test comparison failed")

    # ---------------------------------------------------- knowledge export
    def current_knowledge_root(self) -> Path | None:
        text = self.knowledge_folder.currentText().strip()
        if not text:
            return None
        path = Path(text).expanduser()
        return path if (path / "chunks.jsonl").is_file() else None

    def sync_knowledge(self, after_generation: bool = False):
        if self.gen_runner.is_running():
            QMessageBox.information(self, "Generation running",
                                    "Wait for vector generation to finish before syncing.")
            return
        if self.export_runner.is_running():
            QMessageBox.information(self, "Sync running", "A knowledge export is already running.")
            return
        self.save_settings()
        if self.service.active_model():
            confirmed = self.confirm_destructive_action(
                "Refresh knowledge export",
                "Refreshing replaces the knowledge export. If chunk IDs change, the active "
                f"vector store ({self.service.active_model()}) will be deactivated. Continue?")
            if not confirmed:
                if after_generation:
                    self._end_pipeline()
                return
        self._export_after_generation = after_generation
        self._pipeline_busy = True
        self._export_tmp = self.service.data_root / f".knowledge_store.tmp-{os.getpid()}"
        shutil.rmtree(self._export_tmp, ignore_errors=True)
        self.update_buttons()
        self.append_log("Exporting indexed RMS database to a temporary folder")
        self.export_runner.start(python_executable(), [
            str(EXPORTER),
            "--data-root", str(self.service.data_root),
            "--out", str(self._export_tmp),
            "--replace",
        ])

    def knowledge_export_finished(self, exit_code: int, cancelled: bool):
        tmp = self._export_tmp
        after_generation = self._export_after_generation
        self._export_after_generation = False
        if exit_code != 0 or tmp is None or not (tmp / "chunks.jsonl").is_file():
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            self.append_log(f"Knowledge export failed (exit code {exit_code}); "
                            "existing export left untouched")
            self._end_pipeline()
            QMessageBox.critical(
                self, "Knowledge sync failed",
                "The indexed database could not be exported. The previous export is unchanged. "
                "Review the log for details.")
            return
        final = self.service.knowledge_root
        backup = self.service.data_root / f".knowledge_store.bak-{int(time.time())}"
        try:
            if final.exists():
                final.rename(backup)
            try:
                tmp.rename(final)
            except OSError:
                if backup.exists() and not final.exists():
                    backup.rename(final)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        except OSError as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            self._end_pipeline()
            self.append_log(f"Could not swap in new export: {exc}")
            QMessageBox.critical(self, "Knowledge sync failed", f"Could not swap export: {exc}")
            return

        service, api = self.service, self.api

        def check_and_deactivate():
            model = service.active_model()
            if not model:
                return None
            try:
                stale = service.missing_vector_ids(model)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Could not validate active vectors: {exc}") from exc
            if not stale:
                return None
            self._deactivate_everywhere(service, api)
            return model

        def after(stale_model):
            value = str(final)
            index = self.knowledge_folder.findText(value)
            if index < 0:
                self.knowledge_folder.addItem(value)
                index = self.knowledge_folder.findText(value)
            self.knowledge_folder.setCurrentIndex(index)
            self.append_log(f"Knowledge export refreshed: {final}")
            if stale_model:
                self.append_log(f"Deactivated stale vector store {stale_model}; some of its "
                                "chunk IDs are no longer indexed.")
                self.status_bar.showMessage(
                    "Indexed corpus changed; regenerate and activate a current vector store")
            self.refresh_status()
            if after_generation:
                self._start_generation(self._gen_model)
            else:
                self._end_pipeline()

        self.run_async(check_and_deactivate, after,
                       self._fail_pipeline("Vector-store validation failed"))

    # ----------------------------------------------------------- embedding
    def load_model(self):
        self.save_settings()
        llama_server = shutil.which("llama-server")
        if not llama_server:
            QMessageBox.critical(self, "llama-server missing",
                                 "llama-server was not found in PATH.")
            return
        try:
            _program, args = self._build_llama_command()
        except ValueError as exc:
            QMessageBox.warning(self, "llama-server command", str(exc))
            return
        command = shlex.join([llama_server, *args])
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Launch embedding server")
        box.setText("Review the full command before launch:")
        box.setInformativeText(command)
        box.addButton("Launch", QMessageBox.AcceptRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.buttonRole(box.clickedButton()) != QMessageBox.AcceptRole:
            return
        self._loading_model = True
        self._embedding_health_state = "warning"
        self.update_buttons()
        if self.model_runner.is_running():
            self.append_log("Stopping the running embedding server before reload...")
            self._pending_model_start = (llama_server, args)
            self.model_runner.stop()
            return
        self._launch_model(llama_server, args)

    def _launch_model(self, program: str, args: list[str]):
        self.append_log(f"Loading embedding model: {' '.join(args)}")
        self._embedding_health_state = "warning"
        self._health_attempts = 0
        self.model_runner.start(program, args)
        self.health_timer.start()
        self.update_buttons()
        self.refresh_dashboard()

    def stop_model(self):
        self._pending_model_start = None
        self.health_timer.stop()
        self._loading_model = False
        self._embedding_health_state = "unknown"
        self.model_runner.stop()
        self.update_buttons()
        self.refresh_dashboard()

    def check_model_health(self):
        if self._health_inflight:
            return
        self._health_attempts += 1
        url = self.embedding_url.text().rstrip("/") + "/health"
        self._health_inflight = True

        def probe():
            try:
                with urllib.request.urlopen(url, timeout=1) as response:
                    return response.status == 200
            except (OSError, urllib.error.URLError):
                return False

        def done(ok):
            self._health_inflight = False
            if not self._loading_model:
                return
            if ok:
                self.health_timer.stop()
                self._loading_model = False
                self._embedding_health_state = "success"
                self.append_log("PASS embedding model loaded")
                self.status_bar.showMessage("Embedding model loaded")
                self.update_buttons()
                self.refresh_dashboard()
                self.detect_dimensions(quiet=True)
            elif self._health_attempts >= 120:
                self.health_timer.stop()
                self._loading_model = False
                self._embedding_health_state = "error"
                self.append_log("FAIL embedding model did not become healthy")
                self.update_buttons()
                self.refresh_dashboard()

        self.run_async(probe, done, lambda _m: setattr(self, "_health_inflight", False))

    def model_process_finished(self, exit_code: int, cancelled: bool):
        self.health_timer.stop()
        pending, self._pending_model_start = self._pending_model_start, None
        if pending:
            self._launch_model(*pending)
            return
        self._loading_model = False
        if exit_code != 0 and not cancelled:
            self.append_log(f"Embedding model process exit code: {exit_code}")
            self._embedding_health_state = "error"
        else:
            self._embedding_health_state = "unknown"
        self.update_buttons()
        self.refresh_dashboard()

    def detect_dimensions(self, quiet: bool = False):
        self.save_settings()
        url = self.embedding_url.text().rstrip("/") + "/v1/embeddings"
        model = self.model_name.text().strip() or "default"

        def work():
            body = json.dumps({"input": "dimension probe", "model": model}).encode()
            request = urllib.request.Request(
                url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read())
            return len(payload["data"][0]["embedding"])

        def done(dims):
            self.dimensions.setValue(int(dims))
            self.append_log(f"Detected embedding dimensions: {dims}")
            self.save_settings()

        def failed(message):
            if not quiet:
                QMessageBox.warning(self, "Detect dimensions",
                                    f"Could not query the embedding server:\n{message}")
        self.run_async(work, done, failed)

    # ----------------------------------------------------------- generation
    def _ask_existing_target(self, model: str) -> str:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Vector store exists")
        box.setText(f"A vector store named '{model}' already exists.")
        box.setInformativeText("Resume continues a partial store (needs generator --resume). "
                               "Overwrite deletes it first.")
        resume = box.addButton("Resume", QMessageBox.AcceptRole)
        overwrite = box.addButton("Overwrite", QMessageBox.DestructiveRole)
        rename = box.addButton("New name...", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        return {resume: "resume", overwrite: "overwrite", rename: "rename"}.get(clicked, "cancel")

    def generate_vectors(self):
        if self._busy():
            QMessageBox.information(self, "Busy",
                                    "A vector generation or knowledge sync is already running.")
            return
        self.save_settings()
        try:
            model = self.validated_model_name()
        except ValueError as exc:
            QMessageBox.warning(self, "Model name", str(exc))
            return
        if self.current_knowledge_root() is None and not self.sync_before_generate.isChecked():
            QMessageBox.warning(self, "Knowledge folder",
                                "Choose a valid knowledge export folder (needs chunks.jsonl).")
            return
        self._gen_mode = "new"
        target = self.service.vector_root / model
        if target.exists():
            if (self.rebuild_changed_only.isChecked()
                    and model == self.service.active_model()):
                QMessageBox.warning(
                    self, "Rebuild store",
                    "Deactivate this store before rebuilding its changed chunks.")
                return
            choice = ("changed" if self.rebuild_changed_only.isChecked()
                      else self._ask_existing_target(model))
            if choice == "cancel":
                return
            if choice == "rename":
                new, ok = QInputDialog.getText(self, "New store name", "Name:", text=f"{model}-2")
                if not ok:
                    return
                try:
                    model = validate_model_name(new)
                except ValueError as exc:
                    QMessageBox.warning(self, "Model name", str(exc))
                    return
                if (self.service.vector_root / model).exists():
                    QMessageBox.warning(self, "Model name", f"{model} also exists.")
                    return
                self.model_name.setText(model)
            elif choice == "overwrite":
                if model == self.service.active_model():
                    QMessageBox.warning(self, "Overwrite", "Deactivate this store first.")
                    return
                if not self.confirm_destructive_action(
                        "Overwrite store", f"Move '{model}' to trash and regenerate it?"):
                    return
                self._gen_mode = "overwrite"
            elif choice == "resume":
                self._gen_mode = "resume"
            else:
                self._gen_mode = "changed"
        self._gen_model = model
        self._pipeline_busy = True
        self.update_buttons()

        if self._gen_mode == "resume":
            self.run_async(self._check_resume_support, self._after_resume_check,
                           self._fail_pipeline("Resume check failed"))
        else:
            self._continue_generate()

    def _check_resume_support(self) -> bool:
        if self._resume_supported is None:
            result = subprocess_run_help()
            self._resume_supported = "--resume" in result
        return bool(self._resume_supported)

    def _after_resume_check(self, supported: bool):
        if not supported:
            self._end_pipeline()
            QMessageBox.warning(
                self, "Resume unsupported",
                "generate_embeddings.py does not advertise a --resume option. "
                "Choose Overwrite or New name instead.")
            return
        self._continue_generate()

    def _continue_generate(self):
        if self.sync_before_generate.isChecked() and self._gen_mode != "resume":
            self.sync_knowledge(after_generation=True)
        else:
            self._start_generation(self._gen_model)

    def _start_generation(self, model: str):
        knowledge_root = self.current_knowledge_root()
        if knowledge_root is None:
            self._end_pipeline()
            QMessageBox.warning(self, "Knowledge folder",
                                "Choose a valid knowledge export folder (needs chunks.jsonl).")
            return
        target = self.service.vector_root / model
        mode = self._gen_mode

        def prepare():
            count = 0
            with (knowledge_root / "chunks.jsonl").open("rb") as stream:
                for line in stream:
                    if line.strip():
                        count += 1
            trashed_entry = None
            if mode == "overwrite" and target.exists():
                trashed_entry = self.service.delete_store(model, self._trash_session_id)
            if mode == "new" and target.exists():
                raise ValueError(f"Vector-store folder already exists: {target}")
            return count, trashed_entry

        self.run_async(prepare,
                       lambda result: self._launch_generation(
                           model, knowledge_root, result[0], result[1]),
                       self._fail_pipeline("Generation preparation failed"))

    def _launch_generation(self, model: str, knowledge_root: Path, total: int,
                           overwritten_trash_entry: str | None = None):
        self._gen_model = model
        self._overwritten_trash_entry = overwritten_trash_entry
        command = [
            python_executable(), str(GENERATOR),
            "--knowledge-store", str(knowledge_root),
            "--out", str(self.service.vector_root),
            "--model", model,
            "--dimensions", str(self.dimensions.value()),
            "--base-url", self.embedding_url.text().strip(),
            "--batch-size", str(self.batch_size.value()),
        ]
        if self._gen_mode == "resume":
            command.append("--resume")
        elif self._gen_mode == "changed":
            command.append("--rebuild-changed-only")
        self._gen_total = total
        self._gen_done = 0
        self._gen_started = time.monotonic()
        self._gen_samples = [(self._gen_started, 0)]
        self._gen_paused = False
        self.progress.setValue(0)
        self.append_log(f"Starting vector generation ({self._gen_mode}), {total} chunk(s)")
        self.append_log(" ".join(shlex.quote(c) for c in command))
        self.log_activity(f"Started generation: {model} ({self._gen_mode})")
        self._pipeline_busy = False
        self.gen_runner.start(command[0], command[1:])
        self.update_buttons()
        self.refresh_dashboard()
    
    def pause_generation(self):
        if not self.gen_runner.is_running():
            return
        try:
            self.gen_runner.pause()
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Pause generation", str(exc))
            return
        self._gen_paused = True
        self.append_log("Generation paused")
        self.log_activity("Paused generation")
        self.update_buttons()
    
    def resume_generation(self):
        if not self._gen_paused:
            return
        try:
            self.gen_runner.resume()
        except (OSError, RuntimeError) as exc:
            QMessageBox.warning(self, "Resume generation", str(exc))
            return
        self._gen_paused = False
        self.append_log("Generation resumed")
        self.log_activity("Resumed generation")
        self.update_buttons()

    def cancel_generation(self):
        if self.gen_runner.is_running():
            percent = (self._gen_done * 100 / self._gen_total) if self._gen_total else 0
            if percent > 3 and not self.confirm_destructive_action(
                    "Cancel generation",
                    f"Cancel generation after {percent:.1f}%? The partial build will not be activated."):
                return
            self.append_log("Cancelling generation...")
            self.gen_runner.stop()
            self._gen_paused = False
            self.update_buttons()

    def _on_generate_line(self, line: str):
        self.append_log(line)
        parsed = parse_progress_line(line)
        if not parsed:
            return
        if parsed[0] == "progress":
            self._gen_done, total = parsed[1], parsed[2]
            if total:
                self._gen_total = total
        elif parsed[0] == "tick":
            self._gen_done += 1
        elif parsed[0] == "error":
            self.append_log(f"FAIL generator error: {parsed[1]}")
            return
        if self._gen_total:
            percent = min(100, int(self._gen_done * 100 / self._gen_total))
            self.progress.setValue(percent)
            now = time.monotonic()
            self._gen_samples.append((now, self._gen_done))
            cutoff = now - 20
            while len(self._gen_samples) > 2 and self._gen_samples[1][0] < cutoff:
                self._gen_samples.pop(0)
            if len(self._gen_samples) > 120:
                self._gen_samples = self._gen_samples[-120:]
            elapsed_window = max(
                self._gen_samples[-1][0] - self._gen_samples[0][0], 0.001)
            completed_window = max(
                self._gen_samples[-1][1] - self._gen_samples[0][1], 0)
            speed = completed_window / elapsed_window
            
            eta = ""
            if self._gen_done and speed > 0:
                remaining = max(0, self._gen_total - self._gen_done) / speed
                eta = f" {int(remaining // 60)}m{int(remaining % 60):02d}s"
            
            # Update statistics label
            self.gen_stats_label.setText(
                f"Generation: {self._gen_done}/{self._gen_total} ({percent}%) | "
                f"Speed: {speed:.1f} chunks/s | ETA: {eta or '--'}")
            
            self.status_bar.showMessage(
                f"Generating: {self._gen_done}/{self._gen_total}{eta}")
            self.refresh_dashboard()

    def generation_finished(self, exit_code: int, cancelled: bool):
        self._end_pipeline()
        self._gen_paused = False
        overwritten_entry, self._overwritten_trash_entry = (
            self._overwritten_trash_entry, None)
        self.append_log(f"Generation exit code: {exit_code}")
        
        # Calculate final statistics
        elapsed = max(time.monotonic() - self._gen_started, 0.001)
        avg_speed = self._gen_done / elapsed if elapsed > 0 and self._gen_done > 0 else 0
        
        stats_summary = f"\nFinal statistics:\n  Duration: {elapsed:.1f}s\n  Chunks: {self._gen_done}\n  Avg speed: {avg_speed:.1f} chunks/s"
        self.append_log(stats_summary)
        
        if cancelled:
            self.append_log("Generation cancelled. Incomplete staging data was not activated.")
            if overwritten_entry:
                self._last_deleted = [(self._gen_model, overwritten_entry)]
                self.undo_delete_button.setEnabled(True)
            QMessageBox.information(self, "Generation cancelled",
                                    f"Generation was cancelled. No partial store was activated."
                                    f"{stats_summary}")
        elif exit_code == 0:
            self.progress.setValue(100)
            self.gen_stats_label.setText(f"Generation complete! {stats_summary}")
            QMessageBox.information(self, "Generation complete",
                                    f"The vector store reached complete status.{stats_summary}")
        else:
            if overwritten_entry:
                self._last_deleted = [(self._gen_model, overwritten_entry)]
                self.undo_delete_button.setEnabled(True)
            QMessageBox.critical(self, "Generation failed",
                                 "The incomplete generation was not published. Review the log "
                                 "and start it again; changed-only rebuilds can reuse vectors "
                                 "from a previous complete store."
                                 f"{stats_summary}")
        self.refresh_status()
        self.refresh_dashboard()
        self.log_activity(f"Generation finished: {self._gen_done}/{self._gen_total} chunks")

    # --------------------------------------------------------------- search
    def _fill_results(self, rows: list[dict]):
        self._last_search_rows = rows
        self.result_table.clearContents()
        self.result_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            score = row["score"]
            values = [str(row["rank"]), "", row["record_id"],
                      row["snippet"][:240] + ("…" if len(row["snippet"]) > 240 else "")]
            for c, value in enumerate(values):
                if c != 1:
                    self.result_table.setItem(r, c, QTableWidgetItem(value))
            if isinstance(score, (int, float)):
                meter = QProgressBar()
                meter.setRange(0, 1000)
                meter.setValue(max(0, min(1000, int(score * 1000))))
                meter.setFormat(f"{score:.4f}")
                meter.setTextVisible(True)
                self.result_table.setCellWidget(r, 1, meter)
            else:
                self.result_table.setCellWidget(r, 1, QLabel("-"))
        self.result_detail.clear()

    def _show_result_detail(self, row: int, _column: int, _previous_row: int,
                            _previous_column: int):
        if row < 0 or row >= len(self._last_search_rows):
            self.result_detail.clear()
            return
        result = self._last_search_rows[row]
        self.result_detail.setPlainText(
            f"Record ID: {result['record_id']}\n\n{result['snippet']}")

    def copy_selected_record_id(self):
        row = self.result_table.currentRow()
        if row < 0 or row >= len(self._last_search_rows):
            return
        QApplication.clipboard().setText(self._last_search_rows[row]["record_id"])
        self.status_bar.showMessage("Record ID copied", 3000)

    def export_search_results(self):
        if not self._last_search_rows:
            QMessageBox.information(self, "Export results", "There are no search results to export.")
            return
        path, selected_filter = QFileDialog.getSaveFileName(
            self, "Export search results", str(Path.home() / "search_results.json"),
            "JSON files (*.json);;CSV files (*.csv)")
        if not path:
            return
        is_csv = selected_filter.startswith("CSV")
        destination = Path(path).with_suffix(".csv" if is_csv else ".json")
        try:
            if is_csv:
                with destination.open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(
                        stream, fieldnames=["rank", "score", "record_id", "snippet"])
                    writer.writeheader()
                    writer.writerows(self._last_search_rows)
            else:
                destination.write_text(
                    json.dumps(self._last_search_rows, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Export failed", str(exc))
            return
        self.status_bar.showMessage(f"Search results exported to {destination}")

    def run_search(self):
        query = self.query_edit.text().strip()
        if not query:
            self.tabs.setCurrentIndex(3)
            self.query_edit.setFocus()
            return
        
        # Add to search history
        if query not in self._search_history:
            self._search_history.insert(0, query)
            if len(self._search_history) > 10:
                self._search_history = self._search_history[:10]
            self._refresh_search_chips()
        
        self.save_settings()
        active = self.service.active_model()
        if active:
            manifest_path = self.service.vector_root / active / "manifest.json"
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                stored_dimensions = int(manifest.get("dimensions") or 0)
            except (OSError, ValueError, json.JSONDecodeError):
                stored_dimensions = 0
            configured_dimensions = self.dimensions.value()
            if stored_dimensions and stored_dimensions != configured_dimensions:
                self.dimension_warning.setText(
                    f"Embedding dimension mismatch: active store {active} uses "
                    f"{stored_dimensions}, but Build is configured for "
                    f"{configured_dimensions}. Correct the model dimensions and regenerate "
                    "the store before searching.")
                self.dimension_warning.show()
                self.search_info.setText("Search stopped: fix the embedding dimension mismatch.")
                return
        api, limit = self.api, self.top_k.value()
        min_score = self.min_score.value() / 100.0
        self.search_button.setEnabled(False)

        def work():
            return api.request("/api/knowledge/search", {"query": query, "limit": limit})

        def done(result):
            self.search_button.setEnabled(True)
            rows = extract_results(result)
            
            # Filter by minimum score
            rows = filter_results_min_score(rows, min_score)
            
            # Filter out pinned if enabled
            if self.exclude_pinned.isChecked() and self._pinned_ids:
                rows = [r for r in rows if r.get("record_id") not in self._pinned_ids]
            
            self._fill_results(rows)
            ids = list(dict.fromkeys(r["record_id"] for r in rows if r["record_id"]))
            self._last_search_ids = ids
            mismatch = (result.get("retrieval") or {}).get("embedding_mismatch_count", 0)
            info = f"{len(rows)} result(s) | embedding_mismatch: {mismatch}"
            if mismatch:
                self.dimension_warning.setText(
                    f"The server reported {mismatch} embedding dimension mismatch(es). "
                    "Check the active model and regenerate vectors if dimensions differ.")
                self.dimension_warning.show()
            else:
                self.dimension_warning.hide()
            if min_score > 0:
                info += f" | min_score: {min_score:.2f}"
            if self._pinned_ids:
                shared = len(set(ids) & set(self._pinned_ids))
                union = len(set(ids) | set(self._pinned_ids)) or 1
                info += (f" | overlap with pinned: {shared}/{len(self._pinned_ids)} "
                         f"(Jaccard {shared / union:.2f})")
            self.search_info.setText(info)
            self.append_log(f"Search '{query}': {info}")
            self.log_activity(f"Search: '{query}' ({len(rows)} results)")

        def failed(_message):
            self.search_button.setEnabled(True)
        self.run_async(work, done, failed, error_title="Search failed")

    def pin_results(self):
        self._pinned_ids = list(self._last_search_ids)
        self.status_bar.showMessage(f"Pinned {len(self._pinned_ids)} result ID(s)")

    # ---------------------------------------------------------- saved tests
    def tests_path(self) -> Path:
        return self.service.vector_root.parent / TESTS_FILENAME

    def open_tests_file(self):
        self.save_settings()
        path = self.tests_path()
        if not path.exists():
            self._create_tests_template(path)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _create_tests_template(self, path: Path) -> bool:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(OWNER_TEST_TEMPLATE, indent=2), encoding="utf-8")
            self.append_log(f"Created test file template: {path}")
            return True
        except OSError as exc:
            QMessageBox.critical(self, "Saved tests", str(exc))
            return False

    def edit_saved_tests(self):
        path = self.tests_path()
        try:
            if not path.is_file():
                self._create_tests_template(path)
            cases = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cases, list):
                raise ValueError("Saved tests must be a JSON list.")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            QMessageBox.critical(self, "Edit test cases", str(exc))
            return

        dialog = QDialog(self)
        dialog.setWindowTitle("Edit saved test cases")
        dialog.resize(900, 420)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(len(cases), 4, dialog)
        table.setHorizontalHeaderLabels(
            ["Query", "Expected IDs (comma-separated)", "Limit", "Max mismatch"])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        for row, case in enumerate(cases):
            if not isinstance(case, dict):
                continue
            values = [
                str(case.get("query", "")),
                ", ".join(str(value) for value in case.get("expected_ids", [])),
                str(case.get("limit", 10)),
                str(case.get("max_mismatch", 0)),
            ]
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        layout.addWidget(table)

        actions = QHBoxLayout()
        add_case = QPushButton("Add case")
        remove_case = QPushButton("Remove selected")
        save = QPushButton("Save")
        save.setProperty("primary", True)
        cancel = QPushButton("Cancel")
        actions.addWidget(add_case)
        actions.addWidget(remove_case)
        actions.addStretch()
        actions.addWidget(save)
        actions.addWidget(cancel)
        layout.addLayout(actions)
        add_case.clicked.connect(lambda: table.insertRow(table.rowCount()))
        remove_case.clicked.connect(
            lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        cancel.clicked.connect(dialog.reject)

        def persist():
            saved = []
            try:
                for row in range(table.rowCount()):
                    query_item = table.item(row, 0)
                    query = query_item.text().strip() if query_item else ""
                    if not query:
                        continue
                    ids_item = table.item(row, 1)
                    ids_text = ids_item.text() if ids_item else ""
                    limit_item = table.item(row, 2)
                    mismatch_item = table.item(row, 3)
                    limit = int(limit_item.text()) if limit_item else 10
                    max_mismatch = int(mismatch_item.text()) if mismatch_item else 0
                    if limit < 1 or max_mismatch < 0:
                        raise ValueError(f"Case {row + 1}: limit must be positive and mismatch nonnegative.")
                    saved.append({
                        "query": query,
                        "expected_ids": [value.strip() for value in re.split(r"[,\n]+", ids_text)
                                         if value.strip()],
                        "limit": limit,
                        "max_mismatch": max_mismatch,
                    })
                if not saved:
                    raise ValueError("Add at least one test case.")
                path.write_text(json.dumps(saved, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
            except (OSError, ValueError) as exc:
                QMessageBox.warning(dialog, "Save test cases", str(exc))
                return
            self.append_log(f"Saved {len(saved)} test case(s) to {path}")
            self.status_bar.showMessage(f"Saved {len(saved)} test case(s)")
            dialog.accept()

        save.clicked.connect(persist)
        dialog.exec()

    def run_saved_tests(self):
        self.save_settings()
        path = self.tests_path()
        if not path.is_file():
            if QMessageBox.question(
                    self, "Saved tests",
                    f"No test file found at:\n{path}\n\nCreate one from the owner-question "
                    "template?", QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
                self._create_tests_template(path)
            return
        api = self.api

        def work():
            cases = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cases, list) or not cases:
                raise ValueError("Test file must contain a non-empty JSON list.")
            outcomes = []
            for index, case in enumerate(cases, 1):
                if not isinstance(case, dict) or not case.get("query"):
                    raise ValueError(f"Test case #{index} needs a 'query'.")
                result = api.request("/api/knowledge/search", {
                    "query": str(case["query"]), "limit": int(case.get("limit", 10))})
                ids = {r["record_id"] for r in extract_results(result) if r["record_id"]}
                mismatch = (result.get("retrieval") or {}).get("embedding_mismatch_count", 0)
                expected = {str(i) for i in case.get("expected_ids", [])}
                missing = sorted(expected - ids)
                ok = not missing and mismatch <= int(case.get("max_mismatch", 0))
                outcomes.append({"name": case.get("name") or f"case {index}", "ok": ok,
                                 "missing": missing, "mismatch": mismatch, "ids": sorted(ids)})
            return outcomes

        def done(outcomes):
            lines = []
            for o in outcomes:
                detail = "" if o["ok"] else f" missing={o['missing']}"
                lines.append(f"{'PASS' if o['ok'] else 'FAIL'} {o['name']} "
                             f"(mismatch={o['mismatch']}){detail}")
            summary = "\n".join(lines)
            self.append_log("Saved tests:\n" + summary)
            if all(o["ok"] for o in outcomes):
                QMessageBox.information(self, "Saved tests passed", summary)
            else:
                QMessageBox.critical(self, "Saved tests failed", summary)
        self.run_async(work, done, error_title="Saved tests error")

    # ------------------------------------------------------------ preflight
    def run_preflight(self):
        self.save_settings()
        service, base_url = self.service, self.base_url_edit.text().strip()
        embedding = self.embedding_url.text().strip()
        knowledge = self.current_knowledge_root()

        def reachable(url: str) -> tuple[bool, str]:
            try:
                with urllib.request.urlopen(url, timeout=3):
                    return True, "reachable"
            except urllib.error.HTTPError:
                return True, "reachable (HTTP error response)"
            except (OSError, urllib.error.URLError, ValueError) as exc:
                return False, str(getattr(exc, "reason", exc))

        def work():
            checks = [
                (service.data_root.is_dir(), "Data root exists", str(service.data_root)),
                (knowledge is not None or bool(service.knowledge_folders()),
                 "Knowledge export with chunks.jsonl found", ""),
                (GENERATOR.is_file(), "Generator script found", str(GENERATOR)),
                (EXPORTER.is_file(), "Exporter script found", str(EXPORTER)),
                (Path(python_executable()).is_file(), "Python interpreter", python_executable()),
                (shutil.which("llama-server") is not None, "llama-server in PATH",
                 shutil.which("llama-server") or "not found"),
            ]
            try:
                service.vector_root.mkdir(parents=True, exist_ok=True)
                probe = service.vector_root / ".write_test"
                probe.write_text("ok")
                probe.unlink()
                checks.append((True, "Vector store folder writable", str(service.vector_root)))
            except OSError as exc:
                checks.append((False, "Vector store folder writable", str(exc)))
            ok, detail = reachable(embedding.rstrip("/") + "/health")
            checks.append((ok, "Embedding server reachable", f"{embedding}: {detail}"))
            ok, detail = reachable(base_url)
            checks.append((ok, "Rama server reachable", f"{base_url}: {detail}"))
            return checks

        def done(checks):
            text = "\n".join(f"{'✔' if ok else '✘'} {label}"
                             + (f"\n    {detail}" if detail else "")
                             for ok, label, detail in checks)
            self.append_log("Preflight:\n" + text)
            box = QMessageBox.information if all(c[0] for c in checks) else QMessageBox.warning
            box(self, "Preflight checklist", text)
        self.run_async(work, done, error_title="Preflight failed")


def subprocess_run_help() -> str:
    import subprocess
    try:
        proc = subprocess.run([python_executable(), str(GENERATOR), "--help"],
                              capture_output=True, text=True, timeout=30, check=False)
        return (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""
