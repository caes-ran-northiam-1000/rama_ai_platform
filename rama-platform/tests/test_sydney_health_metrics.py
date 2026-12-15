"""Sydney health/metrics deepening tests.

Covers the additive ``/api/sydney/health`` checks (job worker liveness,
queue depth, last job error, disk usage) and the per-kind 24h job counters
on ``/api/sydney/metrics`` — including graceful degraded states (a pool
with zero live workers must degrade health, never 500).
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings


JOBS_FLAGS = {
    "sydney_jobs_v1": True,
    "sydney_health_v1": True,
    "sydney_metrics_v1": True,
}


def make_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(JOBS_FLAGS if flags is None else flags)}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def syd_app(tmp_path, healthy_disk_usage):
    return create_app(make_settings(tmp_path), frontend_dist=tmp_path / "nodist")


@pytest.fixture
def syd_client(syd_app):
    with TestClient(syd_app) as c:
        yield c


def test_health_extended_checks_present(syd_client):
    r = syd_client.get("/api/sydney/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ready"] is True
    checks = body["checks"]

    # pre-existing checks untouched
    assert checks["database"]["ok"] is True
    assert checks["job_queue"]["ok"] is True

    # queue depth + last-error timestamp (additive fields)
    q = checks["job_queue"]
    assert q["enabled"] is True
    for key in ("status_counts", "queued", "running", "queue_depth",
                "last_error_at"):
        assert key in q, f"job_queue missing {key}"
    assert q["queued"] == 0 and q["running"] == 0
    assert q["queue_depth"] == 0
    assert q["last_error_at"] is None

    # worker pool liveness
    w = checks["job_workers"]
    assert w["ok"] is True and w["enabled"] is True
    assert w["pool_running"] is True
    assert w["configured_workers"] == 2
    assert w["alive_workers"] >= 1
    assert w["all_workers_alive"] is True

    # disk usage of data_root
    d = checks["disk"]
    assert d["ok"] is True
    assert 0.0 <= d["used_percent"] <= 100.0
    assert d["total_bytes"] > 0 and d["free_bytes"] >= 0
    assert d["used_bytes"] + d["free_bytes"] <= d["total_bytes"] + 1


def test_health_queue_reflects_jobs(syd_app):
    with TestClient(syd_app) as client:
        rt = syd_app.state.sydney
        # stop the worker pool first: otherwise it claims the rows we insert
        # below (kind "test.kind" has no handler) and the counts race
        rt.stop_jobs()
        store = rt.job_store  # ensures the jobs DB + schema exist
        now = time.time()
    with sqlite3.connect(str(store.path)) as conn:
        for jid, status in (("h1", "queued"), ("h2", "running"),
                            ("h3", "succeeded")):
            conn.execute(
                "INSERT INTO sydney_jobs(job_id,idempotency_key,kind,payload,"
                "status,attempts,max_attempts,priority,created_at,updated_at,"
                "error) VALUES (?,?,?,'{}',?,1,3,0,?,?,?)",
                (jid, None, "test.kind", status, now, now,
                 "boom" if jid == "h3" else None))
        conn.commit()
        body = client.get("/api/sydney/health").json()
    q = body["checks"]["job_queue"]
    assert q["queued"] == 1 and q["running"] == 1
    assert q["queue_depth"] == 2
    assert q["status_counts"]["succeeded"] == 1
    assert q["last_error_at"] is not None
    assert q["last_error"]["job_id"] == "h3"
    assert q["last_error"]["error"] == "boom"
    assert q["recent_window_hours"] == 24
    assert q["recent_failed"] == 0
    assert q["last_error_is_historical"] is False


def test_health_separates_old_errors_from_recent_failures(syd_app):
    with TestClient(syd_app) as client:
        rt = syd_app.state.sydney
        rt.stop_jobs()
        store = rt.job_store
    old = time.time() - 10 * 24 * 3600
    with sqlite3.connect(str(store.path)) as conn:
        conn.execute(
            "INSERT INTO sydney_jobs(job_id,idempotency_key,kind,payload,status,"
            "attempts,max_attempts,priority,created_at,updated_at,error) "
            "VALUES ('old-error',NULL,'test.kind','{}','failed',1,3,0,?,?,?)",
            (old, old, "historical failure"))
        conn.commit()
        body = client.get("/api/sydney/health").json()
    queue = body["checks"]["job_queue"]
    assert queue["ok"] is True
    assert queue["last_error_is_historical"] is True
    assert queue["recent_failed"] == 0
    assert queue["last_error"]["error"] == "historical failure"


def test_health_workers_zero_degrades_gracefully(syd_app):
    """A started pool with no live worker threads -> degraded, not 500."""
    with TestClient(syd_app) as client:
        rt = syd_app.state.sydney
        pool = rt.jobs.pool
        assert pool is not None
        pool.stop()  # threads exit; pool object remains -> pool_running stays True

        r = client.get("/api/sydney/health")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "degraded"
        assert body["ready"] is False
        w = body["checks"]["job_workers"]
        assert w["ok"] is False
        assert w["enabled"] is True
        assert w["pool_running"] is True
        assert w["alive_workers"] == 0
        assert w["configured_workers"] == 2
        # other checks still report normally
        assert body["checks"]["database"]["ok"] is True
        assert body["checks"]["disk"]["ok"] is True


def test_metrics_jobs_window_per_kind(syd_app):
    with TestClient(syd_app) as client:
        rt = syd_app.state.sydney
        # stop workers so the inserted 'queued' row isn't claimed and
        # flipped to 'failed' before the metrics probe reads the table
        rt.stop_jobs()
        store = rt.job_store
        now = time.time()
    old = now - 25 * 3600  # outside the 24h window
    with sqlite3.connect(str(store.path)) as conn:
        rows = [
            ("m1", "test.alpha", "succeeded", now),
            ("m2", "test.alpha", "failed", now),
            ("m3", "test.alpha", "succeeded", old),   # too old -> excluded
            ("m4", "test.beta", "failed", now),
            ("m5", "test.beta", "queued", now),       # non-terminal -> excluded
        ]
        for jid, kind, status, ts in rows:
            conn.execute(
                "INSERT INTO sydney_jobs(job_id,idempotency_key,kind,payload,"
                "status,attempts,max_attempts,priority,created_at,updated_at) "
                "VALUES (?,?,?,'{}',?,1,3,0,?,?)",
                (jid, None, kind, status, ts, ts))
        conn.commit()
        r = client.get("/api/sydney/metrics")
    assert r.status_code == 200, r.text
    body = r.json()
    # pre-existing counters untouched
    assert "requests" in body and "jobs_succeeded" in body
    window = body["jobs_window"]
    assert window["window_hours"] == 24
    kinds = window["kinds"]
    assert kinds["test.alpha"] == {"succeeded": 1, "failed": 1}
    assert kinds["test.beta"] == {"succeeded": 0, "failed": 1}


def test_health_metrics_jobs_disabled(tmp_path):
    """With sydney_jobs_v1 off the new probes degrade to enabled=False."""
    app = create_app(make_settings(tmp_path, flags={}),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        h = client.get("/api/sydney/health")
        assert h.status_code == 200, h.text
        checks = h.json()["checks"]
        assert checks["job_queue"]["enabled"] is False
        assert checks["job_queue"]["ok"] is True
        assert checks["job_workers"]["enabled"] is False
        assert checks["job_workers"]["ok"] is True
        # disk check is unconditional
        assert "used_percent" in checks["disk"]

        m = client.get("/api/sydney/metrics")
        assert m.status_code == 200, m.text
        assert m.json()["jobs_window"]["kinds"] == {}
