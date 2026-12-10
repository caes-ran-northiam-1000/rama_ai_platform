"""Shared non-mutating dataset validation reports."""
from __future__ import annotations

from collections import Counter
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from .schema_registry import SchemaRegistry


class ValidationService:
    def __init__(self, schema_registry: SchemaRegistry | None = None):
        self.schemas = schema_registry or SchemaRegistry()

    def validate_records(
        self,
        records: Iterable[object],
        *,
        dataset_id: str | None = None,
        schema_id: str | None = None,
    ) -> dict:
        if schema_id is None:
            materialized = list(records)
            resolved_schema = self.schemas.discover_schema(materialized)
            records_to_check: Iterable[object] = materialized
        else:
            resolved_schema = schema_id
            records_to_check = records
        issues = []
        identifiers: Counter[str] = Counter()
        missing_ids = 0
        split_counts: Counter[str] = Counter()
        invalid_splits = []
        record_types: Counter[str] = Counter()
        split_memberships: dict[str, set[str]] = defaultdict(set)
        checked = 0
        for index, record in enumerate(records_to_check, start=1):
            checked += 1
            record_errors = (
                self.schemas.validate_record(record, resolved_schema)
                if resolved_schema in {
                    "rama.schema0", "rama.schema0.legacy-json-tags",
                } else []
            )
            if record_errors:
                record_id = record.get("record_id") if isinstance(record, dict) else None
                issues.append({
                    "index": index,
                    "record_id": record_id,
                    "errors": record_errors,
                })
            if not isinstance(record, dict):
                missing_ids += 1
                continue
            identifier = record.get("record_id")
            if not isinstance(identifier, str) or not identifier.strip():
                missing_ids += 1
            else:
                identifiers[identifier] += 1
            record_type = record.get("record_type")
            if isinstance(record_type, str):
                record_types[record_type] += 1
            split = record.get("split")
            if split is not None:
                if not isinstance(split, str) or split.strip().casefold() not in {
                    "train", "training", "validation", "valid", "dev", "test", "eval",
                }:
                    invalid_splits.append({
                        "index": index,
                        "record_id": identifier,
                        "value": split,
                        "error": "Unsupported train/validation/test split label.",
                    })
                else:
                    normalized_split = split.strip().casefold()
                    split_counts[normalized_split] += 1
                    if isinstance(identifier, str) and identifier.strip():
                        split_memberships[identifier].add(normalized_split)
        duplicate_ids = [
            {"record_id": identifier, "occurrences": count}
            for identifier, count in sorted(identifiers.items()) if count > 1
        ]
        return {
            "dataset_id": dataset_id,
            "schema_id": resolved_schema,
            "schema_status": (
                "unsupported" if resolved_schema.startswith("schema.")
                else "supported"
            ),
            "validation_status": (
                "invalid" if issues or invalid_splits or any(
                    len(splits) > 1 for splits in split_memberships.values()
                )
                else "unverified" if resolved_schema in {"schema.unknown", "schema.unverified"}
                else "valid"
            ),
            "records_checked": checked,
            "valid_records": (
                None if resolved_schema in {"schema.unknown", "schema.unverified"}
                else max(0, checked - len(issues))
            ),
            "invalid_records": len(issues),
            "missing_ids": missing_ids,
            "duplicate_id_count": sum(
                item["occurrences"] - 1 for item in duplicate_ids
            ),
            "duplicate_ids": duplicate_ids,
            "record_types": dict(sorted(record_types.items())),
            "split_counts": dict(sorted(split_counts.items())),
            "split_leakage_count": sum(
                1 for splits in split_memberships.values() if len(splits) > 1
            ),
            "split_leakage": [
                {"record_id": identifier, "splits": sorted(splits)}
                for identifier, splits in sorted(split_memberships.items())
                if len(splits) > 1
            ],
            "invalid_splits": invalid_splits,
            "issues": issues,
        }

    def validate_file(self, path: str | Path, dataset_id: str | None = None) -> dict:
        from .dataset_service import DatasetFormatAdapter

        source = Path(path).expanduser().resolve()
        adapter = DatasetFormatAdapter()
        schema_id = self.schemas.discover_schema(adapter.iter_records(source))
        return self.validate_records(
            adapter.iter_records(source), dataset_id=dataset_id, schema_id=schema_id,
        )
