#!/usr/bin/env python3
"""Validate Rama i01 SFT v2 JSONL files or a corpus directory."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.sft_schema import validate_sft_jsonl

SPLIT_FILES = {"train.jsonl": "train", "valid.jsonl": "validation", "validation.jsonl": "validation", "test.jsonl": "test"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Rama i01 SFT v2 records.")
    parser.add_argument("paths", nargs="+", type=Path, help="JSONL file(s) or a corpus directory.")
    args = parser.parse_args()
    files: list[Path] = []
    for path in args.paths:
        if path.is_dir():
            files.extend(sorted(item for item in path.iterdir() if item.suffix == ".jsonl"))
        else:
            files.append(path)
    if not files:
        parser.error("No JSONL files found.")

    failed = False
    seen_ids: set[str] = set()
    for path in files:
        expected_split = SPLIT_FILES.get(path.name)
        report = validate_sft_jsonl(path, expected_split=expected_split, seen_record_ids=seen_ids)
        state = "VALID" if report["valid"] else "INVALID"
        print(f"{state} {path}: {report['records']} records; {report['counts']}")
        for error in report["errors"][:20]:
            print(f"  {error}")
        if not report["valid"]:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
