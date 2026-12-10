#!/usr/bin/env python3
"""Validate Rama Data V3 JSONL files or release directories."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from rama_slm.data.v3_schema import validate_jsonl


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate canonical Rama Data V3 JSONL.")
    parser.add_argument("paths", nargs="+", type=Path, help="JSONL file(s) or directory.")
    args = parser.parse_args()

    files: list[Path] = []
    for path in args.paths:
        if path.is_dir():
            files.extend(sorted(path.rglob("*.jsonl")))
        else:
            files.append(path)
    if not files:
        parser.error("No JSONL files found.")

    failed = False
    for path in files:
        report = validate_jsonl(path)
        state = "VALID" if report["valid"] else "INVALID"
        print(f"{state} {path}: {report['records']} records")
        for error in report["errors"][:20]:
            print(f"  line {error['line']} ({error['record_id'] or 'unknown ID'}):")
            for message in error["errors"]:
                print(f"    {message}")
        if not report["valid"]:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
