"""Apply evidence-backed, immutable review decisions to Rama Data V3 records."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from rama_slm.data.v3_eligibility import (
    REVIEW_AUTHORITY,
    TASK_RECORD_TYPES,
    calculate_eligibility,
)
from rama_slm.data.v3_schema import validate_jsonl, validate_record


class ReviewError(ValueError):
    """Raised when a V3 review decision is incomplete or invalid."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    from datetime import datetime

    try:
        timestamp = datetime.fromisoformat(
            value[:-1] + "+00:00" if value.endswith("Z") else value
        )
    except ValueError:
        return False
    return timestamp.tzinfo is not None and timestamp.utcoffset() is not None


def _evidence(
    payload: dict,
    *,
    evidence_root: Path,
    label: str,
    required: bool,
) -> tuple[str | None, str | None]:
    path_value = payload.get("evidence_path")
    digest = payload.get("evidence_sha256")
    if not required and path_value is None and digest is None:
        return None, None
    if not isinstance(path_value, str) or not path_value.strip():
        raise ReviewError(f"{label} requires an evidence_path.")
    if not isinstance(digest, str) or len(digest) != 64:
        raise ReviewError(f"{label} requires a SHA-256 evidence_sha256.")
    try:
        evidence_path = (evidence_root / path_value).resolve(strict=True)
        evidence_path.relative_to(evidence_root)
    except (OSError, ValueError) as exc:
        raise ReviewError(f"{label} evidence is missing or outside --evidence-root.") from exc
    if not evidence_path.is_file():
        raise ReviewError(f"{label} evidence must be a regular file.")
    actual = _sha256_file(evidence_path)
    if actual != digest:
        raise ReviewError(f"{label} evidence hash does not match: {path_value}.")
    return path_value, actual


