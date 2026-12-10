#!/usr/bin/env python3
"""Copy supported V2/V3 Q&A or conversation records into Schema 0 JSONL."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.schema0 import validate_record


def _optional_text(value):
    return value if isinstance(value, str) or value is None else None


def _topic(classification: dict):
    topic = classification.get("topics")
    if isinstance(topic, list):
        return "; ".join(value for value in topic if isinstance(value, str)) or None
    if isinstance(topic, str):
        return topic
    domain = classification.get("domains", classification.get("domain"))
    if isinstance(domain, list):
        return "; ".join(value for value in domain if isinstance(value, str)) or None
    return None


def _tags(value):
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str) and item.strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(";") if item.strip()]
    return []


def _source_location(record: dict):
    provenance = record.get("provenance")
    sources = provenance.get("sources") if isinstance(provenance, dict) else None
    if isinstance(sources, list):
        for source in sources:
            if isinstance(source, dict):
                locator = source.get("locator")
                if isinstance(locator, str) and locator.strip():
                    return locator
    extensions = record.get("extensions")
    legacy = extensions.get("legacy_fields") if isinstance(extensions, dict) else None
    if isinstance(legacy, dict):
        return _optional_text(legacy.get("source_location"))
    return None


def migrate_record(record: object) -> dict:
    """Map only Q&A and full conversation records; reject every other type."""
    if not isinstance(record, dict):
        raise ValueError("input record must be an object")

    record_type = record.get("record_type")
    if record_type == "knowledge.qa":
        content = record.get("content")
        if not isinstance(content, dict):
            raise ValueError("knowledge.qa record has no content object")
        classification = record.get("classification")
        classification = classification if isinstance(classification, dict) else {}
        result = {
            "record_type": "knowledge.qa",
            "record_id": _optional_text(record.get("record_id")),
            "question": content.get("question"),
            "answer": content.get("answer"),
            "context": _optional_text(content.get("context")),
            "language": _optional_text(classification.get("language")),
            "topic": _topic(classification),
            "tags": _tags(classification.get("tags")),
            "source_location": _source_location(record),
        }
    elif record_type == "conversation.sft":
        content = record.get("content")
        if not isinstance(content, dict) or not isinstance(content.get("messages"), list):
            raise ValueError("conversation.sft record has no messages array")
        messages = content["messages"]
        selected = content.get("target_turn_indices")
        assistant_indices = [
            index for index, message in enumerate(messages)
            if isinstance(message, dict) and message.get("role") == "assistant"
        ]
        if selected is not None and selected != assistant_indices:
            raise ValueError(
                "conversation has a partial assistant target selection that Schema 0 cannot represent"
            )
        classification = record.get("classification")
        classification = classification if isinstance(classification, dict) else {}
        result = {
            "record_type": "conversation.sft",
            "record_id": _optional_text(record.get("record_id")),
            "messages": messages,
            "language": _optional_text(classification.get("language")),
            "topic": _topic(classification),
            "tags": _tags(classification.get("tags")),
            "source_location": _source_location(record),
        }
    elif record_type is None and isinstance(record.get("input"), str):
        result = {
            "record_type": "knowledge.qa",
            "record_id": _optional_text(record.get("record_id")),
            "question": record["input"],
            "answer": record.get("output"),
            "context": _optional_text(record.get("context")),
            "language": _optional_text(record.get("language")),
            "topic": _optional_text(record.get("topic")),
            "tags": _tags(record.get("tags")),
            "source_location": _optional_text(record.get("source_location")),
        }
    else:
        raise ValueError(f"unsupported record type {record_type!r}; no record was migrated")

    errors = validate_record(result)
    if errors:
        raise ValueError("mapped record is invalid: " + "; ".join(errors))
    return result


def migrate_jsonl(input_path: str | Path, output_path: str | Path) -> int:
    source = Path(input_path).expanduser().resolve()
    destination = Path(output_path).expanduser().resolve()
    if source == destination:
        raise ValueError("Input and output paths must differ.")
    if not source.is_file():
        raise FileNotFoundError(f"Input JSONL does not exist: {source}")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite Schema 0 output: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    count = 0
    try:
        with source.open("r", encoding="utf-8") as input_handle, tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as output_handle:
            temp_path = Path(output_handle.name)
            for line_number, line in enumerate(input_handle, 1):
                if not line.strip():
                    continue
                try:
                    old_record = json.loads(line)
                    new_record = migrate_record(old_record)
                except (json.JSONDecodeError, ValueError, TypeError) as exc:
                    raise ValueError(f"{source}:{line_number}: {exc}") from exc
                output_handle.write(
                    json.dumps(new_record, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
                count += 1
            output_handle.flush()
            os.fsync(output_handle.fileno())
        if count == 0:
            raise ValueError(f"No records were found in {source}.")
        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite Schema 0 output: {destination}")
        os.link(temp_path, destination)
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise
    temp_path.unlink(missing_ok=True)
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Existing V2 or V3 JSONL source.")
    parser.add_argument("output", type=Path, help="New Schema 0 JSONL destination.")
    args = parser.parse_args(argv)
    count = migrate_jsonl(args.input, args.output)
    print(f"Migrated {count} records to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
