#!/usr/bin/env python3
"""Build a small, permission-preserving data fixture from a read-only source DB."""
from __future__ import annotations

import argparse
import shutil
import sqlite3
from pathlib import Path


TABLE_ORDER = (
    "ragplus_records", "ragplus_lineage", "ragplus_chunks", "ragplus_vectors",
    "ragplus_legacy_chunk_map", "ragplus_migrations", "ragplus_fts",
)


def readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def copy_small_tree(source: Path, target: Path, limit: int, dry_run: bool) -> None:
    if source.is_dir():
        if not dry_run:
            target.mkdir(parents=True, exist_ok=True)
            shutil.copystat(source, target, follow_symlinks=True)
        for child in sorted(source.iterdir(), key=lambda item: item.name):
            if child.name.startswith("knowledge.sqlite3"):
                continue
            copy_small_tree(child, target / child.name, limit, dry_run)
        print(f"copied directory {source} -> {target}")
        return
    if source.name.startswith("knowledge.sqlite3"):
        return
    is_sqlite_file = source.name.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm"))
    if not is_sqlite_file and source.stat().st_size > limit:
        print(f"skipped large fixture file {source} ({source.stat().st_size} bytes)")
        return
    if not dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    print(f"copied file {source} -> {target}")


def table_rows(conn: sqlite3.Connection, table: str, where: str, params: tuple):
    cursor = conn.execute(f"SELECT * FROM {table} WHERE {where}", params)
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row, strict=True)) for row in cursor]


def insert_rows(conn: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    if not rows:
        return
    columns = list(rows[0])
    marks = ",".join("?" for _ in columns)
    names = ",".join(f'"{name}"' for name in columns)
    conn.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({marks})',
                     [[row[name] for name in columns] for row in rows])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True,
                        help="Fixture data directory; it must not already exist.")
    parser.add_argument("--limit-chunks", type=int, default=500)
    parser.add_argument("--max-file-mib", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.limit_chunks < 1:
        parser.error("--limit-chunks must be positive")
    source_db = args.source_data / "knowledge.sqlite3"
    if not source_db.is_file():
        parser.error(f"Missing source database: {source_db}")
    if args.out.exists() and not args.dry_run:
        parser.error(f"Refusing to overwrite fixture directory: {args.out}")
    target_db = args.out / "knowledge.sqlite3"
    with readonly(source_db) as source:
        target_chunks = source.execute(
            "SELECT chunk_id,record_id FROM ragplus_chunks WHERE record_id=? ORDER BY ordinal",
            ("59f331a0-ad48-5bc5-aa38-73a57dcc119d",)).fetchall()
        if not target_chunks:
            parser.error("The required impulse record has no chunks in the source database.")
        remaining = max(0, args.limit_chunks - len(target_chunks))
        random_chunks = source.execute(
            "SELECT chunk_id,record_id FROM ragplus_chunks "
            "WHERE record_id<>? ORDER BY random() LIMIT ?",
            ("59f331a0-ad48-5bc5-aa38-73a57dcc119d", remaining)).fetchall()
        selected = {row[0]: row[1] for row in [*target_chunks, *random_chunks]}
        chunk_ids = list(selected)
        record_ids = sorted(set(selected.values()))
        marks = ",".join("?" for _ in record_ids)
        records = table_rows(source, "ragplus_records",
                             f"record_id IN ({marks})", tuple(record_ids))
        lineage = table_rows(source, "ragplus_lineage",
                             f"record_id IN ({marks})", tuple(record_ids))
        id_marks = ",".join("?" for _ in chunk_ids)
        chunks = table_rows(source, "ragplus_chunks",
                            f"chunk_id IN ({id_marks})", tuple(chunk_ids))
        vectors = table_rows(source, "ragplus_vectors",
                             f"chunk_id IN ({id_marks}) AND model=?",
                             (*chunk_ids, "rama-embed"))
        schema_rows = source.execute(
            "SELECT name,sql FROM sqlite_master WHERE type='table' "
            "AND name LIKE 'ragplus_%' AND name NOT LIKE 'ragplus_fts_%' "
            "ORDER BY CASE name WHEN 'ragplus_records' THEN 0 "
            "WHEN 'ragplus_lineage' THEN 1 WHEN 'ragplus_chunks' THEN 2 "
            "WHEN 'ragplus_vectors' THEN 3 ELSE 4 END, name").fetchall()
        schema = {name: sql for name, sql in schema_rows if sql}
        required = {"ragplus_records", "ragplus_lineage", "ragplus_chunks", "ragplus_vectors"}
        if not required.issubset(schema):
            parser.error(f"Required tables are missing: {sorted(required - schema.keys())}")
        table_order = TABLE_ORDER if "ragplus_fts" in schema else TABLE_ORDER[:-1]
        table_names = tuple(schema)
        additional = [name for name in table_names if name not in required | {"ragplus_fts"}]
        extra_rows = {
            name: table_rows(source, name, "1=1", ())
            for name in additional if name == "ragplus_migrations"
        }
        if "ragplus_legacy_chunk_map" in additional:
            extra_rows["ragplus_legacy_chunk_map"] = table_rows(
                source, "ragplus_legacy_chunk_map",
                f"ragplus_chunk_id IN ({id_marks})", tuple(chunk_ids))
        indexes = [row[0] for row in source.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name IN ('ragplus_records','ragplus_lineage','ragplus_chunks','ragplus_vectors') "
            "AND sql IS NOT NULL")]
        triggers = [row[0] for row in source.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' "
            "AND tbl_name IN ('ragplus_chunks','ragplus_records') AND sql IS NOT NULL")]

    print(f"fixture sample records {len(records)} chunks {len(chunks)} vectors {len(vectors)}")
    if args.dry_run:
        print(f"DRY RUN: would create fixture at {args.out}")
        return 0
    args.out.mkdir(parents=True)
    shutil.copystat(args.source_data, args.out, follow_symlinks=True)
    for item in sorted(args.source_data.iterdir(), key=lambda path: path.name):
        if item.name.startswith("knowledge.sqlite3"):
            continue
        copy_small_tree(item, args.out / item.name,
                        args.max_file_mib * 1024 * 1024, False)
    target = sqlite3.connect(target_db)
    try:
        target.execute("PRAGMA foreign_keys=ON")
        for table in table_order:
            if table in schema:
                target.execute(schema[table])
        for table in additional:
            if table not in table_order:
                target.execute(schema[table])
        insert_rows(target, "ragplus_records", records)
        insert_rows(target, "ragplus_lineage", lineage)
        for trigger_sql in triggers:
            target.execute(trigger_sql)
        insert_rows(target, "ragplus_chunks", chunks)
        insert_rows(target, "ragplus_vectors", vectors)
        for table, rows in extra_rows.items():
            insert_rows(target, table, rows)
        for index_sql in indexes:
            target.execute(index_sql)
        target.commit()
        result = target.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"fixture quick_check failed: {result}")
    finally:
        target.close()
    shutil.copystat(source_db, target_db, follow_symlinks=True)
    for suffix in ("-wal", "-shm"):
        side_source = args.source_data / f"knowledge.sqlite3{suffix}"
        if side_source.exists():
            side = args.out / side_source.name
            side.touch()
            shutil.copystat(side_source, side, follow_symlinks=True)
            print(f"created fixture side file {side.name} (empty; source permissions preserved)")
    print(f"fixture complete {target_db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