def _validate_decision(
    record: dict,
    decision: object,
    *,
    evidence_root: Path,
) -> dict:
    if not isinstance(decision, dict):
        raise ReviewError("Each review decision must be a JSON object.")
    allowed = {
        "record_id", "reviewer", "reviewed_at", "answer_quality",
        "source_verification", "rights", "task_approvals",
    }
    extra = set(decision) - allowed
    missing = allowed - set(decision)
    if extra or missing:
        details = []
        if missing:
            details.append("missing fields: " + ", ".join(sorted(missing)))
        if extra:
            details.append("unknown fields: " + ", ".join(sorted(extra)))
        raise ReviewError("; ".join(details))
    if decision.get("record_id") != record.get("record_id"):
        raise ReviewError("Review decision record_id does not match the canonical record.")
    if decision.get("reviewer") != REVIEW_AUTHORITY:
        raise ReviewError(f"reviewer must be the nominated authority {REVIEW_AUTHORITY!r}.")
    if not _is_timestamp(decision.get("reviewed_at")):
        raise ReviewError("reviewed_at must be an ISO 8601 timestamp with timezone.")

    answer_quality = decision.get("answer_quality")
    if not isinstance(answer_quality, dict) or set(answer_quality) != {
        "status", "notes", "criteria",
    }:
        raise ReviewError("answer_quality must include status, notes, and criteria.")
    if answer_quality["status"] not in {"approved", "rejected", "needs_revision"}:
        raise ReviewError("answer_quality.status is unsupported.")
    if not isinstance(answer_quality["notes"], str) or not answer_quality["notes"].strip():
        raise ReviewError("answer_quality.notes must explain the decision.")
    criteria = answer_quality["criteria"]
    required_criteria = {"accuracy", "clarity", "scope", "fairness"}
    if not isinstance(criteria, dict) or set(criteria) != required_criteria:
        raise ReviewError("answer_quality.criteria must score accuracy, clarity, scope, and fairness.")
    if any(value not in {"pass", "fail", "not_applicable"} for value in criteria.values()):
        raise ReviewError("answer_quality criteria values must be pass, fail, or not_applicable.")
    if answer_quality["status"] == "approved" and any(
        value == "fail" for value in criteria.values()
    ):
        raise ReviewError("An answer-quality review with a failed criterion cannot be approved.")

    source_review = decision.get("source_verification")
    if not isinstance(source_review, dict) or set(source_review) != {
        "status", "notes", "evidence_path", "evidence_sha256",
    }:
        raise ReviewError(
            "source_verification must include status, notes, evidence_path, and evidence_sha256."
        )
    if source_review["status"] not in {
        "verified", "partially_verified", "unverified", "not_applicable",
    }:
        raise ReviewError("source_verification.status is unsupported.")
    if not isinstance(source_review["notes"], str) or not source_review["notes"].strip():
        raise ReviewError("source_verification.notes must explain the decision.")
    source_path, source_digest = _evidence(
        source_review,
        evidence_root=evidence_root,
        label="source_verification",
        required=source_review["status"] == "verified",
    )

    rights = decision.get("rights")
    if not isinstance(rights, dict) or set(rights) != {
        "status", "license", "evidence_path", "evidence_sha256",
        "permitted_uses", "notes",
    }:
        raise ReviewError(
            "rights must include status, license, evidence_path, evidence_sha256, "
            "permitted_uses, and notes."
        )
    if rights["status"] not in {"known_permitted", "restricted", "unknown", "not_applicable"}:
        raise ReviewError("rights.status is unsupported.")
    if not isinstance(rights["notes"], str) or not rights["notes"].strip():
        raise ReviewError("rights.notes must explain the decision.")
    permitted_uses = rights["permitted_uses"]
    if not isinstance(permitted_uses, list) or any(
        use not in TASK_RECORD_TYPES for use in permitted_uses
    ) or len(permitted_uses) != len(set(permitted_uses)):
        raise ReviewError("rights.permitted_uses must be unique supported task names.")
    if rights["status"] == "known_permitted":
        if not isinstance(rights["license"], str) or not rights["license"].strip():
            raise ReviewError("known_permitted rights require an explicit license name.")
        if not permitted_uses:
            raise ReviewError("known_permitted rights require at least one permitted task.")
        rights_path, rights_digest = _evidence(
            rights,
            evidence_root=evidence_root,
            label="rights",
            required=True,
        )
    else:
        if rights["license"] not in (None, "") or permitted_uses:
            raise ReviewError(
                "Non-permitted or unknown rights cannot declare a license or permitted uses."
            )
        rights_path, rights_digest = _evidence(
            rights,
            evidence_root=evidence_root,
            label="rights",
            required=False,
        )

    task_approvals = decision.get("task_approvals")
    if not isinstance(task_approvals, dict):
        raise ReviewError("task_approvals must be an object.")
    for task, approval in task_approvals.items():
        if task not in TASK_RECORD_TYPES or record["record_type"] not in TASK_RECORD_TYPES[task]:
            raise ReviewError(
                f"Task {task!r} is not valid for record type {record['record_type']!r}."
            )
        if not isinstance(approval, dict) or set(approval) != {"status", "rationale"}:
            raise ReviewError(f"task_approvals.{task} must include status and rationale.")
        if approval["status"] not in {"approved", "rejected", "needs_revision"}:
            raise ReviewError(f"task_approvals.{task}.status is unsupported.")
        if not isinstance(approval["rationale"], str) or not approval["rationale"].strip():
            raise ReviewError(f"task_approvals.{task}.rationale must explain the decision.")
        if approval["status"] == "approved" and task not in permitted_uses:
            raise ReviewError(
                f"Task {task!r} cannot be approved unless the explicit license permits it."
            )

    return {
        "reviewer": REVIEW_AUTHORITY,
        "reviewed_at": decision["reviewed_at"],
        "answer_quality": answer_quality,
        "source_verification": {
            **source_review,
            "evidence_path": source_path,
            "evidence_sha256": source_digest,
        },
        "rights": {
            **rights,
            "evidence_path": rights_path,
            "evidence_sha256": rights_digest,
        },
        "task_approvals": task_approvals,
    }


def _apply_decision(record: dict, decision: dict) -> dict:
    provenance = record["provenance"]
    quality = record["quality"]
    evaluations = quality.setdefault("evaluations", {})
    if not isinstance(evaluations, dict):
        raise ReviewError(f"{record['record_id']}: quality.evaluations must be an object.")

    reviewer = decision["reviewer"]
    reviewed_at = decision["reviewed_at"]
    answer_quality = decision["answer_quality"]
    quality["status"] = answer_quality["status"]
    quality["reviewer"] = reviewer
    quality["reviewed_at"] = reviewed_at
    evaluations["answer_quality"] = {
        "status": answer_quality["status"],
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "notes": answer_quality["notes"],
        "criteria": answer_quality["criteria"],
    }
    source_review = decision["source_verification"]
    provenance["verification_status"] = source_review["status"]
    evaluations["source_verification"] = {
        "status": source_review["status"],
        "reviewer": reviewer,
        "reviewed_at": reviewed_at,
        "notes": source_review["notes"],
        **({
            "evidence_path": source_review["evidence_path"],
            "evidence_sha256": source_review["evidence_sha256"],
        } if source_review["evidence_path"] else {}),
    }

    rights = decision["rights"]
    provenance["rights_status"] = rights["status"]
    provenance.pop("rights_attestation", None)
    if rights["status"] == "known_permitted":
        provenance["rights_license"] = rights["license"]
        provenance["rights_attestation"] = {
            "license": rights["license"],
            "evidence_path": rights["evidence_path"],
            "evidence_sha256": rights["evidence_sha256"],
            "permitted_uses": rights["permitted_uses"],
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
        }
    elif rights["license"] in (None, ""):
        provenance.pop("rights_license", None)

    evaluations["task_approvals"] = {
        task: {
            "status": approval["status"],
            "reviewer": reviewer,
            "reviewed_at": reviewed_at,
            "rationale": approval["rationale"],
        }
        for task, approval in decision["task_approvals"].items()
    }
    record["eligibility"] = calculate_eligibility(record)
    return record


