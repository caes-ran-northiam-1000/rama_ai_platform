"""Active Rama SFT TSV schema and flexible input validation."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .sft_schema import (
    REMOVED_METADATA_FIELDS,
    SFT_FIELDS,
    normalize_sft_record,
    validate_sft_record,
)

FIELDS = SFT_FIELDS
OUTPUT_FIELDS = tuple("target" if field == "output" else field for field in FIELDS)
LEGACY_HEADERS = (FIELDS,)


def is_rama_header(fields: Iterable[str]) -> bool:
    """Return whether fields are the canonical 11-column header in order."""
    header = tuple(str(field).strip().casefold() for field in fields)
    return header in {tuple(field.casefold() for field in FIELDS)}


def is_rama_header_field_set(fields: Iterable[str]) -> bool:
    """Return whether fields contain all canonical columns, in any order."""
    header = {str(field).strip().casefold() for field in fields}
    return len(header) == len(FIELDS) and header == {field.casefold() for field in FIELDS}


@dataclass
class ValidationReport:
    rows: list[dict]
    errors: list[str]
    warnings: list[str]

    @property
    def valid(self) -> bool:
        return not self.errors


def _nil(value: str | None) -> str | None:
    value = (value or "").strip()
    return None if value.casefold() in {"", "nil", "null", "none", "nan", "n/a", "na"} else value


def validate_tsv(path: str | Path) -> ValidationReport:
    """Validate a TSV with input/output and an optional aggregated extra_data column.

    Old Rama headers remain usable as migration input. The 11 standard fields
    are returned unchanged; non-retired source columns are grouped under the
    optional extra_data text extension.
    """
    path = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    rows: list[dict] = []
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        return ValidationReport([], [f"Cannot read {path}: {exc}"], [])

    with handle:
        physical = [row for row in csv.reader(handle, delimiter="\t")
                    if row and any(cell.strip() for cell in row)]
    if not physical:
        return ValidationReport([], ["Dataset has no data rows."], [])

    header = [cell.strip() for cell in physical[0]]
    normalized = [cell.casefold() for cell in header]
    has_header = (
        {"input", "output"}.issubset(normalized)
        or {"input", "target"}.issubset(normalized)
        or {"question", "answer"}.issubset(normalized)
    )
    if has_header:
        if any(not name for name in header):
            return ValidationReport([], ["Every TSV header column must have a name."], [])
        if len(normalized) != len(set(normalized)):
            return ValidationReport([], ["TSV header column names must be unique."], [])
        data_rows = physical[1:]
        start_line = 2
        input_name = "input" if "input" in normalized else "question"
        output_name = "output" if "output" in normalized else "target" if "target" in normalized else "answer"
        if is_rama_header(header):
            warnings.append("Canonical Rama SFT v2 header detected.")
        elif len(header) > len(FIELDS):
            warnings.append("Additional non-retired columns are grouped into the extra_data text extension.")
    else:
        if len(physical[0]) != 2:
            return ValidationReport([], ["Headerless TSV input must have exactly two columns: input and output."], [])
        header = ["input", "output"]
        normalized = header[:]
        data_rows = physical
        start_line = 1
        input_name, output_name = "input", "output"
        warnings.append("Headerless two-column input/output TSV detected.")

    removed = set(REMOVED_METADATA_FIELDS) | {"quality_score", "license", "thinker", "thinkers"}
    canonical = set(FIELDS)
    seen_record_ids: dict[str, int] = {}
    for line_number, cells in enumerate(data_rows, start=start_line):
        if len(cells) > len(header):
            errors.append(f"Row {line_number}: found {len(cells)} cells, expected no more than {len(header)}.")
            continue
        cells = cells + [""] * (len(header) - len(cells))
        source = dict(zip(normalized, cells))
        input_value = source.get(input_name, "")
        output_value = source.get(output_name, "")
        if not input_value.strip() or not output_value.strip():
            errors.append(f"Row {line_number}: input and output must both be non-empty.")
            continue
        record = {field: None for field in FIELDS}
        record["input"], record["output"] = input_value, output_value
        for field in FIELDS:
            if field in source and field not in {"input", "output"}:
                record[field] = _nil(source[field])
        if record["task_operation"] is None:
            record["task_operation"] = _nil(source.get("task_type"))
        if (record["quality_metric_status"] or "").casefold() in {"unreviewed", "model_reviewed", "human_reviewed"}:
            record["quality_metric_status"] = None
        if record["tags"] is None and "thinkers" in source:
            record["tags"] = _nil(source.get("thinkers"))
        if record["split"] is None:
            raw_split = source.get("split", "").strip().casefold()
            record["split"] = None if raw_split in {"nil", "null", "none"} else "train"
        if record["language"] is None:
            raw_language = source.get("language", "").strip().casefold()
            record["language"] = None if raw_language in {"nil", "null", "none"} else "en"

        for index, (field, value) in enumerate(zip(normalized, cells)):
            if (field in canonical or field in removed or field in {input_name, output_name, "task_type"}
                    or field in {"thinker", "thinkers"} or field.startswith("_rama_")):
                continue
            original_name = header[index]
            record[original_name] = value if value != "" else None

        record = normalize_sft_record(record)
        for error in validate_sft_record(record):
            errors.append(f"Row {line_number}: {error}.")
        record_id = record.get("record_id")
        if isinstance(record_id, str) and record_id:
            if record_id in seen_record_ids:
                errors.append(f"Row {line_number}: duplicate record_id {record_id!r} (first at row {seen_record_ids[record_id]}).")
            else:
                seen_record_ids[record_id] = line_number
        rows.append(record)

    if not rows and not errors:
        errors.append("Dataset has no data rows.")
    return ValidationReport(rows, errors, warnings)


def require_valid(path: str | Path) -> ValidationReport:
    report = validate_tsv(path)
    if report.errors:
        raise ValueError("\n".join(report.errors))
    return report
