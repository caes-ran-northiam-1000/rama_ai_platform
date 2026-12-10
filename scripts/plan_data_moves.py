#!/usr/bin/env python3
"""Create a non-mutating plan from the approved data-layout mapping."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def destination(name: str) -> str | None:
    if name == "README.md":
        return "archive/unclassified/README.old.md"
    if name == ".DS_Store":
        return "archive/unclassified/.DS_Store"
    if name == ".secret_key":
        return "secrets/secret_key"
    if name == ".rag_master_api_key":
        return "secrets/rag_master_api_key"
    if name == "knowledge.sqlite3" or name.startswith("knowledge.sqlite3-"):
        suffix = name[len("knowledge.sqlite3"):]
        return "archive/knowledge.sqlite3" + suffix
    if name == "platform.sqlite3" or name.startswith("platform.sqlite3-"):
        suffix = name[len("platform.sqlite3"):]
        return "platform/platform.sqlite3" + suffix
    if name in {"users", "feedback", "user_requests", "intake", "aib"}:
        return f"platform/{name}"
    if name == "embeddings":
        return "archive/embeddings_legacy"
    if name in {"assets", "backups", "uploads"}:
        return name
    if name in {"sydney_documents", "sydney_exports", "sydney_uploads"}:
        return "sydney/" + {
            "sydney_documents": "documents",
            "sydney_exports": "exports",
            "sydney_uploads": "uploads",
        }[name]
    if re.fullmatch(r"sydney_.+\.sqlite3(?:-(?:wal|shm))?", name):
        return "sydney/" + name
    if re.fullmatch(r"v4(?:\.sqlite3|_.+\.sqlite3)(?:-(?:wal|shm))?", name):
        return "v4/" + name
    if name == "v4_studio":
        return "v4/studio"
    if re.fullmatch(r"v5_.+\.sqlite3(?:-(?:wal|shm))?", name):
        return "v5/" + name
    if name == "v5_events":
        return "v5/events"
    if name == "v5_datasets":
        return "v5/datasets"
    if name == "owis":
        return "evaluation/owis"
    if name == "rama_rag_eval":
        return "evaluation/rag_eval"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    items, unclassified = [], []
    seen_destinations = set()
    for path in sorted(args.data.iterdir(), key=lambda item: item.name):
        relative_destination = destination(path.name)
        if relative_destination is None:
            unclassified.append(path.name)
            print(f"UNCLASSIFIED {path.name} left in place")
            continue
        if path.name.endswith(("-wal", "-shm")) and path.name.startswith(
                ("knowledge.sqlite3-", "platform.sqlite3-", "sydney_", "v4", "v5_")):
            base_name = path.name.rsplit("-", 1)[0]
            if (args.data / base_name).exists():
                continue
        side_files = []
        if path.is_file() and path.name.endswith(".sqlite3"):
            for suffix in ("-wal", "-shm"):
                side = args.data / f"{path.name}{suffix}"
                if side.exists():
                    side_files.append({
                        "source": side.name,
                        "destination": relative_destination + suffix,
                    })
        if relative_destination in seen_destinations:
            parser.error(f"Destination collision: {relative_destination}")
        seen_destinations.add(relative_destination)
        item = {"source": path.name, "destination": relative_destination,
                "side_files": side_files}
        items.append(item)
        print(f"PLAN {item['source']} -> {item['destination']} ({len(side_files)} side files)")
    for item in items:
        for side in item["side_files"]:
            if side["destination"] in seen_destinations:
                parser.error(f"Destination collision: {side['destination']}")
            seen_destinations.add(side["destination"])
    plan = {"items": items, "unclassified": unclassified}
    if args.dry_run:
        print(f"DRY RUN: {len(items)} mapped items; {len(unclassified)} unclassified")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
