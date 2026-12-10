"""Normalize common natural-language datasets into split-safe Rama JSONL."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

from .adapters import load_normalized_dataset, source_digest
from .schema import FIELDS


def prepare_dataset(source: str | Path | Iterable[str | Path], output_dir: str | Path,
                    mapping: dict[str, str] | None = None, seed: int = 17,
                    validation_fraction: float = 0.05,
                    test_fraction: float = 0.05,
                    field_schema: dict | str | Path | None = None,
                    train_only_sources: Iterable[str | Path] = (),
                    derive_pretraining: bool = False) -> dict[str, int]:
    """Write pretraining, domain, instruction, validation and test JSONL files.

    Inputs may be Rama's current input/output TSV, generic CSV/TSV, JSON/JSONL, plain
    text/Markdown, a directory of those files, or Parquet when pyarrow exists.
    Rows without explicit splits are split at the source-row level so turns
    from one conversation cannot leak between training and evaluation.
    """
    output_dir = Path(output_dir)
    records, source_info = load_normalized_dataset(
        source, mapping=mapping, seed=seed,
        validation_fraction=validation_fraction, test_fraction=test_fraction,
        field_schema=field_schema,
        train_only_sources=train_only_sources,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[dict]] = {
        "pretraining_train": [], "domain_train": [], "instruction_train": [],
        "validation": [], "test": [],
    }
    for item in records:
        record = {key: item[key] for key in ("record_id", "task_type", "split", "objective", "text", "prompt", "target", "metadata")}
        if item["split"] == "train":
            name = {"pretraining": "pretraining_train", "domain": "domain_train",
                    "instruction": "instruction_train"}[item["objective"]]
            buckets[name].append(record)
        else:
            buckets[item["split"]].append(record)

    derived_pretraining = {"train": 0, "validation": 0}
    if derive_pretraining:
        # Build an additional next-token view from the existing corpus. This
        # intentionally uses only records already assigned to train or
        # validation; held-out test records never enter pretraining.
        for item in records:
            if item["objective"] == "pretraining" or item["split"] not in {"train", "validation"}:
                continue
            text = item["text"] or "\n".join(part for part in (item["prompt"], item["target"]) if part).strip()
            if not text:
                continue
            metadata = dict(item["metadata"])
            metadata.update({
                "derived_pretraining": True,
                "derived_from_record_id": item["record_id"],
                "derived_from_objective": item["objective"],
            })
            derived = {
                "record_id": f"pretrain-derived-{item['record_id']}",
                "task_type": "pretrain",
                "split": item["split"],
                "objective": "pretraining",
                "text": text,
                "prompt": "",
                "target": "",
                "metadata": metadata,
            }
            if item["split"] == "train":
                buckets["pretraining_train"].append(derived)
            else:
                buckets["validation"].append(derived)
            derived_pretraining[item["split"]] += 1

    temp_paths = {}
    try:
        for name, values in buckets.items():
            fd, temporary = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=output_dir)
            temp_paths[name] = Path(temporary)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                for value in values:
                    handle.write(json.dumps(value, ensure_ascii=False) + "\n")
        counts = {key: len(value) for key, value in buckets.items()}
        manifest = {
            "schema_version": 2,
            "source_files": source_info["source_files"],
            "source_groups": source_info["source_groups"],
            "source_sha256": source_digest(source_info["source_files"]),
            "columns": ["record_id", "task_type", "split", "objective", "text", "prompt", "target", "metadata"],
            "source_schema_columns": list(FIELDS),
            "normalized_format": "rama-jsonl-v2",
            "source_rows": source_info["source_rows"],
            "normalized_records": source_info["normalized_records"],
            "skipped_rows": source_info["skipped_rows"],
            "explicit_split_labels": source_info["explicit_split_labels"],
            "field_mapping": source_info["field_mapping"],
            "field_schema": source_info["field_schema"],
            "split_counts": source_info["split_counts"],
            "pretraining_derivation": {
                "enabled": bool(derive_pretraining),
                "records_by_split": derived_pretraining,
                "policy": "Derived from normalized train and validation records only; test records are excluded.",
            },
            "counts": counts,
            "split_policy": "Explicit splits are preserved. Missing splits are assigned deterministically by source row; conversation turns stay together. Only split=train records enter *_train.jsonl.",
            "seed": seed,
            "validation_fraction": validation_fraction,
            "test_fraction": test_fraction,
            "records": {key: [record["record_id"] for record in value] for key, value in buckets.items()},
        }
        fd, temporary = tempfile.mkstemp(prefix=".manifest.", suffix=".tmp", dir=output_dir)
        temp_paths["manifest"] = Path(temporary)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        for name in buckets:
            os.replace(temp_paths[name], output_dir / f"{name}.jsonl")
        os.replace(temp_paths["manifest"], output_dir / "manifest.json")
    finally:
        for temporary in temp_paths.values():
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return counts
