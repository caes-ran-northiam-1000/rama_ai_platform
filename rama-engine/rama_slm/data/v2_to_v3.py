"""Convert Rama's flat V2 JSONL training records into Rama Data V3."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from rama_slm.data.v3_eligibility import calculate_eligibility
from rama_slm.data.v3_schema import validate_jsonl, validate_record


CONVERSION_VERSION = "rama.data.v2_to_v3.jsonl.v1"
DEFAULT_INPUT = Path("data/raw/combined_ramai01.jsonl")
DEFAULT_OUTPUT_DIR = Path("data/canonical/proposals/combined_ramai01_v3")
_TRAINING_CONTEXT_FIELDS = (
    "language",
    "topic",
    "task_operation",
    "quality_metric_status",
    "tags",
    "source_location",
)


class ConversionError(ValueError):
    """Raised when a V2 JSONL conversion cannot be published safely."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def _parse_json_line(line: str) -> object:
    return json.loads(
        line,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_json_constant,
    )


def _text_or_none(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    if value.strip().casefold() in {"nil", "null", "none", "nan", "n/a"}:
        return None
    return value.strip()


def _split_labels(value: object) -> list[str]:
    if isinstance(value, str):
        values = value.split(";")
    elif isinstance(value, list):
        values = value
    else:
        return []
    return list(dict.fromkeys(
        item.strip() for item in values
        if isinstance(item, str) and item.strip()
    ))


def _training_context(record: dict) -> str | None:
    fields = []
    for name in _TRAINING_CONTEXT_FIELDS:
        value = _text_or_none(record.get(name))
        if value is not None:
            label = "tags" if name == "tags" else name.replace("_", " ")
            fields.append(f"{label}: {value}")
    return "Primary record metadata:\n" + "\n".join(fields) if fields else None


def _duplicate_group(question: str, answer: str) -> str:
    payload = json.dumps([question, answer], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _make_record(
    legacy: dict,
    *,
    source_name: str,
    source_line: int,
    source_sha256: str,
) -> dict:
    record_id = legacy["record_id"]
    metadata = legacy.get("_combinator")
    metadata = metadata if isinstance(metadata, dict) else {}
    legacy_fields = {
        key: value for key, value in legacy.items()
        if key not in {"input", "output"}
    }
    source_reference = {
        "source_type": "v2_jsonl_record",
        "source_file": source_name,
        "source_line": source_line,
        "source_sha256": source_sha256,
        "source_record_id": record_id,
        "upstream_source_file": metadata.get("source_file"),
        "upstream_source_row": metadata.get("source_row"),
    }

    record = {
        "schema_version": "rama.data.v3",
        "record_id": record_id,
        "record_type": "knowledge.qa",
        "content": {
            "question": legacy["input"],
            "answer": legacy["output"],
            "context": _training_context(legacy),
            "answer_type": _text_or_none(legacy.get("task_operation")),
            "answer_variants": [],
            "source_record_ids": [],
            "concept_ids": [],
        },
        "classification": {
            "language": _text_or_none(legacy.get("language")),
            "domains": [],
            "topics": _split_labels(legacy.get("topic")),
            "subtopics": [],
            "concepts": [],
            "traditions": [],
            "tags": _split_labels(legacy.get("tags")),
        },
        "provenance": {
            "sources": [source_reference],
            "verification_status": None,
            "rights_status": None,
            "rights_license": None,
            "transformations": [CONVERSION_VERSION],
        },
        "quality": {
            "status": "unreviewed",
            "reviewer": None,
            "reviewed_at": None,
            "overall_score": None,
            "dimensions": {},
        },
        "dataset": {
            "dataset_id": "combined_ramai01",
            "collection": "v2_jsonl_conversion",
            "lineage": [
                f"{source_name}#{source_line}",
                record_id,
            ],
            "release_id": None,
            "source_group": None,
            "duplicate_group": _duplicate_group(legacy["input"], legacy["output"]),
            "split": None,
        },
        "eligibility": {},
        "lifecycle": {"status": "active"},
        "extensions": {
            "legacy_fields": legacy_fields,
            "training_compatibility": {
                "profile": "rama.sft.v2.flat",
            },
        },
    }
    record["eligibility"] = calculate_eligibility(record)
    return record


def _write_jsonl_line(handle, record: dict) -> None:
    handle.write(json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ) + "\n")


def convert_v2_jsonl(
    input_path: str | Path = DEFAULT_INPUT,
    output_dir: str | Path = DEFAULT_OUTPUT_DIR,
) -> dict:
    """Convert a flat V2 JSONL file into an immutable V3 proposal bundle."""
    input_path = Path(input_path).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"V2 JSONL input does not exist: {input_path}")
    if output_dir == input_path or input_path.is_relative_to(output_dir):
        raise ConversionError("The V3 output directory must not contain or replace its input.")
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite conversion output: {output_dir}")

    input_sha256 = _sha256_file(input_path)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))
    records_path = staging / "knowledge.jsonl"
    excluded_path = staging / "excluded_records.jsonl"
    report_path = staging / "conversion_report.json"
    reason_counts: Counter[str] = Counter()
    split_counts: Counter[str] = Counter()
    source_file_counts: Counter[str] = Counter()
    record_id_counts: Counter[str] = Counter()
    input_records = 0
    malformed_json = 0

    try:
        with input_path.open("r", encoding="utf-8") as source:
            for line_number, line in enumerate(source, 1):
                if not line.strip():
                    continue
                input_records += 1
                try:
                    legacy = _parse_json_line(line)
                except (json.JSONDecodeError, ValueError):
                    malformed_json += 1
                    continue
                if isinstance(legacy, dict):
                    record_id = legacy.get("record_id")
                    if isinstance(record_id, str) and record_id.strip():
                        record_id_counts[record_id] += 1

        counts = {
            "converted_records": 0,
            "excluded_records": 0,
            "conversion_errors": 0,
            "malformed_json": malformed_json,
            "non_object_records": 0,
            "duplicate_record_ids": 0,
            "missing_record_ids": 0,
            "missing_question": 0,
            "missing_answer": 0,
            "invalid_v3_records": 0,
        }

        with (
            input_path.open("r", encoding="utf-8") as source,
            records_path.open("w", encoding="utf-8", newline="\n") as converted,
            excluded_path.open("w", encoding="utf-8", newline="\n") as excluded,
        ):
            for line_number, line in enumerate(source, 1):
                if not line.strip():
                    continue
                reasons: list[str] = []
                raw_record = None
                try:
                    raw_record = _parse_json_line(line)
                except (json.JSONDecodeError, ValueError) as exc:
                    reasons.append("malformed_json")
                    details = str(exc)
                    counts["conversion_errors"] += 1
                    counts["excluded_records"] += 1
                    counts["malformed_json"] += 0
                    excluded.write(json.dumps({
                        "source_line": line_number,
                        "record_id": None,
                        "reason_codes": reasons,
                        "diagnostics": [details],
                        "raw_line_sha256": hashlib.sha256(line.encode("utf-8")).hexdigest(),
                        "raw_line": line.rstrip("\r\n"),
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
                    reason_counts.update(reasons)
                    continue

                if not isinstance(raw_record, dict):
                    reasons.append("record_not_object")
                    counts["non_object_records"] += 1
                    counts["conversion_errors"] += 1
                else:
                    record_id = raw_record.get("record_id")
                    if not isinstance(record_id, str) or not record_id.strip():
                        reasons.append("missing_record_id")
                        counts["missing_record_ids"] += 1
                        counts["conversion_errors"] += 1
                    elif record_id_counts[record_id] > 1:
                        reasons.append("duplicate_record_id")
                        counts["duplicate_record_ids"] += 1
                        counts["conversion_errors"] += 1
                    question = raw_record.get("input")
                    answer = raw_record.get("output")
                    if not isinstance(question, str) or not question.strip():
                        reasons.append("missing_question")
                        counts["missing_question"] += 1
                    if not isinstance(answer, str) or not answer.strip():
                        reasons.append("missing_answer")
                        counts["missing_answer"] += 1

                if reasons:
                    reasons = list(dict.fromkeys(reasons))
                    counts["excluded_records"] += 1
                    reason_counts.update(reasons)
                    excluded.write(json.dumps({
                        "source_line": line_number,
                        "record_id": (
                            raw_record.get("record_id")
                            if isinstance(raw_record, dict) else None
                        ),
                        "reason_codes": reasons,
                        "source_record": raw_record,
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
                    continue

                try:
                    record = _make_record(
                        raw_record,
                        source_name=input_path.name,
                        source_line=line_number,
                        source_sha256=input_sha256,
                    )
                    validation_errors = validate_record(record)
                    if validation_errors:
                        raise ConversionError("; ".join(validation_errors))
                except (KeyError, TypeError, ValueError) as exc:
                    counts["conversion_errors"] += 1
                    counts["excluded_records"] += 1
                    counts["invalid_v3_records"] += 1
                    reason_counts["invalid_v3_record"] += 1
                    excluded.write(json.dumps({
                        "source_line": line_number,
                        "record_id": raw_record.get("record_id"),
                        "reason_codes": ["invalid_v3_record"],
                        "diagnostics": [str(exc)],
                        "source_record": raw_record,
                    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
                    continue

                _write_jsonl_line(converted, record)
                counts["converted_records"] += 1
                legacy_split = raw_record.get("split")
                split_counts[str(legacy_split) if legacy_split is not None else "<null>"] += 1
                metadata = raw_record.get("_combinator")
                source_file = metadata.get("source_file") if isinstance(metadata, dict) else None
                source_file_counts[str(source_file) if source_file is not None else "<null>"] += 1

        if _sha256_file(input_path) != input_sha256:
            raise ConversionError("V2 JSONL input changed while it was being converted.")
        validation = validate_jsonl(records_path)
        if not validation["valid"]:
            raise ConversionError(
                "Converted V3 JSONL failed validation: "
                + "; ".join(
                    error for row in validation["errors"][:5]
                    for error in row.get("errors", [])
                )
            )

        if counts["converted_records"] + counts["excluded_records"] != input_records:
            raise ConversionError("Conversion counts do not reconcile with non-empty input lines.")

        report = {
            "conversion_version": CONVERSION_VERSION,
            "input_file": input_path.name,
            "input_sha256": input_sha256,
            "input_records": input_records,
            **counts,
            "excluded_by_reason": dict(sorted(reason_counts.items())),
            "legacy_split_counts_for_converted_records": dict(sorted(split_counts.items())),
            "upstream_source_file_counts": dict(sorted(source_file_counts.items())),
            "record_id_policy": "Preserve each unique non-empty V2 record_id exactly; records without one or with duplicate IDs are excluded.",
            "split_policy": "Legacy V2 split labels are retained in extensions.legacy_fields and are not assigned to dataset.split; use the V3 group-split manifest before task export.",
            "field_mapping": {
                "input": "content.question (exact text)",
                "output": "content.answer (exact text)",
                "language": "classification.language (null remains null)",
                "topic": "classification.topics (semicolon-separated values split; original retained)",
                "tags": "classification.tags (semicolon-separated values split; original retained)",
                "task_operation": "content.answer_type",
                "V2 training metadata": "content.context, formatted as Primary record metadata in the V2 field order",
                "V2 trainer behavior": "extensions.training_compatibility selects the existing V2 system prompt and Record context marker in the V3 trainer",
                "source_location_and_combinator_metadata": "provenance.sources and extensions.legacy_fields",
                "record_id": "record_id, preserved exactly",
                "split": "extensions.legacy_fields.split only; V3 split remains null",
                "rights_and_review": "remain unknown/unreviewed; no approval or verification is inferred",
                "unmapped_original_fields": "extensions.legacy_fields",
            },
            "information_loss_and_ambiguity": [
                "The V2 records are single-turn input/output examples, not multi-turn conversations; they map to knowledge.qa.",
                "The V2 source has no explicit rights evidence or human review decisions; V3 rights/source verification remain null and quality.status is unreviewed.",
                "Original split labels are preserved for audit only; V3 group-aware splits must be generated separately.",
                "Semicolon-delimited topic and tag strings are split for V3 classification; exact original values remain in extensions.legacy_fields.",
                "Rows with an empty question or answer cannot satisfy knowledge.qa and are listed with their source record in excluded_records.jsonl.",
                "Lifecycle is initialized as active because the V2 source has no lifecycle field; this is not an approval decision.",
            ],
            "validation": {
                "valid": validation["valid"],
                "records": validation["records"],
                "errors": len(validation["errors"]),
            },
            "output_sha256": _sha256_file(records_path),
            "excluded_records_sha256": _sha256_file(excluded_path),
        }
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.rename(staging, output_dir)
        return {
            **report,
            "output_dir": str(output_dir),
            "output_file": str(output_dir / records_path.name),
            "report_file": str(output_dir / report_path.name),
            "excluded_file": str(output_dir / excluded_path.name),
        }
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise
