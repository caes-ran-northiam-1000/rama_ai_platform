"""Create a new V3 SFT export excluding examples above a tokenizer length limit."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from rama_slm.data.v3_exports import (
    SPLITS,
    ExportError,
    _new_staging,
    _publish_directory,
    _sha256_file,
    validate_sft_export_manifest,
)
from rama_slm.data.v3_schema import validate_jsonl


def build_length_filtered_sft_export(
    source_export_dir: str | Path,
    output_dir: str | Path,
    *,
    tokenizer,
    message_builder: Callable[[dict], tuple[list[dict], list[int]]],
    max_seq_length: int,
    tokenizer_identity: dict,
) -> dict:
    """Write an immutable child export; preserve split membership and source records."""
    source_root = Path(source_export_dir).expanduser().resolve()
    destination = Path(output_dir).expanduser().resolve()
    if type(max_seq_length) is not int or max_seq_length < 64:
        raise ExportError("max_seq_length must be an integer of at least 64.")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite existing export folder: {destination}")
    parent = validate_sft_export_manifest(source_root / "manifest.json")
    parent_manifest = json.loads((source_root / "manifest.json").read_text(encoding="utf-8"))
    parent_exclusions_path = source_root / parent_manifest["excluded_records"]["path"]
    expected_exclusions_hash = parent_manifest["excluded_records"]["sha256"]
    if (
        not parent_exclusions_path.is_file()
        or _sha256_file(parent_exclusions_path) != expected_exclusions_hash
    ):
        raise ExportError("Source export exclusion ledger is missing or has changed.")
    with parent_exclusions_path.open("r", encoding="utf-8") as handle:
        inherited_exclusions = [json.loads(line) for line in handle if line.strip()]

    all_ids: set[str] = set()
    split_contents: dict[str, list[tuple[str, dict, int]]] = {}
    excluded = []
    counts = Counter()
    type_counts = Counter()
    for split in SPLITS:
        path = source_root / f"{split}.jsonl"
        report = validate_jsonl(path)
        if not report["valid"]:
            raise ExportError(f"Source {split} split is not valid Rama Data V3 JSONL.")
        kept: list[tuple[str, dict, int]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ExportError(
                        f"Invalid JSON in {split}.jsonl line {line_number}: {exc}"
                    ) from exc
                record_id = record["record_id"]
                if record_id in all_ids:
                    raise ExportError(f"Duplicate record ID across splits: {record_id!r}.")
                all_ids.add(record_id)
                if record.get("dataset", {}).get("split") != split:
                    raise ExportError(
                        f"Record {record_id!r} does not match its {split} split file."
                    )
                messages, target_indices = message_builder(record)
                if not target_indices or any(
                    not isinstance(index, int)
                    or index < 0
                    or index >= len(messages)
                    or messages[index].get("role") != "assistant"
                    for index in target_indices
                ):
                    raise ExportError(
                        f"Record {record_id!r} has invalid assistant target turns."
                    )
                input_ids = tokenizer.apply_chat_template(
                    messages,
                    tokenize=True,
                    add_generation_prompt=False,
                )["input_ids"]
                token_count = len(input_ids)
                if token_count > max_seq_length:
                    excluded.append({
                        "record_id": record_id,
                        "record_type": record["record_type"],
                        "task": "sft",
                        "assigned_split": split,
                        "reason_codes": ["sequence_length_exceeded"],
                        "token_count": token_count,
                        "max_seq_length": max_seq_length,
                    })
                    counts["excluded"] += 1
                    counts[f"excluded_{split}"] += 1
                    continue
                kept.append((line.rstrip("\r\n"), record, token_count))
                counts[split] += 1
                type_counts[record["record_type"]] += 1
        if not kept:
            raise ExportError(
                f"Sequence-length filtering would leave the {split} split empty."
            )
        split_contents[split] = kept

    staging = _new_staging(destination)
    try:
        output_hashes = {}
        for split in SPLITS:
            output_path = staging / f"{split}.jsonl"
            with output_path.open("w", encoding="utf-8", newline="\n") as handle:
                for original_line, _record, _token_count in split_contents[split]:
                    handle.write(original_line + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            output_hashes[output_path.name] = _sha256_file(output_path)

        excluded_path = staging / "excluded_records.jsonl"
        with excluded_path.open("w", encoding="utf-8", newline="\n") as handle:
            for item in (*inherited_exclusions, *excluded):
                handle.write(json.dumps(
                    item, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                ) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        output_hashes[excluded_path.name] = _sha256_file(excluded_path)

        manifest_path = source_root / "manifest.json"
        manifest = parent_manifest
        for split in SPLITS:
            manifest["counts"]["exported_by_split"][split] = counts[split]
        manifest["counts"]["excluded"] = (
            parent_manifest["counts"]["excluded"] + counts["excluded"]
        )
        reason_counts = Counter(manifest["counts"].get("excluded_reasons", {}))
        if counts["excluded"]:
            reason_counts["sequence_length_exceeded"] += counts["excluded"]
        manifest["counts"]["excluded_reasons"] = dict(sorted(reason_counts.items()))
        manifest["counts"]["record_types"] = dict(sorted(type_counts.items()))
        manifest["outputs"] = output_hashes
        manifest["excluded_records"] = {
            "path": "excluded_records.jsonl",
            "sha256": output_hashes["excluded_records.jsonl"],
            "fields": [
                "record_id", "record_type", "task", "assigned_split",
                "reason_codes", "token_count", "max_seq_length",
            ],
        }
        manifest["parent_export"] = {
            "path": str(manifest_path),
            "sha256": parent["sha256"],
        }
        manifest["sequence_length_filter"] = {
            "max_seq_length": max_seq_length,
            "tokenizer": tokenizer_identity,
            "excluded_records": counts["excluded"],
            "excluded_by_split": {
                split: counts[f"excluded_{split}"] for split in SPLITS
            },
            "method": "exclude_full_record_without_truncation",
        }
        manifest["created_at"] = (
            datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
        (staging / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        refreshed_parent = validate_sft_export_manifest(source_root / "manifest.json")
        if refreshed_parent["sha256"] != parent["sha256"]:
            raise ExportError("Source V3 SFT export changed while filtering.")
        _publish_directory(staging, destination)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    verified = validate_sft_export_manifest(destination / "manifest.json")
    return {
        "output_dir": str(destination),
        "status": "ready",
        "export_scope": verified["export_scope"],
        "release_eligible": verified["release_eligible"],
        "counts": manifest["counts"],
        "sequence_length_filter": manifest["sequence_length_filter"],
        "manifest_sha256": verified["sha256"],
    }


def hash_tokenizer_files(tokenizer_path: str | Path) -> dict:
    """Hash local tokenizer/config files, excluding model weight payloads."""
    root = Path(tokenizer_path).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Local tokenizer directory does not exist: {root}")
    files = []
    excluded_suffixes = {".safetensors", ".bin", ".pt", ".pth"}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.suffix in excluded_suffixes:
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        files.append({
            "path": str(path.relative_to(root)),
            "size_bytes": path.stat().st_size,
            "sha256": digest.hexdigest(),
        })
    if not files:
        raise ValueError(f"No tokenizer/configuration files found in {root}.")
    return {"path": str(root), "files": files}
