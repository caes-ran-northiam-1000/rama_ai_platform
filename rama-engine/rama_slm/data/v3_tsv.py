"""Convert legacy Rama question/answer TSV files into V3 knowledge records."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from rama_slm.data.v3_eligibility import calculate_eligibility
from rama_slm.data.v3_schema import validate_jsonl, validate_record


TRANSFORMATION_VERSION = "rama.data.v3.tsv_import.v1"
REQUIRED_COLUMNS = {"input", "output"}


class TSVImportError(ValueError):
    """Raised when a source TSV cannot be safely converted."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _text_or_none(value: str | None) -> str | None:
    value = value.strip() if isinstance(value, str) else ""
    return value or None


def _tags(value: str | None) -> list[str]:
    if not value:
        return []
    return list(dict.fromkeys(
        tag.strip()
        for tag in value.split(";")
        if tag.strip() and tag.strip().casefold() != "none"
    ))


def _pair_digest(question: str, answer: str) -> str:
    payload = json.dumps([question, answer], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _source_reference(
    source_location: str | None,
    *,
    source_file: str,
    source_line: int,
    source_sha256: str,
    source_record_id: str | None,
) -> dict | None:
    locator = _text_or_none(source_location)
    if locator is None or locator.casefold() == "not applicable":
        return None
    parsed = urlsplit(locator)
    source_type = "url" if parsed.scheme in {"http", "https"} and parsed.netloc else "legacy_source_location"
    return {
        "source_type": source_type,
        "locator": locator,
        "source_file": source_file,
        "source_line": source_line,
        "source_sha256": source_sha256,
        "source_record_id": source_record_id,
    }


def _record_from_row(
    row: dict[str, str | None],
    *,
    source_file: str,
    source_line: int,
    source_sha256: str,
) -> dict:
    question = row.get("input") or ""
    answer = row.get("output") or ""
    legacy_id = _text_or_none(row.get("record_id"))
    record_id = legacy_id or f"RAMA01_ROW_{source_line:06d}"
    source = _source_reference(
        row.get("source_location"),
        source_file=source_file,
        source_line=source_line,
        source_sha256=source_sha256,
        source_record_id=legacy_id,
    )
    sources = [source] if source else []
    legacy_fields = {
        key: value or ""
        for key, value in row.items()
        if key not in {"input", "output"}
    }
    record = {
        "schema_version": "rama.data.v3",
        "record_id": record_id,
        "record_type": "knowledge.qa",
        "content": {
            "question": question,
            "answer": answer,
            "context": None,
            "answer_type": _text_or_none(row.get("task_operation")),
            "answer_variants": [],
            "source_record_ids": [],
            "concept_ids": [],
        },
        "classification": {
            "language": _text_or_none(row.get("language")),
            "domains": [],
            "topics": [value] if (value := _text_or_none(row.get("topic"))) else [],
            "subtopics": [],
            "concepts": [],
            "traditions": [],
            "tags": _tags(row.get("tags")),
        },
        "provenance": {
            "sources": sources,
            "verification_status": "unverified",
            "rights_status": "unknown",
            "transformations": [TRANSFORMATION_VERSION],
        },
        "quality": {
            "status": "unreviewed",
            "reviewer": None,
            "reviewed_at": None,
            "overall_score": None,
            "dimensions": {},
        },
        "dataset": {
            "dataset_id": "ramai01",
            "collection": "ramai01_legacy_tsv",
            "lineage": [f"{source_file}#{source_line}", *([legacy_id] if legacy_id else [])],
            "duplicate_group": _pair_digest(question, answer),
        },
        "eligibility": {},
        "lifecycle": {"status": "active"},
        "extensions": {"legacy_fields": legacy_fields},
    }
    record["eligibility"] = calculate_eligibility(record)
    return record


def convert_qa_tsv(
    input_path: str | Path,
    output_path: str | Path,
) -> dict:
    """Convert a TSV to validated V3 JSONL; refuse to overwrite existing output."""
    input_path = Path(input_path).expanduser().resolve()
    output_path = Path(output_path).expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"TSV input does not exist: {input_path}")
    if input_path == output_path:
        raise TSVImportError("Input and output paths must be different.")
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite V3 output: {output_path}")

    input_sha256 = _sha256_file(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    record_count = 0
    ids: set[str] = set()
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=output_path.parent,
            prefix=f".{output_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary_path = Path(output.name)
            with input_path.open("r", encoding="utf-8-sig", newline="") as source:
                reader = csv.DictReader(source, delimiter="\t", strict=True)
                headers = reader.fieldnames or []
                if len(headers) != len(set(headers)):
                    raise TSVImportError("TSV contains duplicate column names.")
                if not REQUIRED_COLUMNS.issubset(headers):
                    missing = ", ".join(sorted(REQUIRED_COLUMNS - set(headers)))
                    raise TSVImportError(f"TSV is missing required columns: {missing}")

                for row in reader:
                    source_line = reader.line_num
                    if None in row:
                        raise TSVImportError(f"Unexpected extra TSV fields at physical line {source_line}.")
                    if not any((value or "").strip() for value in row.values()):
                        continue
                    question = row.get("input") or ""
                    answer = row.get("output") or ""
                    if not question.strip() or not answer.strip():
                        raise TSVImportError(
                            f"Question or answer is empty at physical line {source_line}."
                        )
                    record = _record_from_row(
                        row,
                        source_file=input_path.name,
                        source_line=source_line,
                        source_sha256=input_sha256,
                    )
                    if record["record_id"] in ids:
                        raise TSVImportError(
                            f"Duplicate record_id {record['record_id']!r} at physical line {source_line}."
                        )
                    errors = validate_record(record)
                    if errors:
                        raise TSVImportError(
                            f"Invalid V3 record at physical line {source_line}: " + "; ".join(errors)
                        )
                    ids.add(record["record_id"])
                    output.write(json.dumps(
                        record,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ) + "\n")
                    record_count += 1
            output.flush()
            os.fsync(output.fileno())

        if _sha256_file(input_path) != input_sha256:
            raise TSVImportError("TSV input changed while it was being converted.")
        validation = validate_jsonl(temporary_path)
        if not validation["valid"] or validation["records"] != record_count:
            raise TSVImportError(
                "Generated V3 JSONL failed validation: "
                + json.dumps(validation["errors"][:5], ensure_ascii=False)
            )
        try:
            os.link(temporary_path, output_path)
        except FileExistsError:
            raise FileExistsError(f"Refusing to overwrite V3 output: {output_path}") from None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return {
        "input": str(input_path),
        "input_sha256": input_sha256,
        "output": str(output_path),
        "output_sha256": _sha256_file(output_path),
        "records": record_count,
        "valid": True,
    }
