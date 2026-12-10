"""Safely retag selected stored embeddings from old identities to a stable one.

Dry run by default. Nothing changes unless --apply is given.

  python scripts/embedding_retag.py --db data/knowledge.sqlite3 \
      --from-tag /old/checkout/default_embedding_model/default.gguf \
      --from-tag /old/checkout/default_embedding_model \
      --dimensions 640 --to-tag rama-embed [--apply]

Apply mode makes and verifies a SQLite backup before taking an immediate write
transaction. It refuses target or cross-source chunk collisions and checks the
complete affected identity counts before committing.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import pathlib
import sqlite3
import sys
import uuid


def _connect(path: pathlib.Path, readonly: bool) -> sqlite3.Connection:
    uri = path.resolve().as_uri()
    if readonly:
        uri += "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def _counts(conn: sqlite3.Connection, tags: list[str]) -> dict[tuple[str, int], int]:
    marks = ",".join("?" for _ in tags)
    rows = conn.execute(
        f"SELECT model, dimensions, COUNT(*) AS n FROM ragplus_vectors "
        f"WHERE model IN ({marks}) GROUP BY model, dimensions",
        tags,
    ).fetchall()
    return {(row["model"], row["dimensions"]): row["n"] for row in rows}


def _collisions(
    conn: sqlite3.Connection, tags: list[str], dimensions: int, to_tag: str
) -> tuple[int, int, int, int]:
    marks = ",".join("?" for _ in tags)
    target_rows = conn.execute(
        f"SELECT COUNT(*) FROM ragplus_vectors a JOIN ragplus_vectors b "
        f"ON a.chunk_id=b.chunk_id AND b.model=? "
        f"WHERE a.model IN ({marks}) AND a.dimensions=?",
        (to_tag, *tags, dimensions),
    ).fetchone()[0]
    duplicate_source_chunks, duplicate_source_rows = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(n - 1), 0) FROM "
        f"(SELECT chunk_id, COUNT(*) AS n FROM ragplus_vectors "
        f"WHERE model IN ({marks}) AND dimensions=? "
        f"GROUP BY chunk_id HAVING COUNT(*) > 1)",
        (*tags, dimensions),
    ).fetchone()
    different_source_chunks = conn.execute(
        f"SELECT COUNT(*) FROM ("
        f"SELECT a.chunk_id FROM ragplus_vectors a "
        f"JOIN ragplus_vectors b ON a.chunk_id=b.chunk_id AND a.model < b.model "
        f"WHERE a.model IN ({marks}) AND b.model IN ({marks}) "
        f"AND a.dimensions=? AND b.dimensions=? AND a.vector<>b.vector "
        f"GROUP BY a.chunk_id)",
        (*tags, *tags, dimensions, dimensions),
    ).fetchone()[0]
    return (
        target_rows,
        duplicate_source_chunks,
        duplicate_source_rows,
        different_source_chunks,
    )


def _make_backup(
    db_path: pathlib.Path,
    backup_dir: pathlib.Path,
    tags: list[str],
    before: dict[tuple[str, int], int],
) -> pathlib.Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
    backup = backup_dir / (
        f"{db_path.stem}.before-retag-{stamp}-{uuid.uuid4().hex[:8]}.sqlite3"
    )
    with backup.open("xb"):
        pass
    destination = sqlite3.connect(backup)
    source = _connect(db_path, readonly=True)
    try:
        source.backup(destination)
    finally:
        source.close()
        destination.close()

    check = _connect(backup, readonly=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise sqlite3.DatabaseError(
                f"backup integrity check failed: {integrity}"
            )
        if _counts(check, tags) != before:
            raise sqlite3.DatabaseError(
                "backup vector counts differ from the pre-migration inventory"
            )
    finally:
        check.close()
    return backup


def _expected_after(
    before: dict[tuple[str, int], int],
    tags: list[str],
    dimensions: int,
    to_tag: str,
    total: int,
) -> dict[tuple[str, int], int]:
    expected = dict(before)
    for tag in tags:
        expected.pop((tag, dimensions), None)
    target = (to_tag, dimensions)
    expected[target] = expected.get(target, 0) + total
    return expected


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--db", required=True)
    ap.add_argument("--from-tag", action="append", required=True, dest="from_tags")
    ap.add_argument("--to-tag")
    ap.add_argument("--purge", action="store_true")
    ap.add_argument("--dimensions", type=int, required=True)
    ap.add_argument("--backup-dir")
    ap.add_argument(
        "--dedupe-identical",
        action="store_true",
        help="allow coalescing byte-identical source rows with duplicate chunk IDs",
    )
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)

    tags = list(dict.fromkeys(args.from_tags))
    if (
        not tags
        or any(not tag.strip() for tag in tags)
        or args.dimensions <= 0
    ):
        print(
            "from-tags must be non-empty and dimensions must be positive",
            file=sys.stderr,
        )
        return 2

    db_path = pathlib.Path(args.db).expanduser().resolve()
    if not db_path.is_file():
        print(f"database does not exist: {db_path}", file=sys.stderr)
        return 2

    if args.purge:
        if args.to_tag is not None:
            print("--to-tag cannot be used with --purge", file=sys.stderr)
            return 2
        return _purge(args, tags, db_path)
    if not args.to_tag or not args.to_tag.strip():
        print("--to-tag is required unless --purge is given", file=sys.stderr)
        return 2
    if args.to_tag in tags:
        print("to-tag must differ from every from-tag", file=sys.stderr)
        return 2

    affected_tags = [*tags, args.to_tag]
    ro: sqlite3.Connection | None = None
    try:
        ro = _connect(db_path, readonly=True)
        before = _counts(ro, affected_tags)
        (
            target_collisions,
            duplicate_chunks,
            duplicate_rows,
            different_chunks,
        ) = _collisions(
            ro, tags, args.dimensions, args.to_tag
        )
        source_rows = sum(before.get((tag, args.dimensions), 0) for tag in tags)
        total = source_rows - duplicate_rows
        target_before = before.get((args.to_tag, args.dimensions), 0)
        print(f"dimensions={args.dimensions} to_tag={args.to_tag}")
        for tag in tags:
            print(f"  from {tag!r}: {before.get((tag, args.dimensions), 0)} rows")
        print(f"  existing target rows: {target_before}")
        print(
            f"  source rows: {source_rows}; duplicate rows: {duplicate_rows} "
            f"across {duplicate_chunks} chunks; distinct rows to retag: {total}; "
            f"target collisions: {target_collisions}; differing duplicate chunks: "
            f"{different_chunks}"
        )
        if total == 0:
            print("nothing to do")
            return 0
        if target_collisions or different_chunks or (duplicate_rows and not args.dedupe_identical):
            print(
                "refusing: target collision, differing source vectors, or identical "
                "duplicates without --dedupe-identical",
                file=sys.stderr,
            )
            return 3
        if not args.apply:
            print("dry run: no changes made (re-run with --apply)")
            return 0

    except (OSError, sqlite3.Error) as exc:
        print(f"database operation failed: {exc}", file=sys.stderr)
        return 5
    finally:
        if ro is not None:
            ro.close()

    rw: sqlite3.Connection | None = None
    try:
        rw = _connect(db_path, readonly=False)
        rw.execute("BEGIN IMMEDIATE")
        locked_before = _counts(rw, affected_tags)
        (
            target_collisions,
            duplicate_chunks,
            locked_duplicate_rows,
            different_chunks,
        ) = _collisions(
            rw, tags, args.dimensions, args.to_tag
        )
        if (
            locked_before != before
            or target_collisions
            or locked_duplicate_rows != duplicate_rows
            or different_chunks
            or (duplicate_rows and not args.dedupe_identical)
        ):
            rw.rollback()
            print(
                "refusing: affected rows changed after inventory; rerun the dry run",
                file=sys.stderr,
            )
            return 4

        backup_dir = pathlib.Path(
            args.backup_dir or db_path.parent / "backups"
        ).expanduser().resolve()
        backup = _make_backup(db_path, backup_dir, affected_tags, locked_before)
        print(f"verified backup: {backup}")

        if duplicate_rows:
            deleted = 0
            for index, tag in enumerate(tags[1:], start=1):
                earlier = tags[:index]
                earlier_marks = ",".join("?" for _ in earlier)
                cursor = rw.execute(
                    f"DELETE FROM ragplus_vectors WHERE model=? AND dimensions=? "
                    f"AND EXISTS (SELECT 1 FROM ragplus_vectors b "
                    f"WHERE b.chunk_id=ragplus_vectors.chunk_id "
                    f"AND b.model IN ({earlier_marks}) AND b.dimensions=? "
                    f"AND b.vector=ragplus_vectors.vector)",
                    (tag, args.dimensions, *earlier, args.dimensions),
                )
                deleted += cursor.rowcount
            if deleted != duplicate_rows:
                rw.rollback()
                print(
                    f"rolled back: expected to coalesce {duplicate_rows} identical "
                    f"rows, removed {deleted}",
                    file=sys.stderr,
                )
                return 4

        marks = ",".join("?" for _ in tags)
        cursor = rw.execute(
            f"UPDATE ragplus_vectors SET model=? "
            f"WHERE model IN ({marks}) AND dimensions=?",
            (args.to_tag, *tags, args.dimensions),
        )
        after = _counts(rw, affected_tags)
        expected = _expected_after(before, tags, args.dimensions, args.to_tag, total)
        if cursor.rowcount != total or after != expected:
            rw.rollback()
            print(
                f"rolled back: expected {total} updates and counts {expected}, "
                f"got {cursor.rowcount} updates and {after}",
                file=sys.stderr,
            )
            return 4
        rw.commit()
        if duplicate_rows:
            print(f"coalesced {duplicate_rows} byte-identical duplicate rows")
        print(f"retagged {total} rows to {args.to_tag!r}")
        return 0
    except (OSError, sqlite3.Error) as exc:
        if rw is not None and rw.in_transaction:
            rw.rollback()
        print(f"migration failed and was rolled back: {exc}", file=sys.stderr)
        return 5
    finally:
        if rw is not None:
            if rw.in_transaction:
                rw.rollback()
            rw.close()


def _uncovered(
    conn: sqlite3.Connection, tags: list[str], dimensions: int
) -> int:
    """Count distinct chunks that would have no vector after this purge."""
    marks = ",".join("?" for _ in tags)
    return conn.execute(
        f"SELECT COUNT(DISTINCT p.chunk_id) FROM ragplus_vectors p "
        f"WHERE p.model IN ({marks}) AND p.dimensions=? "
        "AND NOT EXISTS (SELECT 1 FROM ragplus_vectors v "
        "WHERE v.chunk_id=p.chunk_id "
        f"AND NOT (v.model IN ({marks}) AND v.dimensions=?))",
        (*tags, dimensions, *tags, dimensions),
    ).fetchone()[0]


def _purge(args: argparse.Namespace, tags: list[str], db_path: pathlib.Path) -> int:
    ro: sqlite3.Connection | None = None
    try:
        ro = _connect(db_path, readonly=True)
        before = _counts(ro, tags)
        total = sum(before.get((tag, args.dimensions), 0) for tag in tags)
        uncovered = _uncovered(ro, tags, args.dimensions)
        print(
            f"purge dimensions={args.dimensions}: {total} rows; "
            f"chunks left without any vector: {uncovered}"
        )
        if total == 0:
            print("nothing to do")
            return 0
        if uncovered:
            print(
                "refusing: purge would leave chunks without any vector",
                file=sys.stderr,
            )
            return 5
        if not args.apply:
            print("dry run: no changes made (re-run with --apply)")
            return 0
    except (OSError, sqlite3.Error) as exc:
        print(f"database operation failed: {exc}", file=sys.stderr)
        return 5
    finally:
        if ro is not None:
            ro.close()

    rw: sqlite3.Connection | None = None
    try:
        rw = _connect(db_path, readonly=False)
        rw.execute("BEGIN IMMEDIATE")
        locked_before = _counts(rw, tags)
        locked_total = sum(
            locked_before.get((tag, args.dimensions), 0) for tag in tags
        )
        locked_uncovered = _uncovered(rw, tags, args.dimensions)
        if (
            locked_before != before
            or locked_total != total
            or locked_uncovered != 0
        ):
            rw.rollback()
            print(
                "refusing: affected rows or vector coverage changed since dry run",
                file=sys.stderr,
            )
            return 5

        backup_dir = pathlib.Path(
            args.backup_dir or db_path.parent / "backups"
        ).expanduser().resolve()
        backup = _make_backup(db_path, backup_dir, tags, locked_before)
        print(f"verified backup: {backup}")

        marks = ",".join("?" for _ in tags)
        cursor = rw.execute(
            f"DELETE FROM ragplus_vectors WHERE model IN ({marks}) AND dimensions=?",
            (*tags, args.dimensions),
        )
        after = _counts(rw, tags)
        expected = dict(locked_before)
        for tag in tags:
            expected.pop((tag, args.dimensions), None)
        if cursor.rowcount != total or after != expected:
            rw.rollback()
            print(
                f"rolled back: expected to delete {total} rows; "
                f"deleted {cursor.rowcount}, remaining counts {after}",
                file=sys.stderr,
            )
            return 4
        rw.commit()
        print(f"purged {total} rows at dimensions={args.dimensions}")
        return 0
    except (OSError, sqlite3.Error) as exc:
        if rw is not None and rw.in_transaction:
            rw.rollback()
        print(f"purge failed and was rolled back: {exc}", file=sys.stderr)
        return 5
    finally:
        if rw is not None:
            if rw.in_transaction:
                rw.rollback()
            rw.close()


if __name__ == "__main__":
    sys.exit(main())
