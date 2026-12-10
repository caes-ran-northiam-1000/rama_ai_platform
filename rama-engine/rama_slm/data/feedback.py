"""Append-only local feedback storage and safe legacy migration."""
from __future__ import annotations

import csv
import json
import shutil
import sys
import uuid
from pathlib import Path

# Corrected answers are intentionally unbounded; the csv module's default
# 128 KiB field limit would break reads on large corrections.
csv.field_size_limit(sys.maxsize)

from .feedback_lock import exclusive_feedback_file

FEEDBACK_FIELDS = (
    "record_type", "feedback_id", "feedback_type", "question", "original_answer",
    "correct_answer", "context", "messages", "language", "topic", "tags",
    "source_location", "rating", "feedback_category", "error-category",
    "user_comment", "master_rating", "review_type", "original_rating",
    "corrected_rating", "timestamp", "user_id", "username",
)
RATING_VALUES = {"", "0", "1", "2", "3", "4", "5"}
FEEDBACK_CATEGORIES = {"", "complete", "perfect", "true", "not_true", "in_complete", "false"}
ERROR_CATEGORIES = {
    "", "no-error", "generation_err", "retrieval_error", "knowledge_error",
    "context_error", "citation_error", "unknown_",
}
MASTER_RATINGS = {"", "0", "1"}
MAX_FIELD_CHARS = 1_000_000

LEGACY_SCHEMA0_FIELDS = {
    "record_type", "record_id", "question", "answer", "context", "messages",
    "language", "topic", "tags", "source_location",
}


def _blank_row() -> dict[str, str]:
    return dict.fromkeys(FEEDBACK_FIELDS, "")


def _json_field(value: object, field: str, expected_type: type) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{field} must contain valid JSON.") from exc
    else:
        parsed = value
    if not isinstance(parsed, expected_type):
        label = "a JSON array" if expected_type is list else "a JSON array or object"
        raise ValueError(f"{field} must be {label}.")
    return json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))


def _validate_row(row: dict[str, str], row_number: int | None = None) -> None:
    prefix = f"Feedback TSV row {row_number}" if row_number is not None else "Feedback record"
    if set(row) != set(FEEDBACK_FIELDS):
        raise ValueError(f"{prefix} must contain exactly the official fields.")
    for field, value in row.items():
        if not isinstance(value, str):
            raise ValueError(f"{prefix} field {field} must be text or null.")
        if len(value) > MAX_FIELD_CHARS:
            raise ValueError(f"{prefix} field {field} exceeds the local size limit.")
    if not row["feedback_id"].strip():
        raise ValueError(f"{prefix} requires a feedback_id.")
    if row["rating"] not in RATING_VALUES:
        raise ValueError(f"{prefix} rating must be an integer from 0 to 5, or empty.")
    if row["feedback_category"] not in FEEDBACK_CATEGORIES:
        raise ValueError(f"{prefix} feedback_category is not a supported value.")
    if row["error-category"] not in ERROR_CATEGORIES:
        raise ValueError(f"{prefix} error-category is not a supported value.")
    if row["master_rating"] not in MASTER_RATINGS:
        raise ValueError(f"{prefix} master_rating must be 0, 1, or empty.")
    for rating_field in ("original_rating", "corrected_rating"):
        if row.get(rating_field, "") not in RATING_VALUES:
            raise ValueError(f"{prefix} {rating_field} must be an integer from 0 to 5, or empty.")
    for field, expected in (("messages", (list, dict)), ("tags", (list,))):
        if row[field]:
            try:
                value = json.loads(row[field])
            except json.JSONDecodeError as exc:
                raise ValueError(f"{prefix} {field} must contain valid JSON.") from exc
            if not isinstance(value, expected):
                raise ValueError(f"{prefix} {field} has an invalid JSON type.")


def _backup_path(path: Path) -> Path:
    candidate = path.with_suffix(path.suffix + ".bak")
    suffix = 1
    while candidate.exists():
        candidate = path.with_suffix(path.suffix + f".bak.{suffix}")
        suffix += 1
    return candidate


