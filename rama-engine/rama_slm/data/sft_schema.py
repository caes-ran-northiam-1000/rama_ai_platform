"""The active Rama i01 record schema and validation helpers."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

SFT_SCHEMA_VERSION = "rama.sft.v2"
SPLITS = {"train", "validation", "test"}
QUALITY_RATINGS = {"best", "good", "partial", "nope"}
REMOVED_METADATA_FIELDS = {
    "quality_metric", "quality_score", "license", "reasoning_approaches", "domain_lenses",
    "represented_stance", "difficulty", "source_id", "source_type", "quotation_type",
    "source_title", "subtopic", "thinker", "thinkers",
}

# These are the standard Rama fields. Non-retired source columns are normalized
# into the optional ``extra_data`` text extension for training context.
SFT_FIELDS = (
    "input", "output", "schema_version", "record_id", "split", "language",
    "topic", "task_operation", "quality_metric_status", "tags", "source_location",
)
REQUIRED_FIELDS = {"input", "output"}
OPTIONAL_STRING_FIELDS = {
    "schema_version", "record_id", "language", "topic", "task_operation",
    "quality_metric_status", "tags", "source_location",
}


def _missing(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip().casefold() in {"", "nil", "null", "none"})


def _empty_extension(value) -> bool:
    return _missing(value) or (isinstance(value, (dict, list)) and not value)


def _extension_text(value) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def normalize_sft_record(record: object) -> object:
    """Apply Rama defaults and group non-retired extension values under extra_data."""
    if not isinstance(record, dict):
        return record
    normalized = dict(record)
    if "task_operation" not in normalized or _missing(normalized.get("task_operation")):
        if "task_type" in normalized:
            normalized["task_operation"] = normalized.get("task_type")
    if "tags" not in normalized or _missing(normalized.get("tags")):
        for alias in ("thinkers", "thinker"):
            if alias in normalized and not _missing(normalized.get(alias)):
                normalized["tags"] = normalized[alias]
                break
    for alias in ("task_type", "thinkers", "thinker"):
        normalized.pop(alias, None)
    for field in SFT_FIELDS:
        normalized.setdefault(field, None)
    normalized["input"] = "" if _missing(normalized["input"]) else normalized["input"]
    normalized["output"] = "" if _missing(normalized["output"]) else normalized["output"]
    for field in OPTIONAL_STRING_FIELDS:
        if _missing(normalized[field]):
            normalized[field] = None
    for field, value in tuple(normalized.items()):
        if field not in SFT_FIELDS and _missing(value):
            normalized[field] = None
        elif field not in SFT_FIELDS and not isinstance(value, str):
            if isinstance(value, (dict, list)):
                normalized[field] = json.dumps(value, ensure_ascii=False, sort_keys=True)
            elif isinstance(value, (int, float, bool)):
                normalized[field] = str(value)
            else:
                normalized[field] = str(value)
    if "split" not in record:
        normalized["split"] = "train"
    elif _missing(normalized["split"]):
        normalized["split"] = None
    if "language" not in record:
        normalized["language"] = "en"
    elif _missing(normalized["language"]):
        normalized["language"] = None

    existing_extra_data = normalized.pop("extra_data", None)
    extra_parts = []
    if not _empty_extension(existing_extra_data):
        if isinstance(existing_extra_data, dict):
            extra_parts.extend(
                f"{name}: {_extension_text(value)}"
                for name, value in existing_extra_data.items()
                if not _empty_extension(value)
            )
        elif isinstance(existing_extra_data, list):
            extra_parts.extend(
                _extension_text(value) for value in existing_extra_data
                if not _empty_extension(value)
            )
        else:
            extra_parts.append(str(existing_extra_data).strip())

    primary_names = {field.casefold() for field in SFT_FIELDS}
    for field, value in tuple(normalized.items()):
        field_key = field.casefold() if isinstance(field, str) else ""
        if (field_key in primary_names or field_key in REMOVED_METADATA_FIELDS
                or field_key.startswith("_rama_")):
            continue
        if _empty_extension(value):
            normalized.pop(field, None)
            continue
        extra_parts.append(f"{field}: {_extension_text(value)}")
        normalized.pop(field, None)
    if extra_parts:
        normalized["extra_data"] = "\n".join(extra_parts)
    elif "extra_data" in record:
        normalized["extra_data"] = None
    return normalized


def validate_sft_record(record: object, *, training_ready: bool = True) -> list[str]:
    """Validate the 11 standard fields and any text-only extension fields."""
    record = normalize_sft_record(record)
    errors: list[str] = []
    if not isinstance(record, dict):
        return ["record must be a JSON object"]
    extra = set(record) - set(SFT_FIELDS)
    retired = {field for field in extra if isinstance(field, str) and field.casefold() in REMOVED_METADATA_FIELDS}
    if retired:
        errors.append("retired fields: " + ", ".join(sorted(retired)))
    for field in extra - REMOVED_METADATA_FIELDS:
        value = record[field]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f"extension field {field!r} must be null or non-empty text")
    for field in REQUIRED_FIELDS:
        if not isinstance(record.get(field), str) or not record.get(field, "").strip():
            errors.append(f"{field} must be a non-empty string")
    if record.get("schema_version") not in (None, SFT_SCHEMA_VERSION):
        errors.append(f"schema_version must be null or {SFT_SCHEMA_VERSION!r}")
    record_id = record.get("record_id")
    if record_id is not None and (not isinstance(record_id, str) or not record_id.strip()):
        errors.append("record_id must be null or a non-empty string")
    split = record.get("split")
    if split is not None and (not isinstance(split, str) or split not in SPLITS):
        errors.append("split must be null, train, validation, or test")
    language = record.get("language")
    if language is not None and (not isinstance(language, str) or not language.strip()):
        errors.append("language must be null or a non-empty string")
    status = record.get("quality_metric_status")
    if status is not None and (not isinstance(status, str) or status not in QUALITY_RATINGS):
        errors.append("quality_metric_status must be null, best, good, partial, or nope")
    for field in OPTIONAL_STRING_FIELDS - {"schema_version", "record_id", "quality_metric_status"}:
        value = record.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            errors.append(f"{field} must be null or a non-empty string")
    return errors


def validate_sft_jsonl(path: str | Path, *, expected_split: str | None = None,
                        training_ready: bool = True,
                        seen_record_ids: set[str] | None = None) -> dict:
    """Stream-validate JSONL and return counts without loading it all."""
    path = Path(path)
    if expected_split is not None and expected_split not in SPLITS:
        raise ValueError(f"Unsupported expected split {expected_split!r}.")
    counts = Counter()
    seen = seen_record_ids if seen_record_ids is not None else set()
    errors: list[str] = []
    try:
        handle = path.open("r", encoding="utf-8")
    except OSError as exc:
        return {"valid": False, "records": 0, "errors": [f"Cannot read {path}: {exc}"], "counts": {}}
    with handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            counts["records"] += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"Line {line_number}: invalid JSON: {exc.msg}.")
                continue
            normalized_record = normalize_sft_record(record)
            for error in validate_sft_record(normalized_record, training_ready=training_ready):
                errors.append(f"Line {line_number}: {error}.")
            if not isinstance(normalized_record, dict):
                continue
            record_id = normalized_record.get("record_id")
            if isinstance(record_id, str):
                if record_id in seen:
                    errors.append(f"Line {line_number}: duplicate record_id {record_id!r}.")
                seen.add(record_id)
            split = normalized_record.get("split")
            if isinstance(split, str) and split in SPLITS:
                counts[f"split_{split}"] += 1
            if expected_split and split not in (None, expected_split):
                errors.append(f"Line {line_number}: expected split {expected_split!r}, found {split!r}.")
            status = normalized_record.get("quality_metric_status")
            counts[f"status_{status or 'Nil'}"] += 1
    if counts["records"] == 0:
        errors.append("File has no records.")
    return {"valid": not errors, "records": counts["records"],
            "counts": dict(counts), "errors": errors}
