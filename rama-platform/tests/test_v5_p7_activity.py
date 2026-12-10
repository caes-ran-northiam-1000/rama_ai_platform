"""Part-7 tests — GET /api/v5/activity unified activity/trace feed.

Covers: flag gating (off → 404 after auth), aggregation of the three
sources (v5.* domain events in ``v4_domain_events``, sydney job states,
token-usage ledger), owner/workspace scoping for non-admins vs admin
visibility, ``source`` filter, and graceful degradation when the sydney
job runtime is absent.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server import observability
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v5.research.store import (
    ResearchMissionStore, default_store_path)
from rama_server.v4.missions import _common as v4_common

from conftest import register


def make_v5_settings(tmp_path: Path, *, v5: dict | None = None,
                     sydney: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": {"sydney_jobs_v1": True} if sydney is None else sydney,
           "v5": {"activity_v1": True} if v5 is None else v5}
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


@pytest.fixture(autouse=True)
def _clean_token_ledger():
    """The token ledger is a process-global in-memory deque — reset around
    each test so rows seeded here are the only ones present."""
    observability._tokens.reset()  # noqa: SLF001 - no public reset exists
    yield
    observability._tokens.reset()  # noqa: SLF001


def _admin(c: TestClient):
    return register(c, "admin")


def _user(c: TestClient, name: str):
    return register(c, name)


def _stop_workers(c: TestClient) -> None:
    jobs = getattr(getattr(c.app.state, "sydney", None), "jobs", None)
    if jobs is not None and jobs.pool is not None:
        jobs.pool.stop()
        jobs.pool = None


def _emit_v5_event(c: TestClient, *, user_id: str, event_type: str,
                   object_id: str, workspace_id: str | None = None) -> str:
    """Write one ``v5.*`` row into ``v4_domain_events`` inside
    ``v5_research.sqlite3`` — the same store/path the research service uses."""
    data_root = c.app.state.settings.data_root
    store = ResearchMissionStore(default_store_path(data_root))
    try:
        actor = {"kind": "user", "user_id": user_id,
                 "tenant_id": "default", "is_admin": False}
        if workspace_id:
            actor["workspace_id"] = workspace_id
        return v4_common.emit_event(
            store.connection,
            tenant_id="default",
            event_type=event_type,
            object_type="v5_research_mission",
            object_id=object_id,
            actor=actor,
            payload={"probe": True},
            correlation_id=f"corr-{object_id}",
        )
    finally:
        store.connection.commit()


def _enqueue_job(c: TestClient, *, user_id: str, kind: str = "v5.test",
                 workspace_id: str | None = None) -> str:
    jobs = c.app.state.sydney.jobs
    payload = {"mission_id": f"m-{kind}",
               "principal": {"tenant_id": "default", "user_id": user_id,
                             "workspace_ids": [workspace_id] if workspace_id else [],
                             "is_admin": False}}
    job = jobs.store.enqueue(kind, payload)
    return job.job_id


def _items(resp) -> list[dict]:
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


# ------------------------------------------------------------------ gating --

def test_flag_off_returns_404_after_auth(client):
    """Default settings have no v5 section → flag off → 404 for authed."""
    r = client.get("/api/v5/activity")
    assert r.status_code == 401
    admin = _admin(client)
    assert admin.req("GET", "/api/v5/activity").status_code == 404


def test_flag_on_empty_feed(v5_client):
    admin = _admin(v5_client)
    body = admin.req("GET", "/api/v5/activity").json()
    assert body["schema_version"] == "v5.activity/1"
    assert body["items"] == []
    assert body["counts"]["total"] == 0
    assert set(body["counts"]) == {"domain_event", "job", "token_usage",
                                   "total"}


# ------------------------------------------------------------- aggregation --

def test_aggregates_all_three_sources(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    alice = _user(v5_client, "alice")
    aid = alice.data["user_id"]

    eid = _emit_v5_event(v5_client, user_id=aid,
                         event_type="v5.research_mission.created",
                         object_id="m-alice")
    jid = _enqueue_job(v5_client, user_id=aid)
    observability.record_tokens(user_id=aid, prompt_tokens=11,
                                completion_tokens=7, kind="chat")

    items = _items(admin.req("GET", "/api/v5/activity"))
    kinds = {i["kind"] for i in items}
    assert kinds == {"domain_event", "job", "token_usage"}

    ev = next(i for i in items if i["kind"] == "domain_event")
    assert ev["id"] == eid
    assert ev["type"] == "v5.research_mission.created"
    assert ev["status"] == "created"
    assert ev["actor"] == aid
    assert ev["subject"] == "v5_research_mission:m-alice"
    assert ev["ts"]  # ISO-8601

    job = next(i for i in items if i["kind"] == "job")
    assert job["id"] == jid and job["type"] == "v5.test"
    assert job["status"] == "queued" and job["actor"] == aid

    tok = next(i for i in items if i["kind"] == "token_usage")
    assert tok["actor"] == aid and tok["status"] == "recorded"
    assert tok["meta"] == {"prompt_tokens": 11, "completion_tokens": 7}


def test_items_sorted_newest_first(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    _emit_v5_event(v5_client, user_id="admin",
                   event_type="v5.research_mission.created",
                   object_id="m-old")
    import time as _t
    _t.sleep(0.01)
    _enqueue_job(v5_client, user_id="admin")
    observability.record_tokens(user_id="admin", prompt_tokens=1,
                                completion_tokens=1)
    items = _items(admin.req("GET", "/api/v5/activity"))
    epochs = [i["ts"] for i in items]
    assert epochs == sorted(epochs, reverse=True)


# ----------------------------------------------------------------- scoping --

def test_non_admin_sees_only_own_rows(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    alice = _user(v5_client, "alice")
    bob = _user(v5_client, "bob")
    aid, bid = alice.data["user_id"], bob.data["user_id"]

    # alice-owned rows across all three sources
    _emit_v5_event(v5_client, user_id=aid,
                   event_type="v5.research_mission.completed",
                   object_id="m-alice")
    _enqueue_job(v5_client, user_id=aid)
    observability.record_tokens(user_id=aid, prompt_tokens=3,
                                completion_tokens=1)
    # bob-owned + unattributed rows must NOT leak to alice
    _emit_v5_event(v5_client, user_id=bid,
                   event_type="v5.research_mission.failed",
                   object_id="m-bob")
    _emit_v5_event(v5_client, user_id="svc",
                   event_type="v5.research_step.started",
                   object_id="m-svc")
    _enqueue_job(v5_client, user_id=bid)
    observability.record_tokens(user_id=bid, prompt_tokens=9,
                                completion_tokens=9)
    _enqueue_job(v5_client, user_id="", kind="sydney.maintenance")

    items = _items(alice.req("GET", "/api/v5/activity"))
    actors = {i["actor"] for i in items}
    assert actors == {aid}
    assert {i["kind"] for i in items} == {"domain_event", "job",
                                          "token_usage"}

    # bob sees only his own
    bob_items = _items(bob.req("GET", "/api/v5/activity"))
    assert {i["actor"] for i in bob_items} == {bid}

    # admin sees everything, including unattributed/system rows
    all_items = _items(admin.req("GET", "/api/v5/activity"))
    all_actors = {i["actor"] for i in all_items}
    assert {aid, bid, "svc", None} <= all_actors


def test_workspace_scoped_event_visible_to_workspace_member(v5_client):
    """An event with workspace_id set is visible to a non-admin whose
    caller_workspaces contains it (here: the workspace == their user_id is
    NOT the case, so use the shared 'default' workspace)."""
    admin = _admin(v5_client)
    alice = _user(v5_client, "alice")
    _stop_workers(v5_client)
    _emit_v5_event(v5_client, user_id="someone-else",
                   event_type="v5.research_mission.planned",
                   object_id="m-shared", workspace_id="default")
    items = _items(alice.req("GET", "/api/v5/activity"))
    assert any(i["subject"] == "v5_research_mission:m-shared"
               for i in items)


# ------------------------------------------------------------------ filters --

def test_source_filter_and_validation(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    _emit_v5_event(v5_client, user_id="admin",
                   event_type="v5.research_mission.created",
                   object_id="m1")
    _enqueue_job(v5_client, user_id="admin")

    r = admin.req("GET", "/api/v5/activity", params={"source": "job"})
    items = r.json()["items"]
    assert items and all(i["kind"] == "job" for i in items)
    assert r.json()["counts"]["job"] == len(items)

    r = admin.req("GET", "/api/v5/activity", params={"source": "bogus"})
    assert r.status_code == 422


def test_limit_param(v5_client):
    admin = _admin(v5_client)
    _stop_workers(v5_client)
    for n in range(3):
        _emit_v5_event(v5_client, user_id="admin",
                       event_type="v5.research_mission.created",
                       object_id=f"m{n}")
    items = _items(admin.req("GET", "/api/v5/activity",
                             params={"limit": 2}))
    assert len(items) == 2
    r = admin.req("GET", "/api/v5/activity", params={"limit": 0})
    assert r.status_code == 422


# ------------------------------------------------------------- degradation --

def test_works_without_sydney_jobs(v5_factory):
    """sydney_jobs_v1 off → jobs section empty, events/tokens still served."""
    with TestClient(v5_factory(sydney={"sydney_jobs_v1": False})) as c:
        admin = _admin(c)
        observability.record_tokens(user_id="admin", prompt_tokens=1,
                                    completion_tokens=1)
        body = admin.req("GET", "/api/v5/activity").json()
        assert body["counts"]["job"] == 0
        assert body["counts"]["token_usage"] == 1