def _migrate_row(raw: dict[str, str], legacy_schema0: bool) -> dict[str, str]:
    row = _blank_row()
    old_id = str(raw.get("record_id") or "").strip()
    row.update({
        "record_type": "answer.feedback",
        "feedback_id": old_id or f"feedback_{uuid.uuid4().hex}",
        "feedback_type": "correction" if legacy_schema0 else "evaluation",
        "question": str(raw.get("question") or raw.get("input") or ""),
        "correct_answer": str(raw.get("answer") or raw.get("output") or raw.get("target") or ""),
        "context": str(raw.get("context") or ""),
        "language": str(raw.get("language") or ""),
        "topic": str(raw.get("topic") or ""),
        "source_location": str(raw.get("source_location") or ""),
    })
    tags = raw.get("tags")
    if tags:
        try:
            decoded_tags = json.loads(tags)
        except (json.JSONDecodeError, TypeError):
            decoded_tags = [str(tags)]
        if not isinstance(decoded_tags, list):
            decoded_tags = [str(tags)]
        row["tags"] = json.dumps(decoded_tags, ensure_ascii=False, separators=(",", ":"))
    messages = raw.get("messages")
    if messages:
        try:
            row["messages"] = _json_field(messages, "messages", (list, dict))
        except ValueError:
            row["messages"] = json.dumps([{"legacy_messages": messages}], ensure_ascii=False)
    known_fields = LEGACY_SCHEMA0_FIELDS | {"input", "output", "target", "quality_metric_status"}
    extra_fields = {
        key: value for key, value in raw.items()
        if key not in known_fields and value not in (None, "")
    }
    if extra_fields:
        legacy_context = json.dumps({"legacy_fields": extra_fields}, ensure_ascii=False)
        row["context"] = "\n".join(value for value in (row["context"], legacy_context) if value)
    return row


