"""Shared dataset inspection, read/search, comparison, and guarded persistence."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .discovery import DataCatalog
from .schema_registry import SchemaRegistry
from .validation import ValidationService


_WRITE_LOCK = threading.RLock()


class DatasetFormatAdapter:
    """Read common tabular/JSON formats; delegate optional formats to existing loader."""

    _OPTIONAL_FORMATS = {
        ".parquet", ".pq", ".arrow", ".ipc", ".feather", ".orc", ".avro",
        ".xls", ".xlsx", ".xlsm", ".yaml", ".yml", ".txt", ".md", ".rst",
    }

    def iter_records(self, path: str | Path):
        source = Path(path).expanduser().resolve()
        suffix = source.suffix.casefold()
        compressed = suffix == ".gz"
        actual_suffix = Path(source.stem).suffix.casefold() if compressed else suffix
        opener = gzip.open if compressed else open
        if actual_suffix in {".jsonl", ".ndjson"}:
            with opener(source, "rt", encoding="utf-8-sig") as handle:
                for line_number, line in enumerate(handle, start=1):
                    if not line.strip():
                        continue
                    try:
                        value = _strict_json_loads(line)
                    except (json.JSONDecodeError, ValueError) as exc:
                        raise ValueError(f"{source}:{line_number}: invalid JSON: {exc}") from exc
                    yield value
            return
        if actual_suffix in {".csv", ".tsv", ".tab"}:
            delimiter = "\t" if actual_suffix in {".tsv", ".tab"} else ","
            with opener(source, "rt", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle, delimiter=delimiter, strict=True)
                if not reader.fieldnames:
                    raise ValueError(f"{source}: expected a header row.")
                fields = []
                seen: Counter[str] = Counter()
                for index, name in enumerate(reader.fieldnames, start=1):
                    normalized = (name or "").strip() or f"unnamed_column_{index}"
                    seen[normalized] += 1
                    fields.append(
                        normalized if seen[normalized] == 1
                        else f"{normalized}__duplicate_{seen[normalized]}"
                    )
                reader.fieldnames = fields
                for row in reader:
                    extra_cells = row.pop(None, None)
                    if extra_cells:
                        row["_extra_cells"] = extra_cells
                    yield row
            return
        if actual_suffix == ".json":
            try:
                with opener(source, "rt", encoding="utf-8-sig") as handle:
                    value = _strict_json_loads(handle.read())
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"{source}: invalid JSON: {exc}") from exc
            if not isinstance(value, (dict, list)):
                raise ValueError(f"{source}: JSON must contain an object or array.")
            yield from _iterate_json_records(value)
            return
        if actual_suffix in self._OPTIONAL_FORMATS:
            try:
                from webapp.source_loader import _read_excel_records, _read_structured_records
            except ImportError as exc:
                raise RuntimeError(
                    f"Reading {suffix or 'this format'} requires the optional Rama data loader."
                ) from exc
            if compressed and actual_suffix in {
                ".parquet", ".pq", ".arrow", ".ipc", ".feather", ".orc", ".avro",
                ".xls", ".xlsx", ".xlsm",
            }:
                raise ValueError(f"{source}: compressed {actual_suffix.lstrip('.')} files are not supported.")
            if actual_suffix in {".xls", ".xlsx", ".xlsm"}:
                yield from _read_excel_records(source)
            elif actual_suffix in {".txt", ".md", ".rst"}:
                with opener(source, "rt", encoding="utf-8-sig") as handle:
                    text = handle.read()
                if text.strip():
                    yield {"text": text}
            else:
                yield from _read_structured_records(source, actual_suffix)
            return
        raise ValueError(f"Unsupported dataset format: {suffix or '(no extension)'}")

    def read_all(self, path: str | Path) -> list[object]:
        return list(self.iter_records(path))

    def write(self, path: Path, records: Iterable[object]) -> None:
        suffix = path.suffix.casefold()
        values = list(records)
        if suffix in {".jsonl", ".ndjson"}:
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                for record in values:
                    handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            return
        if suffix == ".json":
            path.write_text(
                json.dumps(values, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return
        if suffix in {".csv", ".tsv", ".tab"}:
            rows = list(values)
            if any(not isinstance(row, dict) for row in rows):
                raise ValueError("CSV/TSV writes require object records.")
            fields = sorted({str(key) for row in rows for key in row})
            if not fields:
                raise ValueError("Cannot infer CSV/TSV columns from an empty dataset.")
            delimiter = "\t" if suffix in {".tsv", ".tab"} else ","
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields, delimiter=delimiter, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
            return
        raise ValueError(
            f"Safe write is not supported for {suffix or '(no extension)'}; export to JSONL, JSON, CSV, or TSV."
        )


class DatasetService:
    """Common data operations; all writes require explicit confirmation and CAS."""

    def __init__(
        self,
        project_root: str | Path,
        *,
        read_only: bool = True,
        adapter: DatasetFormatAdapter | None = None,
        schemas: SchemaRegistry | None = None,
    ):
        self.project_root = Path(project_root).expanduser().resolve()
        self.read_only = read_only
        self.adapter = adapter or DatasetFormatAdapter()
        self.schemas = schemas or SchemaRegistry()
        self.validation = ValidationService(self.schemas)
        self.catalog = DataCatalog(self.project_root)
        self._alias_database = self.project_root / ".rama" / "catalog.sqlite3"

    def _identity_alias_path(self) -> Path:
        database_path = self._alias_database.resolve()
        if not database_path.is_relative_to(self.project_root):
            raise PermissionError("Dataset alias storage must remain inside the project root.")
        return database_path

    def list_datasets(self) -> dict:
        return self.catalog.scan()

    def inspect_dataset(self, dataset_id: str) -> dict:
        result = self.catalog.scan()
        dataset = next(
            (item for item in result["datasets"] if item["dataset_id"] == dataset_id),
            None,
        )
        if dataset is None:
            raise KeyError(f"Unknown dataset ID: {dataset_id}")
        return dataset

    def resolve_dataset_path(self, dataset_id: str) -> Path:
        return self._path(dataset_id)

    def read_all_records(self, dataset_id: str) -> list[object]:
        return self.adapter.read_all(self._path(dataset_id))

    def _path(self, dataset_id: str) -> Path:
        dataset = self.inspect_dataset(dataset_id)
        location = dataset.get("location", "")
        if location.startswith("external:"):
            raise PermissionError("External dataset paths are not accessible through this service.")
        path = (self.project_root / location).resolve()
        if not path.is_relative_to(self.project_root):
            raise PermissionError("Dataset path resolves outside the project root.")
        if not path.is_file():
            raise FileNotFoundError(f"Dataset file is unavailable: {location}")
        return path

    def read_records(
        self,
        dataset_id: str,
        *,
        offset: int = 0,
        limit: int = 100,
        filters: dict[str, str] | None = None,
        sort_by: str | None = None,
        descending: bool = False,
    ) -> dict:
        if offset < 0 or not 1 <= limit <= 1000:
            raise ValueError("offset must be non-negative and limit must be between 1 and 1000.")
        path = self._path(dataset_id)
        normalized_filters = {
            str(key): str(value).casefold() for key, value in (filters or {}).items()
        }
        matches = []
        matched_count = 0
        for index, record in enumerate(self.adapter.iter_records(path)):
            if not isinstance(record, dict):
                continue
            if any(
                normalized not in str(record.get(key, "")).casefold()
                for key, normalized in normalized_filters.items()
            ):
                continue
            matched_count += 1
            if sort_by:
                matches.append((index, record))
            elif offset <= matched_count - 1 < offset + limit:
                matches.append((index, record))
        if sort_by:
            matches.sort(
                key=lambda pair: str(pair[1].get(sort_by, "")).casefold(),
                reverse=descending,
            )
        page = matches[offset:offset + limit] if sort_by else matches
        return {
            "dataset_id": dataset_id,
            "offset": offset,
            "limit": limit,
            "matched_records": matched_count,
            "records": [
                {"index": index, "record": record} for index, record in page
            ],
        }

    def search_records(self, dataset_id: str, query: str, *, limit: int = 100) -> dict:
        if not query.strip():
            raise ValueError("Search query must not be empty.")
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000.")
        needle = query.casefold()
        results = []
        for index, record in enumerate(self.adapter.iter_records(self._path(dataset_id))):
            serialized = json.dumps(record, ensure_ascii=False, default=str).casefold()
            if needle in serialized:
                results.append({"index": index, "record": record})
                if len(results) >= limit:
                    break
        return {"dataset_id": dataset_id, "query": query, "records": results}

    def validate_dataset(self, dataset_id: str) -> dict:
        path = self._path(dataset_id)
        schema_id = self.schemas.discover_schema(self.adapter.iter_records(path))
        report = self.validation.validate_records(
            self.adapter.iter_records(path), dataset_id=dataset_id, schema_id=schema_id,
        )
        report["content_fingerprint"] = _fingerprint(path)
        return report

    def compare_datasets(self, left_id: str, right_id: str) -> dict:
        left_path, right_path = self._path(left_id), self._path(right_id)
        left_schema = self.schemas.discover_schema(self.adapter.iter_records(left_path))
        right_schema = self.schemas.discover_schema(self.adapter.iter_records(right_path))
        left = self.validation.validate_records(
            self.adapter.iter_records(left_path), dataset_id=left_id, schema_id=left_schema,
        )
        right = self.validation.validate_records(
            self.adapter.iter_records(right_path), dataset_id=right_id, schema_id=right_schema,
        )
        left_records = {
            record["record_id"]: _record_fingerprint(record)
            for record in self.adapter.iter_records(left_path)
            if isinstance(record, dict)
            and isinstance(record.get("record_id"), str)
            and record["record_id"].strip()
        }
        right_records = {
            record["record_id"]: _record_fingerprint(record)
            for record in self.adapter.iter_records(right_path)
            if isinstance(record, dict)
            and isinstance(record.get("record_id"), str)
            and record["record_id"].strip()
        }
        shared_ids = set(left_records).intersection(right_records)
        conflicts = sorted(
            identifier for identifier in shared_ids
            if left_records[identifier] != right_records[identifier]
        )
        return {
            "left": left,
            "right": right,
            "same_content": _fingerprint(left_path) == _fingerprint(right_path),
            "same_schema": left["schema_id"] == right["schema_id"],
            "record_count_delta": right["records_checked"] - left["records_checked"],
            "shared_record_ids": len(shared_ids),
            "conflicting_record_ids": conflicts[:100],
            "conflicting_record_id_count": len(conflicts),
            "fingerprint_delta": {
                "left": _fingerprint(left_path),
                "right": _fingerprint(right_path),
            },
        }

    def list_identity_aliases(self) -> list[dict]:
        database_path = self._identity_alias_path()
        if not database_path.exists():
            return []
        with sqlite3.connect(database_path) as connection:
            rows = connection.execute(
                "SELECT alias_id, dataset_ids_json, rationale, actor, created_at "
                "FROM dataset_identity_aliases ORDER BY alias_id",
            ).fetchall()
        return [
            {
                "alias_id": row[0],
                "dataset_ids": json.loads(row[1]),
                "rationale": row[2],
                "actor": row[3],
                "created_at": row[4],
            }
            for row in rows
        ]

    def create_identity_alias(
        self,
        alias_id: str,
        dataset_ids: Iterable[str],
        *,
        rationale: str,
        actor: str = "local-user",
    ) -> dict:
        if not isinstance(alias_id, str) or not isinstance(rationale, str) or not isinstance(actor, str):
            raise ValueError("Alias ID, rationale, and actor must be text.")
        if isinstance(dataset_ids, (str, bytes)):
            raise ValueError("dataset_ids must be a list of dataset IDs.")
        normalized_id = alias_id.strip()
        targets = sorted(set(dataset_ids))
        if not normalized_id or len(targets) < 2:
            raise ValueError("An alias ID and at least two distinct dataset IDs are required.")
        if not rationale.strip():
            raise ValueError("A rationale is required for a dataset identity alias.")
        for dataset_id in targets:
            self.inspect_dataset(dataset_id)
        database_path = self._identity_alias_path()
        database_path.parent.mkdir(parents=True, exist_ok=True)
        if not database_path.parent.resolve().is_relative_to(self.project_root):
            raise PermissionError("Dataset alias storage must remain inside the project root.")
        try:
            database_path.parent.chmod(0o700)
        except OSError:
            pass
        with sqlite3.connect(database_path) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS dataset_identity_aliases ("
                "alias_id TEXT PRIMARY KEY, dataset_ids_json TEXT NOT NULL, "
                "rationale TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL)",
            )
            try:
                connection.execute(
                    "INSERT INTO dataset_identity_aliases "
                    "(alias_id, dataset_ids_json, rationale, actor, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        normalized_id,
                        json.dumps(targets, ensure_ascii=False),
                        rationale.strip(),
                        actor.strip() or "local-user",
                        datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Dataset identity alias already exists: {normalized_id}") from exc
        try:
            database_path.chmod(0o600)
        except OSError:
            pass
        return next(
            alias for alias in self.list_identity_aliases()
            if alias["alias_id"] == normalized_id
        )

    def create_record(
        self,
        dataset_id: str,
        record: object,
        *,
        expected_fingerprint: str,
        confirmed: bool = False,
    ) -> dict:
        records = self.adapter.read_all(self._path(dataset_id))
        if (
            isinstance(record, dict)
            and record.get("record_id")
            and any(
                isinstance(existing, dict)
                and existing.get("record_id") == record["record_id"]
                for existing in records
            )
        ):
            raise ValueError(f"Record ID already exists: {record['record_id']}")
        records.append(record)
        return self._save(dataset_id, records, expected_fingerprint, confirmed)

    def update_record(
        self,
        dataset_id: str,
        record_id: str,
        changes: dict,
        *,
        expected_fingerprint: str,
        confirmed: bool = False,
    ) -> dict:
        if not record_id or not isinstance(changes, dict):
            raise ValueError("record_id and a changes object are required.")
        records = self.adapter.read_all(self._path(dataset_id))
        matches = [
            index for index, record in enumerate(records)
            if isinstance(record, dict) and record.get("record_id") == record_id
        ]
        if len(matches) != 1:
            raise ValueError(f"Expected one record with ID {record_id!r}; found {len(matches)}.")
        if any(key in {"record_id", "record_type"} for key in changes):
            raise ValueError("record_id and record_type cannot be changed through update_record.")
        records[matches[0]] = {**records[matches[0]], **changes}
        return self._save(dataset_id, records, expected_fingerprint, confirmed)

    def duplicate_record(
        self,
        dataset_id: str,
        record_id: str,
        new_record_id: str,
        *,
        expected_fingerprint: str,
        confirmed: bool = False,
    ) -> dict:
        if not new_record_id.strip():
            raise ValueError("new_record_id must not be empty.")
        records = self.adapter.read_all(self._path(dataset_id))
        if any(isinstance(record, dict) and record.get("record_id") == new_record_id for record in records):
            raise ValueError(f"Record ID already exists: {new_record_id}")
        matches = [
            record for record in records
            if isinstance(record, dict) and record.get("record_id") == record_id
        ]
        if len(matches) != 1:
            raise ValueError(f"Expected one record with ID {record_id!r}; found {len(matches)}.")
        duplicate = dict(matches[0])
        duplicate["record_id"] = new_record_id
        records.append(duplicate)
        return self._save(dataset_id, records, expected_fingerprint, confirmed)

    def delete_record(
        self,
        dataset_id: str,
        record_id: str,
        *,
        expected_fingerprint: str,
        confirmed: bool = False,
    ) -> dict:
        records = self.adapter.read_all(self._path(dataset_id))
        matches = [
            index for index, record in enumerate(records)
            if isinstance(record, dict) and record.get("record_id") == record_id
        ]
        if not matches:
            raise KeyError(f"Record ID not found: {record_id}")
        if len(matches) != 1:
            raise ValueError(f"Expected one record with ID {record_id!r}; found {len(matches)}.")
        remaining = [record for index, record in enumerate(records) if index != matches[0]]
        return self._save(dataset_id, remaining, expected_fingerprint, confirmed)

    def import_records(
        self,
        dataset_id: str,
        source_path: str | Path,
        *,
        expected_fingerprint: str,
        confirmed: bool = False,
    ) -> dict:
        imported = self.adapter.read_all(source_path)
        target = self.adapter.read_all(self._path(dataset_id))
        existing_ids = {
            str(record["record_id"]) for record in target
            if isinstance(record, dict) and record.get("record_id")
        }
        incoming_ids = [
            str(record["record_id"]) for record in imported
            if isinstance(record, dict) and record.get("record_id")
        ]
        duplicates = sorted(set(existing_ids).intersection(incoming_ids))
        duplicate_import_ids = sorted(
            identifier for identifier, count in Counter(incoming_ids).items() if count > 1
        )
        if duplicates or duplicate_import_ids:
            raise ValueError(
                "Import contains existing record IDs; review conflicts before import: "
                + ", ".join(sorted(set(duplicates + duplicate_import_ids))[:20])
            )
        return self._save(dataset_id, [*target, *imported], expected_fingerprint, confirmed)

    def export_dataset(self, dataset_id: str, destination: str | Path) -> dict:
        source = self._path(dataset_id)
        target = Path(destination).expanduser().resolve()
        if target.exists():
            raise FileExistsError(f"Export destination already exists: {target}")
        if target.suffix.casefold() not in {".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".tab"}:
            raise ValueError("Export format must be JSONL, JSON, CSV, or TSV.")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = _temporary_path(target)
        try:
            self.adapter.write(temporary, self.adapter.iter_records(source))
            with temporary.open("rb") as handle:
                os.fsync(handle.fileno())
            os.link(temporary, target)
            temporary.unlink()
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return {
            "dataset_id": dataset_id,
            "destination": str(target),
            "fingerprint": _fingerprint(target),
        }

    def _save(
        self,
        dataset_id: str,
        records: list[object],
        expected_fingerprint: str,
        confirmed: bool,
    ) -> dict:
        with _WRITE_LOCK:
            return self._save_locked(
                dataset_id, records, expected_fingerprint, confirmed,
            )

    def _save_locked(
        self,
        dataset_id: str,
        records: list[object],
        expected_fingerprint: str,
        confirmed: bool,
    ) -> dict:
        if self.read_only:
            raise PermissionError("Dataset Service is read-only.")
        if not confirmed:
            raise PermissionError("Explicit confirmation is required for dataset writes.")
        path = self._path(dataset_id)
        current_fingerprint = _fingerprint(path)
        if not expected_fingerprint or current_fingerprint != expected_fingerprint:
            raise RuntimeError("Dataset changed since it was inspected; reload before writing.")
        current = self.adapter.read_all(path)
        schema_id = self.schemas.discover_schema(current)
        issues = self.schemas.validate_records(records, schema_id)
        if issues:
            raise ValueError(
                "Cannot save invalid dataset records: "
                + json.dumps(issues[:20], ensure_ascii=False)
            )
        if path.suffix.casefold() not in {".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".tab"}:
            raise ValueError("In-place writes are supported only for JSON, JSONL, CSV, and TSV.")
        backup = _backup_path(path)
        shutil.copy2(path, backup)
        temporary = _temporary_path(path)
        try:
            self.adapter.write(temporary, records)
            if self.validation.validate_records(
                self.adapter.iter_records(temporary), schema_id=schema_id,
            )["validation_status"] != "valid":
                raise ValueError("Post-save validation failed; original file was preserved.")
            with temporary.open("rb") as handle:
                os.fsync(handle.fileno())
            if _fingerprint(path) != expected_fingerprint:
                raise RuntimeError("Dataset changed during the write; original file was preserved.")
            os.replace(temporary, path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return {
            "dataset_id": dataset_id,
            "record_count": len(records),
            "backup": str(backup),
            "fingerprint": _fingerprint(path),
            "validation": self.validation.validate_records(
                self.adapter.iter_records(path), dataset_id=dataset_id,
            ),
        }


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _record_fingerprint(record: dict) -> str:
    serialized = json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _strict_json_loads(text: str):
    def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def reject_constant(value: str):
        raise ValueError(f"non-standard JSON constant {value!r}")

    return json.loads(
        text, object_pairs_hook=reject_duplicate_keys, parse_constant=reject_constant,
    )


def _iterate_json_records(value: object):
    if isinstance(value, list):
        yield from value
        return
    if not isinstance(value, dict):
        yield value
        return
    for key in ("data", "records", "examples", "dataset"):
        nested = value.get(key)
        if isinstance(nested, (dict, list)):
            yield from _iterate_json_records(nested)
            return
    split_values = [
        value[key] for key in ("train", "validation", "valid", "test")
        if isinstance(value.get(key), list)
    ]
    if split_values:
        for records in split_values:
            yield from _iterate_json_records(records)
        return
    yield value


def _temporary_path(destination: Path) -> Path:
    handle = tempfile.NamedTemporaryFile(
        prefix=f".{destination.name}.", suffix=destination.suffix,
        dir=destination.parent, delete=False,
    )
    path = Path(handle.name)
    handle.close()
    return path


def _backup_path(destination: Path) -> Path:
    candidate = destination.with_name(destination.name + ".bak")
    suffix = 1
    while candidate.exists():
        candidate = destination.with_name(f"{destination.name}.bak.{suffix}")
        suffix += 1
    return candidate
