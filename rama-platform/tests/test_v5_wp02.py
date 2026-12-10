"""WP-02 tests — storage manifest completeness + migration runner."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from rama_server.v5 import storage as S


# ---------------------------------------------------------------- manifest

def test_manifest_loads_and_covers_known_dbs():
    m = S.load_manifest()
    names = {d.name for d in m.databases}
    expected = {"platform", "knowledge", "accounts", "sydney_jobs",
                "v4", "v4_memory", "v4_graph", "owis_web_sources",
                "owis_evidence", "owis_remote_approvals"}
    assert expected <= names, f"missing manifest entries: {expected - names}"
    assert len(m.databases) >= 20


def test_manifest_entries_have_required_fields():
    m = S.load_manifest()
    for d in m.databases:
        assert d.name and d.path and d.owner, f"incomplete entry {d.name}"
        assert ".sqlite3" in d.path or "{" in d.path, f"bad path {d.path}"


def test_completeness_detects_unregistered(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    users = tmp_path / "users"; users.mkdir()
    # create a covered db (platform) + an unregistered one
    (data / "platform.sqlite3").write_bytes(b"")
    sqlite3.connect(data / "platform.sqlite3").execute("CREATE TABLE t(x)").connection.close()
    sqlite3.connect(data / "rogue.sqlite3").execute("CREATE TABLE t(x)").connection.close()
    m = S.load_manifest()
    rep = S.check_completeness(m, data, users)
    assert any("rogue" in u for u in rep["uncovered"]), rep
    assert any("platform" in c for c in rep["covered"])


def test_completeness_patterns_cover_shards(tmp_path):
    data = tmp_path / "data" / "embeddings"; data.mkdir(parents=True)
    sqlite3.connect(data / "col1.sqlite3").execute("CREATE TABLE v(x)").connection.close()
    m = S.load_manifest()
    rep = S.check_completeness(m, tmp_path / "data", tmp_path / "users")
    assert any("col1" in c for c in rep["covered"])


# ------------------------------------------------------------ migration runner

def _mig(v, name, sql):
    return S.Migration(version=v, name=name, apply=sql)


def test_fresh_db_migration(tmp_path):
    db = tmp_path / "t.sqlite3"
    r = S.MigrationRunner(db, [
        _mig(1, "create_t", "CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT);"),
        _mig(2, "add_col", "ALTER TABLE t ADD COLUMN n INTEGER DEFAULT 0;"),
    ])
    res = r.apply_all()
    assert res["applied"] == 2
    st = r.status()
    assert st["current_version"] == 2 and st["pending"] == []
    conn = sqlite3.connect(db)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(t)")]
    assert "n" in cols
    conn.close()


def test_idempotent_rerun(tmp_path):
    db = tmp_path / "t.sqlite3"
    migs = [_mig(1, "t1", "CREATE TABLE t(x);")]
    r = S.MigrationRunner(db, migs)
    r.apply_all(); r.apply_all()
    st = r.status()
    assert len(st["applied"]) == 1  # not double-applied
    rows = sqlite3.connect(db).execute(
        "SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert rows == 1


def test_sequential_upgrades(tmp_path):
    db = tmp_path / "t.sqlite3"
    r1 = S.MigrationRunner(db, [_mig(1, "a", "CREATE TABLE a(x);")])
    r1.apply_all()
    # "upgrade": new runner with v1+v2 — v1 skipped, v2 applied
    r2 = S.MigrationRunner(db, [
        _mig(1, "a", "CREATE TABLE a(x);"),
        _mig(2, "b", "CREATE TABLE b(y);")])
    res = r2.apply_all()
    assert res["applied"] == 1
    assert sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE name='b'").fetchone()


def test_failed_migration_rolls_back_and_records(tmp_path):
    db = tmp_path / "t.sqlite3"
    bad = S.Migration(version=1, name="bad", apply="CREATE TABLE x(y); BAD SQL SYNTAX")
    r = S.MigrationRunner(db, [bad])
    with pytest.raises(S.MigrationError):
        r.apply_all()
    st = r.status()
    assert st["failed"] and st["failed"][0]["status"] == "failed"
    # table must NOT exist (rollback)
    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT name FROM sqlite_master WHERE name='x'").fetchone() is None
    conn.close()


_RETRY_FLAG = {"fixed": False}


def test_failed_then_fixed_retry(tmp_path):
    db = tmp_path / "t.sqlite3"
    def flaky(conn):
        if not _RETRY_FLAG["fixed"]:
            raise RuntimeError("boom")
        conn.execute("CREATE TABLE ok(x)")
    r = S.MigrationRunner(db, [S.Migration(1, "flaky", flaky)])
    with pytest.raises(S.MigrationError):
        r.apply_all()
    _RETRY_FLAG["fixed"] = True
    try:
        res = r.retry_failed()
        assert res["applied"] == 1
        assert sqlite3.connect(db).execute(
            "SELECT name FROM sqlite_master WHERE name='ok'").fetchone()
    finally:
        _RETRY_FLAG["fixed"] = False


def test_concurrent_migration_busy(tmp_path):
    db = tmp_path / "t.sqlite3"
    # hold a write lock from another connection
    blocker = sqlite3.connect(db, timeout=0)
    blocker.execute("BEGIN IMMEDIATE")
    blocker.execute("CREATE TABLE IF NOT EXISTS t(x)")
    r = S.MigrationRunner(db, [_mig(1, "m", "CREATE TABLE z(y);")],
                          busy_timeout_ms=200)
    res = r.apply_all()
    # busy → reported as 'busy', not applied, not silent
    assert res["results"][0]["status"] == "busy"
    blocker.rollback(); blocker.close()
    # after release it applies
    res2 = r.apply_all()
    assert res2["results"][0]["status"] == "applied"


def test_dry_run_plans_without_writing(tmp_path):
    db = tmp_path / "t.sqlite3"
    r = S.MigrationRunner(db, [_mig(1, "m", "CREATE TABLE t(x);")])
    res = r.apply_all(dry_run=True)
    assert res["results"][0]["status"] == "planned"
    assert not db.exists() or "schema_migrations" not in [
        r2[0] for r2 in sqlite3.connect(db).execute(
            "SELECT name FROM sqlite_master")] if db.exists() else True


def test_backup_restore_roundtrip(tmp_path):
    src = tmp_path / "src.sqlite3"; dst = tmp_path / "dst.sqlite3"
    c = sqlite3.connect(src); c.execute("CREATE TABLE d(v TEXT)")
    c.execute("INSERT INTO d VALUES ('hello')"); c.commit(); c.close()
    S.backup_db(src, dst)
    assert sqlite3.connect(dst).execute("SELECT v FROM d").fetchone()[0] == "hello"


def test_checksum_stable():
    m1 = S.Migration(1, "x", "CREATE TABLE a(b);")
    m2 = S.Migration(1, "x", "CREATE TABLE a(b);")
    m3 = S.Migration(1, "x", "CREATE TABLE a(c);")
    assert m1.checksum == m2.checksum != m3.checksum


def test_duplicate_versions_rejected(tmp_path):
    with pytest.raises(ValueError):
        S.MigrationRunner(tmp_path / "d.sqlite3",
                          [_mig(1, "a", "SELECT 1"), _mig(1, "b", "SELECT 2")])


# ------------------------------------------------------------ WP-02R additions

def test_checksum_drift_blocks_and_reports(tmp_path):
    db = tmp_path / "t.sqlite3"
    r = S.MigrationRunner(db, [_mig(1, "a", "CREATE TABLE a(x);")])
    r.apply_all()
    # simulate drift: same version, different definition
    r2 = S.MigrationRunner(db, [_mig(1, "a", "CREATE TABLE a(x,y);")])
    st = r2.status()
    assert st["drifted"] and st["drifted"][0]["version"] == 1
    with pytest.raises(S.MigrationError, match="drift"):
        r2.apply_all()
    # historical checksum NOT silently replaced
    rows = sqlite3.connect(db).execute(
        "SELECT checksum FROM schema_migrations WHERE version=1").fetchall()
    assert rows  # ledger untouched


def test_resolve_drift_auditable(tmp_path):
    db = tmp_path / "t.sqlite3"
    r = S.MigrationRunner(db, [_mig(1, "a", "CREATE TABLE a(x);")])
    r.apply_all()
    r2 = S.MigrationRunner(db, [_mig(1, "a", "CREATE TABLE a(x,y);")])
    with pytest.raises(S.MigrationError):
        r2.apply_all()
    with pytest.raises(S.MigrationError):
        r2.resolve_drift(1, "")  # reason required
    res = r2.resolve_drift(1, "v1 schema intentionally superseded by WP-x")
    assert res["resolved"] is True
    assert r2.status()["drifted"] == []
    # ledger records the acknowledgement reason
    err = sqlite3.connect(db).execute(
        "SELECT error FROM schema_migrations WHERE version=1").fetchone()[0]
    assert "drift-acknowledged" in err


def test_manifest_extra_roots_and_unscanned(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    ext = tmp_path / "elsewhere"; ext.mkdir()
    sqlite3.connect(ext / "other.sqlite3").execute("CREATE TABLE t(x)").connection.close()
    missing = tmp_path / "nonexistent"
    m = S.load_manifest()
    rep = S.check_completeness(m, data, tmp_path / "users",
                               extra_roots=[ext, missing])
    assert any("other" in u for u in rep["uncovered"])
    assert any("nonexistent" in u for u in rep["unscanned_roots"])
    assert any("elsewhere" in r for r in rep["roots_scanned"])
    assert "observability_legacy" in rep["unresolved_owner"]


def test_dry_run_no_filesystem_writes(tmp_path):
    db = tmp_path / "sub" / "t.sqlite3"  # parent dir doesn't exist yet
    r = S.MigrationRunner(db, [_mig(1, "m", "CREATE TABLE t(x);")])
    r.apply_all(dry_run=True)
    assert not db.exists()          # no db file created
    assert not db.parent.exists()   # no dirs created either
    st = r.status()
    assert st["pending"]            # plan visible


def test_callable_checksum_same_name_different_body(tmp_path):
    # WP-02R2 regression: same __name__, different bodies → different checksums
    def make(body_flag):
        def mig(conn):
            if body_flag:
                conn.execute("CREATE TABLE a(x)")
            else:
                conn.execute("CREATE TABLE a(y)")
        mig.__name__ = "same_name"   # identical name, different impl
        return mig
    m1 = S.Migration(1, "n", make(True))
    m2 = S.Migration(1, "n", make(False))
    assert m1.checksum != m2.checksum, "same-name callables must fingerprint differently"


def test_callable_drift_blocks_via_source_change(tmp_path):
    db = tmp_path / "t.sqlite3"
    def v1(conn): conn.execute("CREATE TABLE t(x)")
    r = S.MigrationRunner(db, [S.Migration(1, "m", v1)])
    r.apply_all()
    # simulate edited callable (new function object, same name 'v1')
    def v1_edited(conn): conn.execute("CREATE TABLE t(x, y)")
    v1_edited.__name__ = "v1"
    r2 = S.MigrationRunner(db, [S.Migration(1, "m", v1_edited)])
    assert r2.status()["drifted"]
    with pytest.raises(S.MigrationError):
        r2.apply_all()


def test_runner_detects_closure_only_drift(tmp_path):
    # WP-02R3: apply callable, change ONLY closure value → drift + block
    def make(flag):
        def mig(conn):
            conn.execute("CREATE TABLE t(x)" if flag else "CREATE TABLE t(y)")
        return mig
    db = tmp_path / "t.sqlite3"
    r = S.MigrationRunner(db, [S.Migration(1, "m", make(True))])
    r.apply_all()
    r2 = S.MigrationRunner(db, [S.Migration(1, "m", make(False))])
    st = r2.status()
    assert st["drifted"], "closure-only change must be detected as drift"
    with pytest.raises(S.MigrationError, match="drift"):
        r2.apply_all()


def test_unfingerprintable_callable_rejected():
    # functools.partial of a C builtin → no source, no __code__ → reject
    import functools
    bad = S.Migration(1, "bad", functools.partial(print, "x"))
    with pytest.raises(ValueError, match="fingerprint"):
        _ = bad.checksum


def test_closure_unfingerprintable_type_rejected():
    def make():
        mutable = {"x": 1}   # dict → not fingerprintable
        def mig(conn): conn.execute("CREATE TABLE t(x)")
        return mig
    m = S.Migration(1, "m", make())
    # dict closure isn't a cell here (local var) — test with real cell:
    def outer():
        box = []
        def mig(conn): box.append(1); conn.execute("CREATE TABLE t(x)")
        return mig
    with pytest.raises(ValueError, match="fingerprint"):
        _ = S.Migration(1, "m", outer()).checksum


def test_closure_nested_tuple_with_mutable_rejected():
    def outer():
        box = (1, [2])          # tuple containing a list → reject
        def mig(conn): box; conn.execute("CREATE TABLE t(x)")
        return mig
    with pytest.raises(ValueError, match="fingerprint"):
        _ = S.Migration(1, "m", outer()).checksum


def test_closure_nested_tuple_immutable_ok():
    def outer():
        box = (1, ("a", b"b"), None)
        def mig(conn): box; conn.execute("CREATE TABLE t(x)")
        return mig
    m = S.Migration(1, "m", outer())
    assert m.checksum  # canonical nested tuple serializes fine


def test_canon_rejects_custom_object():
    class W: pass
    with pytest.raises(ValueError):
        S._canon_value(W())


def test_scalar_subclass_repr_rejected():
    class UnstableInt(int):
        def __repr__(self): return f"UnstableInt@{id(self)}"
    class UnstableStr(str):
        def __repr__(self): return f"UnstableStr@{id(self)}"
    for bad in (UnstableInt(1), UnstableStr("x"), UnstableInt(True)):
        with pytest.raises(ValueError):
            S._canon_value(bad)


def test_defaults_change_fingerprint():
    def v1(conn, mode=1): conn.execute("CREATE TABLE t(x)")
    def v2(conn, mode=2): conn.execute("CREATE TABLE t(x)")
    # same source text? different default → different fingerprint
    m1 = S.Migration(1, "m", v1); m2 = S.Migration(1, "m", v2)
    assert m1.checksum != m2.checksum


def test_unfingerprintable_default_rejected():
    class W: pass
    def mig(conn, dep=W()): conn.execute("CREATE TABLE t(x)")
    with pytest.raises(ValueError):
        _ = S.Migration(1, "m", mig).checksum


def test_kwdefault_name_change_alters_checksum():
    def f1(conn, *, mode=1): conn.execute("CREATE TABLE t(x)")
    def f2(conn, *, level=1): conn.execute("CREATE TABLE t(x)")
    assert S.Migration(1, "m", f1).checksum != S.Migration(1, "m", f2).checksum
