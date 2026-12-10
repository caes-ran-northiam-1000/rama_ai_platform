"""Main application for Maya Data Workbench."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, List, Dict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rashell import AppShell, register_icon
from rashell.app import run
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath

from .loader import RecordLoader
from .quality import QualityEngine


class RecordEditor(QWidget):
    """Editor for a single record in the side panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_record_idx: int | None = None
        self.current_record: Dict[str, Any] | None = None
        self.field_widgets: Dict[str, QWidget] = {}
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Header
        self.header_label = QLabel("No record selected")
        self.header_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(self.header_label)

        # Scrollable form
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        self.form_widget = QWidget()
        self.form_layout = QVBoxLayout(self.form_widget)
        self.form_layout.setContentsMargins(2, 2, 2, 2)
        self.form_layout.setSpacing(10)
        scroll.setWidget(self.form_widget)
        layout.addWidget(scroll, 1)

        # Actions
        actions = QHBoxLayout()
        self.full_record_button = QPushButton("View / Edit Full Record")
        self.full_record_button.clicked.connect(self._open_full_record)
        self.full_record_button.setEnabled(False)
        actions.addWidget(self.full_record_button)

        self.save_button = QPushButton("Save Changes")
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(self._save_changes)
        self.save_button.setEnabled(False)
        actions.addWidget(self.save_button)

        actions.addStretch()
        layout.addLayout(actions)

    def set_record(self, record_idx: int, record: Dict[str, Any]) -> None:
        """Display a record for editing."""
        self.current_record_idx = record_idx
        self.current_record = record.copy()

        self.header_label.setText(f"Record #{record_idx + 1} · {len(record)} fields")
        self._build_form()
        self.full_record_button.setEnabled(True)
        self.save_button.setEnabled(False)

    def _build_form(self) -> None:
        """Build the form based on current record fields."""
        # Clear existing widgets
        for i in reversed(range(self.form_layout.count())):
            item = self.form_layout.takeAt(i)
            if item.widget():
                item.widget().deleteLater()
        self.field_widgets.clear()

        if self.current_record is None:
            self.full_record_button.setEnabled(False)
            return

        # Sort fields: priority fields first, then alphabetically
        priority = ["record_id", "record_type", "question", "answer", "topic", "language"]
        fields = [k for k in priority if k in self.current_record]
        fields.extend(sorted(k for k in self.current_record if k not in priority))

        for field in fields:
            value = self.current_record[field]
            widget = self._create_field_widget(field, value)
            self.field_widgets[field] = widget

            card = QFrame(self.form_widget)
            card.setObjectName("recordFieldCard")
            card.setFrameShape(QFrame.Shape.StyledPanel)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 10)
            card_layout.setSpacing(6)
            field_label = QLabel(field, card)
            field_label.setObjectName("recordFieldLabel")
            field_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card_layout.addWidget(field_label)
            card_layout.addWidget(widget)
            self.form_layout.addWidget(card)

        self.form_layout.addStretch(1)

    def _create_field_widget(self, field: str, value: Any) -> QWidget:
        """Create appropriate widget for a field based on its type."""
        if isinstance(value, bool):
            combo = QComboBox()
            combo.addItems(["True", "False"])
            combo.setCurrentText(str(value))
            combo.currentTextChanged.connect(lambda: self._mark_dirty())
            return combo
        elif isinstance(value, (list, dict)):
            editor = QPlainTextEdit()
            editor.setPlainText(json.dumps(value, ensure_ascii=False, indent=2))
            editor.textChanged.connect(lambda: self._mark_dirty())
            editor.setMaximumHeight(200)
            return editor
        elif isinstance(value, str) and len(str(value)) > 100:
            editor = QPlainTextEdit()
            editor.setPlainText(str(value))
            editor.textChanged.connect(lambda: self._mark_dirty())
            editor.setMaximumHeight(150)
            return editor
        else:
            line_edit = QLineEdit(str(value))
            line_edit.textChanged.connect(lambda: self._mark_dirty())
            return line_edit

    def _mark_dirty(self) -> None:
        """Mark the editor as having unsaved changes."""
        self.save_button.setEnabled(True)

    def _open_full_record(self) -> None:
        if self.current_record_idx is None:
            return

        if self.save_button.isEnabled():
            self._save_changes()

        parent = self.parent()
        while parent and not hasattr(parent, "_show_record_dialog"):
            parent = parent.parent()
        if parent:
            parent._show_record_dialog(self.current_record_idx)

    def _save_changes(self) -> None:
        """Save changes from the form back to the record."""
        if self.current_record is None or self.current_record_idx is None:
            return

        for field, widget in self.field_widgets.items():
            original_value = self.current_record[field]

            if isinstance(widget, QComboBox):
                new_value = widget.currentText() == "True"
            elif isinstance(widget, QPlainTextEdit):
                try:
                    new_value = json.loads(widget.toPlainText())
                except json.JSONDecodeError:
                    new_value = widget.toPlainText()
            elif isinstance(widget, QLineEdit):
                text = widget.text()
                # Try to preserve original type
                if isinstance(original_value, int):
                    try:
                        new_value = int(text)
                    except ValueError:
                        new_value = text
                elif isinstance(original_value, float):
                    try:
                        new_value = float(text)
                    except ValueError:
                        new_value = text
                else:
                    new_value = text
            else:
                new_value = widget.text()

            self.current_record[field] = new_value

        # Emit signal to notify parent to update
        if self.parent():
            parent = self.parent()
            while parent and not hasattr(parent, '_update_record_from_editor'):
                parent = parent.parent()
            if parent and hasattr(parent, '_update_record_from_editor'):
                parent._update_record_from_editor(self.current_record_idx, self.current_record)

        self.save_button.setEnabled(False)


