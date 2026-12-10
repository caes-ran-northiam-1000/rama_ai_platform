"""Versioned schema metadata and explicit legacy compatibility contracts."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .data.schema0 import RECORD_TYPES, validate_record


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


class SchemaRegistry:
    """Resolve and validate supported Rama record contracts."""

    def __init__(self, schema_directory: str | Path | None = None):
        self.schema_directory = Path(schema_directory or _PROJECT_ROOT / "docs").resolve()
        self._schemas = self._load_schemas()

    def _load_schemas(self) -> dict[str, dict]:
        contracts: dict[str, dict] = {}
        schema_path = self.schema_directory / "schema0.schema.json"
        try:
            definition = json.loads(schema_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            definition = None
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot load Schema 0 contract {schema_path}: {exc}") from exc
        if definition is not None:
            contracts["rama.schema0"] = {
                "schema_id": "rama.schema0",
                "version": "0",
                "status": "supported",
                "source": schema_path.as_posix(),
                "definition": definition,
                "record_types": sorted(RECORD_TYPES),
                "compatibility": [],
                "validator": "rama_slm.data.schema0.validate_record",
            }
        contracts["rama.schema0.legacy-json-tags"] = {
            "schema_id": "rama.schema0.legacy-json-tags",
            "version": "legacy-tags-json",
            "status": "supported",
            "source": "explicit in-memory compatibility adapter",
            "definition": {
                "extends": "rama.schema0",
                "compatibility": {
                    "fields": {
                        "tags": [
                            "JSON array serialized as a string",
                            "semicolon-separated tags",
                            "a single non-empty tag string",
                            "empty string as null",
                        ],
                        "messages": ["JSON array serialized in a TSV cell"],
                    },
                    "normalization": "validation-only in-memory view; stored records are not rewritten",
                },
            },
            "record_types": sorted(RECORD_TYPES),
            "compatibility": ["rama.schema0"],
            "validator": "Schema Registry compatibility validator",
        }
        return contracts

    def list_schemas(self) -> list[dict]:
        return [
            {key: value for key, value in schema.items() if key != "definition"}
            | {"definition": schema["definition"]}
            for schema in sorted(self._schemas.values(), key=lambda item: item["schema_id"])
        ]

    def get_schema(self, schema_id: str) -> dict | None:
        schema = self._schemas.get(schema_id)
        return dict(schema) if schema is not None else None

    def discover_schema(self, records: Iterable[object]) -> str:
        found_record = False
        strict_valid = True
        compatible_valid = True
        supported_types = set(RECORD_TYPES)
        for record in records:
            found_record = True
            if not isinstance(record, dict) or record.get("record_type") not in supported_types:
                return "schema.unverified"
            strict_valid = strict_valid and not validate_record(record)
            compatible_valid = compatible_valid and not self.validate_record(
                record, "rama.schema0.legacy-json-tags",
            )
        if not found_record:
            return "schema.unknown"
        if strict_valid:
            return "rama.schema0"
        return (
            "rama.schema0.legacy-json-tags"
            if compatible_valid else "rama.schema0"
        )

    def validate_record(self, record: object, schema_id: str) -> list[str]:
        if schema_id == "rama.schema0":
            return validate_record(record)
        if schema_id != "rama.schema0.legacy-json-tags":
            return [f"Unsupported schema: {schema_id}"]
        if isinstance(record, dict):
            tags = record.get("tags")
            if isinstance(tags, str) and tags.strip().startswith("["):
                try:
                    parsed_tags = json.loads(tags.strip())
                except json.JSONDecodeError:
                    return ["tags: legacy JSON string is not a valid JSON array"]
                if not isinstance(parsed_tags, list):
                    return ["tags: legacy JSON string must encode an array"]
        return validate_record(self.normalize_record(record, schema_id))

    def normalize_record(self, record: object, schema_id: str) -> object:
        """Return an explicit in-memory compatibility view; never modify its source."""
        if schema_id == "rama.schema0":
            return dict(record) if isinstance(record, dict) else record
        if schema_id != "rama.schema0.legacy-json-tags":
            raise ValueError(f"Unsupported schema: {schema_id}")
        if not isinstance(record, dict):
            return record
        compatible = dict(record)
        messages = compatible.get("messages")
        if isinstance(messages, str) and messages.strip().startswith("["):
            try:
                parsed_messages = json.loads(messages.strip())
            except json.JSONDecodeError:
                return compatible
            if isinstance(parsed_messages, list):
                compatible["messages"] = parsed_messages
        raw_tags = compatible.get("tags")
        if isinstance(raw_tags, str):
            text = raw_tags.strip()
            if not text:
                compatible["tags"] = None
            elif text.startswith("["):
                try:
                    parsed_tags = json.loads(text)
                except json.JSONDecodeError:
                    return compatible
                if not isinstance(parsed_tags, list):
                    return compatible
                compatible["tags"] = parsed_tags
            elif ";" in text:
                compatible["tags"] = [tag.strip() for tag in text.split(";") if tag.strip()]
            else:
                compatible["tags"] = [text]
        return compatible

    def validate_records(self, records: Iterable[object], schema_id: str) -> list[dict]:
        results = []
        for index, record in enumerate(records, start=1):
            errors = self.validate_record(record, schema_id)
            if errors:
                record_id = record.get("record_id") if isinstance(record, dict) else None
                results.append({
                    "index": index,
                    "record_id": record_id,
                    "errors": errors,
                })
        return results
