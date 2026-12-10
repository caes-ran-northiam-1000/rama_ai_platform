"""Read-only discovery services for Rama applications, resources, and datasets."""
from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.util
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .data.schema0 import validate_record
from .schema_registry import SchemaRegistry


def _config_path(project_root: Path) -> Path:
    canonical = project_root / "config" / "config.json"
    legacy = project_root / "config.json"
    return canonical if canonical.is_file() or not legacy.is_file() else legacy


_DATA_SUFFIXES = {
    ".json", ".jsonl", ".ndjson", ".csv", ".tsv", ".tab", ".parquet", ".pq",
    ".arrow", ".ipc", ".feather", ".orc", ".avro", ".xls", ".xlsx", ".xlsm",
    ".yaml", ".yml", ".txt", ".md", ".rst",
    ".gz",
}
_IGNORED_DIRECTORIES = {
    ".git", ".pytest_cache", "__pycache__", "node_modules", ".venv",
}
_SCHEMA_REGISTRY = SchemaRegistry()
_APPLICATIONS = (
    ("app.browser", "Browser Workbench", "webapp", "webapp.__main__:main"),
    ("app.cli", "Rama CLI", "rama_slm", "rama_slm.cli:main"),
    ("app.finetuner", "Fine Tuner", "rama_finetuner", "rama_finetuner.__main__:main"),
)
_CORE_MODULES = (
    ("module.schemas", "Schema and data contracts", "rama_slm/data"),
    ("module.retrieval", "Retrieval and semantic indexing", "rama_slm/knowledge"),
    ("module.inference", "Model interfaces and backends", "rama_slm/model"),
    ("module.webapp", "Browser application and APIs", "webapp"),
    ("module.workbench", "Schema 0 data editor", "rdw"),
    ("module.finetuner", "Fine-tuning and experiment tracking", "rama_finetuner"),
)
_KNOWN_DATABASES = (
    ("database.accounts", "Account database", "users/accounts.sqlite3"),
    ("database.experiments", "Fine Tuner experiment registry", "experiments/rama_finetuner/registry.sqlite3"),
)
_KNOWN_COMPONENTS = (
    ("config.project", "configuration", "Project configuration", "config.json",
     {"authority": "project-config"}),
    ("schema.schema0", "schema", "Rama Schema 0 contract", "docs/schema0.schema.json",
     {"schema_id": "rama.schema0", "version": "0"}),
    ("worker.finetuner", "background_worker", "Fine Tuner subprocess worker", "rama_finetuner/app.py",
     {"runtime_status": "not_observed", "launch_model": "subprocess"}),
    ("integration.delivery", "external_integration", "Optional email/SMS delivery adapter",
     "webapp/verification_delivery.py", {"provider_configuration": "operator-managed"}),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stable_id(kind: str, identity: str) -> str:
    digest = hashlib.sha256(f"{kind}\0{identity}".encode("utf-8")).hexdigest()[:20]
    return f"{kind}_{digest}"


def _file_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _relative_location(path: Path, root: Path) -> str:
    try:
        return path.resolve(strict=False).relative_to(root).as_posix()
    except ValueError:
        return "external:" + path.name


def _format_name(path: Path) -> str:
    if path.suffix.casefold() == ".gz":
        inner_format = Path(path.stem).suffix.casefold().lstrip(".")
        return f"{inner_format}.gz" if inner_format else "gz"
    return path.suffix.casefold().lstrip(".") or "unknown"


def _walk_records(value: object) -> Iterable[object]:
    if isinstance(value, list):
        for item in value:
            yield item
        return
    if not isinstance(value, dict):
        return
    for key in ("data", "records", "examples", "dataset"):
        nested = value.get(key)
        if isinstance(nested, (dict, list)):
            yield from _walk_records(nested)
            return
    split_records = [
        value[key] for key in ("train", "validation", "valid", "test")
        if isinstance(value.get(key), list)
    ]
    if split_records:
        for records in split_records:
            yield from _walk_records(records)
        return
    yield value


class DataCatalog:
    """Inspect local data files without changing them or asserting authority."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).expanduser().resolve()

    def _configuration(self) -> tuple[dict, list[dict]]:
        path = _config_path(self.project_root)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("config.json must contain a JSON object")
            return value, []
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return {}, [{
                "location": "config.json",
                "stage": "configuration",
                "error": str(exc),
                "status": "unavailable",
            }]

    def _candidate_files(self, config: dict, errors: list[dict]) -> dict[Path, set[str]]:
        candidates: dict[Path, set[str]] = {}

        def add(path: Path, role: str | None = None, *, configured: bool = False) -> None:
            try:
                resolved = path.expanduser().resolve(strict=False)
                resolved.relative_to(self.project_root)
            except (OSError, ValueError):
                if configured:
                    errors.append({
                        "location": "external:" + path.name,
                        "stage": "discovery",
                        "error": "Configured path is outside the project root; inspection was skipped.",
                        "status": "unverified",
                    })
                return
            if resolved.suffix.casefold() not in _DATA_SUFFIXES:
                return
            candidates.setdefault(resolved, set())
            if role:
                candidates[resolved].add(role)

        paths = config.get("paths", {})
        if isinstance(paths, dict):
            for key in ("knowledge_source", "knowledge_index", "knowledge_store", "feedback_store"):
                value = paths.get(key)
                if isinstance(value, str) and value.strip():
                    configured = Path(value).expanduser()
                    if not configured.is_absolute():
                        configured = self.project_root / configured
                    add(configured, key, configured=True)

        roots = [self.project_root / "archive", self.project_root / "data"]
        for scan_root in roots:
            if not scan_root.exists():
                continue
            if not scan_root.is_dir():
                errors.append({
                    "location": _relative_location(scan_root, self.project_root),
                    "stage": "discovery",
                    "error": "Expected a directory but found a non-directory path.",
                    "status": "unavailable",
                })
                continue
            def on_walk_error(exc: OSError) -> None:
                errors.append({
                    "location": _relative_location(Path(exc.filename or scan_root), self.project_root),
                    "stage": "discovery",
                    "error": str(exc),
                    "status": "inaccessible",
                })

            for current, dirs, filenames in os.walk(
                scan_root, followlinks=False, onerror=on_walk_error,
            ):
                dirs[:] = sorted(
                    name for name in dirs
                    if name not in _IGNORED_DIRECTORIES
                    and not name.startswith(".")
                    and not (scan_root.name == "data" and name == "derived")
                )
                for filename in filenames:
                    candidate = Path(current) / filename
                    if candidate.suffix.casefold() in _DATA_SUFFIXES:
                        add(candidate)

        try:
            with os.scandir(self.project_root) as entries:
                for entry in entries:
                    if entry.is_file(follow_symlinks=False):
                        root_file = Path(entry.path)
                        if root_file.name == "config.json":
                            continue
                        add(root_file)
        except OSError as exc:
            errors.append({
                "location": ".",
                "stage": "discovery",
                "error": str(exc),
                "status": "inaccessible",
            })
        return candidates

    def scan(self) -> dict:
        started = _now()
        config, errors = self._configuration()
        candidates = self._candidate_files(config, errors)
        datasets = [
            self._inspect(path, roles)
            for path, roles in sorted(
                candidates.items(),
                key=lambda item: _relative_location(item[0], self.project_root).casefold(),
            )
        ]
        fingerprints: dict[str, list[str]] = {}
        for dataset in datasets:
            fingerprint = dataset.get("content_fingerprint")
            if fingerprint:
                fingerprints.setdefault(fingerprint, []).append(dataset["dataset_id"])
        for dataset in datasets:
            equivalents = fingerprints.get(dataset.get("content_fingerprint"), [])
            dataset["content_equivalent_dataset_ids"] = sorted(
                value for value in equivalents if value != dataset["dataset_id"]
            )
        return {
            "project_root": self.project_root.name,
            "scan_started_at": started,
            "scan_completed_at": _now(),
            "datasets": datasets,
            "scan_errors": errors,
        }

    def _inspect(self, path: Path, roles: set[str]) -> dict:
        location = _relative_location(path, self.project_root)
        identity = location
        dataset_id = _stable_id("dataset", identity)
        result = {
            "dataset_id": dataset_id,
            "name": path.stem,
            "location": location,
            "format": _format_name(path),
            "configuration_roles": sorted(roles),
            "authority": "unknown",
            "discovery_status": "unverified",
            "source_kind": _source_kind(location),
            "schema": None,
            "record_count": None,
            "valid_record_count": None,
            "invalid_record_count": None,
            "duplicate_identifier_count": None,
            "missing_identifier_count": None,
            "file_size_bytes": None,
            "modified_at": None,
            "content_fingerprint": None,
            "provenance": "unknown",
            "owner": _owner(location, roles),
            "consumers": _consumers(roles),
            "last_successful_validation": None,
            "validation_status": "unverified",
            "health_status": "unknown",
            "scan_status": "pending",
            "issues": [],
            "issue_count": 0,
            "scanned_at": _now(),
        }
        try:
            before = path.stat()
            if not path.is_file():
                raise OSError("Not a regular file.")
            if not path.resolve(strict=True).is_relative_to(self.project_root):
                raise OSError("File resolves outside the project root; inspection skipped.")
            result.update({
                "file_size_bytes": before.st_size,
                "modified_at": datetime.fromtimestamp(before.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "content_fingerprint": _file_fingerprint(path),
            })
            inspection = _inspect_records(path)
            result.update(inspection)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                result.update({
                    "scan_status": "stale",
                    "discovery_status": "unverified",
                    "health_status": "stale",
                })
                _append_issue(result, "File changed while it was being inspected.")
                return result
            if result["scan_status"] == "pending":
                result["scan_status"] = "complete"
            result["discovery_status"] = "verified"
            result["health_status"] = _health_status(result)
            if result.get("validation_status") == "valid":
                result["last_successful_validation"] = result["scanned_at"]
        except FileNotFoundError as exc:
            result.update({
                "scan_status": "missing",
                "discovery_status": "missing",
                "validation_status": "unavailable",
                "health_status": "unknown",
            })
            _append_issue(result, str(exc))
        except PermissionError as exc:
            result.update({
                "scan_status": "inaccessible",
                "discovery_status": "inaccessible",
                "validation_status": "unavailable",
                "health_status": "unknown",
            })
            _append_issue(result, str(exc))
        except (UnicodeError, ValueError, csv.Error, ImportError) as exc:
            result.update({
                "scan_status": "invalid",
                "discovery_status": "verified",
                "validation_status": "invalid",
                "health_status": "unhealthy",
            })
            _append_issue(result, str(exc))
        except OSError as exc:
            result.update({
                "scan_status": "inaccessible",
                "discovery_status": "inaccessible",
                "validation_status": "unavailable",
                "health_status": "unknown",
            })
            _append_issue(result, str(exc))
        return result


def _source_kind(location: str) -> str:
    parts = Path(location).parts
    if "derived" in parts or location.endswith((".npz", ".npy")):
        return "derived"
    if any(part in {"processed", "combined", "Combined"} for part in parts):
        return "transformed"
    return "unknown"


def _owner(location: str, roles: set[str]) -> str | None:
    if "feedback_store" in roles or "feedback" in Path(location).parts:
        return "webapp.feedback"
    parts = Path(location).parts
    if "evaluation" in parts:
        return "evaluation"
    return None


def _consumers(roles: set[str]) -> list[str]:
    consumers = []
    if roles & {"knowledge_source", "knowledge_index", "knowledge_store"}:
        consumers.extend(("webapp", "rama_slm.cli"))
    if "feedback_store" in roles:
        consumers.extend(("webapp", "rama_slm.feedback_retriever"))
    return sorted(set(consumers))


def _append_issue(result: dict, message: str) -> None:
    result["issue_count"] += 1
    if len(result["issues"]) < 50:
        result["issues"].append(message)


def _inspect_records(path: Path) -> dict:
    suffix = path.suffix.casefold()
    compressed = suffix == ".gz"
    if compressed:
        suffix = Path(path.stem).suffix.casefold()
    if compressed and suffix in {
        ".parquet", ".pq", ".arrow", ".ipc", ".feather", ".orc", ".avro",
        ".xls", ".xlsx", ".xlsm",
    }:
        return {
            "schema": None,
            "record_count": None,
            "valid_record_count": None,
            "invalid_record_count": None,
            "validation_status": "unavailable",
            "scan_status": "unsupported",
            "issues": [f"Compressed {suffix.lstrip('.')} files are not supported by the catalog."],
            "issue_count": 1,
        }
    if suffix in {".jsonl", ".ndjson"}:
        return _inspect_jsonl(path)
    if suffix in {".csv", ".tsv", ".tab"}:
        return _inspect_table(path, "\t" if suffix in {".tsv", ".tab"} else ",")
    if suffix == ".json":
        return _inspect_json(path)
    if suffix in {".parquet", ".pq"}:
        return _inspect_parquet(path)
    if suffix in {".txt", ".md", ".rst"}:
        return {
            "schema": {"schema_id": "unstructured.text", "fields": []},
            "validation_status": "unverified",
            "scan_status": "complete",
        }
    return {
        "schema": None,
        "validation_status": "unavailable",
        "scan_status": "unsupported",
        "issues": ["Record counting is unavailable for this format in the read-only catalog."],
        "issue_count": 1,
    }


def _schema_summary(field_types: dict[str, set[str]], record_types: Counter[str]) -> dict:
    return {
        "schema_id": (
            "rama.schema0" if record_types and set(record_types) <= {"knowledge.qa", "conversation.sft"}
            else "observed"
        ),
        "record_types": dict(sorted(record_types.items())),
        "fields": [
            {"name": name, "observed_types": sorted(types)}
            for name, types in sorted(field_types.items())
        ],
    }


def _type_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _inspect_jsonl(path: Path) -> dict:
    record_count = valid_count = invalid_count = 0
    field_types: dict[str, set[str]] = {}
    record_types: Counter[str] = Counter()
    identifiers: Counter[str] = Counter()
    id_field_observed = False
    records_missing_ids = 0
    schema0_eligible = True
    compatibility_eligible = True
    compatibility_used = False
    issues: list[str] = []
    issue_count = 0
    opener = gzip.open if path.suffix.casefold() == ".gz" else open
    for line_number, raw in enumerate(opener(path, "rb"), start=1):
        if not raw.strip():
            continue
        record_count += 1
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            compatibility_eligible = False
            invalid_count += 1
            issue_count += 1
            if len(issues) < 50:
                issues.append(f"line {line_number}: invalid JSON ({exc})")
            continue
        if not isinstance(record, dict):
            schema0_eligible = False
            compatibility_eligible = False
            invalid_count += 1
            issue_count += 1
            if len(issues) < 50:
                issues.append(f"line {line_number}: JSONL record is not an object")
            continue
        for name, value in record.items():
            field_types.setdefault(str(name), set()).add(_type_name(value))
        record_type = record.get("record_type")
        if isinstance(record_type, str):
            record_types[record_type] += 1
        if record_type not in {"knowledge.qa", "conversation.sft"}:
            schema0_eligible = False
            compatibility_eligible = False
        if "record_id" in record:
            id_field_observed = True
            identifier = record.get("record_id")
            if isinstance(identifier, str) and identifier.strip():
                identifiers[identifier] += 1
            else:
                records_missing_ids += 1
        else:
            records_missing_ids += 1
        record_errors = validate_record(record) if record_type in {"knowledge.qa", "conversation.sft"} else []
        compatibility_errors = _SCHEMA_REGISTRY.validate_record(
            record, "rama.schema0.legacy-json-tags",
        ) if record_type in {"knowledge.qa", "conversation.sft"} else record_errors
        if record_errors and not compatibility_errors:
            compatibility_used = True
            valid_count += 1
        elif record_errors:
            compatibility_eligible = False
            invalid_count += 1
            issue_count += 1
            if len(issues) < 50:
                issues.append(f"line {line_number}: " + "; ".join(record_errors))
        elif schema0_eligible:
            valid_count += 1
    duplicate_count = sum(count - 1 for count in identifiers.values())
    missing_ids = records_missing_ids if id_field_observed else None
    if record_count == 0:
        schema0_eligible = False
    if schema0_eligible:
        if compatibility_used and compatibility_eligible:
            valid_count = record_count
            invalid_count = 0
            issue_count = 0
            issues = []
        else:
            invalid_count += record_count - valid_count - invalid_count
        validation_status = "valid" if invalid_count == 0 else "invalid"
        valid_records: int | None = valid_count
        invalid_records: int | None = invalid_count
    else:
        validation_status = "unverified" if invalid_count == 0 else "invalid"
        valid_records = None
        invalid_records = invalid_count if invalid_count else None
    schema = _schema_summary(field_types, record_types) if record_count else None
    if schema and compatibility_used and compatibility_eligible:
        schema["schema_id"] = "rama.schema0.legacy-json-tags"
    return {
        "schema": schema,
        "record_count": record_count,
        "valid_record_count": valid_records,
        "invalid_record_count": invalid_records,
        "duplicate_identifier_count": duplicate_count if id_field_observed else None,
        "missing_identifier_count": missing_ids,
        "validation_status": validation_status,
        "scan_status": "complete",
        "issues": issues,
        "issue_count": issue_count,
    }


def _inspect_table(path: Path, delimiter: str) -> dict:
    field_types: dict[str, set[str]] = {}
    record_types: Counter[str] = Counter()
    identifiers: Counter[str] = Counter()
    row_count = 0
    missing_ids = 0
    issues: list[str] = []
    issue_count = 0
    opener = gzip.open if path.suffix.casefold() == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter, strict=True)
        fieldnames = [name for name in (reader.fieldnames or []) if name]
        id_field_observed = "record_id" in fieldnames
        for row_number, row in enumerate(reader, start=2):
            row_count += 1
            if None in row:
                issue_count += 1
                if len(issues) < 50:
                    issues.append(f"line {row_number}: extra columns beyond the header")
            for name in fieldnames:
                value = row.get(name)
                if value not in (None, ""):
                    field_types.setdefault(name, set()).add("string")
            record_type = row.get("record_type")
            if record_type:
                record_types[record_type] += 1
            if id_field_observed:
                identifier = (row.get("record_id") or "").strip()
                if identifier:
                    identifiers[identifier] += 1
                else:
                    missing_ids += 1
    return {
        "schema": {
            "schema_id": "observed",
            "record_types": dict(sorted(record_types.items())),
            "fields": [
                {"name": name, "observed_types": sorted(field_types.get(name, {"string"}))}
                for name in sorted(fieldnames)
            ],
        },
        "record_count": row_count,
        "valid_record_count": None,
        "invalid_record_count": None,
        "duplicate_identifier_count": sum(count - 1 for count in identifiers.values()) if id_field_observed else None,
        "missing_identifier_count": missing_ids if id_field_observed else None,
        "validation_status": "unverified",
        "scan_status": "complete",
        "issues": issues,
        "issue_count": issue_count,
    }


def _inspect_json(path: Path) -> dict:
    opener = gzip.open if path.suffix.casefold() == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    records = list(_walk_records(value))
    object_records = [record for record in records if isinstance(record, dict)]
    non_object_count = len(records) - len(object_records)
    field_types: dict[str, set[str]] = {}
    record_types: Counter[str] = Counter()
    for record in object_records:
        for name, item in record.items():
            field_types.setdefault(str(name), set()).add(_type_name(item))
        if isinstance(record.get("record_type"), str):
            record_types[record["record_type"]] += 1
    schema0 = bool(records) and non_object_count == 0 and all(
        record.get("record_type") in {"knowledge.qa", "conversation.sft"} for record in records
    )
    compatibility_used = False
    valid_count = None
    if schema0:
        compatibility_errors = [
            _SCHEMA_REGISTRY.validate_record(record, "rama.schema0.legacy-json-tags")
            for record in records
        ]
        strict_errors = [validate_record(record) for record in records]
        compatibility_used = any(strict and not compatible for strict, compatible in zip(
            strict_errors, compatibility_errors,
        ))
        if compatibility_used and all(not errors for errors in compatibility_errors):
            valid_count = len(records)
        else:
            valid_count = sum(not errors for errors in strict_errors)
    invalid_count = len(records) - valid_count if schema0 else None
    identifiers = Counter(
        record["record_id"] for record in records
        if isinstance(record, dict)
        and isinstance(record.get("record_id"), str)
        and record["record_id"].strip()
    )
    has_ids = any(isinstance(record, dict) and "record_id" in record for record in records)
    missing_ids = sum(
        not isinstance(record, dict)
        or not isinstance(record.get("record_id"), str)
        or not record["record_id"].strip()
        for record in records
    )
    if non_object_count:
        invalid_count = non_object_count
    return {
        "schema": (
            {
                **_schema_summary(field_types, record_types),
                "schema_id": "rama.schema0.legacy-json-tags",
            } if compatibility_used and object_records
            else _schema_summary(field_types, record_types) if object_records else None
        ),
        "record_count": len(records),
        "valid_record_count": valid_count,
        "invalid_record_count": invalid_count,
        "duplicate_identifier_count": sum(count - 1 for count in identifiers.values()) if has_ids else None,
        "missing_identifier_count": missing_ids if has_ids else None,
        "validation_status": (
            "valid" if schema0 and invalid_count == 0 else
            "invalid" if schema0 or non_object_count else "unverified"
        ),
        "scan_status": "complete",
        "issues": [],
        "issue_count": 0,
    }


def _inspect_parquet(path: Path) -> dict:
    if importlib.util.find_spec("pyarrow") is None:
        return {
            "schema": None,
            "record_count": None,
            "valid_record_count": None,
            "invalid_record_count": None,
            "validation_status": "unavailable",
            "scan_status": "unsupported",
            "issues": ["Parquet metadata requires the optional pyarrow dependency."],
            "issue_count": 1,
        }
    import pyarrow.parquet as parquet

    metadata = parquet.read_metadata(path)
    schema = parquet.read_schema(path)
    return {
        "schema": {
            "schema_id": "observed",
            "record_types": {},
            "fields": [
                {"name": field.name, "observed_types": [str(field.type)]}
                for field in schema
            ],
        },
        "record_count": metadata.num_rows,
        "valid_record_count": None,
        "invalid_record_count": None,
        "duplicate_identifier_count": None,
        "missing_identifier_count": None,
        "validation_status": "unverified",
        "scan_status": "complete",
        "issues": [],
        "issue_count": 0,
    }


def _health_status(dataset: dict) -> str:
    if dataset["scan_status"] in {"missing", "inaccessible", "stale"}:
        return dataset["scan_status"]
    if dataset["scan_status"] not in {"complete"}:
        return "unknown"
    if dataset["validation_status"] == "invalid":
        return "unhealthy"
    if dataset["validation_status"] in {"unverified", "unavailable"}:
        return "unknown"
    if dataset.get("duplicate_identifier_count", 0) or dataset.get("missing_identifier_count", 0):
        return "warning"
    if dataset.get("issue_count"):
        return "warning"
    return "healthy"


class SystemRegistry:
    """Describe known Rama components and the state of their local resources."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).expanduser().resolve()

    def list_resources(self, datasets: list[dict] | None = None) -> list[dict]:
        config, config_error = self._read_config()
        resources = []
        for resource_id, resource_type, name, location, details in _KNOWN_COMPONENTS:
            resources.append(self._resource(
                resource_id, resource_type, name, location, details=details,
            ))
        for resource_id, name, location, entrypoint in _APPLICATIONS:
            resources.append(self._resource(
                resource_id, "application", name, location,
                entrypoint=entrypoint,
            ))
        for resource_id, name, location in _CORE_MODULES:
            resources.append(self._resource(resource_id, "module", name, location))
        resources.extend(self._configured_resources(config))
        for resource_id, name, location in _KNOWN_DATABASES:
            resources.append(self._resource(resource_id, "database", name, location))
        if config_error:
            config_resource = next(
                item for item in resources if item["resource_id"] == "config.project"
            )
            config_exists = _config_path(self.project_root).is_file()
            config_resource.update({
                "availability": "available" if config_exists else "missing",
                "discovery_status": "verified" if config_exists else "missing",
                "health_status": "unhealthy" if config_exists else "unknown",
                "details": {"error": config_error},
            })
        for dataset in datasets or []:
            resources.append({
                "resource_id": dataset["dataset_id"],
                "resource_type": "dataset",
                "name": dataset["name"],
                "location": dataset["location"],
                "availability": dataset["discovery_status"],
                "discovery_status": dataset["discovery_status"],
                "health_status": dataset["health_status"],
                "authority": dataset["authority"],
                "details": {
                    "format": dataset["format"],
                    "fingerprint": dataset["content_fingerprint"],
                    "source_kind": dataset["source_kind"],
                },
            })
        return sorted(resources, key=lambda resource: resource["resource_id"])

    def _read_config(self) -> tuple[dict, str | None]:
        try:
            value = json.loads(_config_path(self.project_root).read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("config.json must contain a JSON object")
            return value, None
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return {}, str(exc)

    def _configured_resources(self, config: dict) -> list[dict]:
        resources = []
        paths = config.get("paths", {})
        if isinstance(paths, dict):
            for key in ("knowledge_source", "knowledge_index", "knowledge_store", "feedback_store"):
                value = paths.get(key)
                if isinstance(value, str) and value.strip():
                    resource_id = f"config.path.{key}"
                    resources.append(self._resource(
                        resource_id, "configured_data_source", key.replace("_", " ").title(), value,
                        details={"configuration_key": f"paths.{key}", "authority": "unknown"},
                    ))
        model = config.get("model", {})
        if isinstance(model, dict):
            for key, resource_type in (("path", "model"), ("adapter_path", "model_adapter")):
                value = model.get(key)
                if isinstance(value, str) and value.strip():
                    resources.append(self._resource(
                        f"config.model.{key}", resource_type, f"Configured model {key}", value,
                        details={"configuration_key": f"model.{key}"},
                    ))
        retrieval = config.get("retrieval", {})
        if isinstance(retrieval, dict):
            for key, resource_type in (
                ("embedding_model", "embedding_model"), ("semantic_index", "retrieval_index"),
            ):
                value = retrieval.get(key)
                if isinstance(value, str) and value.strip():
                    resources.append(self._resource(
                        f"config.retrieval.{key}", resource_type, f"Configured retrieval {key}", value,
                        details={
                            "configuration_key": f"retrieval.{key}",
                            "derived": key == "semantic_index",
                            "freshness": "unverified" if key == "semantic_index" else None,
                        },
                    ))
                    if key == "semantic_index":
                        index_path = Path(value).expanduser()
                        if not index_path.is_absolute():
                            index_path = self.project_root / index_path
                        manifest_path = Path(str(index_path) + ".manifest.json")
                        resources.append(self._resource(
                            "artifact.semantic_manifest",
                            "derived_artifact",
                            "Semantic index manifest",
                            str(manifest_path),
                            details={
                                "derived_from": paths.get("knowledge_source"),
                                "freshness": "unverified",
                                "note": "The catalog does not rebuild or validate embedding contents.",
                            },
                        ))
        sentiment = config.get("sentiment", {})
        if isinstance(sentiment, dict):
            for key in ("script_path", "model_path"):
                value = sentiment.get(key)
                if isinstance(value, str) and value.strip():
                    resources.append(self._resource(
                        f"config.sentiment.{key}", "external_integration" if key == "script_path" else "model",
                        f"Sentiment {key}", value,
                        details={"configuration_key": f"sentiment.{key}"},
                    ))
        return resources

    def _resource(
        self,
        resource_id: str,
        resource_type: str,
        name: str,
        location: str,
        *,
        entrypoint: str | None = None,
        discovery_status: str | None = None,
        details: dict | None = None,
    ) -> dict:
        requested = Path(location).expanduser()
        if not requested.is_absolute():
            requested = self.project_root / requested
        try:
            resolved = requested.resolve(strict=False)
            relative = resolved.relative_to(self.project_root).as_posix()
            exists = resolved.exists()
            availability = "available" if exists else "missing"
        except (OSError, ValueError):
            relative = "external:" + requested.name
            availability = "unverified"
        return {
            "resource_id": resource_id,
            "resource_type": resource_type,
            "name": name,
            "location": relative,
            "entrypoint": entrypoint,
            "availability": availability,
            "discovery_status": discovery_status or ("verified" if availability == "available" else "missing"),
            "health_status": "unknown",
            "authority": "unknown",
            "details": details or {},
        }


class DiscoveryService:
    """Shared read-only API for dataset catalog and system registry consumers."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).expanduser().resolve()
        self.catalog = DataCatalog(self.project_root)
        self.registry = SystemRegistry(self.project_root)

    def list_datasets(self) -> dict:
        return self.catalog.scan()

    def get_dataset(self, dataset_id: str) -> dict | None:
        result = self.catalog.scan()
        return next(
            (dataset for dataset in result["datasets"] if dataset["dataset_id"] == dataset_id),
            None,
        )

    def list_resources(self) -> dict:
        catalog = self.catalog.scan()
        return {
            "scan_started_at": catalog["scan_started_at"],
            "scan_completed_at": catalog["scan_completed_at"],
            "resources": self.registry.list_resources(catalog["datasets"]),
            "scan_errors": catalog["scan_errors"],
        }

    def get_resource(self, resource_id: str) -> dict | None:
        result = self.list_resources()
        return next(
            (resource for resource in result["resources"] if resource["resource_id"] == resource_id),
            None,
        )
