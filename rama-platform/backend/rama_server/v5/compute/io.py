"""Bounded tabular input loading for the V5 safe executor.

v1 supports CSV and JSONL (newline-delimited JSON objects) read through the
standard library only — no pandas, no pickle, no formula evaluation. Every
read is bounded: file size, row count, column count, cell size. Path
resolution is the executor's job (this module takes an already-resolved
Path); it never follows URIs or opens sockets itself.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Iterator

MAX_FILE_BYTES = 64 * 1024 * 1024      # 64 MiB hard cap per input
MAX_ROWS = 100_000                     # rows per input
MAX_COLS = 200                         # columns per input
MAX_CELL_CHARS = 8_192                 # per-cell truncation threshold


class InputError(Exception):
    """Malformed/oversized/unsupported input — always a clean rejection."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass
class Table:
    """In-memory tabular data: column names + rows of string cells.

    Values stay strings at this layer; ops coerce numeric columns
    themselves so type inference is part of the *operation's* contract,
    recorded in its output.
    """
    columns: list[str]
    rows: list[list[str]]
    source_format: str
    truncated_cells: int = 0
    row_count: int = field(init=False)

    def __post_init__(self):
        self.row_count = len(self.rows)

    def numeric_columns(self) -> list[str]:
        return [c for c in self.columns if _is_numeric_column(self, c)]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_size(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise InputError("INPUT_NOT_FOUND", f"cannot stat {path}: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise InputError("LIMIT_EXCEEDED",
                         f"{path.name} is {size} bytes > {MAX_FILE_BYTES} cap")
    if size == 0:
        raise InputError("MALFORMED_INPUT", f"{path.name} is empty")


def _truncate(cell: str) -> str:
    return cell if len(cell) <= MAX_CELL_CHARS else cell[:MAX_CELL_CHARS]


def _csv_table(path: Path, delimiter: str) -> Table:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise InputError("INPUT_NOT_FOUND", f"cannot read {path}: {exc}") from exc
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        raise InputError("MALFORMED_INPUT", f"{path.name}: no header row")
    except csv.Error as exc:
        raise InputError("MALFORMED_INPUT", f"{path.name}: {exc}") from exc
    columns = [_truncate(h.strip()) or f"col_{i}"
               for i, h in enumerate(header)]
    if len(columns) > MAX_COLS:
        raise InputError("LIMIT_EXCEEDED",
                         f"{len(columns)} columns > {MAX_COLS} cap")
    rows: list[list[str]] = []
    truncated = 0
    try:
        for row in reader:
            if len(rows) >= MAX_ROWS:
                raise InputError("LIMIT_EXCEEDED",
                                 f"row count exceeds {MAX_ROWS} cap")
            if not row or all(not c.strip() for c in row):
                continue  # skip blank lines
            cells = [_truncate(c) for c in row[:len(columns)]]
            cells += [""] * (len(columns) - len(cells))
            truncated += sum(1 for c in cells if len(c) >= MAX_CELL_CHARS)
            rows.append(cells)
    except csv.Error as exc:
        raise InputError("MALFORMED_INPUT", f"{path.name}: {exc}") from exc
    if not rows:
        raise InputError("MALFORMED_INPUT", f"{path.name}: no data rows")
    return Table(columns=columns, rows=rows,
                 source_format=f"csv{delimiter!r}", truncated_cells=truncated)


def _jsonl_table(path: Path) -> Table:
    columns: list[str] | None = None
    rows: list[list[str]] = []
    truncated = 0
    try:
        with path.open("r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip():
                    continue
                if len(rows) >= MAX_ROWS:
                    raise InputError("LIMIT_EXCEEDED",
                                     f"row count exceeds {MAX_ROWS} cap")
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise InputError(
                        "MALFORMED_INPUT",
                        f"{path.name}:{lineno}: invalid JSON — {exc}") from exc
                if not isinstance(obj, dict):
                    raise InputError(
                        "MALFORMED_INPUT",
                        f"{path.name}:{lineno}: expected JSON object per line")
                if columns is None:
                    columns = list(obj.keys())
                    if len(columns) > MAX_COLS:
                        raise InputError("LIMIT_EXCEEDED",
                                         f"{len(columns)} columns > {MAX_COLS} cap")
                cells = []
                for c in columns:
                    v = obj.get(c, "")
                    s = v if isinstance(v, str) else json.dumps(v, default=str)
                    s = _truncate(s)
                    truncated += int(len(s) >= MAX_CELL_CHARS)
                    cells.append(s)
                rows.append(cells)
    except OSError as exc:
        raise InputError("INPUT_NOT_FOUND", f"cannot read {path}: {exc}") from exc
    if not rows:
        raise InputError("MALFORMED_INPUT", f"{path.name}: no data rows")
    return Table(columns=columns or [], rows=rows,
                 source_format="jsonl", truncated_cells=truncated)


def detect_format(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix in (".jsonl", ".ndjson"):
        return "jsonl"
    if suffix == ".tsv":
        return "tsv"
    if suffix == ".json":
        return "json"   # loaded as jsonl-style? No — see load_table
    raise InputError("UNSUPPORTED_FORMAT",
                     f"{path.name}: unsupported extension {suffix!r} "
                     f"(supported: .csv .tsv .jsonl .ndjson)")


def load_table(path: Path) -> Table:
    """Load a bounded table from a local file. Raises InputError on any
    violation — callers must treat that as a job rejection, not a crash."""
    _check_size(path)
    fmt = detect_format(path)
    if fmt == "csv":
        return _csv_table(path, ",")
    if fmt == "tsv":
        return _csv_table(path, "\t")
    if fmt == "jsonl":
        return _jsonl_table(path)
    raise InputError("UNSUPPORTED_FORMAT",
                     f"{path.name}: .json arrays not supported in v1 — "
                     "use .jsonl (one object per line)")


# ------------------------------------------------------------- type helpers

def _is_numeric_column(table: Table, col: str) -> bool:
    """A column is numeric iff ≥90% of non-empty cells parse as float and at
    least one does. Empty cells don't disqualify; all-empty does."""
    idx = table.columns.index(col)
    seen = parsed = 0
    for row in table.rows:
        cell = row[idx].strip()
        if not cell:
            continue
        seen += 1
        try:
            float(cell)
            parsed += 1
        except ValueError:
            pass
    return seen > 0 and parsed / seen >= 0.9


def column_values(table: Table, col: str,
                  numeric: bool = False) -> tuple[list[Any], int]:
    """Return (values, null_count) for a column. numeric=True yields float
    values with unparseable/empty cells counted as nulls."""
    if col not in table.columns:
        raise InputError("UNKNOWN_COLUMN", f"column {col!r} not in input")
    idx = table.columns.index(col)
    values: list[Any] = []
    nulls = 0
    for row in table.rows:
        cell = row[idx].strip()
        if not cell:
            nulls += 1
            continue
        if numeric:
            try:
                values.append(float(cell))
            except ValueError:
                nulls += 1
        else:
            values.append(cell)
    return values, nulls


def iter_numeric_pairs(table: Table, a: str, b: str) -> Iterator[tuple[float, float]]:
    """Yield aligned (x, y) float pairs, skipping rows where either side is
    missing/unparseable (pairwise-complete observations only)."""
    if a not in table.columns or b not in table.columns:
        raise InputError("UNKNOWN_COLUMN",
                         f"columns {a!r}/{b!r} not both present")
    ia, ib = table.columns.index(a), table.columns.index(b)
    for row in table.rows:
        try:
            yield float(row[ia]), float(row[ib])
        except (ValueError, IndexError):
            continue
