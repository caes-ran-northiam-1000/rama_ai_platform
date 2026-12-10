# Maya Data Workbench

A PySide6 GUI application to view, edit, and analyze records from various file formats.

## Features

- **Multiple Format Support**: CSV, TSV, JSONL, JSON, Parquet, Excel (.xlsx, .xls)
- **Advanced Table View**: 
  - Field prioritization (important fields shown first)
  - Smart column ordering based on coverage
  - Select a record to view and edit each field in the right panel
  - Double-click a record to view and edit its complete JSON content
- **Record Editing**: Add or amend fields from the full-record editor; malformed JSON is rejected
- **Search/Filter**: Real-time text filtering across all record fields
- **Quality Validation**: 
  - Heuristic quality scoring
  - Duplicate detection
  - Missing field detection
  - Training readiness checks
- **Edit**: Edit fields in the right panel or open the full-record editor by double-clicking a table row
- **Save**: Save changes back to the original file or export to a different format
- **Built with Rashell**: Uses the Rashell themed desktop shell

## Installation

```bash
cd maya_data_workbench
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -e .
```

## Usage

```bash
maya-data-workbench
```

Or run directly:

```bash
python -m maya_data_workbench.app
```

## Supported Formats

- `.csv` - Comma-separated values
- `.tsv` - Tab-separated values
- `.jsonl` - JSON Lines (one JSON object per line)
- `.json` - JSON array or object
- `.parquet` - Apache Parquet
- `.xlsx` - Excel (modern)
- `.xls` - Excel (legacy)

## Dependencies

- PySide6 (GUI framework)
- pandas (data handling)
- pyarrow (Parquet support)
- openpyxl (Excel support)
- rashell (desktop shell)
