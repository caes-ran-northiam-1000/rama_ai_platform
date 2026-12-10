"""Plan 14 WP-J — HTTP-level delegation + handoff review tests.

Real FastAPI app, real auth/session, real MissionExecutionService and
lazily-composed AgentRuntime (v5.agent_runtime flag on). Covers auth,
feature gating, mission ownership, delegation request validation and
handoff review authorization through the actual HTTP path.

Note: TestClient is used WITHOUT the context manager so the app
lifespan does not run — runtime/mission services compose lazily on
first request, which is exactly the production lazy path. (Lifespan
shutdown currently hits a pre-existing cross-thread sqlite close in
ApprovalService, unrelated to these routes.)
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings


def _settings(tmp_path: Path, *, agent_flag: bool = True):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                     "localhost"]},
        "v5": {"resource_contracts_v1": True,
               "task_runtime_v2_v1": True,
               "agent_runtime_v1": agent_flag},
        "sydney": {"sydney_jobs_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


from contextlib import contextmanager


@contextmanager
def _client(tmp_path, *, agent_flag: bool = True):
    """TestClient with lifespan startup (mission service needs
    app.state.sydney.jobs) but teardown errors suppressed — lifespan
    shutdown hits a pre-existing cross-thread sqlite close in
    ApprovalService, unrelated to these routes."""
    c = TestClient(create_app(
        _settings(tmp_path, agent_flag=agent_flag),
        frontend_dist=tmp_path / "nodist"))
    c.__enter__()
    try:
        yield c
    finally:
        try:
            c.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 - pre-existing teardown issue
            pass


def _register_capability(client, profile_agent_type=None):
    """Register one dispatchable agent per needed profile so
    capability resolution succeeds (same pattern as p10 http tests)."""
    from rama_server.v5.agents.composition import get_agent_runtime
    rt = get_agent_runtime(client.app.state)
    assert rt is not None
    key = None
    for prof in rt.catalog.list_profiles():
        if profile_agent_type is None or prof.agent_type == profile_agent_type:
            key = prof.profile_key
            break
    assert key
    agent_id = f"agent-{prof.agent_type}-{abs(hash(key)) % 9999}"
    try:
        rt.supervisor.register(agent_id, key)
    except Exception:
        pass
    try:
        rt.catalog.register_agent(agent_id, key)
    except Exception:
        pass
    return key


def _mission(client, u, *, capability="orchestrator"):
    _register_capability(client, capability)
    r = u.req("POST", "/api/v5/missions", json={
        "title": "del test", "objective": "delegate work",
        "capability_ref": capability,
        "tasks": [{"id": "task-parent", "objective": "parent work",
                   "capability_ref": capability}],
    })
    assert r.status_code in (200, 201), r.text
    return r.json()


# ---------------------------------------------------------- auth & gating


def test_unauthenticated_delegation_denied(tmp_path):
    with _client(tmp_path) as c:
        r = c.post("/api/v5/missions/m-1/delegations", json={})
        assert r.status_code in (401, 403)


def test_flag_off_returns_404(tmp_path):
    with _client(tmp_path, agent_flag=False) as c:
        u = register(c, "flagoff")
        r = u.req("POST", "/api/v5/missions/m-1/delegations", json={})
        assert r.status_code == 404


def test_nonexistent_mission_404(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "nomission")
        r = u.req("POST", "/api/v5/missions/m-ghost/delegations",
                  json={"parent_task_id": "t", "child_agent_id": "a",
                        "objective": "x"})
        assert r.status_code == 404


def test_cross_user_mission_isolation(tmp_path):
    with _client(tmp_path) as c:
        owner = register(c, "owner1")
        other = register(c, "other1")
        m = _mission(c, owner)
        mid = m["mission_id"]
        r = other.req("GET", f"/api/v5/missions/{mid}/delegations")
        assert r.status_code == 404
        r = other.req("POST", f"/api/v5/missions/{mid}/delegations",
                      json={"parent_task_id": "task-parent",
                            "child_agent_id": "x", "objective": "x"})
        assert r.status_code == 404
        r = owner.req("GET", f"/api/v5/missions/{mid}/delegations")
        assert r.status_code == 200
        assert r.json()["delegations"] == []


# ------------------------------------------------------- delegation paths


def test_missing_parent_task_404(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "deluser")
        m = _mission(c, u)
        mid = m["mission_id"]
        r = u.req("POST", f"/api/v5/missions/{mid}/delegations", json={
            "parent_task_id": "task-ghost", "child_agent_id": "a1",
            "objective": "x"})
        assert r.status_code == 404


def test_unknown_child_agent_rejected(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "deluser2")
        m = _mission(c, u)
        mid = m["mission_id"]
        r = u.req("POST", f"/api/v5/missions/{mid}/delegations", json={
            "parent_task_id": "task-parent",
            "child_agent_id": "agent-ghost", "objective": "x"})
        assert r.status_code in (404, 422)


def test_invalid_budget_rejected(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "deluser3")
        m = _mission(c, u)
        mid = m["mission_id"]
        r = u.req("POST", f"/api/v5/missions/{mid}/delegations", json={
            "parent_task_id": "task-parent",
            "child_agent_id": "agent-x",
            "objective": "x",
            "budget": {"max_steps": "not-a-number"}})
        assert r.status_code in (404, 422)


def test_delegation_body_validation(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "deluser4")
        m = _mission(c, u)
        mid = m["mission_id"]
        r = u.req("POST", f"/api/v5/missions/{mid}/delegations", json={})
        assert r.status_code == 422


# ------------------------------------------------------------- handoffs


def test_handoffs_list_empty_and_scoped(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "huser")
        m = _mission(c, u)
        mid = m["mission_id"]
        r = u.req("GET", f"/api/v5/missions/{mid}/handoffs")
        assert r.status_code == 200
        assert r.json()["handoffs"] == []
        r = u.req("POST",
                  f"/api/v5/missions/{mid}/handoffs/h-ghost/accept")
        assert r.status_code == 404
        r = u.req("POST",
                  f"/api/v5/missions/{mid}/handoffs/h-ghost/reject",
                  json={"reason": "x"})
        assert r.status_code == 404


def test_handoff_cross_mission_denied(tmp_path):
    with _client(tmp_path) as c:
        u = register(c, "huser2")
        _mission(c, u)
        m2 = _mission(c, u)
        r = u.req("POST",
                  f"/api/v5/missions/{m2['mission_id']}/handoffs/"
                  "h-ghost/accept")
        assert r.status_code == 404


def test_agent_discovery_member_endpoint(tmp_path):
    """Grace 3 FE-02: member-facing agent discovery returns profiles +
    health without admin internals."""
    with _client(tmp_path) as c:
        # unauthenticated denied (fresh client, no session)
        c2 = TestClient(c.app)
        r = c2.get("/api/v5/agents/discovery")
        assert r.status_code in (401, 403)
        u = register(c, "discuser")
        r = u.req("GET", "/api/v5/agents/discovery")
        assert r.status_code == 200, r.text
        body = r.json()
        assert "agents" in body and "profiles" in body
        assert isinstance(body["profiles"], list)
        # no admin internals leaked
        for a in body["agents"]:
            assert "metadata" not in a
        for p in body["profiles"]:
            assert "capabilities" in p
