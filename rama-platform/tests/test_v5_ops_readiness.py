"""V5 ops readiness tests — startup migration gate, /api/ready, sydney WAL.

Covers the Hailey monolith-gap closures:
- ``v5.storage.run_startup_migrations`` invoked from the app lifespan:
  no-op with an empty registry, idempotent re-runs, drift reported (not
  silently applied, never crashing boot).
- ``GET /api/ready``: liveness + critical dependency checks (platform DB
  writable, sydney health snapshot, storage migration report); 503 on
  failure. ``/api/health`` unchanged.
- Sydney store open functions set ``journal_mode=WAL`` + ``busy_timeout``.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5 import storage as S


def make_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(flags or {"sydney_jobs_v1": True,
                                    "sydney_health_v1": True,
                                    "sydney_metrics_v1": True})}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def app(tmp_path, healthy_disk_usage):
    return create_app(make_settings(tmp_path),
                      frontend_dist=tmp_path / "nodist")


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------- startup migration gate

def _manifest_for(tmp_path: Path, name: str = "testdb") -> S.StorageManifest:
    entry = S.DbEntry(name=name, path="{data_root}/testdb.sqlite3",
                      owner="test")
    return S.StorageManifest(version=1, roots={}, databases=[entry])


def test_startup_migrations_noop_when_unregistered(tmp_path):
    """Empty registry → cheap no-op; no DB files created."""
    data = tmp_path / "data"
    rep = S.run_startup_migrations(data, tmp_path / "users")
    assert rep["manifest_version"] == 1
    assert rep["databases"] == {}
    assert rep["drifted"] == [] and rep["errors"] == []
    assert not data.exists() or not list(data.rglob("*.sqlite3"))


def test_startup_migrations_apply_and_idempotent(tmp_path):
    data = tmp_path / "data"
    manifest = _manifest_for(tmp_path)
    migs = {"testdb": [S.Migration(1, "create_t",
                                  "CREATE TABLE t(id INTEGER PRIMARY KEY);")]}
    rep1 = S.run_startup_migrations(data, tmp_path / "users",
                                    manifest=manifest, migrations=migs)
    db = data / "testdb.sqlite3"
    assert db.is_file()
    entry = rep1["databases"]["testdb"]
    assert entry["applied"] == [1]
    assert entry["current_version"] == 1
    assert entry["applied_checksums"], "applied identity must be recorded"
    # second run: nothing pending, ledger untouched
    rep2 = S.run_startup_migrations(data, tmp_path / "users",
                                    manifest=manifest, migrations=migs)
    assert rep2["databases"]["testdb"]["applied"] == [1]
    rows = sqlite3.connect(db).execute(
        "SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert rows == 1


def test_startup_migrations_drift_reported_not_applied(tmp_path, caplog):
    import logging
    data = tmp_path / "data"
    manifest = _manifest_for(tmp_path)
    v1 = {"testdb": [S.Migration(1, "m", "CREATE TABLE t(x);")]}
    S.run_startup_migrations(data, tmp_path / "users",
                             manifest=manifest, migrations=v1)
    # same version, different definition → checksum drift
    v2 = {"testdb": [S.Migration(1, "m", "CREATE TABLE t(x,y);")]}
    with caplog.at_level(logging.ERROR, logger="rama.v5.storage"):
        rep = S.run_startup_migrations(data, tmp_path / "users",
                                       manifest=manifest, migrations=v2)
    assert rep["drifted"] and rep["drifted"][0]["db"] == "testdb"
    assert rep["errors"] == []
    assert "DRIFT" in caplog.text
    # drift blocks application — ledger still holds the v1 checksum
    st = S.MigrationRunner(data / "testdb.sqlite3",
                           v2["testdb"]).status()
    assert st["drifted"]


def test_startup_migrations_unknown_db_reported(tmp_path):
    rep = S.run_startup_migrations(
        tmp_path / "data", tmp_path / "users",
        migrations={"not_in_manifest": [S.Migration(1, "m", "SELECT 1")]})
    assert rep["errors"] and rep["errors"][0]["db"] == "not_in_manifest"


# ------------------------------------------------------------- /api/ready

def test_ready_shape_and_health_unchanged(client):
    r = client.get("/api/ready")
    body = r.json()
    expected_ready = all(check.get("ok") for name, check in body["checks"].items()
                         if name != "vision")
    assert body["ready"] is expected_ready
    assert r.status_code == (200 if expected_ready else 503)
    expected_status = ("not_ready" if not expected_ready else
                       "degraded" if body["degraded"] else "ready")
    assert body["status"] == expected_status
    assert body["checks"]["vision"]["required"] is False
    assert body["version"]
    checks = body["checks"]
    assert checks["liveness"]["ok"] is True
    assert checks["platform_db"]["ok"] is True
    assert checks["sydney"]["ok"] is True
    # storage gate ran during lifespan and reported cleanly
    sm = checks["storage_migrations"]
    assert sm["ok"] is True
    assert sm["manifest_version"] == 1
    # sydney snapshot carries the registered dependency checks
    schecks = checks["sydney"]["checks"]
    assert "job_queue" in schecks and "job_workers" in schecks

    # /api/health keeps its original shape
    h = client.get("/api/health")
    assert h.status_code == 200
    hb = h.json()
    assert hb["ok"] is True and "version" in hb \
        and "model_backend" in hb and "uptime_s" in hb


def test_ready_reports_unavailable_vision_as_optional_degradation(client, monkeypatch):
    class ReadyVectorStore:
        _loaded = None

        def active_model(self):
            return "test-embedding-model"

        def _load(self):
            return None

    monkeypatch.setattr(client.app.state.models, "status", lambda: {
        "backend": "daemon", "readiness": "ready", "last_error": None,
    })
    monkeypatch.setattr(client.app.state.index, "file_vector_store", ReadyVectorStore())
    monkeypatch.setattr(client.app.state.sydney.health, "snapshot",
                        lambda: {"status": "healthy", "checks": {}})
    monkeypatch.setattr(
        client.app.state.vision_manager, "snapshot",
        lambda: {"enabled": True, "state": "degraded", "ok": False, "managed": False,
                 "error": "local model is unavailable", "consecutive_failures": 3,
                 "next_retry_in": 30.0},
    )

    response = client.get("/api/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["status"] == "degraded"
    assert body["degraded"] == ["vision"]
    assert body["checks"]["vision"]["ok"] is False


def test_ready_reports_storage_drift_as_not_ready(client, monkeypatch):
    """A drifted storage report must surface as not-ready (503)."""
    client.app.state.v5_storage_report = {
        "manifest_version": 1,
        "databases": {},
        "drifted": [{"db": "x", "version": 1}],
        "errors": [], "busy": []}
    r = client.get("/api/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["ready"] is False
    assert body["checks"]["storage_migrations"]["ok"] is False


def test_ready_platform_db_failure_is_not_ready(client, monkeypatch):
    class _Boom:
        def connect(self):
            raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(client.app.state, "platform", _Boom())
    r = client.get("/api/ready")
    assert r.status_code == 503
    assert r.json()["checks"]["platform_db"]["ok"] is False


# ------------------------------------------------------------- sydney WAL

def _assert_wal(store, tmp_path: Path):
    """journal_mode is persistent — verify via a fresh connection; the
    busy_timeout pragma is per-connection so check the store's own."""
    conn = sqlite3.connect(str(store.path))
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert mode.lower() == "wal", f"{store.path} journal_mode={mode}"
    bt = store._connection.execute("PRAGMA busy_timeout").fetchone()[0]
    assert bt and bt > 0, "busy_timeout pragma missing"


def test_sydney_stores_use_wal_and_busy_timeout(tmp_path):
    from rama_server.sydney.notifications.service import NotificationService
    from rama_server.sydney.ops.sydney_rate_limit import SQLiteRateLimiter
    from rama_server.sydney.orgs.service import OrgService
    from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
    from rama_server.sydney.workspace.services.projects_service import (
        ProjectService)

    stores = [
        JobStore(tmp_path / "sydney_jobs.sqlite3"),
        SQLiteRateLimiter(tmp_path / "sydney_rate_limits.sqlite3"),
        ProjectService(tmp_path / "sydney_projects.sqlite3"),
        OrgService(tmp_path / "sydney_orgs.sqlite3"),
        NotificationService(tmp_path / "sydney_notifications.sqlite3"),
    ]
    for store in stores:
        _assert_wal(store, tmp_path)
