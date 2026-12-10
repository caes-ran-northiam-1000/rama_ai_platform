"""Deterministic V3 split manifests and local/reviewed task exports."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from rama_slm.data.v3_eligibility import (
    ELIGIBILITY_POLICY_VERSION,
    TASK_RECORD_TYPES,
    calculate_eligibility,
    calculate_local_training_eligibility,
)
from rama_slm.data.v3_schema import validate_jsonl, validate_record
from rama_slm.knowledge.retriever import build_search_index


SPLIT_VERSION = "rama.data.v3.group_split.v1"
EXPORT_VERSION = "rama.data.v3.task_export.v1"
SPLITS = ("train", "validation", "test")


class ExportError(ValueError):
    """Raised when a V3 split or task export cannot be built safely."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_sft_export_manifest(
    manifest_path: str | Path,
    *,
    require_release_eligible: bool = False,
) -> dict:
    """Verify export integrity; optionally require formal release eligibility."""
    manifest_path = Path(manifest_path).expanduser().resolve()
    if not manifest_path.is_file():
        raise ExportError(f"V3 SFT export manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExportError(f"Cannot read V3 SFT export manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ExportError("V3 SFT export manifest must contain a JSON object.")
    if (
        manifest.get("schema_version") != "rama.data.v3"
        or manifest.get("task") != "sft"
        or manifest.get("status") != "ready"
    ):
        raise ExportError("Manifest is not a ready Rama Data V3 SFT export.")
    export_scope = manifest.get("export_scope")
    release_eligible = manifest.get("release_eligible")
    if export_scope not in {
        "local_training", "local_personal_unreviewed", "release_reviewed",
    } or not isinstance(release_eligible, bool):
        raise ExportError("V3 SFT manifest has an unsupported export scope or release status.")
    if (export_scope == "release_reviewed") != release_eligible:
        raise ExportError("V3 SFT export scope and release-eligibility status are inconsistent.")
    if require_release_eligible and (
        export_scope != "release_reviewed" or release_eligible is not True
    ):
        raise ExportError("This operation requires a release-reviewed, release-eligible V3 export.")

    counts = manifest.get("counts")
    exported_counts = counts.get("exported_by_split") if isinstance(counts, dict) else None
    output_hashes = manifest.get("outputs")
    if not isinstance(exported_counts, dict) or not isinstance(output_hashes, dict):
        raise ExportError("V3 SFT export manifest is missing split counts or output hashes.")
    export_dir = manifest_path.parent
    verified_counts = {}
    for split in SPLITS:
        filename = f"{split}.jsonl"
        expected_count = exported_counts.get(split)
        expected_hash = output_hashes.get(filename)
        data_path = export_dir / filename
        if type(expected_count) is not int or expected_count <= 0:
            raise ExportError(f"V3 SFT manifest has an invalid {split} record count.")
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise ExportError(f"V3 SFT manifest has no valid SHA-256 for {filename}.")
        if not data_path.is_file():
            raise ExportError(f"V3 SFT export is missing {filename}.")
        if _sha256_file(data_path) != expected_hash:
            raise ExportError(f"V3 SFT export hash does not match the manifest for {filename}.")
        with data_path.open("r", encoding="utf-8") as handle:
            actual_count = sum(1 for line in handle if line.strip())
        if actual_count != expected_count:
            raise ExportError(
                f"V3 SFT export count mismatch for {filename}: "
                f"manifest={expected_count}, file={actual_count}."
            )
        verified_counts[split] = actual_count

    source = manifest.get("input")
    split_manifest = manifest.get("split_manifest")
    if not isinstance(source, dict) or not re.fullmatch(
        r"[0-9a-f]{64}", str(source.get("sha256", "")),
    ):
        raise ExportError("V3 SFT manifest has no valid source-data hash.")
    if (
        not isinstance(split_manifest, dict)
        or not re.fullmatch(r"[0-9a-f]{64}", str(split_manifest.get("sha256", "")))
        or not re.fullmatch(r"[0-9a-f]{64}", str(split_manifest.get("assignments_sha256", "")))
    ):
        raise ExportError("V3 SFT manifest has incomplete split-manifest lineage.")
    return {
        "path": str(manifest_path),
        "sha256": _sha256_file(manifest_path),
        "export_scope": export_scope,
        "release_eligible": release_eligible is True,
        "source": source,
        "split_manifest": split_manifest,
        "counts": verified_counts,
    }


def _iter_records(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if line.strip():
                yield line_number, json.loads(line)


def _group_tokens(record: dict) -> list[str]:
    dataset = record.get("dataset", {})
    content = record.get("content", {})
    tokens = []
    for field in ("source_group", "duplicate_group"):
        value = dataset.get(field) if isinstance(dataset, dict) else None
        if isinstance(value, str) and value.strip():
            tokens.append(f"{field}:{value}")
    if isinstance(content, dict):
        for field in ("conversation_id", "split_group"):
            value = content.get(field)
            if isinstance(value, str) and value.strip():
                tokens.append(f"{field}:{value}")
        if record.get("record_type") == "preference.dpo":
            prompt = json.dumps(content.get("prompt"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            tokens.append("preference_prompt:" + hashlib.sha256(prompt.encode("utf-8")).hexdigest())
    return tokens or ["record_id:" + record["record_id"]]


def _find(parent: dict[str, str], item: str) -> str:
    root = item
    while parent[root] != root:
        root = parent[root]
    while parent[item] != item:
        next_item = parent[item]
        parent[item] = root
        item = next_item
    return root


def _union(parent: dict[str, str], left: str, right: str) -> None:
    left_root = _find(parent, left)
    right_root = _find(parent, right)
    if left_root != right_root:
        root, child = sorted((left_root, right_root))
        parent[child] = root


def _split_for(group_id: str, seed: int, train_fraction: float, validation_fraction: float) -> str:
    digest = hashlib.sha256(f"{SPLIT_VERSION}\0{seed}\0{group_id}".encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], "big") / 2**64
    if value < train_fraction:
        return "train"
    if value < train_fraction + validation_fraction:
        return "validation"
    return "test"


def _new_staging(output_dir: Path) -> Path:
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite V3 output directory: {output_dir}")
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f".{output_dir.name}.", dir=output_dir.parent))


def _publish_directory(staging: Path, output_dir: Path) -> None:
    if output_dir.exists():
        raise FileExistsError(f"Refusing to overwrite V3 output directory: {output_dir}")
    os.rename(staging, output_dir)


def build_group_splits(
    records_path: str | Path,
    output_dir: str | Path,
    *,
    seed: int = 17,
    train_fraction: float = 0.8,
    validation_fraction: float = 0.1,
) -> dict:
    """Build deterministic, transitive group splits without editing canonical records."""
    records_path = Path(records_path).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    if not records_path.is_file():
        raise FileNotFoundError(f"V3 input does not exist: {records_path}")
    if not 0 < train_fraction < 1 or not 0 < validation_fraction < 1:
        raise ExportError("Train and validation fractions must be between zero and one.")
    if train_fraction + validation_fraction >= 1:
        raise ExportError("Train and validation fractions must sum to less than one.")
    validation = validate_jsonl(records_path)
    if not validation["valid"]:
        raise ExportError("Split input failed V3 validation.")
    input_hash = _sha256_file(records_path)
    parent: dict[str, str] = {}
    record_groups: dict[str, list[str]] = {}
    for line_number, record in _iter_records(records_path):
        if record["dataset"].get("split") is not None:
            raise ExportError(
                f"Canonical input already has dataset.split at line {line_number}; "
                "remove legacy assignments only through a reviewed new release."
            )
        tokens = _group_tokens(record)
        record_groups[record["record_id"]] = tokens
        for token in tokens:
            parent.setdefault(token, token)
        for token in tokens[1:]:
            _union(parent, tokens[0], token)

    assignments = {}
    counts = Counter()
    id_digests = {split: hashlib.sha256() for split in SPLITS}
    for record_id, tokens in record_groups.items():
        group_id = _find(parent, tokens[0])
        split = _split_for(group_id, seed, train_fraction, validation_fraction)
        assignments[record_id] = (split, group_id)
        counts[split] += 1
        id_digests[split].update((record_id + "\n").encode("utf-8"))

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = _new_staging(output_dir)
    try:
        assignment_path = staging / "assignments.jsonl"
        with assignment_path.open("w", encoding="utf-8", newline="\n") as handle:
            for record_id in sorted(assignments):
                split, group_id = assignments[record_id]
                handle.write(json.dumps({
                    "record_id": record_id,
                    "split": split,
                    "group_id": group_id,
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
        # Count distinct groups explicitly; this remains small compared with the source records.
        unique_groups = {split: set() for split in SPLITS}
        for split, group_id in assignments.values():
            unique_groups[split].add(group_id)
        manifest = {
            "manifest_version": "rama.data.v3.split_manifest.v1",
            "split_version": SPLIT_VERSION,
            "schema_version": "rama.data.v3",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "input": {
                "path": str(records_path),
                "sha256": input_hash,
                "records": validation["records"],
            },
            "options": {
                "seed": seed,
                "grouping_rule": [
                    "transitive union of dataset.source_group, dataset.duplicate_group, "
                    "content.conversation_id, content.split_group, and preference prompt hash",
                ],
                "fallback_group": "record_id",
                "fractions": {
                    "train": train_fraction,
                    "validation": validation_fraction,
                    "test": 1 - train_fraction - validation_fraction,
                },
            },
            "counts": {
                "records": dict(sorted(counts.items())),
                "groups": {split: len(unique_groups[split]) for split in SPLITS},
                "record_id_sha256": {split: id_digests[split].hexdigest() for split in SPLITS},
            },
            "assignments_sha256": _sha256_file(assignment_path),
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if _sha256_file(records_path) != input_hash:
            raise ExportError("V3 input changed while splits were being built.")
        _publish_directory(staging, output_dir)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "output_dir": str(output_dir),
        "records": validation["records"],
        "counts": manifest["counts"],
        "assignments_sha256": manifest["assignments_sha256"],
    }


def _load_assignments(assignments_dir: Path, records_path: Path) -> tuple[dict, dict]:
    manifest_path = assignments_dir / "manifest.json"
    assignment_path = assignments_dir / "assignments.jsonl"
    if not manifest_path.is_file() or not assignment_path.is_file():
        raise ExportError("Split directory must contain manifest.json and assignments.jsonl.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("input", {}).get("sha256") != _sha256_file(records_path):
        raise ExportError("Split manifest was created from a different V3 input.")
    if manifest.get("assignments_sha256") != _sha256_file(assignment_path):
        raise ExportError("Split assignments changed after the manifest was written.")
    assignments = {}
    with assignment_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            record_id = row.get("record_id")
            if (
                not isinstance(record_id, str)
                or row.get("split") not in SPLITS
                or not isinstance(row.get("group_id"), str)
                or record_id in assignments
            ):
                raise ExportError(f"Invalid or duplicate split assignment at line {line_number}.")
            assignments[record_id] = row
    return assignments, manifest


def _retrieval_document(record: dict) -> dict:
    content = record["content"]
    classification = record["classification"]
    sources = record["provenance"]["sources"]
    source_location = next(
        (
            source.get("locator") or source.get("url")
            for source in sources
            if isinstance(source, dict) and (source.get("locator") or source.get("url"))
        ),
        None,
    )
    if record["record_type"] == "knowledge.qa":
        question = content["question"]
        text = "\n\n".join(
            part for part in (content.get("answer"), content.get("context")) if part
        )
        output = content["answer"]
    else:
        question = ""
        text = content.get("text") or content.get("abstract") or content.get("locator")
        output = ""
        source_location = source_location or content.get("locator")
    return {
        "document_id": record["record_id"],
        "record_id": record["record_id"],
        "question": question,
        "output": output,
        "instruction": content.get("answer_type", ""),
        "topic": " ".join(classification.get("topics", [])),
        "tags": " ".join(classification.get("tags", [])),
        "language": classification.get("language"),
        "text": text,
        "source_location": source_location or "",
        "v3_record_type": record["record_type"],
        "v3_source_refs": sources,
        "legacy_record_ids": sorted({
            str(source["source_record_id"])
            for source in sources
            if isinstance(source, dict) and source.get("source_record_id")
        }),
    }


def _verify_evidence_file(
    payload: object,
    *,
    evidence_root: Path,
    label: str,
) -> None:
    if not isinstance(payload, dict):
        raise ExportError(f"{label} evidence metadata is missing.")
    relative_path = payload.get("evidence_path")
    expected_hash = payload.get("evidence_sha256")
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ExportError(f"{label} evidence path is missing.")
    try:
        evidence_path = (evidence_root / relative_path).resolve(strict=True)
        evidence_path.relative_to(evidence_root)
    except (OSError, ValueError) as exc:
        raise ExportError(
            f"{label} evidence is missing or outside --evidence-root: {relative_path}"
        ) from exc
    if not evidence_path.is_file():
        raise ExportError(f"{label} evidence must be a regular file: {relative_path}")
    if not isinstance(expected_hash, str) or _sha256_file(evidence_path) != expected_hash:
        raise ExportError(f"{label} evidence hash no longer matches: {relative_path}")


def build_task_export(
    records_path: str | Path,
    assignments_dir: str | Path,
    output_dir: str | Path,
    *,
    task: str,
    evidence_root: str | Path | None = None,
    reviewed_release: bool = False,
) -> dict:
    """Write an immutable local-training export or an explicit reviewed release export."""
    records_path = Path(records_path).expanduser().resolve()
    assignments_dir = Path(assignments_dir).expanduser().resolve()
    output_dir = Path(output_dir).expanduser().resolve()
    if task not in {"sft", "retrieval"}:
        raise ExportError("Only SFT and retrieval exports are implemented.")
    if not records_path.is_file():
        raise FileNotFoundError(f"V3 input does not exist: {records_path}")
    validation = validate_jsonl(records_path)
    if not validation["valid"]:
        raise ExportError("Task export input failed V3 validation.")
    input_hash = _sha256_file(records_path)
    assignments, split_manifest = _load_assignments(assignments_dir, records_path)
    resolved_evidence_root = (
        Path(evidence_root).expanduser().resolve()
        if evidence_root is not None else None
    )
    allowed_types = TASK_RECORD_TYPES[task]
    counts = Counter()
    reason_counts = Counter()
    type_counts = Counter()
    output_hashes = {}
    staging = _new_staging(output_dir)
    output_handles = {}
    excluded_handle = None
    excluded_path = None
    try:
        for split in SPLITS:
            output_handles[split] = (staging / f"{split}.jsonl").open(
                "w", encoding="utf-8", newline="\n",
            )
        excluded_path = staging / "excluded_records.jsonl"
        excluded_handle = excluded_path.open("w", encoding="utf-8", newline="\n")
        seen_ids = set()
        for line_number, record in _iter_records(records_path):
            record_id = record["record_id"]
            if record_id not in assignments:
                raise ExportError(f"Record {record_id!r} has no split assignment.")
            if record_id in seen_ids:
                raise ExportError(f"Duplicate record ID {record_id!r} in export source.")
            seen_ids.add(record_id)
            decision = (
                calculate_eligibility(record)[task]
                if reviewed_release
                else calculate_local_training_eligibility(record, task)
            )
            if record["record_type"] not in allowed_types or not decision["eligible"]:
                counts["excluded"] += 1
                for reason in decision["reason_codes"]:
                    reason_counts[reason] += 1
                excluded_handle.write(json.dumps({
                    "record_id": record_id,
                    "record_type": record["record_type"],
                    "task": task,
                    "assigned_split": assignments[record_id]["split"],
                    "reason_codes": decision["reason_codes"],
                }, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
                continue
            if reviewed_release:
                if resolved_evidence_root is None:
                    raise ExportError(
                        "Eligible records require --evidence-root so license evidence "
                        "can be re-verified at export time."
                    )
                _verify_evidence_file(
                    record["provenance"].get("rights_attestation"),
                    evidence_root=resolved_evidence_root,
                    label="rights",
                )
                sources = record["provenance"].get("sources")
                source_verification_required = (
                    record["record_type"] == "knowledge.source_passage"
                    or (isinstance(sources, list) and bool(sources))
                )
                if source_verification_required:
                    evaluations = record["quality"].get("evaluations", {})
                    _verify_evidence_file(
                        evaluations.get("source_verification")
                        if isinstance(evaluations, dict) else None,
                        evidence_root=resolved_evidence_root,
                        label="source-verification",
                    )
            assigned_split = assignments[record_id]["split"]
            if record["dataset"].get("split") is not None:
                raise ExportError(
                    f"Canonical record {record_id!r} carries a split; use a clean reviewed release."
                )
            exported = json.loads(json.dumps(record))
            exported["dataset"]["split"] = assigned_split
            exported["eligibility"] = calculate_eligibility(exported)
            errors = validate_record(exported)
            local_decision = (
                None if reviewed_release
                else calculate_local_training_eligibility(exported, task)
            )
            if errors or (
                not exported["eligibility"][task]["eligible"]
                and (reviewed_release or not local_decision["eligible"])
            ):
                raise ExportError(
                    f"Refusing ineligible/invalid export row {record_id!r}: "
                    + "; ".join(
                        errors
                        or (
                            exported["eligibility"][task]["reason_codes"]
                            if reviewed_release else local_decision["reason_codes"]
                        )
                    )
                )
            if task == "retrieval":
                document = _retrieval_document(exported)
                if not isinstance(document["text"], str) or not document["text"].strip():
                    raise ExportError(f"Retrieval text is empty for {record_id!r}.")
                output_handles[assigned_split].write(json.dumps(
                    document,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ) + "\n")
            else:
                output_handles[assigned_split].write(json.dumps(
                    exported,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ) + "\n")
            counts[assigned_split] += 1
            type_counts[record["record_type"]] += 1
        missing_assignments = set(assignments) - seen_ids
        if missing_assignments:
            raise ExportError(f"Split file contains unknown record ID {min(missing_assignments)!r}.")
        for handle in output_handles.values():
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
        output_handles.clear()
        excluded_handle.flush()
        os.fsync(excluded_handle.fileno())
        excluded_handle.close()
        excluded_handle = None
        for split in SPLITS:
            path = staging / f"{split}.jsonl"
            output_hashes[path.name] = _sha256_file(path)
        output_hashes["excluded_records.jsonl"] = _sha256_file(excluded_path)

        retrieval_index_count = None
        if task == "retrieval" and counts["train"]:
            retrieval_index_count = build_search_index(
                staging / "train.jsonl",
                staging / "index.sqlite",
            )
            if retrieval_index_count != counts["train"]:
                raise ExportError("Retrieval index document count does not match train export.")
            output_hashes["index.sqlite"] = _sha256_file(staging / "index.sqlite")

        required_splits = set(SPLITS)
        status = "ready" if all(counts[split] > 0 for split in required_splits) else "blocked_missing_task_split"
        if counts["train"] == 0:
            status = "blocked_no_eligible_records"
        manifest = {
            "manifest_version": "rama.data.v3.task_export_manifest.v1",
            "export_version": EXPORT_VERSION,
            "schema_version": "rama.data.v3",
            "task": task,
            "export_scope": "release_reviewed" if reviewed_release else "local_training",
            "release_eligible": reviewed_release and status == "ready",
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "status": status,
            "input": {
                "path": str(records_path),
                "sha256": input_hash,
                "records": validation["records"],
            },
            "split_manifest": {
                "path": str(assignments_dir / "manifest.json"),
                "sha256": _sha256_file(assignments_dir / "manifest.json"),
                "assignments_sha256": split_manifest["assignments_sha256"],
                "split_version": split_manifest["split_version"],
                "seed": split_manifest["options"]["seed"],
            },
            "policy_version": ELIGIBILITY_POLICY_VERSION,
            "evidence_verification": (
                "not required for local training; provenance values are preserved"
                if not reviewed_release
                else "SHA-256 evidence re-verified during export"
            ),
            "counts": {
                "exported_by_split": {split: counts[split] for split in SPLITS},
                "excluded": counts["excluded"],
                "excluded_reasons": dict(sorted(reason_counts.items())),
                "record_types": dict(sorted(type_counts.items())),
            },
            "excluded_records": {
                "path": "excluded_records.jsonl",
                "sha256": output_hashes["excluded_records.jsonl"],
                "fields": ["record_id", "record_type", "task", "assigned_split", "reason_codes"],
            },
            "retrieval_index_documents": retrieval_index_count,
            "outputs": output_hashes,
            "record_id_traceability": "Each exported record retains its canonical record_id and lineage.",
        }
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if _sha256_file(records_path) != input_hash:
            raise ExportError("V3 input changed while the task export was built.")
        _publish_directory(staging, output_dir)
    except Exception:
        for handle in output_handles.values():
            handle.close()
        if excluded_handle is not None:
            excluded_handle.close()
        shutil.rmtree(staging, ignore_errors=True)
        raise

    return {
        "output_dir": str(output_dir),
        "task": task,
        "status": manifest["status"],
        "export_scope": manifest["export_scope"],
        "release_eligible": manifest["release_eligible"],
        "counts": manifest["counts"],
        "retrieval_index_documents": retrieval_index_count,
    }