def _read_jsonl_rows(path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Feedback JSONL line {line_number} is not valid JSON: {path}") from exc
            if not isinstance(rec, dict):
                raise ValueError(f"Feedback JSONL line {line_number} is not an object: {path}")
            row = {field: str(rec.get(field) or "") for field in FEEDBACK_FIELDS}
            for field in ("messages", "tags"):
                value = rec.get(field)
                if isinstance(value, (list, dict)):
                    row[field] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            _validate_row(row, line_number)
            if row["feedback_id"] in seen_ids:
                raise ValueError(f"Feedback JSONL contains duplicate feedback_id values: {path}")
            seen_ids.add(row["feedback_id"])
            rows.append(row)
    return rows


def _read_rows(path: Path) -> tuple[list[dict[str, str]], bool]:
    if not path.exists() or path.stat().st_size == 0:
        return [], False
    if path.suffix == ".jsonl":
        return _read_jsonl_rows(path), False
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        fields = list(reader.fieldnames or ())
        if not fields:
            raise ValueError(f"Feedback TSV has no header: {path}")
        official = set(fields) == set(FEEDBACK_FIELDS) and len(fields) == len(FEEDBACK_FIELDS)
        legacy_schema0 = LEGACY_SCHEMA0_FIELDS.issubset(fields)
        legacy_input_output = {"input", "output"}.issubset(fields)
        if not official and not legacy_schema0 and not legacy_input_output:
            raise ValueError(f"Feedback TSV uses an unsupported schema: {path}")
        rows: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for line_number, raw in enumerate(reader, start=2):
            if None in raw:
                raise ValueError(f"Feedback TSV row {line_number} has extra columns.")
            if official:
                row = {field: str(raw.get(field) or "") for field in FEEDBACK_FIELDS}
                _validate_row(row, line_number)
            else:
                row = _migrate_row(raw, legacy_schema0)
                while row["feedback_id"] in seen_ids:
                    row["feedback_id"] = f"feedback_{uuid.uuid4().hex}"
                _validate_row(row, line_number)
                seen_ids.add(row["feedback_id"])
            rows.append(row)
    if official:
        ids = [row["feedback_id"] for row in rows if row["feedback_id"]]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Feedback TSV contains duplicate feedback_id values: {path}")
        return rows, False
    return rows, True


def _write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        if path.suffix == ".jsonl":
            with temporary.open("w", encoding="utf-8") as handle:
                for row in rows:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        else:
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=FEEDBACK_FIELDS, delimiter="\t",
                    lineterminator="\n", extrasaction="raise",
                )
                writer.writeheader()
                writer.writerows(rows)
        temporary.chmod(0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_feedback_file(path: str | Path) -> None:
    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, migrated = _read_rows(feedback_path)
        if migrated:
            backup = _backup_path(feedback_path)
            shutil.copy2(feedback_path, backup)
            _write_rows(feedback_path, rows)
        elif not feedback_path.exists() or feedback_path.stat().st_size == 0:
            _write_rows(feedback_path, rows)


def read_feedback_file(path: str | Path) -> list[dict[str, str]]:
    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, migrated = _read_rows(feedback_path)
        if migrated:
            shutil.copy2(feedback_path, _backup_path(feedback_path))
            _write_rows(feedback_path, rows)
        elif not feedback_path.exists() or feedback_path.stat().st_size == 0:
            _write_rows(feedback_path, rows)
        return rows


def append_feedback(
    path: str | Path,
    *,
    question: str = "",
    original_answer: str = "",
    correct_answer: str = "",
    feedback_type: str = "correction",
    context: str = "",
    messages: object = None,
    language: str = "",
    topic: str = "",
    tags: object = None,
    source_location: str = "",
    rating: int | str | None = None,
    feedback_category: str = "",
    error_category: str = "",
    user_comment: str = "",
    master_rating: int | str | None = None,
    review_type: str = "",
    original_rating: int | str | None = None,
    corrected_rating: int | str | None = None,
    user_id: str = "",
    username: str = "",
    timestamp: str = "",
) -> dict:
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Feedback requires the original question.")
    text_values = (question, original_answer, correct_answer, feedback_type, context,
                   language, topic, source_location, feedback_category, error_category, user_comment)
    if any(not isinstance(value, str) for value in text_values):
        raise ValueError("Feedback text and metadata fields must be strings.")
    row = _blank_row()
    row.update({
        "record_type": "answer.feedback",
        "feedback_id": f"feedback_{uuid.uuid4().hex}",
        "feedback_type": feedback_type.strip(),
        "question": question,
        "original_answer": original_answer,
        "correct_answer": correct_answer,
        "context": context,
        "messages": _json_field(messages, "messages", (list, dict)),
        "language": language,
        "topic": topic,
        "tags": _json_field(tags, "tags", list),
        "source_location": source_location,
        "rating": "" if rating is None else str(rating),
        "feedback_category": feedback_category,
        "error-category": error_category,
        "user_comment": user_comment,
        "master_rating": "" if master_rating is None else str(master_rating),
        "review_type": review_type.strip(),
        "original_rating": "" if original_rating is None else str(original_rating),
        "corrected_rating": "" if corrected_rating is None else str(corrected_rating),
        "timestamp": timestamp or __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "user_id": user_id,
        "username": username,
    })
    _validate_row(row)

    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, migrated = _read_rows(feedback_path)
        if migrated:
            backup = _backup_path(feedback_path)
            shutil.copy2(feedback_path, backup)
        existing_ids = {item["feedback_id"] for item in rows}
        while row["feedback_id"] in existing_ids:
            row["feedback_id"] = f"feedback_{uuid.uuid4().hex}"
        rows.append(row)
        _write_rows(feedback_path, rows)
    return {"saved": True, "feedback_id": row["feedback_id"], "feedback_count": len(rows)}


def set_master_rating(path: str | Path, feedback_id: str, master_rating: int | None) -> dict:
    if master_rating not in (None, 0, 1) or isinstance(master_rating, bool):
        raise ValueError("master_rating must be 0, 1, or null.")
    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, migrated = _read_rows(feedback_path)
        if migrated:
            backup = _backup_path(feedback_path)
            shutil.copy2(feedback_path, backup)
        row = next((item for item in rows if item["feedback_id"] == feedback_id), None)
        if row is None:
            raise ValueError("Feedback record was not found.")
        row["master_rating"] = "" if master_rating is None else str(master_rating)
        _write_rows(feedback_path, rows)
    return {"feedback_id": feedback_id, "master_rating": row["master_rating"] or None}