def _register_icons() -> None:
    """Register custom icons for the app."""
    def folder() -> QPainterPath:
        p = QPainterPath()
        p.addRoundedRect(QRectF(4, 4, 16, 14), 2, 2)
        p.moveTo(4, 8); p.lineTo(10, 2); p.lineTo(20, 2); p.lineTo(20, 18); p.lineTo(4, 18); p.closeSubpath()
        return p

    def save() -> QPainterPath:
        p = QPainterPath()
        p.moveTo(5, 4); p.lineTo(5, 20); p.lineTo(19, 20); p.lineTo(19, 10); p.lineTo(13, 4); p.closeSubpath()
        p.moveTo(13, 4); p.lineTo(13, 10); p.lineTo(19, 10)
        return p

    def refresh() -> QPainterPath:
        p = QPainterPath()
        p.addEllipse(QPointF(12, 12), 9, 9)
        p.moveTo(12, 3); p.lineTo(12, 6)
        p.moveTo(12, 18); p.lineTo(12, 21)
        p.moveTo(3, 12); p.lineTo(6, 12)
        p.moveTo(18, 12); p.lineTo(21, 12)
        p.moveTo(5.5, 5.5); p.lineTo(7.7, 7.7)
        p.moveTo(16.3, 16.3); p.lineTo(18.5, 18.5)
        p.moveTo(5.5, 18.5); p.lineTo(7.7, 16.3)
        p.moveTo(16.3, 7.7); p.lineTo(18.5, 5.5)
        p.moveTo(10, 10); p.lineTo(12, 8); p.lineTo(14, 10); p.lineTo(12, 15); p.closeSubpath()
        return p

    for name, fn in (("folder", folder), ("save", save), ("refresh", refresh)):
        register_icon(name, fn)


