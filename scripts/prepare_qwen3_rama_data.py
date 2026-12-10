#!/usr/bin/env python3
"""Create grouped, deterministic 80/10/10 Schema 0 chat-SFT splits for Qwen3."""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from rama_slm.data.schema0 import validate_jsonl, write_jsonl
from rama_slm.data.schema0_training import export_sft_jsonl, to_training_record


def prepare_qwen3_splits(
    source_path: str | Path,
    output_dir: str | Path,
    seed: int = 17,
) -> dict:
    source = Path(source_path).expanduser().resolve()
    destination = Path(output_dir).expanduser().resolve()
    if source == destination or destination in source.parents:
        raise ValueError("The output directory must not contain or replace the source file.")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite Qwen3 training data: {destination}")

    source_report = validate_jsonl(source)
    if not source_report["valid"]:
        raise ValueError(f"Invalid Schema 0 input: {source_report['errors'][:5]}")
    rows = [
        json.loads(line)
        for line in source.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        messages = to_training_record(row)["messages"]
        key = json.dumps(messages, ensure_ascii=False, separators=(",", ":"))
        groups[key].append(row)

    strata: dict[tuple[str, ...], list[tuple[str, list[dict]]]] = defaultdict(list)
    for key, group in groups.items():
        strata[tuple(sorted({row["record_type"] for row in group}))].append((key, group))

    rng = random.Random(seed)
    split_rows: dict[str, list[dict]] = {
        "train": [],
        "validation": [],
        "test": [],
    }
    group_counts = {split: 0 for split in split_rows}
    for _, grouped_rows in sorted(strata.items()):
        rng.shuffle(grouped_rows)
        train_end = round(len(grouped_rows) * 0.8)
        validation_end = train_end + round(len(grouped_rows) * 0.1)
        partitions = {
            "train": grouped_rows[:train_end],
            "validation": grouped_rows[train_end:validation_end],
            "test": grouped_rows[validation_end:],
        }
        for split, partition in partitions.items():
            group_counts[split] += len(partition)
            split_rows[split].extend(
                row for _, group in partition for row in group
            )

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{destination.name}.", dir=destination.parent))
    try:
        canonical_dir = staging / "canonical"
        sft_dir = staging / "sft"
        canonical_dir.mkdir()
        sft_dir.mkdir()
        for split, records in split_rows.items():
            canonical_path = canonical_dir / f"{split}.jsonl"
            write_jsonl(canonical_path, records)
            export_sft_jsonl(canonical_path, sft_dir / f"{split}.jsonl")

        manifest = {
            "source": str(source),
            "seed": seed,
            "strategy": (
                "80/10/10 deterministic split stratified by record_type; "
                "exact duplicate training-message groups stay in one split"
            ),
            "source_records": len(rows),
            "unique_message_groups": len(groups),
            "groups_per_split": group_counts,
            "records_per_split": {
                split: len(records) for split, records in split_rows.items()
            },
            "record_types_per_split": {
                split: dict(sorted(Counter(row["record_type"] for row in records).items()))
                for split, records in split_rows.items()
            },
        }
        with (staging / "split_manifest.json").open(
            "x", encoding="utf-8", newline="\n",
        ) as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

        if destination.exists():
            raise FileExistsError(f"Refusing to overwrite Qwen3 training data: {destination}")
        os.rename(staging, destination)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise

    return {
        "output_dir": str(destination),
        "records_per_split": manifest["records_per_split"],
        "groups_per_split": manifest["groups_per_split"],
        "unique_message_groups": len(groups),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Canonical Schema 0 JSONL.")
    parser.add_argument("--output-dir", required=True, type=Path, help="New output directory.")
    parser.add_argument("--seed", type=int, default=17)
    args = parser.parse_args(argv)
    result = prepare_qwen3_splits(args.input, args.output_dir, args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
