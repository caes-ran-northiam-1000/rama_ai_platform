#!/usr/bin/env python3
"""Export an existing model's vectors into vectors.npy plus ordered IDs and manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import numpy as np


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True,
                        help="Vector-store root; the model folder is created beneath it.")
    parser.add_argument("--model", required=True)
    parser.add_argument("--dimensions", type=int, required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    target = args.out / args.model
    with readonly(args.db) as conn:
        rows = conn.execute(
            "SELECT chunk_id,dimensions,vector FROM ragplus_vectors WHERE model=? ORDER BY chunk_id",
            (args.model,)).fetchall()
    count = len(rows)
    data_bytes = sum(len(row[2]) for row in rows)
    row_ok = all(int(row[1]) == args.dimensions and len(row[2]) == args.dimensions * 4
                 for row in rows)
    status = "complete" if count > 0 and row_ok and data_bytes == count * args.dimensions * 4 else "incomplete"
    print(f"rows {count}")
    print(f"vector_bytes {data_bytes}")
    print(f"expected_bytes {count * args.dimensions * 4}")
    if args.dry_run:
        print(f"status {status}")
        return 0 if status == "complete" else 1
    if target.exists():
        parser.error(f"Refusing to overwrite existing vector-store path: {target}")
    target.mkdir(parents=True, exist_ok=False)
    ids = []
    vectors = []
    for chunk_id, _dimensions, vector in rows:
        ids.append(chunk_id)
        vectors.append(np.frombuffer(vector, dtype=np.float32).copy())
        print(f"exported vector {chunk_id}")
    array = (np.vstack(vectors).astype(np.float32, copy=False) if vectors
             else np.zeros((0, args.dimensions), dtype=np.float32))
    vectors_path, ids_path = target / "vectors.npy", target / "ids.json"
    np.save(vectors_path, array, allow_pickle=False)
    ids_path.write_text(json.dumps(ids, separators=(",", ":")) + "\n", encoding="utf-8")
    manifest = {
        "model": args.model, "dimensions": args.dimensions, "count": count,
        "status": status, "database_vector_bytes": data_bytes,
        "expected_vector_bytes": count * args.dimensions * 4,
        "vectors_bytes": vectors_path.stat().st_size,
        "vector_data_bytes": int(array.nbytes),
        "sha256": {"vectors.npy": sha256(vectors_path), "ids.json": sha256(ids_path)},
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"manifest status {status}")
    return 0 if status == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