class RecordsPage(QWidget):
    """Main page for viewing and editing records."""

    PRIORITY_FIELDS = [
        "record_id", "record_type", "question", "answer", "prompt", "response",
        "domain", "topic", "subtopic", "tags", "entities", "language", "language_code"
    ]

    PAGE_SIZE = 100

    def __init__(self, shell: "MayaDataWorkbenchShell"):
        super().__init__()
        self.shell = shell
        self.current_file: Path | None = None
        self.records: List[Dict[str, Any]] = []
        self._fields: List[str] = []
        self._dirty: set = set()
        self._current_page = 0
        self._filtered_indices: List[int] = []
        self.record_editor: RecordEditor | None = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Header with file info
        header = QHBoxLayout()
        self.file_label = QLabel("No file loaded")
        self.file_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        header.addWidget(self.file_label)
        header.addStretch()
        layout.addLayout(header)

        # Actions toolbar
        toolbar = QHBoxLayout()

        self.open_button = QPushButton("Open File")
        self.open_button.setObjectName("primaryButton")
        self.open_button.clicked.connect(self._open_file)
        toolbar.addWidget(self.open_button)

        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._save_file)
        self.save_button.setEnabled(False)
        toolbar.addWidget(self.save_button)

        self.save_as_button = QPushButton("Save As...")
        self.save_as_button.clicked.connect(self._save_as_file)
        self.save_as_button.setEnabled(False)
        toolbar.addWidget(self.save_as_button)

        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(self._reload_file)
        self.reload_button.setEnabled(False)
        toolbar.addWidget(self.reload_button)

        self.validate_button = QPushButton("Validate")
        self.validate_button.clicked.connect(self._validate_records)
        self.validate_button.setEnabled(False)
        toolbar.addWidget(self.validate_button)

        toolbar.addStretch()
        layout.addLayout(toolbar)

        # Search/filter
        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("Filter:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Type to filter records...")
        self.search_input.textChanged.connect(self._filter_records)
        search_layout.addWidget(self.search_input)
        layout.addLayout(search_layout)

        # Records table
        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(self._show_record_dialog_for_cell)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        layout.addWidget(self.table)

        # Pagination controls
        pagination = QHBoxLayout()
        self.prev_button = QPushButton("← Previous")
        self.prev_button.clicked.connect(self._prev_page)
        self.prev_button.setEnabled(False)
        pagination.addWidget(self.prev_button)

        self.page_label = QLabel("Page 1 of 1")
        self.page_label.setStyleSheet("font-weight: bold;")
        pagination.addWidget(self.page_label)

        self.next_button = QPushButton("Next →")
        self.next_button.clicked.connect(self._next_page)
        self.next_button.setEnabled(False)
        pagination.addWidget(self.next_button)

        pagination.addStretch()
        layout.addLayout(pagination)

        # Status bar
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("color: #666;")
        layout.addWidget(self.status_label)

    def _open_file(self) -> None:
        """Open a file and load its records."""
        file_filter = ";;".join([
            "All Supported Files (*.csv *.tsv *.jsonl *.json *.parquet *.xlsx *.xls)",
            "CSV Files (*.csv)",
            "TSV Files (*.tsv)",
            "JSONL Files (*.jsonl)",
            "JSON Files (*.json)",
            "Parquet Files (*.parquet)",
            "Excel Files (*.xlsx *.xls)",
            "All Files (*)",
        ])
        
        path, _ = QFileDialog.getOpenFileName(
            self, "Open File", "", file_filter
        )
        
        if not path:
            return

        try:
            self._load_file(Path(path))
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to load file:\n{str(e)}")

    def _load_file(self, path: Path) -> None:
        """Load records from a file."""
        self.current_file = path
        self.records = RecordLoader.load(path)
        self._current_page = 0
        self._filtered_indices = []
        self._dirty.clear()
        self._populate_table()

        # Clear the record editor
        if self.record_editor:
            self.record_editor.current_record_idx = None
            self.record_editor.current_record = None
            self.record_editor.header_label.setText("No record selected")
            self.record_editor._build_form()
            self.record_editor.save_button.setEnabled(False)

        self.file_label.setText(f"File: {path.name} ({len(self.records)} records)")
        self.save_button.setEnabled(True)
        self.save_as_button.setEnabled(True)
        self.reload_button.setEnabled(True)
        self.validate_button.setEnabled(True)
        self.status_label.setText(f"Loaded {len(self.records)} records from {path.name}")

    def _populate_table(self) -> None:
        """Populate the table with records using field prioritization and pagination."""
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setColumnCount(0)

        if not self.records:
            self._filtered_indices = []
            self._update_pagination()
            self.table.blockSignals(False)
            return

        # Use filtered indices if filter is active, otherwise use all indices
        indices = self._filtered_indices if self._filtered_indices else list(range(len(self.records)))

        # Get all columns from all records with coverage
        coverage = {}
        for idx in indices:
            record = self.records[idx]
            for k in record:
                coverage[k] = coverage.get(k, 0) + 1

        # Prioritize fields, then sort by coverage
        priority = [k for k in self.PRIORITY_FIELDS if k in coverage]
        rest = sorted((k for k in coverage if k not in priority), key=lambda k: (-coverage[k], k))
        self._fields = priority + rest

        self.table.setColumnCount(len(self._fields))
        self.table.setHorizontalHeaderLabels(self._fields)

        # Calculate page boundaries
        start_idx = self._current_page * self.PAGE_SIZE
        end_idx = min(start_idx + self.PAGE_SIZE, len(indices))
        page_indices = indices[start_idx:end_idx]

        # Populate rows for current page
        for display_row, record_idx in enumerate(page_indices):
            record = self.records[record_idx]
            self.table.insertRow(display_row)
            for col_idx, column in enumerate(self._fields):
                value = record.get(column, "")
                # Store the actual record index in UserRole
                item = self._create_cell(display_row, col_idx, column, value, record_idx)
                self.table.setItem(display_row, col_idx, item)

        # Set column widths
        for col_idx, column in enumerate(self._fields):
            width = 240 if column in ("answer", "response", "tldr_summary", "question",
                                     "question_variants", "section_headings",
                                     "related_record_ids", "entities", "tags") else 130
            self.table.setColumnWidth(col_idx, width)

        self._update_pagination()
        self.table.blockSignals(False)

    def _create_cell(self, display_row: int, col_idx: int, column: str, value: Any, record_idx: int) -> QTableWidgetItem:
        """Create a table cell with proper formatting and record index."""
        if isinstance(value, (list, dict)):
            display = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        else:
            display = "" if value is None else str(value)

        item = QTableWidgetItem(display)
        item.setData(Qt.ItemDataRole.UserRole, (record_idx, column))
        return item

    def _update_pagination(self) -> None:
        """Update pagination controls and labels."""
        indices = self._filtered_indices if self._filtered_indices else list(range(len(self.records)))
        total_pages = max(1, (len(indices) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)

        # Ensure current page is valid
        if self._current_page >= total_pages:
            self._current_page = max(0, total_pages - 1)

        self.page_label.setText(f"Page {self._current_page + 1} of {total_pages} ({len(indices)} records)")
        self.prev_button.setEnabled(self._current_page > 0)
        self.next_button.setEnabled(self._current_page < total_pages - 1)

    def _prev_page(self) -> None:
        """Go to previous page."""
        if self._current_page > 0:
            self._current_page -= 1
            self._populate_table()

    def _next_page(self) -> None:
        """Go to next page."""
        indices = self._filtered_indices if self._filtered_indices else list(range(len(self.records)))
        total_pages = max(1, (len(indices) + self.PAGE_SIZE - 1) // self.PAGE_SIZE)
        if self._current_page < total_pages - 1:
            self._current_page += 1
            self._populate_table()

    def _filter_records(self, text: str) -> None:
        """Filter records based on search text."""
        if not text:
            self._filtered_indices = []
            self._current_page = 0
            self._populate_table()
            self.status_label.setText(f"Showing all {len(self.records)} records")
            return

        if not self.records:
            return

        text = text.lower()
        self._filtered_indices = []

        for idx, record in enumerate(self.records):
            record_text = " ".join(str(v) for v in record.values()).lower()
            if text in record_text:
                self._filtered_indices.append(idx)

        self._current_page = 0
        self._populate_table()
        self.status_label.setText(f"Showing {len(self._filtered_indices)} of {len(self.records)} records")

    def _save_file(self) -> None:
        """Save records to the current file."""
        if not self.current_file:
            return

        try:
            RecordLoader.save(self.current_file, self.records)
            self.status_label.setText(f"Saved {len(self.records)} records to {self.current_file.name}")
            QMessageBox.information(self, "Success", f"Saved {len(self.records)} records to {self.current_file.name}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save file:\n{str(e)}")

    def _save_as_file(self) -> None:
        """Save records to a new file."""
        if not self.current_file:
            QMessageBox.warning(self, "Warning", "No file loaded")
            return

        file_filter = ";;".join([
            "CSV Files (*.csv)",
            "TSV Files (*.tsv)",
            "JSONL Files (*.jsonl)",
            "JSON Files (*.json)",
            "Parquet Files (*.parquet)",
            "Excel Files (*.xlsx)",
            "All Files (*)",
        ])

        path, _ = QFileDialog.getSaveFileName(
            self, "Save As", str(self.current_file), file_filter
        )

        if not path:
            return

        try:
            RecordLoader.save(Path(path), self.records)
            self.current_file = Path(path)
            self.file_label.setText(f"File: {path.name} ({len(self.records)} records)")
            self.status_label.setText(f"Saved {len(self.records)} records to {path.name}")
            QMessageBox.information(self, "Success", f"Saved {len(self.records)} records to {path.name}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save file:\n{str(e)}")

    def _reload_file(self) -> None:
        """Reload the current file."""
        if not self.current_file:
            return

        try:
            self._load_file(self.current_file)
            self.status_label.setText(f"Reloaded {len(self.records)} records from {self.current_file.name}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to reload file:\n{str(e)}")

    def _show_record_dialog_for_cell(self, display_row: int, col: int) -> None:
        item = self.table.item(display_row, col)
        if not item:
            return
        record_idx, _ = item.data(Qt.ItemDataRole.UserRole)
        self._show_record_dialog(record_idx)

    def _show_record_dialog(self, record_idx: int) -> None:
        """Show and edit every field in a record, including fields not in the table."""
        if not 0 <= record_idx < len(self.records):
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"Record #{record_idx + 1} — Full content")
        dialog.setMinimumSize(640, 520)
        layout = QVBoxLayout(dialog)
        description = QLabel("This editor contains only the selected record. "
                             "Edit its JSON fields and save to apply the changes.")
        description.setWordWrap(True)
        layout.addWidget(description)
        editor = QPlainTextEdit(dialog)
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        editor.setPlainText(json.dumps(
            self.records[record_idx], ensure_ascii=False, indent=2, default=str
        ))
        layout.addWidget(editor, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        def save_record() -> None:
            try:
                updated_record = json.loads(editor.toPlainText())
                if not isinstance(updated_record, dict):
                    raise ValueError("A record must be a JSON object.")
            except (json.JSONDecodeError, ValueError) as error:
                QMessageBox.critical(
                    dialog, "Invalid Record", f"Could not save this record:\n{error}"
                )
                return

            self._update_record_from_editor(record_idx, updated_record)
            dialog.accept()

        buttons.accepted.connect(save_record)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _validate_records(self) -> None:
        """Validate records using the quality engine."""
        if not self.records:
            QMessageBox.information(self, "Validation", "No records to validate")
            return

        try:
            engine = QualityEngine()
            report = engine.validate(self.records)

            # Show validation report
            msg = f"""
Quality Score: {report['score']}/100

Dimensions:
"""
            for dim, score in report['dimensions'].items():
                msg += f"  {dim}: {score}\n"

            msg += f"\nTotal Records: {report['records']}"
            msg += f"\nIssues Found: {len(report['issues'])}"
            msg += f"\nDuplicate IDs: {len(report['duplicate_ids'])}"
            msg += f"\nDuplicate Content: {report['duplicate_content_count']}"

            if report['issues']:
                msg += "\n\nFirst 5 issues:\n"
                for issue in report['issues'][:5]:
                    msg += f"  - {issue['code']}: {issue['message']}\n"

            QMessageBox.information(self, "Validation Report", msg)
            self.status_label.setText(f"Validation complete: Score {report['score']}/100")

        except Exception as e:
            QMessageBox.critical(self, "Validation Error", f"Failed to validate:\n{str(e)}")

    def create_side_panel(self) -> QWidget:
        """Create the side panel for record editing."""
        self.record_editor = RecordEditor(self)
        return self.record_editor

    def _on_selection_changed(self) -> None:
        """Handle table selection change to show record in side panel."""
        selected = self.table.selectedItems()
        if not selected or not self.record_editor:
            return

        # Get the first selected item
        item = selected[0]
        record_idx, _ = item.data(Qt.ItemDataRole.UserRole)

        if record_idx < len(self.records):
            self.record_editor.set_record(record_idx, self.records[record_idx])

    def _update_record_from_editor(self, record_idx: int, updated_record: Dict[str, Any]) -> None:
        """Update a record from the side panel editor."""
        if record_idx < len(self.records):
            self.records[record_idx] = updated_record.copy()
            self._dirty.add(record_idx)
            query = self.search_input.text().strip().lower()
            if query:
                self._filtered_indices = [
                    index for index, record in enumerate(self.records)
                    if query in " ".join(str(value) for value in record.values()).lower()
                ]
            else:
                self._filtered_indices = []
            self._populate_table()
            if self.record_editor and self.record_editor.current_record_idx == record_idx:
                self.record_editor.set_record(record_idx, self.records[record_idx])
            self.status_label.setText(f"Updated record {record_idx + 1}")


class MayaDataWorkbenchShell(AppShell):
    """Main shell for Maya Data Workbench."""

    app_name = "Maya Data Workbench"
    org = "MayaDataWorkbench"
    workspace_tabs = ()  # No workspace tabs needed

    # Enable side panel by default
    defaults = {
        "theme": "daylight",
        "drawer_expanded": True,
        "drawer_width": 280,
        "side_panel_expanded": True,
        "side_panel_width": 400,
        "side_panel_visible": True,
    }

    def build_main_page(self) -> QWidget:
        """Build the main page."""
        return self._ensure_records_page()

    def build_drawer_body(self) -> QWidget | None:
        """Build the right side panel for record editing."""
        return self._ensure_records_page().create_side_panel()

    def _ensure_records_page(self) -> RecordsPage:
        """Create the shared records page before either shell surface needs it."""
        if not hasattr(self, "records_page"):
            self.records_page = RecordsPage(self)
        return self.records_page


def main() -> None:
    """Main entry point."""
    _register_icons()
    return run(MayaDataWorkbenchShell)


if __name__ == "__main__":
    main()
