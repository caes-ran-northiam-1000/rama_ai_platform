#!/usr/bin/env python3
"""Move only planned, classified entries; refuse every destination overwrite."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def move_one(source: Path, destination: Path, dry_run: bool) -> None:
    if not source.exists():
        if destination.exists():
            print(f"already at destination {destination}")
            return
        raise FileNotFoundError(f"source does not exist: {source}")
    if source.resolve() == destination.resolve():
        print(f"already at destination {destination}")
        return
    if destination.exists():
        if source.is_dir() and destination.is_dir():
            for child in sorted(source.iterdir(), key=lambda item: item.name):
                move_one(child, destination / child.name, dry_run)
            print(f"moved {source} -> {destination}")
            return
        raise FileExistsError(f"refusing to overwrite: {destination}")
    if dry_run:
        print(f"DRY RUN moved {source} -> {destination}")
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, destination)
    print(f"moved {source} -> {destination}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--from", dest="source_root", type=Path, required=True)
    parser.add_argument("--to", dest="destination_root", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    for item in plan.get("items", []):
        source = args.source_root / item["source"]
        destination = args.destination_root / item["destination"]
        move_one(source, destination, args.dry_run)
        for side in item.get("side_files", []):
            side_source = args.source_root / side["source"]
            side_destination = args.destination_root / side["destination"]
            if not side_source.exists():
                print(f"side file absent {side_source}")
                continue
            move_one(side_source, side_destination, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
