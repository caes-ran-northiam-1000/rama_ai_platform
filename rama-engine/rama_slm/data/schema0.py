"""Validation and JSONL helpers for the minimal Rama canonical record format."""
from __future__ import annotations

import json
from pathlib import Path


RECORD_TYPES = {"knowledge.qa", "conversation.sft"}
CORPUS_META_FIELDS = {"legacy_id", "status", "removal_reason", "canonical_record_id"}
RAMA_COMPAT_FIELDS = {
    "record_type", "record_id", "question", "answer", "context", "messages",
    "language", "topic", "tags", "source_location",
} | CORPUS_META_FIELDS
QA_FIELDS = {
    "record_type", "record_id", "question", "answer", "context", "messages",
    "language", "topic", "tags", "source_location",
} | CORPUS_META_FIELDS
CONVERSATION_FIELDS = {
    "record_type", "record_id", "question", "answer", "context", "messages",
    "language", "topic", "tags", "source_location",
} | CORPUS_META_FIELDS
OPTIONAL_TEXT_FIELDS = {"record_id", "context", "language", "topic", "source_location"}
MESSAGE_ROLES = {"system", "user", "assistant"}


def _non_empty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_metadata(record: dict, errors: list[str]) -> None:
    for field in OPTIONAL_TEXT_FIELDS:
        if field in record and record[field] is not None and not isinstance(record[field], str):
            errors.append(f"{field}: must be text or null")
    if "tags" in record and record["tags"] is not None:
        tags = record["tags"]
        if not isinstance(tags, list) or any(not _non_empty_text(tag) for tag in tags):
            errors.append("tags: must be an array of non-empty strings or null")


def validate_record(record: object) -> list[str]:
    """Return field-qualified diagnostics for one Rama record.

    Rama training files often carry a compatibility header with both `question`/`answer`
    and `messages` fields, even when the row is structurally a conversation. Treat those as
    valid aliases for the same input while preserving canonical JSONL output with the
    standard fields for each record type.
    """
    if not isinstance(record, dict):
        return ["record: must be an object"]

    record_type = record.get("record_type")
    if not isinstance(record_type, str) or record_type not in RECORD_TYPES:
        return ["record_type: must be 'knowledge.qa' or 'conversation.sft'"]

    errors: list[str] = []
    allowed_fields = QA_FIELDS if record_type == "knowledge.qa" else CONVERSATION_FIELDS
    unknown = set(record) - allowed_fields
    if unknown:
        errors.append("record: unknown fields: " + ", ".join(sorted(unknown)))
    _validate_metadata(record, errors)

    if record_type == "knowledge.qa":
        for field in ("question", "answer"):
            if not _non_empty_text(record.get(field)):
                errors.append(f"{field}: must be a non-empty string")
        return errors

    messages = record.get("messages")
    if messages is None:
        question = record.get("question")
        answer = record.get("answer")
        if _non_empty_text(question) and _non_empty_text(answer):
            messages = [
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer},
            ]
        elif _non_empty_text(question) or _non_empty_text(answer):
            errors.append("messages: must be a non-empty array or provide both question and answer values")
            return errors

    if not isinstance(messages, list) or not messages:
        errors.append("messages: must be a non-empty array")
        return errors

    roles: list[str] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            errors.append(f"messages[{index}]: must be an object")
            continue
        extra = set(message) - {"role", "content"}
        missing = {"role", "content"} - set(message)
        if missing:
            errors.append(f"messages[{index}]: missing fields: " + ", ".join(sorted(missing)))
        if extra:
            errors.append(f"messages[{index}]: unknown fields: " + ", ".join(sorted(extra)))
        role = message.get("role")
        if not isinstance(role, str) or role not in MESSAGE_ROLES:
            errors.append(f"messages[{index}].role: unsupported role")
        else:
            roles.append(role)
        if not _non_empty_text(message.get("content")):
            errors.append(f"messages[{index}].content: must be non-empty text")

    if "user" not in roles:
        errors.append("messages: must contain at least one user message")
    if "assistant" not in roles:
        errors.append("messages: must contain at least one assistant message")
    return errors


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_nonstandard_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def validate_jsonl(path: str | Path) -> dict:
    """Stream-validate Schema 0 JSONL without loading the complete file."""
    source = Path(path)
    errors = []
    count = 0
    try:
        handle = source.open("rb")
    except OSError as exc:
        return {
            "valid": False,
            "records": 0,
            "errors": [{"line": None, "record_id": None, "errors": [f"file: {exc}"]}],
        }

    with handle:
        for line_number, raw_line in enumerate(handle, 1):
            if not raw_line.strip():
                continue
            count += 1
            try:
                line = raw_line.decode("utf-8")
                record = json.loads(
                    line,
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_nonstandard_constant,
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                errors.append({
                    "line": line_number,
                    "record_id": None,
                    "errors": [f"json: {exc}"],
                })
                continue
            record_id = record.get("record_id") if isinstance(record, dict) else None
            record_errors = validate_record(record)
            if record_errors:
                errors.append({
                    "line": line_number,
                    "record_id": record_id,
                    "errors": record_errors,
                })
    return {"valid": not errors, "records": count, "errors": errors}


def write_jsonl(path: str | Path, records) -> int:
    """Write validated records to a new JSONL path without overwriting data."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    created = False
    try:
        with destination.open("x", encoding="utf-8", newline="\n") as handle:
            created = True
            for record in records:
                errors = validate_record(record)
                if errors:
                    raise ValueError("Invalid Schema 0 record: " + "; ".join(errors))
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                count += 1
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise
    return count
