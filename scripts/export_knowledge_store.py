#!/usr/bin/env python3
"""Export the ragplus record, chunk, and lineage tables as JSONL."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "rama-platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from rama_server.data_paths import knowledge_database_path  # noqa: E402


TABLES = {
    "ragplus_records": ("records.jsonl", "record_id"),
    "ragplus_chunks": ("chunks.jsonl", "chunk_id"),
    "ragplus_lineage": ("lineage.jsonl", "record_id"),
}


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def export_knowledge_store(db: Path, out: Path, *, replace: bool = False) -> dict[str, int]:
    """Export the live indexed corpus, replacing only its three JSONL files when requested."""
    outputs = [filename for filename, _ in TABLES.values()]
    existing = [out / filename for filename in outputs if (out / filename).exists()]
    if existing and not replace:
        raise FileExistsError(f"Refusing to overwrite files in {out}; pass --replace to refresh them.")

    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        out.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix=".knowledge-export-", dir=out.parent) as tmp:
        staging = Path(tmp)
        counts: dict[str, int] = {}
        all_samples_pass = True
        with readonly(db) as conn:
            for table in TABLES:
                counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            samples = [row[0] for row in conn.execute(
                "SELECT chunk_id FROM ragplus_chunks ORDER BY random() LIMIT 5")]

            for table, (filename, order_key) in TABLES.items():
                cursor = conn.execute(f"SELECT * FROM {table} ORDER BY {order_key}")
                columns = [column[0] for column in cursor.description]
                written = 0
                with (staging / filename).open("w", encoding="utf-8") as stream:
                    for values in cursor:
                        row = dict(zip(columns, values, strict=True))
                        if table == "ragplus_records":
                            row.setdefault("schema", "rama_universal_base_schema")
                            row.setdefault("schema_version", "1.0")
                            row.setdefault("parent_record_id", None)
                            row["title"] = row.pop("title ", row.get("title", ""))
                        elif table == "ragplus_chunks":
                            prompts = row.get("prompts")
                            if not prompts:
                                prompts = [row["question"]] if row.get("question") else []
                            elif isinstance(prompts, str):
                                try:
                                    prompts = json.loads(prompts)
                                except json.JSONDecodeError:
                                    prompts = [prompts]
                            row["prompts"] = prompts
                            row.pop("question", None)
                        stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                        written += 1
                if written != counts[table]:
                    raise RuntimeError(f"Exported {written} rows from {table}; expected {counts[table]}.")

        sample_ids = set(samples)
        exported_samples = set()
        with (staging / "chunks.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    chunk_id = str(json.loads(line).get("chunk_id") or "")
                    if chunk_id in sample_ids:
                        exported_samples.add(chunk_id)
        all_samples_pass = sample_ids == exported_samples
        if not all_samples_pass:
            raise RuntimeError("Export sample verification failed.")

        # Stage each complete file beside the destination, then atomically replace
        # its corresponding path so readers never observe a partially written file.
        for filename in outputs:
            os.replace(staging / filename, out / filename)
        return {table.removeprefix("ragplus_"): count for table, count in counts.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--db", type=Path, help="Knowledge SQLite database to export.")
    source.add_argument("--data-root", type=Path,
                        help="Resolve the active knowledge database from this Rama data root.")
    parser.add_argument("--out", type=Path, required=True, help="Directory for records/chunks/lineage JSONL.")
    parser.add_argument("--replace", action="store_true",
                        help="Replace existing records.jsonl, chunks.jsonl, and lineage.jsonl.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    db = args.db or knowledge_database_path(args.data_root)
    if not db.is_file():
        parser.error(f"Knowledge database does not exist: {db}")
    if args.dry_run:
        with readonly(db) as conn:
            for table in TABLES:
                print(f"{table.removeprefix('ragplus_')} {conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]}")
        return 0
    try:
        counts = export_knowledge_store(db, args.out, replace=args.replace)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    for name, count in counts.items():
        print(f"{name} {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