def apply_review_file(
    records_path: str | Path,
    decisions_path: str | Path,
    output_path: str | Path,
    *,
    evidence_root: str | Path,
) -> dict:
    """Create a new reviewed JSONL file; never mutate or overwrite canonical input."""
    records_path = Path(records_path).expanduser().resolve()
    decisions_path = Path(decisions_path).expanduser().resolve()
    output_path = Path(output_path).expanduser().resolve()
    evidence_root = Path(evidence_root).expanduser().resolve()
    if not records_path.is_file() or not decisions_path.is_file():
        raise FileNotFoundError("Records and review-decision JSONL files must both exist.")
    if output_path in {records_path, decisions_path}:
        raise ReviewError("Output must be a new path, separate from both inputs.")
    if output_path.exists():
        raise FileExistsError(f"Refusing to overwrite reviewed output: {output_path}")
    input_hash = _sha256_file(records_path)
    decisions_hash = _sha256_file(decisions_path)
    source_validation = validate_jsonl(records_path)
    if not source_validation["valid"]:
        raise ReviewError("Input records failed V3 validation.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    database_path = None
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=output_path.parent, prefix=".v3_reviews_", suffix=".sqlite", delete=False,
        ) as temp_db:
            database_path = Path(temp_db.name)
        with closing(sqlite3.connect(database_path)) as database:
            database.execute(
                "CREATE TABLE decisions (record_id TEXT PRIMARY KEY, payload TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0)"
            )
            with decisions_path.open("r", encoding="utf-8") as handle:
                for line_number, line in enumerate(handle, 1):
                    if not line.strip():
                        continue
                    try:
                        decision = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ReviewError(f"Invalid decision JSON at line {line_number}: {exc}") from exc
                    if not isinstance(decision, dict) or not isinstance(decision.get("record_id"), str):
                        raise ReviewError(f"Review decision line {line_number} needs a record_id.")
                    try:
                        database.execute(
                            "INSERT INTO decisions(record_id, payload) VALUES (?, ?)",
                            (decision["record_id"], json.dumps(decision, ensure_ascii=False)),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise ReviewError(
                            f"Duplicate review decision for {decision['record_id']!r}."
                        ) from exc
            database.commit()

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
                applied = 0
                eligible_counts = {task: 0 for task in TASK_RECORD_TYPES}
                with records_path.open("r", encoding="utf-8") as source:
                    for line_number, line in enumerate(source, 1):
                        if not line.strip():
                            continue
                        record = json.loads(line)
                        row = database.execute(
                            "SELECT payload FROM decisions WHERE record_id = ?",
                            (record["record_id"],),
                        ).fetchone()
                        if row is not None:
                            decision = _validate_decision(
                                record,
                                json.loads(row[0]),
                                evidence_root=evidence_root,
                            )
                            record = _apply_decision(record, decision)
                            database.execute(
                                "UPDATE decisions SET used = 1 WHERE record_id = ?",
                                (record["record_id"],),
                            )
                            applied += 1
                        errors = validate_record(record)
                        if errors:
                            raise ReviewError(
                                f"Invalid reviewed record at line {line_number}: "
                                + "; ".join(errors)
                            )
                        for task, allowed_types in TASK_RECORD_TYPES.items():
                            if (
                                record["record_type"] in allowed_types
                                and record["eligibility"][task]["eligible"]
                            ):
                                eligible_counts[task] += 1
                        output.write(json.dumps(
                            record,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ) + "\n")
                unused = database.execute(
                    "SELECT record_id FROM decisions WHERE used = 0 LIMIT 1"
                ).fetchone()
                if unused:
                    raise ReviewError(f"Review decision references unknown record {unused[0]!r}.")
                output.flush()
                os.fsync(output.fileno())

        if _sha256_file(records_path) != input_hash or _sha256_file(decisions_path) != decisions_hash:
            raise ReviewError("Review inputs changed during processing.")
        validation = validate_jsonl(temporary_path)
        if not validation["valid"]:
            raise ReviewError("Reviewed output failed V3 validation.")
        try:
            os.link(temporary_path, output_path)
        except FileExistsError:
            raise FileExistsError(f"Refusing to overwrite reviewed output: {output_path}") from None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        if database_path is not None:
            database_path.unlink(missing_ok=True)

    return {
        "records": source_validation["records"],
        "review_decisions_applied": applied,
        "eligible_records_by_task": eligible_counts,
        "output": str(output_path),
        "output_sha256": _sha256_file(output_path),
        "valid": True,
    }
