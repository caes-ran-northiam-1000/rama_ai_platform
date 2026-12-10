"""PySide6 Fine Tuner workspace for local SFT + LoRA experiments."""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import sys as _sys
from pathlib import Path as _Path
for _cand in (_Path(__file__).resolve().parents[1],           # rama-engine (rama_slm)
              _Path(__file__).resolve().parents[2] / "archive" / "legacy-rama",  # rama_ui
              _Path(__file__).resolve().parents[2] / "one_wireframe"):
    if _cand.is_dir() and str(_cand) not in _sys.path:
        _sys.path.insert(0, str(_cand))

from rama_slm.dataset_service import DatasetService
from rama_slm.observability import ObservabilityStore
from rama_shell_v5 import WidgetShell as RamaShellWindow
from . import __version__
from .core import (
    PROJECT_ROOT,
    ExperimentRegistry,
    build_training_metadata,
    detect_hardware,
    inspect_dataset_folder,
    inspect_model,
    new_dataset_id,
    new_run_id,
    package_version,
    preview_records,
    project_path,
    validate_resume_checkpoint,
)


class RamaFineTunerApp(RamaShellWindow):
    TABS = ["Overview", "Data prep", "Models & data",
            "Training studio", "Runs & artifacts",
            "Evaluation", "System & logs", "Settings"]
    _TAB_FOR = {"Overview": "overview", "Data prep": "dataprep",
                "Models & data": "models",
                "Training studio": "training",
                "Runs & artifacts": "experiments",
                "Evaluation": "evaluation",
                "System & logs": "logs"}
    PAGE_KEYS = ("overview", "dataprep", "models", "training", "experiments", "evaluation", "logs")

    def __init__(self, config_path: str | Path):
        self.config_path = project_path(config_path)
        try:
            profile = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read Rama profile {self.config_path}: {exc}") from exc
        if not isinstance(profile, dict):
            raise ValueError("Rama profile must contain a JSON object.")
        self.profile = profile
        self.hardware = detect_hardware()
        self.registry = ExperimentRegistry()
        try:
            recovered = self.registry.recover_interrupted()
            if any(recovered.values()):
                print(f"[fine-tuner] recovered interrupted jobs: {recovered}")
        except Exception:
            pass
        self.dataset_service = DatasetService(PROJECT_ROOT)
        self.observability = ObservabilityStore(PROJECT_ROOT)
        self.dataset_summary: dict | None = None
        self.selected_run_id: str | None = None
        self.active_job: dict | None = None
        self.close_when_done = False
        self.evaluation_path: Path | None = None
        model = profile.get("model", {})
        self.base_path_value = str(project_path(model.get("path", "")))
        self.model_id_value = str(model.get("model_id", ""))
        self.adapter_value = str(project_path(model.get("adapter_path", ""))) if model.get("adapter_path") else ""
        self.dataset_value = ""
        self.output_value = str(PROJECT_ROOT / "checkpoints" / new_run_id())
        self.resume_value = ""
        self.data_schema_value = "schema0"
        self.train_fields: dict[str, QWidget] = {}
        self._process: QProcess | None = None
        super().__init__()
        self.setWindowTitle(f"RAMA FINE TUNER  /  v{__version__}")
        self.resize(1480, 960)
        self.setMinimumSize(1080, 700)
        self._build_pages()
        self._inspect_dataset()
        self._refresh_experiments()
        self._refresh_diagnostics()

    def _v4_page(self, tab):
        key = self._TAB_FOR.get(tab)
        if key is None:
            return super()._v4_page(tab)
        return self.pages[key]

    def _build_pages(self) -> None:
        self.pages: dict[str, QWidget] = {}
        self.page_contents: dict[str, QWidget] = {}
        for key in self.PAGE_KEYS:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(12)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.pages[key] = scroll
            self.page_contents[key] = page
        self._build_overview()
        self._build_dataprep()
        self._build_models()
        self._build_training()
        self._refresh_estimate_on_settings()
        self._build_experiments()
        self._build_evaluation()
        self._build_logs()

    def _card(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        frame = QWidget()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)
        label = QLabel(title.upper())
        label.setObjectName("cardTitle")
        layout.addWidget(label)
        return frame, layout

    @staticmethod
    def _heading(page: QWidget, title: str, subtitle: str) -> None:
        layout = page.layout()
        eyebrow = QLabel("RAMA FINE TUNER / LOCAL MODEL LAB")
        eyebrow.setObjectName("pageEyebrow")
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        detail = QLabel(subtitle)
        detail.setObjectName("muted")
        detail.setWordWrap(True)
        layout.addWidget(eyebrow)
        layout.addWidget(heading)
        layout.addWidget(detail)

    def _build_overview(self) -> None:
        page = self.page_contents["overview"]
        self._heading(page, "Build a better Rama.", "Prepare data, train any compatible causal model, and review results.")
        cards = QGridLayout()
        self.overview_values = []
        for column, title in enumerate(("BASE MODEL", "ACTIVE DATASET", "COMPUTE", "EXPERIMENTS")):
            card, layout = self._card(title)
            value = QLabel("—")
            value.setObjectName("metric")
            value.setWordWrap(True)
            layout.addWidget(value)
            cards.addWidget(card, 0, column)
            self.overview_values.append(value)
        page.layout().addLayout(cards)
        health, health_layout = self._card("Dataset health")
        self.dataset_health = QLabel("Choose a dataset folder in Models & data.")
        self.dataset_health.setWordWrap(True)
        health_layout.addWidget(self.dataset_health)
        open_models = QPushButton("Inspect models & data")
        open_models.clicked.connect(lambda: self._show_page("models"))
        health_layout.addWidget(open_models, 0, Qt.AlignmentFlag.AlignLeft)
        page.layout().addWidget(health)
        self.recent_table = self._table(("EXPERIMENT", "STATUS", "STARTED", "DEVICE"))
        recent, recent_layout = self._card("Recent experiments")
        recent_layout.addWidget(self.recent_table)
        page.layout().addWidget(recent, 1)

    def _build_dataprep(self) -> None:
        """Control Room workspace-07 equivalent: audit raw datasets, map fields,
        tune split, and save a reviewable rama.training-plan.v1 draft."""
        page = self.page_contents["dataprep"]
        self._heading(page, "Data preparation", "Audit candidate datasets and save a training plan draft. Nothing here trains or changes weights.")

        data_card, data_layout = self._card("Dataset selection & audit")
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Data mode"))
        self.dp_mode = QComboBox()
        self.dp_mode.addItems(("Automatic split from one source", "Explicit train / validation / test files"))
        self.dp_mode.currentIndexChanged.connect(self._invalidate_dp_audit)
        mode_row.addWidget(self.dp_mode, 1)
        data_layout.addLayout(mode_row)
        self.dp_paths = {}
        for key, label in (("source", "Source dataset"), ("train", "Train file"),
                           ("validation", "Validation file"), ("test", "Test file")):
            edit = QLineEdit()
            edit.textChanged.connect(self._invalidate_dp_audit)
            self.dp_paths[key] = edit
            self._path_field(data_layout, label, edit, lambda e=edit: self._browse_dp_file(e))
        split_row = QHBoxLayout()
        for label, attr, default in (("Validation fraction", "dp_val", "0.05"),
                                     ("Test fraction", "dp_test", "0.05"),
                                     ("Split seed", "dp_seed", "17")):
            split_row.addWidget(QLabel(label))
            w = QLineEdit(default)
            w.textChanged.connect(self._invalidate_dp_audit)
            setattr(self, attr, w)
            split_row.addWidget(w)
        split_row.addStretch(1)
        data_layout.addLayout(split_row)
        map_row = QHBoxLayout()
        map_row.addWidget(QLabel("Field mapping JSON"))
        self.dp_mapping = QLineEdit()
        self.dp_mapping.textChanged.connect(self._invalidate_dp_audit)
        map_row.addWidget(self.dp_mapping, 1)
        mb = QPushButton("Browse"); mb.clicked.connect(lambda: self._browse_dp_file(self.dp_mapping))
        map_row.addWidget(mb)
        data_layout.addLayout(map_row)
        audit_row = QHBoxLayout()
        audit = QPushButton("Audit datasets")
        audit.clicked.connect(self._audit_datasets)
        audit_row.addWidget(audit)
        self.dp_audit_status = QLabel("Not audited yet.")
        self.dp_audit_fingerprint = None
        self.dp_audit_status.setObjectName("muted")
        self.dp_audit_status.setWordWrap(True)
        audit_row.addWidget(self.dp_audit_status, 1)
        data_layout.addLayout(audit_row)
        page.layout().addWidget(data_card)

        plan_card, plan_layout = self._card("Training plan (draft)")
        self.dp_plan_fields = {}
        plan_grid = QGridLayout()
        plan_items = (
            ("learning_rate", "Learning rate", "2e-4"), ("batch_size", "Batch size", "4"),
            ("gradient_accumulation_steps", "Grad accum", "8"), ("epochs", "Epochs", "3"),
            ("max_steps", "Max steps (-1 = all)", "-1"), ("warmup_ratio", "Warmup ratio", "0.03"),
            ("weight_decay", "Weight decay", "0.01"), ("max_seq_length", "Max seq length", "2048"),
            ("lora_rank", "LoRA rank", "16"), ("lora_alpha", "LoRA alpha", "32"),
            ("lora_dropout", "LoRA dropout", "0.05"), ("qlora_bits", "QLoRA bits (0/4/8)", "0"),
            ("eval_steps", "Eval steps", "50"), ("save_steps", "Save steps", "50"),
            ("logging_steps", "Logging steps", "10"), ("seed", "Seed", "17"),
        )
        for i, (key, label, default) in enumerate(plan_items):
            plan_grid.addWidget(QLabel(label), i // 4, (i % 4) * 2)
            w = QLineEdit(default)
            self.dp_plan_fields[key] = w
            plan_grid.addWidget(w, i // 4, (i % 4) * 2 + 1)
        plan_layout.addLayout(plan_grid)
        plan_row = QHBoxLayout()
        save_plan = QPushButton("Save plan draft…")
        save_plan.clicked.connect(self._save_training_plan)
        plan_row.addWidget(save_plan)
        self.dp_plan_status = QLabel("")
        self.dp_plan_status.setObjectName("muted")
        plan_row.addWidget(self.dp_plan_status, 1)
        plan_layout.addLayout(plan_row)
        page.layout().addWidget(plan_card, 1)

    def _browse_dp_file(self, edit: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose data file", edit.text() or str(PROJECT_ROOT),
            "Data files (*.tsv *.csv *.json *.jsonl *.txt *.md *.parquet);;All files (*)")
        if path:
            edit.setText(path)

    def _dp_input_fingerprint(self) -> str:
        # content-aware: path text + file size/mtime so same-path edits invalidate
        try:
            from .dataset_intel import fingerprint_inputs
            paths = {k: Path(w.text().strip()) for k, w in self.dp_paths.items() if w.text().strip()}
            if self.dp_mapping.text().strip():
                paths["__mapping__"] = Path(self.dp_mapping.text().strip())
            return fingerprint_inputs(paths) + "|" + str(self.dp_mode.currentIndex()) \
                + "|" + "|".join(getattr(self, a).text().strip() for a in ("dp_val", "dp_test", "dp_seed"))
        except Exception:
            import hashlib
            parts = [str(self.dp_mode.currentIndex())]
            parts += [w.text().strip() for w in self.dp_paths.values()]
            parts += [getattr(self, a).text().strip() for a in ("dp_val", "dp_test", "dp_seed")]
            parts.append(self.dp_mapping.text().strip())
            return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]

    def _invalidate_dp_audit(self, *_args) -> None:
        if getattr(self, "dp_audit_ok", False):
            self.dp_audit_ok = False
            self.dp_audit_fingerprint = None
            self.dp_audit_status.setText("Inputs changed — re-audit before saving a plan.")

    def _audit_datasets(self) -> None:
        try:
            from rama_slm.data.adapters import load_normalized_dataset
            selected = []
            mode = self.dp_mode.currentIndex()
            if mode == 0:
                src = self.dp_paths["source"].text().strip()
                if not src:
                    raise ValueError("Choose a source dataset file.")
                selected = [("source", Path(src))]
            else:
                for key in ("train", "validation", "test"):
                    p = self.dp_paths[key].text().strip()
                    if p:
                        selected.append((key, Path(p)))
                keys = {k for k, _ in selected}
                if "train" not in keys or "validation" not in keys:
                    raise ValueError("Explicit mode requires both a train file and a validation file.")
            mapping = None
            if self.dp_mapping.text().strip():
                mapping = json.loads(Path(self.dp_mapping.text().strip()).read_text(encoding="utf-8"))
            seed = int(self.dp_seed.text() or 17)
            vf = float(self.dp_val.text() or 0)
            tf = float(self.dp_test.text() or 0)
            if not 0 <= vf < 1 or not 0 <= tf < 1 or vf + tf >= 1:
                raise ValueError("Validation/test fractions must be in [0,1) and sum < 1.")
            reports = []
            split_records: dict[str, list] = {}
            for role, path in selected:
                if not path.is_file():
                    raise FileNotFoundError(f"{role} file not found: {path}")
                records, report = load_normalized_dataset(
                    path, mapping=mapping, seed=seed,
                    validation_fraction=vf if role == "source" else 0,
                    test_fraction=tf if role == "source" else 0)
                split_records[role] = records if isinstance(records, list) else list(records or [])
                counts = report.get("split_counts", {})
                reports.append(
                    f"{role}: {report.get('source_rows', 0):,} rows → {report.get('normalized_records', 0):,} usable"
                    + (f" · train {counts.get('train', 0):,} / val {counts.get('validation', 0):,} / test {counts.get('test', 0):,}"
                       if role == "source" else ""))
            # dataset intelligence: dedup + cross-split leakage
            try:
                from .dataset_intel import analyze_records, leakage_report
                intel = []
                for role, recs in split_records.items():
                    a = analyze_records(recs, label=role)
                    if a.get("exact_duplicates"):
                        intel.append(f"{role}: {a['exact_duplicates']:,} exact duplicates")
                    if a.get("empty_records"):
                        intel.append(f"{role}: {a['empty_records']:,} empty records")
                leak = leakage_report(split_records)
                if not leak["clean"]:
                    intel.append(f"LEAKAGE: {leak['leaked_records']:,} records appear in multiple splits {leak['overlap_by_pair']}")
                if intel:
                    reports.append("intel: " + " | ".join(intel))
            except Exception:
                pass
            self.dp_audit_ok = True
            self.dp_audit_fingerprint = self._dp_input_fingerprint()
            self.dp_audit_status.setText("Audit passed · " + " | ".join(reports))
        except Exception as exc:
            self.dp_audit_ok = False
            self.dp_audit_status.setText(f"Audit needs attention · {exc}")

    def _save_training_plan(self) -> None:
        try:
            if not getattr(self, "dp_audit_ok", False):
                raise ValueError("Audit the datasets successfully before saving a plan.")
            if getattr(self, "dp_audit_fingerprint", None) != self._dp_input_fingerprint():
                raise ValueError("Dataset inputs changed since the last audit — re-audit first.")
            numeric = {"learning_rate": float, "batch_size": int,
                       "gradient_accumulation_steps": int, "epochs": float,
                       "max_steps": int, "warmup_ratio": float, "weight_decay": float,
                       "max_seq_length": int, "lora_rank": int, "lora_alpha": int,
                       "lora_dropout": float, "qlora_bits": int, "eval_steps": int,
                       "save_steps": int, "logging_steps": int, "seed": int}
            settings = {k: numeric[k](w.text().strip()) for k, w in self.dp_plan_fields.items()}
            if settings["learning_rate"] <= 0 or settings["max_seq_length"] < 1:
                raise ValueError("Learning rate and sequence length must be positive.")
            if settings["lora_rank"] < 1 or settings["lora_alpha"] < 1 or not 0 <= settings["lora_dropout"] < 1:
                raise ValueError("LoRA rank/alpha must be positive; dropout in [0,1).")
            if settings["qlora_bits"] not in {0, 4, 8}:
                raise ValueError("QLoRA bits must be 0, 4, or 8.")
            plan = {
                "schema_version": "rama.training-plan.v1",
                "plan_status": "draft",
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "engine_candidate": self.base_path.text().strip(),
                "data_mode": self.dp_mode.currentText(),
                "datasets": {k: w.text().strip() for k, w in self.dp_paths.items()},
                "field_mapping": self.dp_mapping.text().strip() or None,
                "split": {"validation_fraction": float(self.dp_val.text() or 0),
                          "test_fraction": float(self.dp_test.text() or 0),
                          "seed": int(self.dp_seed.text() or 17)},
                "settings": settings,
            }
            default = PROJECT_ROOT / "data" / "processed" / f"training_plan_{datetime.now():%Y%m%d_%H%M%S}.json"
            path, _ = QFileDialog.getSaveFileName(self, "Save training plan", str(default), "JSON (*.json)")
            if not path:
                return
            import os, tempfile
            target = Path(path)
            fd, tmp = tempfile.mkstemp(prefix=".plan.", suffix=".tmp", dir=target.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(plan, fh, indent=2)
                    fh.write("\n")
                os.replace(tmp, target)
            except Exception:
                try: os.unlink(tmp)
                except OSError: pass
                raise
            self.dp_plan_status.setText(f"Plan saved: {path}")
        except Exception as exc:
            QMessageBox.warning(self, "Cannot save plan", str(exc))

    def _build_models(self) -> None:
        page = self.page_contents["models"]
        self._heading(page, "Models & datasets", "Choose local files. Training never modifies the original model or source data.")
        model_card, model_layout = self._card("Local model")
        self.base_path = QLineEdit(self.base_path_value)
        self.base_path.textChanged.connect(lambda _t: self._refresh_model_summary())
        self.model_id = QLineEdit(self.model_id_value)
        self.adapter_path = QLineEdit(self.adapter_value)
        self._path_field(model_layout, "Base model", self.base_path, self._browse_model)
        self._path_field(model_layout, "Model ID", self.model_id)
        self._path_field(model_layout, "Adapter for evaluation", self.adapter_path, self._browse_adapter)
        self.model_summary = QLabel("Model compatibility has not been inspected.")
        self.model_summary.setObjectName("muted")
        model_layout.addWidget(self.model_summary)
        page.layout().addWidget(model_card)

        dataset_card, dataset_layout = self._card("Rama dataset")
        self.dataset_dir = QLineEdit(self.dataset_value)
        self._path_field(dataset_layout, "Prepared SFT folder", self.dataset_dir, self._browse_dataset)
        schema_row = QHBoxLayout()
        schema_row.addWidget(QLabel("Data schema"))
        self.schema_combo = QComboBox()
        self.schema_combo.addItems(("schema0", "v2"))
        self.schema_combo.currentTextChanged.connect(lambda _text: self._inspect_dataset())
        schema_row.addWidget(self.schema_combo)
        schema_row.addStretch(1)
        dataset_layout.addLayout(schema_row)
        tools = QHBoxLayout()
        inspect = QPushButton("Inspect splits")
        inspect.clicked.connect(self._inspect_dataset)
        prepare = QPushButton("Prepare V2 from TSV…")
        prepare.clicked.connect(self._prepare_tsv)
        tools.addWidget(inspect)
        tools.addWidget(prepare)
        tools.addStretch(1)
        dataset_layout.addLayout(tools)
        self.dataset_summary_label = QLabel("Select a Schema 0 SFT folder with train.jsonl and validation.jsonl.")
        self.dataset_summary_label.setObjectName("muted")
        dataset_layout.addWidget(self.dataset_summary_label)
        self.split_table = self._table(("SPLIT", "STATUS", "RECORDS", "FILE"))
        dataset_layout.addWidget(self.split_table)
        self.dataset_preview = QPlainTextEdit()
        self.dataset_preview.setReadOnly(True)
        self.dataset_preview.setMaximumHeight(210)
        dataset_layout.addWidget(self.dataset_preview)
        page.layout().addWidget(dataset_card, 1)

    def _build_training(self) -> None:
        page = self.page_contents["training"]
        self._heading(page, "Training studio", "New runs use fresh output folders. Resume requires a matching, complete checkpoint.")
        settings_card, settings_layout = self._card("Training configuration")
        self.output_path = QLineEdit(self.output_value)
        self.resume_path = QLineEdit(self.resume_value)
        self._path_field(settings_layout, "Output adapter folder", self.output_path, self._browse_output)
        self._path_field(settings_layout, "Resume checkpoint", self.resume_path, self._browse_resume)
        grid = QGridLayout()
        defaults = (
            ("epochs", "Epochs", "3", "double"), ("batch_size", "Batch size", "1", "int"),
            ("gradient_accumulation_steps", "Gradient accumulation", "1", "int"),
            ("learning_rate", "Learning rate", "0.0001", "double"),
            ("max_seq_length", "Maximum sequence length", "640", "int"),
            ("lora_rank", "LoRA rank", "8", "int"), ("lora_alpha", "LoRA alpha", "16", "int"),
            ("lora_dropout", "LoRA dropout", "0.05", "double"), ("seed", "Random seed", "17", "int"),
            ("max_train_samples", "Training sample limit (0 = all)", "0", "int"),
        )
        for index, (key, label, value, kind) in enumerate(defaults):
            row, column = divmod(index, 3)
            control: QWidget
            if kind == "double":
                spin = QDoubleSpinBox()
                spin.setDecimals(5)
                spin.setRange(0, 1_000_000)
                spin.setSingleStep(0.01)
                spin.setValue(float(value))
                control = spin
            else:
                spin = QSpinBox()
                spin.setRange(0, 1000000)
                spin.setValue(int(value))
                control = spin
            self.train_fields[key] = control
            grid.addWidget(QLabel(label.upper()), row * 2, column)
            grid.addWidget(control, row * 2 + 1, column)
        self.device_combo = QComboBox()
        self.device_combo.addItems(("mps", "cpu", "cuda"))
        self.device_combo.setCurrentText(
            "mps" if self.hardware.get("mps_available") else "cuda" if self.hardware.get("cuda_available") else "cpu"
        )
        grid.addWidget(QLabel("TRAINING DEVICE"), 8, 0)
        grid.addWidget(self.device_combo, 9, 0)
        settings_layout.addLayout(grid)
        self.estimate_label = QLabel("Choose a valid dataset to estimate optimizer steps.")
        self.estimate_label.setObjectName("muted")
        settings_layout.addWidget(self.estimate_label)
        page.layout().addWidget(settings_card)

        actions = QHBoxLayout()
        preflight = QPushButton("Run preflight")
        preflight.clicked.connect(self._run_preflight)
        self.start_button = QPushButton("Start training")
        self.start_button.setObjectName("primaryButton")
        self.start_button.clicked.connect(self._start_training)
        self.stop_button = QPushButton("Request stop")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_process)
        actions.addWidget(preflight)
        actions.addStretch(1)
        actions.addWidget(self.stop_button)
        actions.addWidget(self.start_button)
        page.layout().addLayout(actions)
        self.preflight_output = QPlainTextEdit()
        self.preflight_output.setReadOnly(True)
        self.preflight_output.setMaximumHeight(170)
        page.layout().addWidget(self.preflight_output)
        monitor, monitor_layout = self._card("Live worker output")
        self.training_log = QPlainTextEdit()
        self.training_log.setReadOnly(True)
        monitor_layout.addWidget(self.training_log)
        page.layout().addWidget(monitor, 1)

    def _build_experiments(self) -> None:
        page = self.page_contents["experiments"]
        self._heading(page, "Runs & artifacts", "Inspect configurations and open completed adapter folders.")
        controls = QHBoxLayout()
        self.run_filter = QLineEdit()
        self.run_filter.setPlaceholderText("Filter runs")
        self.run_filter.textChanged.connect(self._refresh_experiments)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self._refresh_experiments)
        open_folder = QPushButton("Open adapter folder")
        open_folder.clicked.connect(self._open_selected_run)
        controls.addWidget(self.run_filter, 1)
        controls.addWidget(refresh)
        controls.addWidget(open_folder)
        page.layout().addLayout(controls)
        self.runs_table = self._table(("EXPERIMENT", "STATUS", "STARTED", "DEVICE", "OUTPUT"))
        self.runs_table.itemSelectionChanged.connect(self._select_experiment)
        page.layout().addWidget(self.runs_table, 1)
        self.run_details = QPlainTextEdit()
        self.run_details.setReadOnly(True)
        page.layout().addWidget(self.run_details, 1)

    def _build_evaluation(self) -> None:
        page = self.page_contents["evaluation"]
        self._heading(page, "Evaluation lab", "Compare held-out generations from the untouched base and a selected LoRA adapter.")
        setup, setup_layout = self._card("Evaluation setup")
        self.test_path = QLineEdit()
        self._path_field(setup_layout, "Held-out test JSONL", self.test_path, self._browse_test)
        settings = QFormLayout()
        self.eval_limit = QSpinBox()
        self.eval_limit.setRange(1, 10000)
        self.eval_limit.setValue(3)
        self.eval_tokens = QSpinBox()
        self.eval_tokens.setRange(1, 8192)
        self.eval_tokens.setValue(160)
        self.eval_device = QComboBox()
        self.eval_device.addItems(("mps", "cpu"))
        self.eval_device.setCurrentText("mps" if self.hardware.get("mps_available") else "cpu")
        self.eval_temperature = QDoubleSpinBox()
        self.eval_temperature.setRange(0.01, 5)
        self.eval_temperature.setValue(0.7)
        self.eval_top_k = QSpinBox()
        self.eval_top_k.setRange(0, 1000)
        self.eval_top_k.setValue(64)
        self.eval_top_p = QDoubleSpinBox()
        self.eval_top_p.setRange(0.01, 1)
        self.eval_top_p.setValue(0.95)
        self.eval_repeat = QDoubleSpinBox()
        self.eval_repeat.setRange(0.01, 5)
        self.eval_repeat.setValue(1.08)
        self.eval_seed = QSpinBox()
        self.eval_seed.setRange(0, 2**31 - 1)
        self.eval_seed.setValue(17)
        self.eval_sampling = QCheckBox("Enable sampling (outputs may vary)")
        for label, control in (
            ("Held-out examples", self.eval_limit), ("Maximum new tokens", self.eval_tokens),
            ("Device", self.eval_device), ("Temperature", self.eval_temperature),
            ("Top-k (0 disables)", self.eval_top_k), ("Top-p", self.eval_top_p),
            ("Repetition penalty", self.eval_repeat), ("Sampling seed", self.eval_seed),
        ):
            settings.addRow(label, control)
        settings.addRow(self.eval_sampling)
        setup_layout.addLayout(settings)
        run_button = QPushButton("Compare base vs adapter")
        run_button.setObjectName("primaryButton")
        run_button.clicked.connect(self._start_evaluation)
        setup_layout.addWidget(run_button, 0, Qt.AlignmentFlag.AlignLeft)
        page.layout().addWidget(setup)
        self.evaluation_summary = QLabel("Run a held-out comparison to review base and adapter outputs.")
        self.evaluation_summary.setObjectName("muted")
        self.evaluation_summary.setWordWrap(True)
        page.layout().addWidget(self.evaluation_summary)
        self.evaluation_table = self._table(("EXAMPLE", "QUESTION"))
        self.evaluation_table.setMaximumHeight(180)
        self.evaluation_table.itemSelectionChanged.connect(self._select_evaluation_example)
        page.layout().addWidget(self.evaluation_table)
        self.evaluation_question = QLabel("Select an evaluated example.")
        self.evaluation_question.setObjectName("pageEyebrow")
        self.evaluation_question.setWordWrap(True)
        page.layout().addWidget(self.evaluation_question)
        answers = QHBoxLayout()
        self.evaluation_reference = self._evaluation_text_card(answers, "REFERENCE ANSWER")
        self.evaluation_base = self._evaluation_text_card(answers, "UNTOUCHED BASE")
        self.evaluation_adapter = self._evaluation_text_card(answers, "LORA ADAPTER")
        page.layout().addLayout(answers)
        review, review_layout = self._card("Optional manual review · no approval gate")
        self.review_fields: dict[str, QComboBox] = {}
        review_form = QFormLayout()
        for key, label in (
            ("relevance", "Relevance"),
            ("factuality", "Factuality"),
            ("instruction_following", "Instruction following"),
        ):
            control = QComboBox()
            control.addItems(("Not rated", "Needs work", "Adequate", "Strong"))
            self.review_fields[key] = control
            review_form.addRow(label, control)
        review_layout.addLayout(review_form)
        self.review_notes = QPlainTextEdit()
        self.review_notes.setPlaceholderText("Optional notes about this example")
        self.review_notes.setMaximumHeight(90)
        review_layout.addWidget(self.review_notes)
        save_review = QPushButton("Save review for this example")
        save_review.clicked.connect(self._save_evaluation_review)
        review_layout.addWidget(save_review, 0, Qt.AlignmentFlag.AlignRight)
        page.layout().addWidget(review)
        self.evaluation_output = QPlainTextEdit()
        self.evaluation_output.setReadOnly(True)
        self.evaluation_output.setMaximumHeight(180)
        page.layout().addWidget(self.evaluation_output, 1)

    def _evaluation_text_card(self, layout: QHBoxLayout, title: str) -> QPlainTextEdit:
        card, card_layout = self._card(title)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setMinimumHeight(120)
        card_layout.addWidget(text)
        layout.addWidget(card, 1)
        return text

    def _build_logs(self) -> None:
        page = self.page_contents["logs"]
        self._heading(page, "System & logs", "Hardware and dependency availability from this local environment.")
        refresh = QPushButton("Refresh environment")
        refresh.clicked.connect(self._refresh_diagnostics)
        page.layout().addWidget(refresh, 0, Qt.AlignmentFlag.AlignLeft)
        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setReadOnly(True)
        page.layout().addWidget(self.diagnostics)
        self.full_log = QPlainTextEdit()
        self.full_log.setReadOnly(True)
        page.layout().addWidget(self.full_log, 1)

    def _table(self, headers: tuple[str, ...]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _path_field(self, layout: QVBoxLayout, label: str, editor: QLineEdit, browse=None) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel(label), 0)
        row.addWidget(editor, 1)
        if browse:
            button = QPushButton("Browse…")
            button.clicked.connect(browse)
            row.addWidget(button)
        layout.addLayout(row)

    def _show_page(self, key: str) -> None:
        if key not in self.pages:
            return
        try:
            label = next(t for t, k in self._TAB_FOR.items() if k == key)
            self.top.rail.setCurrent(self.TABS.index(label))
        except Exception:
            pass
        if key == "experiments":
            self._refresh_experiments()
        elif key == "overview":
            self._refresh_overview()
        elif key == "logs":
            self._refresh_diagnostics()

    def _browse_model(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose base model")
        if path:
            self.base_path.setText(path)

    def _browse_adapter(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose LoRA adapter")
        if path:
            self.adapter_path.setText(path)

    def _browse_dataset(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose prepared SFT dataset")
        if path:
            self.dataset_dir.setText(path)
            self._inspect_dataset()

    def _browse_output(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose output parent folder")
        if path:
            self.output_path.setText(str(Path(path) / new_run_id()))

    def _browse_resume(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose a complete checkpoint")
        if path:
            self.resume_path.setText(path)

    def _browse_test(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose held-out test JSONL", "", "JSON Lines (*.jsonl)")
        if path:
            self.test_path.setText(path)

    def _browse_tsv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a Rama TSV", "", "TSV files (*.tsv *.txt)")
        if path:
            self._prepare_tsv_from_path(path)

    def _prepare_tsv(self) -> None:
        if self.schema_combo.currentText() != "v2":
            QMessageBox.information(self, "V2 preparation only", "Select V2 to prepare legacy TSV training data.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose a Rama TSV", "", "TSV files (*.tsv *.txt)")
        if path:
            self._prepare_tsv_from_path(path)

    def _prepare_tsv_from_path(self, source: str) -> None:
        dataset_id = new_dataset_id(source)
        output = PROJECT_ROOT / "data" / "processed" / "rama_finetuner" / dataset_id
        if output.exists():
            QMessageBox.critical(self, "Dataset folder exists", str(output))
            return
        command = [
            sys.executable, "-u", str(PROJECT_ROOT / "scripts" / "build_rama_sft_data.py"),
            "--source", str(Path(source).resolve()), "--sft-dir", str(output),
            "--knowledge-store", str(PROJECT_ROOT / "data" / "philosophy" / "rama_finetuner" / f"{dataset_id}_knowledge.jsonl"),
            "--index", str(output / "knowledge.sqlite"),
        ]
        if QMessageBox.question(
            self, "Prepare Rama dataset", f"Prepare this TSV as Rama SFT v2 data?\n\n{output}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            self._start_process("prepare", command, dataset_id, output, output / "prepare.log")

    def _refresh_model_summary(self) -> None:
        if not hasattr(self, "model_summary"):
            return
        path = self.base_path.text().strip()
        if not path:
            self.model_summary.setText("No base model selected.")
            return
        try:
            info = inspect_model(path)
            if not info.get("available"):
                self.model_summary.setText(f"NOT READY · {info.get('weights_error') or 'weights/config missing'}")
                return
            caps = []
            try:
                from .backends import compatible_backends
                for bid, rep in compatible_backends(info, {}):
                    caps.append(f"{bid}:{rep['status']}")
            except Exception:
                pass
            self.model_summary.setText(
                f"{info.get('architecture')} · ctx {info.get('context_length') or '?'} · "
                f"tokenizer {'ok' if info.get('tokenizer_config_available') else 'missing'}"
                + (f" · backends: {', '.join(caps)}" if caps else " · no verified backend"))
        except Exception as exc:
            self.model_summary.setText(f"Inspection failed: {exc}")

    def _inspect_dataset(self) -> dict | None:
        if not hasattr(self, "dataset_dir"):
            return None
        folder = self.dataset_dir.text().strip()
        if not folder:
            self.dataset_summary = None
            if hasattr(self, "dataset_summary_label"):
                self.dataset_summary_label.setText("Choose a dataset folder to inspect.")
                self.split_table.setRowCount(0)
                self.dataset_preview.setPlainText("No dataset selected.")
            return None
        summary = inspect_dataset_folder(folder, data_schema=self.schema_combo.currentText())
        self.dataset_summary = summary if summary.get("ready") else None
        self.split_table.setRowCount(0)
        for split in ("train", "validation", "test"):
            info = summary["splits"][split]
            row = self.split_table.rowCount()
            self.split_table.insertRow(row)
            optional_missing = split == "test" and info["records"] == 0 and not Path(info["path"]).exists()
            values = (
                split.title(),
                "Optional · not found" if optional_missing else "VALID" if info["valid"] and info["records"] else "INVALID",
                str(info["records"]),
                str(info["path"]),
            )
            for col, value in enumerate(values):
                self.split_table.setItem(row, col, QTableWidgetItem(value))
        self.dataset_summary_label.setText(
            f"{'Ready' if summary['ready'] else 'Needs attention'} · "
            f"{summary['splits']['train']['records']:,} train · "
            f"{summary['splits']['validation']['records']:,} validation · "
            f"{summary['splits']['test']['records']:,} test"
        )
        train_path = summary["splits"]["train"]["path"]
        previews = preview_records(train_path, 3, data_schema=self.schema_combo.currentText()) if summary["splits"]["train"]["records"] else []
        def _preview_text(item: dict) -> str:
            msgs = item.get("messages") or []
            if msgs:
                lines = [f"{item.get('record_id', 'record')} · chat SFT · {item.get('turns', '?')} turns"]
                for m in msgs:
                    role = str(m.get("role", "?")).upper()
                    content = str(m.get("content", ""))
                    lines.append(f"{role}: {content[:400]}")
                return "\n".join(lines)
            return (f"{item.get('record_id', 'record')} · {item.get('record_type', '')}\n"
                    f"INPUT: {str(item.get('input', ''))[:500]}\nOUTPUT: {str(item.get('output', ''))[:700]}")
        self.dataset_preview.setPlainText("\n\n".join(
            _preview_text(item) for item in previews
        ) or "No records to preview.")
        self._refresh_overview()
        self._update_estimate()
        return summary

    def _training_options(self) -> dict:
        value = {
            "epochs": self.train_fields["epochs"].value(),
            "batch_size": self.train_fields["batch_size"].value(),
            "gradient_accumulation_steps": self.train_fields["gradient_accumulation_steps"].value(),
            "learning_rate": self.train_fields["learning_rate"].value(),
            "max_seq_length": self.train_fields["max_seq_length"].value(),
            "lora_rank": self.train_fields["lora_rank"].value(),
            "lora_alpha": self.train_fields["lora_alpha"].value(),
            "lora_dropout": self.train_fields["lora_dropout"].value(),
            "seed": self.train_fields["seed"].value(),
            "max_train_samples": self.train_fields["max_train_samples"].value() or None,
            "device": self.device_combo.currentText(),
        }
        if value["learning_rate"] <= 0 or value["max_seq_length"] < 64 or value["lora_rank"] < 1:
            raise ValueError("Learning rate must be positive, sequence length at least 64, and LoRA rank positive.")
        if value["max_train_samples"] == 0:
            value["max_train_samples"] = None
        if value["lora_alpha"] < 1 or not 0 <= value["lora_dropout"] < 1:
            raise ValueError("LoRA alpha must be positive and dropout must be in [0, 1).")
        return value

    def _preflight(self) -> tuple[list[str], list[str], dict, dict]:
        errors: list[str] = []
        warnings: list[str] = []
        model = inspect_model(self.base_path.text().strip())
        if not model.get("available"):
            errors.append(f"Base model weights/config are missing: {model['path']}")
        if model.get("model_type") in {"gemma3_text", "gemma3"}:
            pass
        elif not model.get("available"):
            pass
        # causal-LM families are all supported; only missing weights block
        for package in ("torch", "transformers", "peft"):
            if package_version(package) == "not installed":
                errors.append(f"Required package is not installed: {package}")
        try:
            options = self._training_options()
        except ValueError as exc:
            options = {}
            errors.append(str(exc))
        data = inspect_dataset_folder(self.dataset_dir.text().strip(), data_schema=self.schema_combo.currentText())
        if not data.get("ready"):
            errors.extend(
                f"{split.title()} split: {message}"
                for split in ("train", "validation")
                for message in data["splits"][split].get("errors", [])[:3]
            )
        output = project_path(self.output_path.text().strip()) if self.output_path.text().strip() else None
        if output is None:
            errors.append("Choose a new output adapter folder.")
        elif self.resume_path.text().strip():
            try:
                metadata = build_training_metadata(
                    base_model=self.base_path.text().strip(),
                    base_model_id=self.model_id.text().strip(),
                    train_data=data["splits"]["train"]["path"],
                    validation_data=data["splits"]["validation"]["path"],
                    test_data=data["splits"]["test"]["path"] if data["splits"]["test"]["records"] else None,
                    data_schema=self.schema_combo.currentText(),
                    settings={**options, "max_steps": -1, "max_eval_samples": 512, "logging_steps": 10},
                )
                _, resume_errors = validate_resume_checkpoint(self.resume_path.text(), output, metadata)
                errors.extend(resume_errors)
            except (OSError, KeyError, ValueError) as exc:
                errors.append(f"Could not validate resume settings: {exc}")
        elif output and output.exists():
            errors.append(f"Output folder already exists: {output}")
        if options.get("device") == "mps" and not self.hardware.get("mps_available"):
            errors.append("PyTorch MPS is unavailable; choose CPU or CUDA.")
        if options.get("device") == "cuda" and not self.hardware.get("cuda_available"):
            errors.append("PyTorch CUDA is unavailable on this machine; choose CPU or MPS.")
        if model.get("context_length") and options.get("max_seq_length", 0) > model["context_length"]:
            errors.append(f"Sequence length exceeds model context limit ({model['context_length']}).")
        if not data["splits"]["test"]["records"]:
            warnings.append("No held-out test split was found; evaluation must use another test JSONL.")
        return errors, warnings, options, data

    def _run_preflight(self) -> None:
        try:
            errors, warnings, _options, data = self._preflight()
            model = inspect_model(self.base_path.text().strip())
            text = [
                f"Model: {'READY' if model.get('available') else 'NOT READY'} · {model.get('architecture')} · context {model.get('context_length') or 'unknown'}",
                f"Dataset: {'READY' if data.get('ready') else 'NOT READY'} · {self.schema_combo.currentText()} · "
                f"train {data['splits']['train']['records']:,} · validation {data['splits']['validation']['records']:,}",
                f"Runtime: PyTorch {package_version('torch')} · Transformers {package_version('transformers')} · PEFT {package_version('peft')}",
                f"Output: {project_path(self.output_path.text()) if self.output_path.text().strip() else 'not selected'}",
            ]
            text.extend("BLOCKER · " + error for error in errors)
            text.extend("CAUTION · " + warning for warning in warnings)
            if not errors:
                text.append("READY · Review cautions before starting.")
            self.preflight_output.setPlainText("\n".join(text))
            if errors:
                QMessageBox.warning(self, "Preflight needs attention", "\n".join(errors[:8]))
            self.set_status("PREFLIGHT BLOCKED" if errors else "PREFLIGHT READY", working=bool(errors))
        except (OSError, ValueError, KeyError) as exc:
            self.preflight_output.setPlainText(f"Preflight failed: {exc}")
            QMessageBox.critical(self, "Preflight failed", str(exc))

    def _start_training(self) -> None:
        if self._process is not None:
            return
        try:
            errors, warnings, options, data = self._preflight()
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.critical(self, "Preflight failed", str(exc))
            return
        if errors:
            self._run_preflight()
            return
        output = project_path(self.output_path.text().strip())
        resume = Path(self.resume_path.text()).resolve() if self.resume_path.text().strip() else None
        run_id = new_run_id("resume" if resume else "train")
        train_path = Path(data["splits"]["train"]["path"])
        valid_path = Path(data["splits"]["validation"]["path"])
        test_path = Path(data["splits"]["test"]["path"]) if data["splits"]["test"]["records"] else None
        trainer_settings = {**options, "max_steps": -1, "max_eval_samples": 512, "logging_steps": 10}
        try:
            metadata = build_training_metadata(
                base_model=self.base_path.text().strip(),
                base_model_id=self.model_id.text().strip(),
                train_data=train_path, validation_data=valid_path, test_data=test_path,
                data_schema=self.schema_combo.currentText(), settings=trainer_settings,
            )
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could not fingerprint training inputs", str(exc))
            return
        caution = "\n\nCautions:\n• " + "\n• ".join(warnings) if warnings else ""
        plan = (
            f"Base model: {metadata['base_model']}\nTraining records: {data['splits']['train']['records']:,}\n"
            f"Validation records: {data['splits']['validation']['records']:,}\nDevice: {options['device']}\n"
            f"Output: {output}{caution}"
        )
        if QMessageBox.question(
            self, "Start or resume LoRA run?", plan,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        log_path = PROJECT_ROOT / "experiments" / "rama_finetuner" / "logs" / f"{run_id}.log"
        report_path = output / "finetune_report.json"
        config = {
            **metadata, "app_version": __version__, "method": "SFT + LoRA",
            "data_schema": self.schema_combo.currentText(), "output_dir": str(output), **options,
            "resume_from_checkpoint": str(resume) if resume else None,
            "experiment_system": "legacy" if resume else "ground",
        }
        try:
            self.registry.create_run({
                "run_id": run_id, "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
                "base_model": config["base_model"], "train_data": str(train_path),
                "validation_data": str(valid_path), "test_data": str(test_path) if test_path else None,
                "output_dir": str(output), "device": options["device"],
                "config_json": json.dumps(config, ensure_ascii=False),
                "train_sha256": metadata["train_data_sha256"],
                "validation_sha256": metadata["validation_data_sha256"],
                "test_sha256": metadata["test_data_sha256"],
                "trainer_version": metadata["trainer_version"],
                "log_path": str(log_path), "report_path": str(report_path),
            })
        except (sqlite3.Error, OSError, ValueError, KeyError) as exc:
            QMessageBox.critical(self, "Could not record experiment", str(exc))
            return
        # Ground is the canonical experiment path for new runs; resume stays on
        # the legacy validated-checkpoint path until backend resume is unified.
        ground_project = None
        if resume is None:
            try:
                from .ground import GroundOrchestrator
                orchestrator = GroundOrchestrator(registry=self.registry)
                ground_project = orchestrator.create_experiment(
                    experiment_root=PROJECT_ROOT / "experiments" / "rama_finetuner" / "ground",
                    model_path=self.base_path.text().strip(),
                    model_id=self.model_id.text().strip(),
                    model_revision=None,
                    dataset_dir=self.dataset_dir.text().strip(),
                    data_schema=self.schema_combo.currentText(),
                    training_config={**options, "max_steps": -1},
                )
                run_id = ground_project["experiment_id"]
                output = Path(ground_project["output_dir"])
                command = orchestrator.build_trainer_command(ground_project)
            except Exception as exc:
                QMessageBox.critical(self, "Ground experiment failed", str(exc))
                return
        else:
            command = [
                sys.executable, "-u", str(PROJECT_ROOT / "scripts" / "finetune_rama.py"),
                "--base-model", config["base_model"], "--base-model-id", config["base_model_id"],
                "--train-data", str(train_path), "--validation-data", str(valid_path),
                "--output-dir", str(output), "--device", options["device"],
                "--data-schema", self.schema_combo.currentText(),
            ]
            for flag, key in (
                ("--epochs", "epochs"), ("--batch-size", "batch_size"),
                ("--gradient-accumulation-steps", "gradient_accumulation_steps"),
                ("--learning-rate", "learning_rate"), ("--max-seq-length", "max_seq_length"),
                ("--lora-rank", "lora_rank"), ("--lora-alpha", "lora_alpha"),
                ("--lora-dropout", "lora_dropout"), ("--seed", "seed"),
            ):
                command.extend((flag, str(options[key])))
            command.extend(("--logging-steps", "10"))
            if test_path:
                command.extend(("--test-data", str(test_path)))
            command.extend(("--resume-from-checkpoint", str(resume)))
            if options["max_train_samples"]:
                command.extend(("--max-train-samples", str(options["max_train_samples"])))
        self._start_process("training", command, run_id, output, log_path, report_path=report_path)

    def _start_evaluation(self) -> None:
        if self._process is not None:
            return
        base = project_path(self.base_path.text().strip())
        adapter = project_path(self.adapter_path.text().strip()) if self.adapter_path.text().strip() else None
        test_data = project_path(self.test_path.text().strip()) if self.test_path.text().strip() else None
        if not inspect_model(base).get("available"):
            QMessageBox.critical(self, "Base model not ready", f"Model files are missing or incomplete:\n{base}")
            return
        if not adapter or not (adapter / "adapter_config.json").is_file() or not any(
            (adapter / file).is_file() for file in ("adapter_model.safetensors", "adapter_model.bin")
        ):
            QMessageBox.critical(self, "Adapter not ready", "Choose a completed LoRA adapter folder.")
            return
        try:
            ad_cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
            ad_base = str(ad_cfg.get("base_model_name_or_path") or "")
            base_str = str(base)
            if ad_base and ad_base not in {base_str, self.model_id.text().strip()} \
                    and Path(ad_base).name != Path(base_str).name:
                QMessageBox.warning(
                    self, "Adapter/base mismatch",
                    f"Adapter was trained on '{ad_base}' but base model is '{base_str}'.\n"
                    "Evaluation may be invalid — continue anyway?")
        except (OSError, ValueError):
            pass
        if not test_data or not test_data.is_file():
            QMessageBox.critical(self, "Test data needed", "Choose a held-out test JSONL file.")
            return
        eval_id = new_run_id("eval")
        report_path = PROJECT_ROOT / "experiments" / "rama_finetuner" / "evaluations" / f"{eval_id}.json"
        log_path = PROJECT_ROOT / "experiments" / "rama_finetuner" / "logs" / f"{eval_id}.log"
        try:
            self.registry.create_evaluation({
                "evaluation_id": eval_id, "run_id": self.selected_run_id or "manual",
                "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
                "report_path": str(report_path), "log_path": str(log_path),
            })
        except (sqlite3.Error, OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could not record evaluation", str(exc))
            return
        command = [
            sys.executable, "-u", "-m", "rama_finetuner.evaluate_compare",
            "--base-model", str(base), "--adapter", str(adapter), "--test-data", str(test_data),
            "--output", str(report_path), "--device", self.eval_device.currentText(),
            "--limit", str(self.eval_limit.value()), "--max-new-tokens", str(self.eval_tokens.value()),
            "--temperature", str(self.eval_temperature.value()), "--top-k", str(self.eval_top_k.value()),
            "--top-p", str(self.eval_top_p.value()), "--repetition-penalty", str(self.eval_repeat.value()),
            "--seed", str(self.eval_seed.value()), "--data-schema", self.schema_combo.currentText(),
        ]
        if self.eval_sampling.isChecked():
            command.append("--sampling")
        self._start_process("evaluation", command, eval_id, adapter, log_path, report_path=report_path)

    def _start_process(self, kind: str, command: list[str], job_id: str, output: Path, log_path: Path, **metadata) -> None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self.active_job = {
            "kind": kind, "job_id": job_id, "output": output, "log_path": log_path,
            "stop_requested": False, **metadata,
        }
        self._append_log(f"\n[{kind.upper()} · {job_id}]\n$ {' '.join(command)}\n")
        process = QProcess(self)
        process.setWorkingDirectory(str(PROJECT_ROOT))
        process.setProgram(command[0])
        process.setArguments(command[1:])
        process.readyReadStandardOutput.connect(lambda: self._read_process_output(process, log_path))
        process.readyReadStandardError.connect(lambda: self._read_process_output(process, log_path, error=True))
        process.finished.connect(lambda code, _status: self._process_finished(code))
        process.errorOccurred.connect(lambda _error: self._process_error(process, log_path))
        self._process = process
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.set_status(f"{kind.upper()} RUNNING", active=True, working=True)
        try:
            self.observability.create_job(
                f"finetuner.{kind}", message=f"{kind.title()} started",
                metadata={"workflow": kind, "output_path": str(output), "log_path": str(log_path)},
                job_id=job_id,
            )
            self.observability.update_job(job_id, "running", message=f"{kind.title()} started")
        except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
            self._append_log(f"OBSERVABILITY WARNING · {exc}\n")
        process.start()
        if not process.waitForStarted(5000):
            self._process_finished(-1)

    def _read_process_output(self, process: QProcess, log_path: Path, *, error: bool = False) -> None:
        data = process.readAllStandardError() if error else process.readAllStandardOutput()
        text = bytes(data).decode("utf-8", errors="replace")
        if text:
            self._append_log(text)
            try:
                with log_path.open("a", encoding="utf-8") as handle:
                    handle.write(text)
            except OSError as exc:
                self._append_log(f"LOG WRITE ERROR · {exc}")

    def _process_error(self, process: QProcess, log_path: Path) -> None:
        message = process.errorString()
        self._append_log(f"PROCESS ERROR · {message}\n")
        try:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(f"PROCESS ERROR · {message}\n")
        except OSError:
            pass

    def _process_finished(self, return_code: int) -> None:
        if self._process is None:
            return
        job = self.active_job or {}
        kind = job.get("kind")
        job_id = job.get("job_id", "")
        self._process.deleteLater()
        self._process = None
        self.active_job = None
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        stopped = bool(job.get("stop_requested")) and return_code != 0
        status = "completed" if return_code == 0 else "stopped" if stopped else "failed"
        error = None if return_code == 0 else f"Process exited with code {return_code}."
        try:
            if kind == "training":
                self.registry.finish_run(job_id, status, return_code, error)
            elif kind == "evaluation":
                self.registry.finish_evaluation(job_id, status, return_code, error)
            obs_status = {"completed": "succeeded", "stopped": "cancelled"}.get(status, "failed")
            self.observability.update_job(job_id, obs_status,
                                          message=f"{kind.title()} {status}", error_message=error)
        except (sqlite3.Error, OSError, ValueError, KeyError) as exc:
            self._append_log(f"Could not persist job completion: {exc}\n")
        self.set_status("STANDBY" if return_code == 0 else "ATTENTION", active=return_code == 0)
        if kind == "training" and return_code == 0:
            self.adapter_path.setText(str(job["output"]))
            self.output_path.setText(str(PROJECT_ROOT / "checkpoints" / new_run_id()))
            self._refresh_experiments()
        if kind == "evaluation" and return_code == 0:
            self._load_evaluation_report(Path(job["report_path"]))
        self._append_log(f"\n{kind.title()} {status} (exit code {return_code}).\n")
        if self.close_when_done:
            self.close()

    def _stop_process(self) -> None:
        if self._process is None:
            return
        if self.active_job is not None:
            self.active_job["stop_requested"] = True
        self.set_status("STOP REQUESTED", working=True)
        self._process.terminate()
        # non-blocking escalation: QTimer kills if the graceful stop stalls
        QTimer.singleShot(8000, self._force_kill_process)

    def _force_kill_process(self) -> None:
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.kill()

    def _run_preflight(self) -> None:
        errors, warnings, _options, data = self._preflight()
        model = inspect_model(self.base_path.text().strip())
        lines = [
            f"Model: {'READY' if model.get('available') else 'NOT READY'} · {model.get('architecture')}",
            f"Dataset: {'READY' if data.get('ready') else 'NOT READY'} · "
            f"train {data['splits']['train']['records']:,} · validation {data['splits']['validation']['records']:,}",
            f"PyTorch {package_version('torch')} · Transformers {package_version('transformers')} · PEFT {package_version('peft')}",
            f"Output: {self.output_path.text()}",
        ]
        lines.extend("BLOCKER · " + item for item in errors)
        lines.extend("CAUTION · " + item for item in warnings)
        if not errors:
            lines.append("READY · Preflight passed. Confirm again to start training.")
        self.preflight_output.setPlainText("\n".join(lines))
        self.set_status("PREFLIGHT BLOCKED" if errors else "PREFLIGHT READY", working=bool(errors))

    def _update_estimate(self) -> None:
        if self.dataset_summary is None:
            self.estimate_label.setText("Select a valid train/validation dataset.")
            return
        try:
            records = self.dataset_summary["splits"]["train"]["records"]
            sample_limit = self.train_fields["max_train_samples"].value()
            if sample_limit:
                records = min(records, sample_limit)
            batch = self.train_fields["batch_size"].value()
            accumulation = self.train_fields["gradient_accumulation_steps"].value()
            epochs = self.train_fields["epochs"].value()
            if batch < 1 or accumulation < 1 or epochs <= 0:
                raise ValueError("Training settings must be positive.")
            steps = math.ceil(math.ceil(records / batch) / accumulation * epochs)
            self.estimate_label.setText(
                f"~{steps:,} optimizer updates · {records:,} records · effective batch {batch * accumulation}"
            )
        except (KeyError, ValueError):
            self.estimate_label.setText("Enter positive epochs, batch, and accumulation values.")

    def _refresh_experiments(self) -> None:
        if not hasattr(self, "runs_table"):
            return
        try:
            runs = self.registry.list_runs()
        except (sqlite3.Error, OSError) as exc:
            self.run_details.setPlainText(f"Experiment history is unavailable: {exc}")
            return
        query = self.run_filter.text().strip().casefold()
        filtered = [
            run for run in runs
            if not query or query in " ".join(
                str(run.get(field, "")) for field in ("run_id", "status", "device", "output_dir", "base_model")
            ).casefold()
        ]
        self._fill_table(self.runs_table, filtered, (
            "run_id", "status", "started_at", "device", "output_dir",
        ))
        self._fill_table(self.recent_table, runs[:5], ("run_id", "status", "started_at", "device"))
        self.overview_values[3].setText(str(len(runs)))

    def _select_experiment(self) -> None:
        row = self.runs_table.currentRow()
        if row < 0:
            return
        run_id = self.runs_table.item(row, 0).text()
        self.selected_run_id = run_id
        run = next((item for item in self.registry.list_runs() if item["run_id"] == run_id), None)
        if run is None:
            return
        self.adapter_path.setText(run["output_dir"])
        detail = {key: run.get(key) for key in (
            "run_id", "status", "base_model", "train_data", "validation_data",
            "test_data", "train_sha256", "validation_sha256", "test_sha256",
            "trainer_version", "output_dir", "device", "log_path", "error",
        )}
        try:
            detail["configuration"] = json.loads(run.get("config_json") or "{}")
        except json.JSONDecodeError as exc:
            detail["configuration_error"] = str(exc)
        self.run_details.setPlainText(json.dumps(detail, ensure_ascii=False, indent=2))

    def _open_selected_run(self) -> None:
        row = self.runs_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select an experiment", "Choose a run first.")
            return
        path = Path(self.runs_table.item(row, 4).text())
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.warning(self, "Folder not found", str(path))

    def _load_evaluation_report(self, path: Path) -> None:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.evaluation_output.setPlainText(f"Could not read evaluation report: {exc}")
            return
        if not isinstance(report, dict) or not isinstance(report.get("comparisons"), list):
            self.evaluation_output.setPlainText("Could not read evaluation report: invalid report structure.")
            return
        self.evaluation_path = path
        self._last_evaluation_report = report
        comparisons = report["comparisons"]
        self.evaluation_summary.setText(
            f"{len(comparisons)} held-out examples · deterministic generations · "
            f"no automatic quality score · report: {path}"
        )
        self._fill_table(self.evaluation_table, comparisons, ("record_id", "question"))
        if self.evaluation_table.rowCount():
            self.evaluation_table.selectRow(0)
        else:
            self.evaluation_question.setText("No examples were evaluated.")
            for editor in (self.evaluation_reference, self.evaluation_base, self.evaluation_adapter):
                editor.clear()
        self.evaluation_output.setPlainText(json.dumps(report, ensure_ascii=False, indent=2))

    def _select_evaluation_example(self) -> None:
        row = self.evaluation_table.currentRow()
        report = getattr(self, "_last_evaluation_report", {})
        comparisons = report.get("comparisons", [])
        if row < 0 or row >= len(comparisons):
            return
        item = comparisons[row]
        self.evaluation_question.setText(
            f"{item.get('record_id') or f'Example {row + 1}'} · {item.get('question', '')}"
        )
        self.evaluation_reference.setPlainText(item.get("reference_answer", ""))
        self.evaluation_base.setPlainText(item.get("base_answer", ""))
        self.evaluation_adapter.setPlainText(item.get("adapter_answer", ""))
        reviews = self._load_evaluation_reviews()
        if reviews is None:
            return
        review = reviews.get(str(row), {})
        for key, control in self.review_fields.items():
            value = review.get(key, "Not rated")
            control.setCurrentText(value if value in ("Not rated", "Needs work", "Adequate", "Strong") else "Not rated")
        self.review_notes.setPlainText(review.get("notes", ""))

    def _load_evaluation_reviews(self) -> dict | None:
        if self.evaluation_path is None:
            return {}
        review_path = self.evaluation_path.with_suffix(".review.json")
        if not review_path.is_file():
            return {}
        try:
            data = json.loads(review_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "Could not read manual review", str(exc))
            return None
        if (
            not isinstance(data, dict)
            or data.get("evaluation_report") != str(self.evaluation_path)
            or data.get("test_data_sha256") != self._last_evaluation_report.get("test_data_sha256")
            or not isinstance(data.get("reviews"), dict)
        ):
            QMessageBox.critical(
                self, "Review file does not match",
                "The saved review references a different report or test split and was not loaded.",
            )
            return None
        return data["reviews"]

    def _save_evaluation_review(self) -> None:
        row = self.evaluation_table.currentRow()
        if self.evaluation_path is None or row < 0:
            QMessageBox.information(self, "Select an example", "Choose a held-out example before saving a review.")
            return
        reviews = self._load_evaluation_reviews()
        if reviews is None:
            return
        reviews[str(row)] = {
            **{key: control.currentText() for key, control in self.review_fields.items()},
            "notes": self.review_notes.toPlainText().strip(),
        }
        review_path = self.evaluation_path.with_suffix(".review.json")
        temporary = review_path.with_suffix(f".{new_run_id('review')}.tmp")
        contents = {
            "evaluation_report": str(self.evaluation_path),
            "test_data_sha256": self._last_evaluation_report.get("test_data_sha256"),
            "reviews": reviews,
        }
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(contents, ensure_ascii=False, indent=2) + "\n")
            os.replace(temporary, review_path)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.critical(self, "Could not save manual review", str(exc))
            return
        finally:
            temporary.unlink(missing_ok=True)
        self.set_status(f"MANUAL REVIEW SAVED · {review_path.name}", active=True)

    def _refresh_overview(self) -> None:
        if not hasattr(self, "overview_values"):
            return
        model = inspect_model(self.base_path.text().strip())
        self.overview_values[0].setText(
            f"{'READY' if model.get('available') else 'CHECK PATH'}\n{Path(model['path']).name}"
        )
        data = self.dataset_summary
        if data:
            self.overview_values[1].setText(f"{data['splits']['train']['records']:,} train records")
            self.dataset_health.setText(
                f"READY · {data['splits']['train']['records']:,} training · "
                f"{data['splits']['validation']['records']:,} validation · "
                f"{data['splits']['test']['records']:,} held-out test"
            )
        else:
            self.overview_values[1].setText("SELECT DATA")
        memory = self.hardware.get("memory_total_bytes")
        self.overview_values[2].setText(
            f"{self.hardware.get('machine')} · {memory // 1024**3 if memory else '—'} GB"
        )

    def _refresh_diagnostics(self) -> None:
        if not hasattr(self, "diagnostics"):
            return
        self.hardware = detect_hardware()
        lines = [
            f"Machine: {self.hardware.get('machine')} · {self.hardware.get('platform')}",
            f"Python: {self.hardware.get('python')} · CPU cores: {self.hardware.get('cpu_count')}",
            f"Memory: {self.hardware.get('memory_total_bytes') or 'unavailable'}",
            f"PyTorch: {self.hardware.get('torch_version')} · MPS: {self.hardware.get('mps_available')}",
            f"Transformers: {self.hardware.get('transformers_version')} · PEFT: {self.hardware.get('peft_version')}",
            f"MLX-LM: {self.hardware.get('mlx_lm_version')} · available: {self.hardware.get('mlx_available')}",
            f"Configuration: {self.config_path}",
        ]
        self.diagnostics.setPlainText("\n".join(lines))

    def _fill_table(self, table: QTableWidget, rows: list[dict], keys: tuple[str, ...]) -> None:
        table.setRowCount(len(rows))
        for row_index, data in enumerate(rows):
            for column, key in enumerate(keys):
                value = str(data.get(key, ""))
                if key == "started_at":
                    value = value[:19].replace("T", " ")
                item = QTableWidgetItem(value)
                table.setItem(row_index, column, item)

    _LOG_CAP = 200_000  # chars kept in each GUI log widget

    def _append_log(self, text: str) -> None:
        for attr in ("training_log", "full_log"):
            widget = getattr(self, attr, None)
            if widget is None:
                continue
            widget.appendPlainText(text.rstrip("\n"))
            # bound GUI memory: disk log stays the complete record
            doc = widget.document()
            if doc.characterCount() > self._LOG_CAP:
                cursor = widget.textCursor()
                cursor.movePosition(cursor.MoveOperation.Start)
                cursor.movePosition(cursor.MoveOperation.Down,
                                    cursor.MoveMode.KeepAnchor,
                                    cursor.MoveOperation.Start)
                # trim oldest ~25% by block count via selectAll-from-top
                widget.selectAll()
                # simpler: keep tail by rebuilding from plain text tail
                tail = widget.toPlainText()[-self._LOG_CAP // 2:]
                widget.setPlainText("…[log truncated — full log on disk]…\n" + tail)

    def _refresh_estimate_on_settings(self) -> None:
        for field in self.train_fields.values():
            if hasattr(field, "valueChanged"):
                field.valueChanged.connect(self._update_estimate)

    def _close_process(self) -> None:
        if self._process is None:
            return
        if QMessageBox.question(
            self, "A job is running", "Request a stop and wait for the worker before closing?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.close_when_done = True
        self._stop_process()

    def closeEvent(self, event) -> None:
        if self._process is not None:
            event.ignore()
            self._close_process()
            return
        event.accept()


def parse_evaluation_settings(
    *,
    limit: str,
    max_new_tokens: str,
    do_sample: bool,
    temperature: str,
    top_k: str,
    top_p: str,
    repetition_penalty: str,
    seed: str,
) -> dict:
    try:
        settings = {
            "limit": int(limit),
            "max_new_tokens": int(max_new_tokens),
            "do_sample": bool(do_sample),
            "temperature": float(temperature),
            "top_k": int(top_k),
            "top_p": float(top_p),
            "repetition_penalty": float(repetition_penalty),
            "seed": int(seed),
        }
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Evaluation settings contain an invalid number: {exc}") from exc
    numeric = (
        settings["temperature"], settings["top_p"], settings["repetition_penalty"],
    )
    if not all(math.isfinite(value) for value in numeric):
        raise ValueError("Temperature, top-p, and repetition penalty must be finite numbers.")
    if settings["limit"] < 1:
        raise ValueError("Held-out example count must be positive.")
    if not 1 <= settings["max_new_tokens"] <= 8192:
        raise ValueError("Maximum new tokens must be from 1 to 8,192.")
    if settings["temperature"] <= 0:
        raise ValueError("Temperature must be greater than zero.")
    if settings["top_k"] < 0:
        raise ValueError("Top-k must be zero or greater.")
    if not 0 < settings["top_p"] <= 1:
        raise ValueError("Top-p must be greater than zero and at most one.")
    if settings["repetition_penalty"] <= 0:
        raise ValueError("Repetition penalty must be greater than zero.")
    if settings["seed"] < 0:
        raise ValueError("Sampling seed must be zero or greater.")
    return settings


def parse_args(argv=None):
    default = PROJECT_ROOT / "config_checkpoint_0.json"
    if not default.is_file():
        default = PROJECT_ROOT / "config" / "config.json"
    if not default.is_file():
        default = PROJECT_ROOT / "config.json"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=default, help="Rama JSON profile for model defaults.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        app = QApplication.instance() or QApplication(sys.argv)
        app.setApplicationName("Rama Fine Tuner")
        app.setOrganizationName("Rama")
        window = RamaFineTunerApp(args.config)
        window.show()
        app.exec()
        return 0
    except (OSError, ValueError) as exc:
        print(f"Rama Fine Tuner: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
