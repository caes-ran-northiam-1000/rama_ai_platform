"""Read-only dry-run mapping from the Rama combinator JSONL format to V3."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from rama_slm.data.v3_eligibility import calculate_eligibility
from rama_slm.data.v3_schema import validate_jsonl, validate_record


MIGRATION_VERSION = "rama.data.v3.migration_dry_run.v3"


class MigrationError(ValueError):
    """Raised when a dry-run cannot safely identify its inputs or output."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _pair_digest(question: object, answer: object) -> str | None:
    if question is None:
        question = ""
    if answer is None:
        answer = ""
    if not isinstance(question, str) or not isinstance(answer, str):
        return None
    canonical = json.dumps([question, answer], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON key {key!r}")
        record[key] = value
    return record


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def _iter_input(path: Path):
    with path.open("rb") as handle:
        for line_number, raw_line in enumerate(handle, 1):
            if not raw_line.strip():
                continue
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError as exc:
                yield line_number, None, f"invalid_utf8:{exc.start}"
                continue
            try:
                record = json.loads(
                    line,
                    object_pairs_hook=_reject_duplicate_keys,
                    parse_constant=_reject_json_constant,
                )
            except (json.JSONDecodeError, ValueError) as exc:
                yield line_number, None, f"invalid_json:{exc}"
                continue
            yield line_number, record, None


def _source_index(path: Path) -> tuple[str, dict[int, str]]:
    digest = _sha256_file(path)
    rows: dict[int, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        headers = [value.strip().casefold() for value in next(reader, [])]
        if "input" not in headers or "output" not in headers:
            return digest, rows
        input_index = headers.index("input")
        output_index = headers.index("output")
        for cells in reader:
            if not cells or not any(cell.strip() for cell in cells):
                continue
            if len(cells) <= max(input_index, output_index):
                continue
            pair_hash = _pair_digest(cells[input_index], cells[output_index])
            if pair_hash is not None:
                rows[reader.line_num] = pair_hash
    return digest, rows


def _source_names(input_path: Path) -> set[str]:
    names = set()
    for _, record, error in _iter_input(input_path):
        if error or not isinstance(record, dict):
            continue
        metadata = record.get("_combinator")
        source_file = metadata.get("source_file") if isinstance(metadata, dict) else None
        if isinstance(source_file, str) and Path(source_file).name:
            names.add(Path(source_file).name)
    return names


def _mapped_record(
    legacy: dict,
    *,
    source_name: str | None,
    source_row: int | None,
    source_sha256: str | None,
    input_file_name: str,
    input_sha256: str,
    input_line: int,
    new_record_id: str,
    record_type: str,
    source_match: bool,
    release_id: str | None = None,
) -> dict:
    metadata = legacy.get("_combinator")
    metadata = metadata if isinstance(metadata, dict) else {}
    language = legacy.get("language")
    if not isinstance(language, str) or not language.strip():
        language = None

    tags = legacy.get("tags")
    if isinstance(tags, str):
        tags = [value.strip() for value in tags.split(";") if value.strip()]
    elif not isinstance(tags, list):
        tags = []

    original_fields = {
        key: value
        for key, value in legacy.items()
        if key not in {"input", "output", "_combinator"}
    }
    source_ref = {
        "source_type": "legacy_combinator_jsonl",
        "source_file": source_name,
        "source_record_id": legacy.get("record_id"),
        "source_row": source_row,
        "source_sha256": source_sha256,
        "source_row_content_match": source_match,
        "derived_from_file": input_file_name,
        "derived_from_sha256": input_sha256,
        "derived_from_line": input_line,
    }
    record = {
        "schema_version": "rama.data.v3",
        "record_id": new_record_id,
        "record_type": record_type,
        "content": {
            "question": legacy.get("input"),
            "answer": legacy.get("output"),
            "context": None,
            "answer_type": legacy.get("task_operation"),
            "answer_variants": [],
            "source_record_ids": [],
            "concept_ids": [],
        },
        "classification": {
            "language": language,
            "domains": [],
            "topics": [legacy["topic"]] if isinstance(legacy.get("topic"), str) and legacy["topic"].strip() else [],
            "subtopics": [],
            "concepts": [],
            "traditions": [],
            "tags": tags,
        },
        "provenance": {
            "sources": [source_ref],
            "verification_status": "unverified",
            "rights_status": "unknown",
            "transformations": [MIGRATION_VERSION],
        },
        "quality": {
            "status": "unreviewed",
            "reviewer": None,
            "reviewed_at": None,
            "overall_score": None,
            "dimensions": {},
        },
        "dataset": {
            "dataset_id": Path(input_file_name).stem,
            "collection": "legacy_sft_rows",
            "lineage": [
                f"{input_file_name}#{input_line}",
                *([str(legacy["record_id"])] if legacy.get("record_id") is not None else []),
            ],
            "release_id": release_id,
            "source_group": f"{source_name}:{source_row}" if source_name and source_row else None,
            "duplicate_group": _pair_digest(legacy.get("input"), legacy.get("output")),
        },
        "eligibility": {},
        "lifecycle": {"status": "active"},
        "extensions": {
            "legacy_fields": original_fields,
            "legacy_combinator": {
                "source_group": Path(metadata["source_group"]).name
                if isinstance(metadata.get("source_group"), str) else None,
                "source_index": metadata.get("source_index"),
                "input_format": metadata.get("input_format"),
            },
        },
    }
    record["eligibility"] = calculate_eligibility(record)
    return record


def run_dry_run(
    input_path: str | Path,
    report_dir: str | Path,
    *,
    source_root: str | Path | None = None,
    record_type: str = "knowledge.qa",
) -> dict:
    """Write a new migration report and per-row decisions without writing V3 data."""
    input_path = Path(input_path).expanduser().resolve()
    report_dir = Path(report_dir).expanduser().resolve()
    source_root = Path(source_root).expanduser().resolve() if source_root else input_path.parent
    if record_type != "knowledge.qa":
        raise MigrationError("This first migration mapper supports only knowledge.qa.")
    if not input_path.is_file():
        raise FileNotFoundError(f"Migration input does not exist: {input_path}")
    if report_dir.exists():
        raise FileExistsError(f"Refusing to overwrite migration report directory: {report_dir}")

    input_hash = _sha256_file(input_path)
    source_indexes = {}
    for name in sorted(_source_names(input_path)):
        candidate = (source_root / name).resolve()
        if candidate.parent != source_root or not candidate.is_file():
            continue
        digest, index = _source_index(candidate)
        source_indexes[name] = {"sha256": digest, "rows": index}

    parent = report_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".rama_v3_migration_", dir=parent))
    decisions_path = staging / "record_decisions.jsonl"
    total = mapped = quarantined = 0
    reason_counts: Counter[str] = Counter()
    source_counts: dict[str, Counter[str]] = {}
    eligibility_counts: Counter[str] = Counter()
    try:
        with decisions_path.open("w", encoding="utf-8", newline="\n") as output:
            for line_number, legacy, parse_error in _iter_input(input_path):
                total += 1
                reasons: list[str] = []
                source_name = None
                source_row = None
                source_match = False
                if parse_error:
                    reasons.append(parse_error.split(":", 1)[0])
                elif not isinstance(legacy, dict):
                    reasons.append("record_not_object")
                    legacy = {}
                metadata = legacy.get("_combinator")
                if not isinstance(metadata, dict):
                    metadata = {}
                    reasons.append("missing_source_locator")
                source_file = metadata.get("source_file")
                if isinstance(source_file, str) and Path(source_file).name:
                    source_name = Path(source_file).name
                else:
                    reasons.append("missing_source_file")
                raw_row = metadata.get("source_row")
                source_row = raw_row if type(raw_row) is int and raw_row > 0 else None
                if source_row is None:
                    reasons.append("invalid_source_row")
                if source_name not in source_indexes:
                    reasons.append("source_file_unavailable")
                elif source_row is not None:
                    actual = source_indexes[source_name]["rows"].get(source_row)
                    expected = _pair_digest(legacy.get("input"), legacy.get("output"))
                    source_match = actual is not None and actual == expected
                    if not source_match:
                        reasons.append("source_row_content_mismatch")
                if not isinstance(legacy.get("input"), str) or not legacy["input"].strip():
                    reasons.append("missing_question")
                if not isinstance(legacy.get("output"), str) or not legacy["output"].strip():
                    reasons.append("missing_answer")

                legacy_id = legacy.get("record_id")
                new_id_digest = hashlib.sha256(
                    f"{input_hash}:{line_number}:{legacy_id or ''}".encode("utf-8")
                ).hexdigest()[:24]
                projected = _mapped_record(
                    legacy,
                    source_name=source_name,
                    source_row=source_row,
                    source_sha256=source_indexes.get(source_name, {}).get("sha256"),
                    input_file_name=input_path.name,
                    input_sha256=input_hash,
                    input_line=line_number,
                    new_record_id=f"RAMA_KNOW_{new_id_digest}",
                    record_type=record_type,
                    source_match=source_match,
                )
                projection_errors = validate_record(projected)
                if projection_errors and not {"missing_question", "missing_answer"} & set(reasons):
                    reasons.append("projected_record_invalid")
                reasons = list(dict.fromkeys(reasons))
                is_quarantined = bool(reasons)
                if is_quarantined:
                    quarantined += 1
                    for reason in reasons:
                        reason_counts[reason] += 1
                else:
                    mapped += 1
                if source_name:
                    counts = source_counts.setdefault(source_name, Counter())
                    counts["records"] += 1
                    counts["row_matches" if source_match else "row_mismatches"] += 1

                projected["lifecycle"]["status"] = "quarantined" if is_quarantined else "active"
                projected["eligibility"] = calculate_eligibility(projected)
                for task, decision in projected["eligibility"].items():
                    eligibility_counts[f"{task}_{'eligible' if decision['eligible'] else 'ineligible'}"] += 1
                eligibility_blockers = sorted({
                    reason
                    for decision in projected["eligibility"].values()
                    for reason in decision["reason_codes"]
                })
                result = {
                    "input_line": line_number,
                    "legacy_record_id": legacy_id,
                    "new_record_id": projected["record_id"],
                    "record_type": record_type,
                    "mapping_status": "quarantined" if is_quarantined else "mapped",
                    "reason_codes": reasons,
                    "source_file": source_name,
                    "source_row": source_row,
                    "source_row_content_match": source_match,
                    "legacy_split": legacy.get("split"),
                    "projection_errors": projection_errors,
                    "eligibility_status": (
                        "eligible_for_some_task"
                        if any(decision["eligible"] for decision in projected["eligibility"].values())
                        else "ineligible_for_all_tasks"
                    ),
                    "eligibility_blockers": eligibility_blockers,
                }
                output.write(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            output.flush()
            os.fsync(output.fileno())
        if total == 0:
            raise MigrationError("The input JSONL contains no non-empty records.")

        report = {
            "manifest_version": MIGRATION_VERSION,
            "input": {
                "file_name": input_path.name,
                "sha256": input_hash,
                "bytes": input_path.stat().st_size,
                "record_count": total,
            },
            "mapping": {
                "record_type": record_type,
                "question_field": "input",
                "answer_field": "output",
                "legacy_split_policy": "preserved_in_decisions_only; recompute for release",
                "status": "dry_run_only_no_canonical_records_written",
            },
            "sources": {
                name: {
                    "sha256": source_indexes.get(name, {}).get("sha256"),
                    "records": counts["records"],
                    "row_matches": counts["row_matches"],
                    "row_mismatches": counts["row_mismatches"],
                }
                for name, counts in sorted(source_counts.items())
            },
            "counts": {
                "records": total,
                "mapped": mapped,
                "quarantined": quarantined,
                "quarantine_reasons": dict(sorted(reason_counts.items())),
                "eligibility_preview": dict(sorted(eligibility_counts.items())),
            },
            "outputs": {
                "record_decisions.jsonl": _sha256_file(decisions_path),
            },
            "notes": [
                "Original input and raw source files were read only.",
                "Mapped records remain unreviewed with unknown rights and are ineligible by policy.",
                "The legacy split is recorded for audit only; V3 release splits must be recomputed.",
                "Source-row matches establish locator/content correspondence, not factual verification or usage rights.",
            ],
        }
        (staging / "migration_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        staging.replace(report_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    report["report_dir"] = str(report_dir)
    return report


def publish_release(
    input_path: str | Path,
    dry_run_dir: str | Path,
    release_dir: str | Path,
    *,
    source_root: str | Path | None = None,
) -> dict:
    """Publish a validated, immutable V3 release from an unchanged dry-run."""
    input_path = Path(input_path).expanduser().resolve()
    dry_run_dir = Path(dry_run_dir).expanduser().resolve()
    release_dir = Path(release_dir).expanduser().resolve()
    source_root = Path(source_root).expanduser().resolve() if source_root else input_path.parent
    report_path = dry_run_dir / "migration_report.json"
    decisions_path = dry_run_dir / "record_decisions.jsonl"
    if not input_path.is_file():
        raise FileNotFoundError(f"Migration input does not exist: {input_path}")
    if not report_path.is_file() or not decisions_path.is_file():
        raise MigrationError(f"Incomplete migration dry-run directory: {dry_run_dir}")
    if release_dir.exists():
        raise FileExistsError(f"Refusing to overwrite V3 release directory: {release_dir}")

    dry_run = json.loads(report_path.read_text(encoding="utf-8"))
    if dry_run.get("manifest_version") != MIGRATION_VERSION:
        raise MigrationError("Dry-run report was produced by a different migration version.")
    if dry_run.get("input", {}).get("sha256") != _sha256_file(input_path):
        raise MigrationError("Migration input changed after the dry-run; run a new dry-run.")
    if dry_run.get("outputs", {}).get("record_decisions.jsonl") != _sha256_file(decisions_path):
        raise MigrationError("Dry-run decision file changed; run a new dry-run.")

    source_indexes = {}
    for name, source in dry_run.get("sources", {}).items():
        expected_hash = source.get("sha256")
        if not expected_hash:
            raise MigrationError(f"Raw source {name!r} was unavailable during the dry-run.")
        candidate = (source_root / name).resolve()
        if candidate.parent != source_root or not candidate.is_file():
            raise MigrationError(f"Raw source {name!r} is unavailable at publication time.")
        digest, index = _source_index(candidate)
        if digest != expected_hash:
            raise MigrationError(f"Raw source {name!r} changed after the dry-run.")
        source_indexes[name] = {"sha256": digest, "rows": index}

    release_id = release_dir.name
    record_type = dry_run.get("mapping", {}).get("record_type")
    if record_type != "knowledge.qa":
        raise MigrationError(f"Unsupported canonical record type in dry-run: {record_type!r}.")

    release_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".rama_v3_release_", dir=release_dir.parent))
    records_path = staging / "knowledge.jsonl"
    total = mapped = quarantined = unrepresentable = 0
    reason_counts: Counter[str] = Counter()
    eligibility_counts: Counter[str] = Counter()
    try:
        with decisions_path.open("r", encoding="utf-8") as decisions, records_path.open(
            "w", encoding="utf-8", newline="\n",
        ) as output:
            for line_number, legacy, parse_error in _iter_input(input_path):
                decision_line = decisions.readline()
                if not decision_line:
                    raise MigrationError("Dry-run decisions ended before the input records.")
                decision = json.loads(decision_line)
                if decision.get("input_line") != line_number:
                    raise MigrationError(f"Dry-run decision/input line mismatch at line {line_number}.")
                total += 1
                if parse_error or not isinstance(legacy, dict):
                    unrepresentable += 1
                    continue
                source_name = decision.get("source_file")
                source_row = decision.get("source_row")
                source_index = source_indexes.get(source_name, {})
                projected = _mapped_record(
                    legacy,
                    source_name=source_name,
                    source_row=source_row,
                    source_sha256=source_index.get("sha256"),
                    input_file_name=input_path.name,
                    input_sha256=dry_run["input"]["sha256"],
                    input_line=line_number,
                    new_record_id=decision["new_record_id"],
                    record_type=record_type,
                    source_match=decision.get("source_row_content_match") is True,
                    release_id=release_id,
                )
                projection_errors = validate_record(projected)
                if projection_errors:
                    unrepresentable += 1
                    continue

                is_quarantined = decision.get("mapping_status") == "quarantined"
                if is_quarantined:
                    quarantined += 1
                    for reason in decision.get("reason_codes", []):
                        reason_counts[reason] += 1
                    projected["lifecycle"]["status"] = "quarantined"
                else:
                    if decision.get("mapping_status") != "mapped":
                        raise MigrationError(f"Unknown mapping decision at input line {line_number}.")
                    mapped += 1

                projected["eligibility"] = calculate_eligibility(projected)
                for task, eligibility in projected["eligibility"].items():
                    eligibility_counts[
                        f"{task}_{'eligible' if eligibility['eligible'] else 'ineligible'}"
                    ] += 1
                record_errors = validate_record(projected)
                if record_errors:
                    raise MigrationError(
                        f"Projected record {projected['record_id']} failed V3 validation: "
                        + "; ".join(record_errors)
                    )
                output.write(json.dumps(
                    projected,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ) + "\n")
            if decisions.readline():
                raise MigrationError("Dry-run decisions contain more rows than the input.")
            output.flush()
            os.fsync(output.fileno())

        validation = validate_jsonl(records_path)
        if not validation["valid"]:
            raise MigrationError("Published JSONL failed validation: " + json.dumps(validation["errors"][:5]))
        if total != dry_run["input"]["record_count"]:
            raise MigrationError("Input record count changed after the dry-run.")

        migration_report = {
            "report_version": "rama.data.v3.published_migration.v1",
            "dry_run_report_sha256": _sha256_file(report_path),
            "dry_run_decisions_sha256": _sha256_file(decisions_path),
            "input_sha256": dry_run["input"]["sha256"],
            "counts": {
                "input_rows": total,
                "canonical_records": validation["records"],
                "active_mapped": mapped,
                "quarantined_canonical": quarantined,
                "unrepresentable_rows": unrepresentable,
                "quarantine_reasons": dict(sorted(reason_counts.items())),
                "eligibility": dict(sorted(eligibility_counts.items())),
            },
            "split_policy": "not assigned; V3 release splits require a separate group-aware build",
        }
        migration_report_path = staging / "migration_report.json"
        migration_report_path.write_text(
            json.dumps(migration_report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        manifest = {
            "manifest_version": "rama.data.v3.release.v1",
            "schema_version": "rama.data.v3",
            "release_id": release_id,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "migration_tool": MIGRATION_VERSION,
            "input": dry_run["input"],
            "sources": dry_run["sources"],
            "mapping": {
                **dry_run["mapping"],
                "status": "published_after_dry_run_review",
            },
            "counts": migration_report["counts"],
            "validation": {"valid": True, "records": validation["records"]},
            "outputs": {
                "knowledge.jsonl": _sha256_file(records_path),
                "migration_report.json": _sha256_file(migration_report_path),
            },
            "rollback": "Current SFT v2 configs and data remain unchanged; this release is not runtime-selected.",
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        staging.replace(release_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "release_dir": str(release_dir),
        "release_id": release_id,
        "counts": migration_report["counts"],
        "manifest_sha256": _sha256_file(release_dir / "manifest.json"),
        "knowledge_sha256": _sha256_file(release_dir / "knowledge.jsonl"),
    }
