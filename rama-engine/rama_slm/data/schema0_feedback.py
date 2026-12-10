"""Schema 0 storage for local answer corrections."""
from __future__ import annotations

import csv
import json
import re
import uuid
from pathlib import Path

from .feedback_lock import exclusive_feedback_file
from .schema0 import validate_record

SCHEMA0_FEEDBACK_FIELDS = (
    "record_type", "record_id", "question", "answer", "context", "messages",
    "language", "topic", "tags", "source_location",
)


def _normalize_question(question: str) -> str:
    return re.sub(r"\W+", " ", question.casefold(), flags=re.UNICODE).strip()


def _validate_feedback_record(row: dict[str, str], line_number: int) -> None:
    record = {
        key: value
        for key, value in row.items()
        if value and key != "messages"
    }
    if row["tags"]:
        try:
            tags = json.loads(row["tags"])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Feedback TSV row {line_number} tags must be a JSON string array.") from exc
        record["tags"] = tags
    errors = validate_record(record)
    if errors:
        raise ValueError(f"Feedback TSV row {line_number} is not valid Schema 0: {'; '.join(errors)}")


def _read_rows(path: Path) -> tuple[list[dict[str, str]], bool]:
    if not path.exists() or path.stat().st_size == 0:
        return [], False
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        columns = set(reader.fieldnames or ())
        if not columns:
            raise ValueError(f"Feedback TSV has no header: {path}")
        is_schema0 = set(SCHEMA0_FEEDBACK_FIELDS).issubset(columns)
        is_legacy = {"input", "output"}.issubset(columns)
        if not is_schema0 and not is_legacy:
            raise ValueError(f"Feedback TSV must use the Schema 0 header: {path}")
        if is_schema0 and columns - set(SCHEMA0_FEEDBACK_FIELDS):
            unexpected = ", ".join(sorted(columns - set(SCHEMA0_FEEDBACK_FIELDS)))
            raise ValueError(f"Feedback TSV contains fields outside Schema 0: {unexpected}")

        rows: list[dict[str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            if None in raw:
                raise ValueError(f"Feedback TSV row {line_number} has extra columns.")
            if is_schema0:
                row = {field: str(raw.get(field) or "") for field in SCHEMA0_FEEDBACK_FIELDS}
                if row["record_type"] != "knowledge.qa":
                    raise ValueError(f"Feedback TSV row {line_number} must be a knowledge.qa record.")
            else:
                if str(raw.get("quality_metric_status") or "").strip().casefold() == "nope":
                    continue
                row = {field: "" for field in SCHEMA0_FEEDBACK_FIELDS}
                row.update({
                    "record_type": "knowledge.qa",
                    "record_id": str(raw.get("record_id") or ""),
                    "question": str(raw.get("input") or ""),
                    "answer": str(raw.get("output") or raw.get("target") or ""),
                    "language": str(raw.get("language") or "en"),
                    "topic": str(raw.get("topic") or ""),
                    "source_location": str(raw.get("source_location") or ""),
                })
                if not row["record_id"]:
                    row["record_id"] = f"feedback_{uuid.uuid4().hex}"
            _validate_feedback_record(row, line_number)
            rows.append(row)
    return rows, not is_schema0


def _write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=SCHEMA0_FEEDBACK_FIELDS,
                delimiter="\t",
                lineterminator="\n",
                extrasaction="raise",
            )
            writer.writeheader()
            writer.writerows(rows)
        temporary.chmod(0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_schema0_feedback(path: str | Path) -> None:
    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, migrated = _read_rows(feedback_path)
        if migrated or not feedback_path.exists() or feedback_path.stat().st_size == 0:
            _write_rows(feedback_path, rows)


def save_schema0_feedback(
    path: str | Path,
    question: str,
    answer: str,
    *,
    topic: str = "",
    language: str = "en",
    context: str = "",
    tags: list[str] | None = None,
    source_location: str = "",
    record_id: str = "",
) -> dict:
    if not question.strip() or not answer.strip():
        raise ValueError("Question and answer are required.")
    if len(question) > 1_000_000 or len(answer) > 1_000_000:
        raise ValueError("Feedback text exceeds the local size limit.")
    tags = [] if tags is None else tags
    if not isinstance(tags, list) or any(not isinstance(tag, str) or not tag.strip() for tag in tags):
        raise ValueError("Feedback tags must be a list of non-empty strings.")
    if not all(isinstance(value, str) for value in (topic, language, context, source_location, record_id)):
        raise ValueError("Feedback metadata must be text.")
    if len(topic) > 200 or len(language) > 40 or len(context) > 4000 or len(source_location) > 4000:
        raise ValueError("Feedback metadata exceeds the local size limit.")

    feedback_path = Path(path)
    with exclusive_feedback_file(feedback_path):
        rows, _migrated = _read_rows(feedback_path)
        normalized_question = _normalize_question(question)
        row = next(
            (
                item for item in reversed(rows)
                if _normalize_question(item["question"]) == normalized_question
            ),
            None,
        )
        updated = row is not None
        if row is None:
            row = {field: "" for field in SCHEMA0_FEEDBACK_FIELDS}
            row.update({
                "record_type": "knowledge.qa",
                "record_id": record_id.strip() or f"feedback_{uuid.uuid4().hex}",
                "question": question.strip(),
            })
            if any(item["record_id"] == row["record_id"] for item in rows):
                raise ValueError(f"Feedback record ID is already in use: {row['record_id']}")
            rows.append(row)
        row.update({
            "answer": answer.strip(),
            "context": context.strip(),
            "topic": topic.strip(),
            "language": language.strip() or "en",
            "tags": json.dumps(tags, ensure_ascii=False) if tags else "",
            "source_location": source_location.strip(),
        })
        _validate_feedback_record(row, rows.index(row) + 2)
        _write_rows(feedback_path, rows)
    return {
        "saved": True,
        "updated": updated,
        "record_id": row["record_id"],
        "feedback_count": len(rows),
    }
