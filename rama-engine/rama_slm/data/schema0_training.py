"""Conversion between canonical Schema 0 records and chat-SFT JSONL."""
from __future__ import annotations

import json
from pathlib import Path

from .schema0 import validate_jsonl, validate_record


def to_training_record(record: dict) -> dict:
    """Convert one canonical Q&A or conversation record to assistant-target messages."""
    errors = validate_record(record)
    if errors:
        raise ValueError("Invalid Schema 0 record: " + "; ".join(errors))

    if record["record_type"] == "knowledge.qa":
        question = record["question"]
        context = record.get("context")
        if isinstance(context, str) and context.strip():
            question += "\n\nContext:\n" + context
        messages = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": record["answer"]},
        ]
    else:
        messages = [
            {"role": message["role"], "content": message["content"]}
            for message in record["messages"]
        ]

    result = {"messages": messages}
    if record.get("record_id") is not None:
        result["record_id"] = record["record_id"]
    return result


def validate_training_record(record: object) -> list[str]:
    """Validate the separate, minimal chat-SFT export representation."""
    if not isinstance(record, dict):
        return ["record: must be an object"]
    errors = []
    if set(record) - {"record_id", "messages"}:
        errors.append("record: unknown fields: " + ", ".join(sorted(set(record) - {"record_id", "messages"})))
    if "record_id" in record and record["record_id"] is not None and not isinstance(record["record_id"], str):
        errors.append("record_id: must be text or null")
    messages = record.get("messages")
    if not isinstance(messages, list) or not messages:
        errors.append("messages: must be a non-empty array")
        return errors
    roles = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            errors.append(f"messages[{index}]: must contain only role and content")
            continue
        if not isinstance(message["role"], str) or message["role"] not in {
            "system", "user", "assistant",
        }:
            errors.append(f"messages[{index}].role: unsupported role")
        else:
            roles.append(message["role"])
        if not isinstance(message["content"], str) or not message["content"].strip():
            errors.append(f"messages[{index}].content: must be non-empty text")
    if "user" not in roles:
        errors.append("messages: must contain at least one user message")
    if "assistant" not in roles:
        errors.append("messages: must contain at least one assistant message")
    return errors


def validate_training_jsonl(path: str | Path) -> dict:
    """Stream-validate chat-SFT JSONL produced from Schema 0 records."""
    from .schema0 import _reject_duplicate_keys, _reject_nonstandard_constant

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
                record = json.loads(
                    raw_line.decode("utf-8"),
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_nonstandard_constant,
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                errors.append({"line": line_number, "record_id": None, "errors": [f"json: {exc}"]})
                continue
            record_id = record.get("record_id") if isinstance(record, dict) else None
            record_errors = validate_training_record(record)
            if record_errors:
                errors.append({"line": line_number, "record_id": record_id, "errors": record_errors})
    return {"valid": not errors, "records": count, "errors": errors}


def export_sft_jsonl(source_path: str | Path, output_path: str | Path) -> dict:
    """Convert a canonical Schema 0 JSONL file to chat-SFT JSONL without overwriting."""
    source = Path(source_path).expanduser().resolve()
    destination = Path(output_path).expanduser().resolve()
    if source == destination:
        raise ValueError("Canonical input and training output paths must differ.")
    report = validate_jsonl(source)
    if not report["valid"]:
        raise ValueError(f"Invalid Schema 0 input: {report['errors'][:5]}")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite training data: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    created = False
    try:
        with source.open("r", encoding="utf-8") as input_handle, destination.open(
            "x", encoding="utf-8", newline="\n",
        ) as output_handle:
            created = True
            for line in input_handle:
                if not line.strip():
                    continue
                training_record = to_training_record(json.loads(line))
                output_handle.write(
                    json.dumps(training_record, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
                count += 1
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise
    validation = validate_training_jsonl(destination)
    if not validation["valid"] or validation["records"] != count:
        destination.unlink(missing_ok=True)
        raise ValueError(f"Training export validation failed: {validation['errors'][:5]}")
    return {"input": str(source), "output": str(destination), "records": count}
