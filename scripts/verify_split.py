#!/usr/bin/env python3
"""Verify exported JSONL and vectors against a read-only source database."""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from pathlib import Path

import numpy as np


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def jsonl_count(path: Path) -> int:
    with path.open("rb") as stream:
        return sum(1 for line in stream if line.strip())


def main() -> int:
    if len(sys.argv) != 5 or sys.argv[1] != "--db" or sys.argv[3] != "--new":
        print("usage: verify_split.py --db DB --new NEW", file=sys.stderr)
        return 2
    db, new = Path(sys.argv[2]), Path(sys.argv[4])
    knowledge_ok = False
    vector_ok = False
    sample_ok = False
    with readonly(db) as conn:
        expected = {
            "records": int(conn.execute("SELECT COUNT(*) FROM ragplus_records").fetchone()[0]),
            "chunks": int(conn.execute("SELECT COUNT(*) FROM ragplus_chunks").fetchone()[0]),
            "lineage": int(conn.execute("SELECT COUNT(*) FROM ragplus_lineage").fetchone()[0]),
        }
        actual = {
            "records": jsonl_count(new / "knowledge_store" / "records.jsonl"),
            "chunks": jsonl_count(new / "knowledge_store" / "chunks.jsonl"),
            "lineage": jsonl_count(new / "knowledge_store" / "lineage.jsonl"),
        }
        knowledge_ok = actual == expected
        manifest_path = new / "vector_store" / "rama-embed" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        vectors_path = manifest_path.parent / "vectors.npy"
        ids_path = manifest_path.parent / "ids.json"
        ids = json.loads(ids_path.read_text(encoding="utf-8"))
        vectors = np.load(vectors_path, mmap_mode="r", allow_pickle=False)
        count = int(conn.execute(
            "SELECT COUNT(*) FROM ragplus_vectors WHERE model=? AND dimensions=?",
            ("rama-embed", 640)).fetchone()[0])
        vector_ok = (manifest.get("status") == "complete" and manifest.get("count") == count
                     and len(ids) == count and vectors.shape == (count, 640))
        db_rows = conn.execute(
            "SELECT chunk_id,vector FROM ragplus_vectors "
            "WHERE model=? AND dimensions=? ORDER BY chunk_id",
            ("rama-embed", 640)).fetchall()
        if vector_ok and len(db_rows) >= 10:
            positions = random.SystemRandom().sample(range(len(db_rows)), 10)
            id_positions = {chunk_id: i for i, chunk_id in enumerate(ids)}
            sample_ok = all(
                db_rows[pos][0] in id_positions
                and bytes(db_rows[pos][1]) == vectors[id_positions[db_rows[pos][0]]].tobytes()
                for pos in positions
            )
    print(f"{'PASS' if knowledge_ok else 'FAIL'} knowledge_store counts")
    print(f"{'PASS' if vector_ok else 'FAIL'} vector_store count")
    print(f"{'PASS' if sample_ok else 'FAIL'} sample vectors match (10 random vectors compared byte-for-byte)")
    return 0 if knowledge_ok and vector_ok and sample_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
