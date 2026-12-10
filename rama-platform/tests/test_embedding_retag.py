"""Safety checks for the embedding identity migration utility."""
import importlib.util
import sqlite3
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "embedding_retag.py"


def _load():
    spec = importlib.util.spec_from_file_location("embedding_retag", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _db(tmp_path, rows):
    path = tmp_path / "knowledge.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE ragplus_vectors ("
        "chunk_id TEXT, model TEXT, dimensions INTEGER, vector BLOB, "
        "PRIMARY KEY (chunk_id, model))"
    )
    conn.executemany("INSERT INTO ragplus_vectors VALUES (?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return path


def _tags(path):
    conn = sqlite3.connect(path)
    out = dict(
        conn.execute(
            "SELECT model, COUNT(*) FROM ragplus_vectors GROUP BY model"
        ).fetchall()
    )
    conn.close()
    return out


def test_dry_run_changes_nothing(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c2", "old", 640, b""), ("c3", "big", 1024, b"")],
    )
    assert _load().main(
        ["--db", str(db), "--from-tag", "old", "--to-tag", "rama-embed", "--dimensions", "640"]
    ) == 0
    assert _tags(db) == {"old": 2, "big": 1}
    assert not (tmp_path / "backups").exists()


def test_apply_retags_only_matching_dimension_and_makes_verified_backup(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c2", "old", 640, b""), ("c3", "old", 1024, b"")],
    )
    backup_dir = tmp_path / "backup"
    rc = _load().main(
        [
            "--db", str(db), "--from-tag", "old", "--to-tag", "rama-embed",
            "--dimensions", "640", "--backup-dir", str(backup_dir), "--apply",
        ]
    )
    assert rc == 0
    assert _tags(db) == {"rama-embed": 2, "old": 1}
    backups = list(backup_dir.glob("*.sqlite3"))
    assert len(backups) == 1
    assert _tags(backups[0]) == {"old": 3}
    with sqlite3.connect(backups[0]) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_non_colliding_target_rows_are_preserved_and_counted(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c2", "rama-embed", 640, b"")],
    )
    rc = _load().main(
        ["--db", str(db), "--from-tag", "old", "--to-tag", "rama-embed", "--dimensions", "640", "--apply"]
    )
    assert rc == 0
    assert _tags(db) == {"rama-embed": 2}


def test_target_collision_refuses_without_changes_or_backup(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c1", "rama-embed", 640, b"")],
    )
    rc = _load().main(
        ["--db", str(db), "--from-tag", "old", "--to-tag", "rama-embed", "--dimensions", "640", "--apply"]
    )
    assert rc == 3
    assert _tags(db) == {"old": 1, "rama-embed": 1}
    assert not (tmp_path / "backups").exists()


def test_duplicate_chunks_across_source_tags_refuse_without_changes(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old-a", 640, b""), ("c1", "old-b", 640, b"")],
    )
    rc = _load().main(
        [
            "--db", str(db), "--from-tag", "old-a", "--from-tag", "old-b",
            "--to-tag", "rama-embed", "--dimensions", "640", "--apply",
        ]
    )
    assert rc == 3
    assert _tags(db) == {"old-a": 1, "old-b": 1}


def test_identical_source_duplicates_require_opt_in_and_coalesce_after_backup(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old-a", 640, b"same"), ("c1", "old-b", 640, b"same")],
    )
    script = _load()
    args = [
        "--db", str(db), "--from-tag", "old-a", "--from-tag", "old-b",
        "--to-tag", "rama-embed", "--dimensions", "640",
    ]
    assert script.main(args) == 3
    assert _tags(db) == {"old-a": 1, "old-b": 1}
    rc = script.main([*args, "--dedupe-identical", "--apply"])
    assert rc == 0
    assert _tags(db) == {"rama-embed": 1}
    backups = list((tmp_path / "backups").glob("*.sqlite3"))
    assert len(backups) == 1
    assert _tags(backups[0]) == {"old-a": 1, "old-b": 1}


def test_different_source_duplicates_refuse_even_with_opt_in(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old-a", 640, b"first"), ("c1", "old-b", 640, b"second")],
    )
    rc = _load().main(
        [
            "--db", str(db), "--from-tag", "old-a", "--from-tag", "old-b",
            "--to-tag", "rama-embed", "--dimensions", "640",
            "--dedupe-identical", "--apply",
        ]
    )
    assert rc == 3
    assert _tags(db) == {"old-a": 1, "old-b": 1}


def test_invalid_or_identical_tags_and_dimensions_refuse(tmp_path):
    db = _db(tmp_path, [("c1", "old", 640, b"")])
    script = _load()
    assert script.main(
        ["--db", str(db), "--from-tag", "old", "--to-tag", "old", "--dimensions", "640"]
    ) == 2
    assert script.main(
        ["--db", str(db), "--from-tag", "old", "--to-tag", "new", "--dimensions", "0"]
    ) == 2


def test_purge_dry_run_refuses_chunks_without_another_vector(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c1", "big", 1024, b""), ("c2", "big", 1024, b"")],
    )
    rc = _load().main(
        ["--db", str(db), "--purge", "--from-tag", "big", "--dimensions", "1024"]
    )
    assert rc == 5
    assert _tags(db) == {"old": 1, "big": 2}
    assert not (tmp_path / "backups").exists()


def test_purge_dry_run_of_covered_rows_changes_nothing(tmp_path):
    db = _db(
        tmp_path,
        [("c1", "old", 640, b""), ("c1", "big", 1024, b""), ("c2", "old", 640, b"")],
    )
    rc = _load().main(
        ["--db", str(db), "--purge", "--from-tag", "big", "--dimensions", "1024"]
    )
    assert rc == 0
    assert _tags(db) == {"old": 2, "big": 1}
    assert not (tmp_path / "backups").exists()


def test_purge_removes_only_covered_dimension_and_makes_backup(tmp_path):
    db = _db(
        tmp_path,
        [
            ("c1", "old", 640, b""),
            ("c1", "big", 1024, b""),
            ("c2", "old", 640, b""),
            ("c2", "big", 1024, b""),
        ],
    )
    rc = _load().main(
        [
            "--db", str(db), "--purge", "--from-tag", "big",
            "--dimensions", "1024", "--apply",
        ]
    )
    assert rc == 0
    assert _tags(db) == {"old": 2}
    backups = list((tmp_path / "backups").glob("*.sqlite3"))
    assert len(backups) == 1
    assert _tags(backups[0]) == {"old": 2, "big": 2}


def test_purge_apply_refuses_to_delete_last_vector(tmp_path):
    db = _db(tmp_path, [("c1", "big", 1024, b""), ("c2", "old", 640, b"")])
    rc = _load().main(
        [
            "--db", str(db), "--purge", "--from-tag", "big",
            "--dimensions", "1024", "--apply",
        ]
    )
    assert rc == 5
    assert _tags(db) == {"big": 1, "old": 1}
    assert not (tmp_path / "backups").exists()
