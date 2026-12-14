"""WP-05 tests — V5 task-runtime surface over the existing job runtime.

Covers /api/v5/tasks{,/{id},/{id}/cancel}: flag gating (off → 404),
runtime-unavailable → 503, list/status/cancel semantics, distinguishable
terminal states (succeeded/failed/cancelled carry result/error), authz
(admin-only, same as /api/sydney/jobs*).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def make_v5_settings(tmp_path: Path, *, v5: dict | None = None,
                     sydney: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": {"sydney_jobs_v1": True} if sydney is None else sydney,
           "v5": {"resource_contracts_v1": True,
                  "task_runtime_v2_v1": True} if v5 is None else v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def v5_factory(tmp_path):
    def build(**kw):
        return create_app(make_v5_settings(tmp_path, **kw),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def v5_client(v5_factory):
    with TestClient(v5_factory()) as c:
        yield c


def _admin(c: TestClient):
    """First registered user is admin (matches /api/sydney/jobs tests)."""
    return register(c, "admin")


def _jobs(c: TestClient):
    return c.app.state.sydney.jobs


def _stop_workers(c: TestClient) -> None:
    """Halt the worker pool (store stays open) so job states are deterministic."""
    jobs = _jobs(c)
    if jobs is not None and jobs.pool is not None:
        jobs.pool.stop()
        jobs.pool = None


def _mk_states(store):
    """Seed one job per lifecycle state directly in the JobStore."""
    out = {}
    # succeeded: claim then complete
    j = store.enqueue("v5.test", {"n": "succeeded"})
    store.claim("test-w")
    store.complete(j.job_id, {"ok": True})
    out["succeeded"] = j.job_id
    # failed: max_attempts=1, claim -> attempts=1, fail -> terminal failed
    j = store.enqueue("v5.test", {"n": "failed"}, max_attempts=1)
    store.claim("test-w")
    store.fail(j.job_id, "boom")
    out["failed"] = j.job_id
    # running: claim and leave (lease still valid)
    j = store.enqueue("v5.test", {"n": "running"})
    store.claim("test-w")
    out["running"] = j.job_id
    # queued: untouched
    j = store.enqueue("v5.test", {"n": "queued"})
    out["queued"] = j.job_id
    # cancelled: cancel while queued
    j = store.enqueue("v5.test", {"n": "cancelled"})
    store.cancel(j.job_id)
    out["cancelled"] = j.job_id
    return out


# ------------------------------------------------------------------ gating --

def test_flag_off_returns_404(client):
    """Default settings have no v5 section → flag off → 404 (auth still runs)."""
    r = client.get("/api/v5/tasks")
    assert r.status_code == 401
    admin = _admin(client)
    assert admin.req("GET", "/api/v5/tasks").status_code == 404
    assert admin.req("GET", "/api/v5/tasks/abc").status_code == 404
    r = admin.req("POST", "/api/v5/tasks/abc/cancel")
    assert r.status_code == 404
    assert admin.req("POST", "/api/v5/tasks/abc/retry").status_code == 404


def test_flag_on_but_sydney_jobs_off_returns_503(v5_factory, tmp_path):
    with TestClient(v5_factory(sydney={"sydney_jobs_v1": False})) as c:
        admin = _admin(c)
        r = admin.req("GET", "/api/v5/tasks")
        assert r.status_code == 503
        assert "unavailable" in r.json()["detail"].lower()


def test_v5_flag_requires_resource_contracts_dep(v5_factory):
    """task_runtime_v2 depends on resource_contracts — dep off → 404."""
    with TestClient(v5_factory(v5={"task_runtime_v2_v1": True})) as c:
        admin = _admin(c)
        assert admin.req("GET", "/api/v5/tasks").status_code == 404


# ------------------------------------------------------------------ authz ---

def test_admin_only(v5_client):
    admin = _admin(v5_client)
    # a second, non-admin user is verified but not admin → 403
    user = register(v5_client, "alice")
    assert user.req("GET", "/api/v5/tasks").status_code == 403
    assert user.req("GET", "/api/v5/tasks/x").status_code == 403
    assert user.req("POST", "/api/v5/tasks/x/cancel").status_code == 403
    assert user.req("POST", "/api/v5/tasks/x/retry").status_code == 403
    # admin still fine
    assert admin.req("GET", "/api/v5/tasks").status_code == 200


# --------------------------------------------------------------- list/detail

def test_list_empty_and_counts(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    r = admin.req("GET", "/api/v5/tasks")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["schema_version"] == "v5.tasks/1"
    assert body["tasks"] == []
    assert body["counts"] == {"queued": 0, "running": 0, "succeeded": 0,
                              "failed": 0, "cancelled": 0}


def test_all_states_distinguishable(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    ids = _mk_states(_jobs(v5_client).store)

    r = admin.req("GET", "/api/v5/tasks", params={"limit": 50})
    assert r.status_code == 200, r.text
    tasks = {t["job_id"]: t for t in r.json()["tasks"]}
    assert set(tasks) == set(ids.values())
    for state, jid in ids.items():
        t = tasks[jid]
        assert t["status"] == state and t["state"] == state
        assert t["terminal"] is (state in ("succeeded", "failed", "cancelled"))
        assert t["cancelable"] is (state in ("queued", "running"))
    # terminal payloads distinguishable: result on success, error on failure
    assert tasks[ids["succeeded"]]["result"] == {"ok": True}
    assert tasks[ids["failed"]]["error"] == "boom"
    assert tasks[ids["failed"]]["attempts"] == 1
    assert tasks[ids["running"]]["cancel_requested"] is False
    counts = r.json()["counts"]
    assert counts == {"queued": 1, "running": 1, "succeeded": 1,
                      "failed": 1, "cancelled": 1}


def test_status_and_kind_filters(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    ids = _mk_states(_jobs(v5_client).store)

    r = admin.req("GET", "/api/v5/tasks", params={"status": "failed"})
    assert [t["job_id"] for t in r.json()["tasks"]] == [ids["failed"]]
    r = admin.req("GET", "/api/v5/tasks", params={"status": "cancelled"})
    assert [t["job_id"] for t in r.json()["tasks"]] == [ids["cancelled"]]
    # unknown kind filter → empty, not error
    r = admin.req("GET", "/api/v5/tasks", params={"kind": "no.such.kind"})
    assert r.json()["tasks"] == []
    # invalid status → 422
    r = admin.req("GET", "/api/v5/tasks", params={"status": "bogus"})
    assert r.status_code == 422


def test_detail_endpoint(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    ids = _mk_states(_jobs(v5_client).store)

    r = admin.req("GET", f"/api/v5/tasks/{ids['failed']}")
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "failed" and task["terminal"] is True
    assert task["error"] == "boom"
    assert task["created_at"] and task["updated_at"]
    # timestamps are epoch floats (UI can format)
    assert isinstance(task["created_at"], float)

    assert admin.req("GET", "/api/v5/tasks/nope").status_code == 404


# ------------------------------------------------------------------ cancel --

def test_cancel_queued_job(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    store = _jobs(v5_client).store
    j = store.enqueue("v5.test", {"n": "to-cancel"})

    r = admin.req("POST", f"/api/v5/tasks/{j.job_id}/cancel")
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "cancelled" and task["terminal"] is True
    # persisted — detail agrees
    r = admin.req("GET", f"/api/v5/tasks/{j.job_id}")
    assert r.json()["task"]["status"] == "cancelled"


def test_cancel_running_sets_cooperative_flag(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    store = _jobs(v5_client).store
    j = store.enqueue("v5.test", {"n": "running"})
    store.claim("test-w")

    r = admin.req("POST", f"/api/v5/tasks/{j.job_id}/cancel")
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    # running jobs are NOT force-killed — cooperative flag only
    assert task["status"] == "running"
    assert task["cancel_requested"] is True
    assert task["cancelable"] is True


def test_cancel_terminal_and_missing(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    store = _jobs(v5_client).store
    j = store.enqueue("v5.test", {"n": "done"}, max_attempts=1)
    store.claim("test-w")
    store.complete(j.job_id, {})

    r = admin.req("POST", f"/api/v5/tasks/{j.job_id}/cancel")
    assert r.status_code == 409
    assert admin.req("POST", "/api/v5/tasks/nope/cancel").status_code == 404


def test_retry_failed_job_creates_new_history_row(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    jobs = _jobs(v5_client)
    original = jobs.store.enqueue(
        "sydney.parse_document", {"document_id": "doc-retry"},
        max_attempts=1)
    jobs.store.claim("test-w")
    jobs.store.fail(original.job_id, "temporary parser failure")

    response = admin.req("POST", f"/api/v5/tasks/{original.job_id}/retry")
    assert response.status_code == 200, response.text
    result = response.json()
    retry = result["task"]
    assert result["retried_from"] == original.job_id
    assert retry["job_id"] != original.job_id
    assert retry["kind"] == "sydney.parse_document"
    assert retry["payload"] == {"document_id": "doc-retry"}
    assert retry["status"] == "queued"
    assert jobs.store.detail(original.job_id)["status"] == "failed"


def test_retry_rejects_nonfailed_and_missing_jobs(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    queued = _jobs(v5_client).store.enqueue("sydney.parse_document", {})
    assert admin.req(
        "POST", f"/api/v5/tasks/{queued.job_id}/retry").status_code == 409
    assert admin.req("POST", "/api/v5/tasks/missing/retry").status_code == 404


def test_cancel_already_cancelled_is_idempotent(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    store = _jobs(v5_client).store
    j = store.enqueue("v5.test", {})
    store.cancel(j.job_id)
    r = admin.req("POST", f"/api/v5/tasks/{j.job_id}/cancel")
    assert r.status_code == 200
    assert r.json()["task"]["status"] == "cancelled"


# ------------------------------------------------- parity with sydney surface

def test_same_store_as_sydney_surface(v5_client):
    """WP-05 must reuse — not fork — the durable store: a job enqueued via
    /api/sydney/jobs is visible via /api/v5/tasks and vice versa."""
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    r = admin.req("POST", "/api/sydney/jobs",
                  json={"kind": "v5.test", "payload": {"via": "sydney"}})
    # /api/sydney/jobs validates kind against handlers → 400 for v5.test;
    # enqueue directly in the shared store instead (same sqlite the
    # sydney surface reads).
    assert r.status_code == 400
    store = _jobs(v5_client).store
    j = store.enqueue("v5.test", {"via": "shared"})
    # visible through the v3 sydney status surface too
    r = admin.req("GET", "/api/sydney/jobs")
    assert any(t["job_id"] == j.job_id for t in r.json()["jobs"])
    r = admin.req("GET", "/api/v5/tasks")
    assert any(t["job_id"] == j.job_id for t in r.json()["tasks"])
