"""WP-14 (MT4) tests — V5 agent observability surface.

Covers ``GET /api/v5/agents/health``, ``GET /api/v5/agents/{id}/tasks`` and
``GET /api/v5/missions/{id}/graph``: flag gating (off → uniform 404 after
auth), supervisor health rollup, per-agent assignment history, the
mission delegation tree (missions→tasks→runs→agents→handoffs) assembled
from the AgentSupervisor store + ``v4_domain_events`` + ``v4_agent_runs``,
and owner-or-admin scoping.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.missions import _common as v4_common
from rama_server.v5.agents.supervisor import AgentSupervisor
from rama_server.v5.research.store import ResearchMissionStore


def _settings(tmp_path: Path, v5: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1",
                                        "localhost"]},
           "v5": {"agent_observability_v1": True} if v5 is None else v5}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def obs_factory(tmp_path):
    def build(**kw):
        v5 = kw.pop("v5", None)
        return create_app(_settings(tmp_path, v5=v5),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def obs_client(obs_factory):
    with TestClient(obs_factory()) as c:
        yield c


def _data_root(c: TestClient) -> Path:
    return Path(c.app.state.settings.data_root)


def _admin(c: TestClient):
    return register(c, "admin")


def _user(c: TestClient, name: str):
    return register(c, name)


# ------------------------------------------------------------------ seeders --

def _add_supervisor(c: TestClient, agents: list[dict]) -> AgentSupervisor:
    """``agents``: [{agent_id, profile_key, tasks: [{task_id, run_id,
    states}]}] — states is the transition path after ``assigned``."""
    sup = AgentSupervisor()
    for spec in agents:
        aid = spec["agent_id"]
        sup.register(aid, spec.get("profile_key", "test.profile"))
        sup.heartbeat(aid)
        for t in spec.get("tasks", []):
            sup.assign(aid, t["task_id"], run_id=t.get("run_id"))
            # ``states`` is the ordered path of target states; each entry
            # performs exactly one supervisor transition.
            for state in t.get("states", []):
                if state == "running":
                    sup.start_run(aid, t["task_id"])
                elif state == "handoff":
                    sup.submit_handoff(aid, t["task_id"])
                elif state == "reviewed":
                    sup.mark_reviewed(aid, t["task_id"])
                elif state == "failed":
                    sup.fail_task(aid, t["task_id"])
                elif state == "cancelled":
                    sup.request_cancel(aid, task_id=t["task_id"])
    c.app.state.v5_agent_supervisor = sup
    return sup


def _add_v4_mission(c: TestClient, *, owner_id: str,
                    mission_id: str = "m-1",
                    title: str = "Mission One") -> None:
    path = _data_root(c) / "v4.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        v4_common.ensure_schema(conn)
        conn.execute(
            "INSERT INTO v4_missions (id, tenant_id, owner_id, title, goal,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (mission_id, "default", owner_id, title, "goal text",
             "running", "2026-01-01T00:00:00+00:00",
             "2026-01-01T00:00:00+00:00"))
        conn.commit()
    finally:
        conn.close()


def _add_domain_event(c: TestClient, *, event_id: str, event_type: str,
                      object_id: str, payload: dict,
                      object_type: str = "mission",
                      correlation_id: str | None = None) -> None:
    path = _data_root(c) / "v4.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        v4_common.ensure_schema(conn)
        conn.execute(
            "INSERT INTO v4_domain_events (event_id, tenant_id, event_type,"
            " event_version, occurred_at, actor_json, object_type,"
            " object_id, correlation_id, payload_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (event_id, "default", event_type, 1,
             "2026-01-02T00:00:00+00:00",
             json.dumps({"kind": "service", "actor_id": "test"}),
             object_type, object_id, correlation_id or object_id,
             json.dumps(payload)))
        conn.commit()
    finally:
        conn.close()


# -------------------------------------------------------------------- gating --

def test_flag_off_returns_404_after_auth(client):
    """Default settings have no v5 flag → 404 for every authed caller."""
    assert client.get("/api/v5/agents/health").status_code == 401
    admin = _admin(client)
    for url in ("/api/v5/agents/health",
                "/api/v5/missions/m-1/graph",
                "/api/v5/agents/agent-a/tasks"):
        assert admin.req("GET", url).status_code == 404, url


def test_flag_off_anon_still_401(obs_client):
    """Anonymous callers get 401 before the flag gate even with flag on."""
    # obs_client has the flag ON — anon must still be 401.
    assert obs_client.get("/api/v5/agents/health").status_code == 401
    assert obs_client.get("/api/v5/missions/m-1/graph").status_code == 401
    assert obs_client.get("/api/v5/agents/a/tasks").status_code == 401


# -------------------------------------------------------------------- health --

def test_agents_health_empty_without_supervisor(obs_client):
    admin = _admin(obs_client)
    body = admin.req("GET", "/api/v5/agents/health").json()
    assert body["schema_version"] == "v5.agents.observability/1"
    assert body["supervisor"] == {"reachable": False, "agent_count": 0}
    assert body["agents"] == []
    assert body["counts_by_health"] == {}


def test_agents_health_reports_supervisor_state(obs_client):
    admin = _admin(obs_client)
    _add_supervisor(obs_client, [
        {"agent_id": "agent-a", "profile_key": "researcher",
         "tasks": [{"task_id": "t-1", "run_id": "run-1",
                    "states": ["running", "handoff"]}]},
        {"agent_id": "agent-b", "profile_key": "writer", "tasks": []},
    ])
    body = admin.req("GET", "/api/v5/agents/health").json()
    assert body["supervisor"]["reachable"] is True
    assert body["supervisor"]["agent_count"] == 2
    by_id = {a["agent_id"]: a for a in body["agents"]}
    a = by_id["agent-a"]
    assert a["profile_key"] == "researcher"
    assert a["health"] == "available"
    assert a["active_tasks"] == 1
    assert a["tasks_by_state"] == {"handoff": 1}
    assert a["heartbeat_age_s"] is not None
    assert by_id["agent-b"]["tasks_by_state"] == {}
    assert body["counts_by_health"]["available"] == 2


# -------------------------------------------------------------- agent tasks --

def test_agent_tasks_assignment_history(obs_client):
    admin = _admin(obs_client)
    _add_supervisor(obs_client, [
        {"agent_id": "agent-a", "tasks": [
            {"task_id": "t-1", "run_id": "run-1",
             "states": ["running", "handoff"]},
            {"task_id": "t-2", "states": ["running", "handoff", "reviewed"]},
        ]},
    ])
    _add_domain_event(
        obs_client, event_id="ev-1", event_type="task.state_changed",
        object_id="agent-a", object_type="agent",
        payload={"agent_id": "agent-a", "task_id": "t-1",
                 "old": "running", "new": "handoff"})

    body = admin.req("GET", "/api/v5/agents/agent-a/tasks").json()
    assert body["reachable"] is True
    assert body["profile_key"] == "test.profile"
    assignments = {a["task_id"]: a for a in body["assignments"]}
    assert set(assignments) == {"t-1", "t-2"}
    assert assignments["t-1"]["run_id"] == "run-1"
    assert assignments["t-1"]["state"] == "handoff"
    assert assignments["t-2"]["state"] == "reviewed"
    # event-derived transition history
    assert any(h["event_id"] == "ev-1" and h["task_id"] == "t-1"
               for h in body["history"])


def test_agent_tasks_unknown_agent_404(obs_client):
    admin = _admin(obs_client)
    _add_supervisor(obs_client, [{"agent_id": "agent-a", "tasks": []}])
    assert admin.req("GET", "/api/v5/agents/ghost/tasks").status_code == 404


def test_agent_tasks_no_supervisor_reachable_false(obs_client):
    admin = _admin(obs_client)
    body = admin.req("GET", "/api/v5/agents/any/tasks").json()
    assert body["reachable"] is False
    assert body["assignments"] == []
    assert body["history"] == []


# ------------------------------------------------------------ mission graph --

def _seed_mission_graph(c: TestClient, owner_id: str) -> None:
    """Mission + supervisor delegation + handoff event."""
    _add_v4_mission(c, owner_id=owner_id, mission_id="m-1")
    _add_supervisor(c, [
        {"agent_id": "agent-a", "profile_key": "researcher", "tasks": [
            {"task_id": "m-1:task-1", "run_id": "run-1",
             "states": ["running", "handoff"]},
        ]},
        {"agent_id": "agent-b", "profile_key": "writer", "tasks": [
            {"task_id": "m-1:task-2"},
        ]},
        {"agent_id": "agent-c", "profile_key": "unrelated", "tasks": [
            {"task_id": "other-mission:task-9", "run_id": "run-9"},
        ]},
    ])
    _add_domain_event(
        c, event_id="ev-h1", event_type="agent.handoff.submitted",
        object_id="m-1",
        payload={"handoff_id": "h-1", "task_id": "m-1:task-1",
                 "from_agent_id": "agent-a", "to_agent_id": "agent-b",
                 "status": "succeeded", "summary": "done"})


def _node(graph: dict, kind: str, ref: str) -> dict | None:
    for n in graph["nodes"]:
        if n["kind"] == kind and n["ref"] == ref:
            return n
    return None


def _edge(graph: dict, src: str, dst: str, kind: str) -> dict | None:
    for e in graph["edges"]:
        if e["from"] == src and e["to"] == dst and e["kind"] == kind:
            return e
    return None


def test_mission_graph_delegation_tree(obs_client):
    admin = _admin(obs_client)
    aid = admin.data["user_id"]
    _seed_mission_graph(obs_client, aid)

    body = admin.req("GET", "/api/v5/missions/m-1/graph").json()
    assert body["schema_version"] == "v5.agents.observability/1"
    assert body["mission_id"] == "m-1"
    assert body["scope"] == "admin"
    assert body["mission"]["source"] == "v4_mission"
    assert body["mission"]["title"] == "Mission One"
    assert body["sources"]["supervisor_reachable"] is True
    assert body["sources"]["domain_events"] >= 1

    g = body["graph"]
    # mission + two mission tasks + unrelated task excluded
    assert _node(g, "mission", "m-1") is not None
    assert _node(g, "task", "m-1:task-1") is not None
    assert _node(g, "task", "m-1:task-2") is not None
    assert _node(g, "task", "other-mission:task-9") is None
    assert _node(g, "run", "run-1") is not None
    assert _node(g, "run", "run-9") is None
    for aid_ in ("agent-a", "agent-b"):
        assert _node(g, "agent", aid_) is not None
    assert _node(g, "agent", "agent-c") is None
    assert _node(g, "handoff", "h-1") is not None

    # chain edges: mission→task→run→agent, agent→handoff→agent
    m = "mission:m-1"
    t1, t2 = "task:m-1:task-1", "task:m-1:task-2"
    r1 = "run:run-1"
    aa, ab = "agent:agent-a", "agent:agent-b"
    h1 = "handoff:h-1"
    assert _edge(g, m, t1, "contains")
    assert _edge(g, m, t2, "contains")
    assert _edge(g, t1, r1, "has_run")
    assert _edge(g, r1, aa, "executed_by")
    assert _edge(g, t2, ab, "assigned_to")  # no run_id → direct link
    assert _edge(g, aa, h1, "submitted")
    assert _edge(g, h1, ab, "delivered")
    assert _edge(g, t1, h1, "reports")


def test_mission_graph_scoping(obs_client):
    admin = _admin(obs_client)
    alice = _user(obs_client, "alice")
    bob = _user(obs_client, "bob")
    aid = alice.data["user_id"]
    _add_v4_mission(obs_client, owner_id=aid, mission_id="m-alice")

    # owner sees it (scope=owner), other non-admin gets 404, admin sees all
    own = alice.req("GET", "/api/v5/missions/m-alice/graph")
    assert own.status_code == 200
    assert own.json()["scope"] == "owner"
    assert bob.req("GET", "/api/v5/missions/m-alice/graph").status_code == 404
    assert admin.req("GET", "/api/v5/missions/m-alice/graph").status_code == 200
    # unknown mission → 404 for everyone
    assert admin.req("GET", "/api/v5/missions/nope/graph").status_code == 404


def test_mission_graph_research_mission(obs_client):
    admin = _admin(obs_client)
    aid = admin.data["user_id"]
    store = ResearchMissionStore(_data_root(obs_client) / "v5_research.sqlite3")
    try:
        mid = store.create_mission(question="what changed?", owner_id=aid,
                                   title="Research Q")
        store.update_mission(mid, run_id="rm-run-1", status="running")
    finally:
        store.close()
    _add_supervisor(obs_client, [
        {"agent_id": "agent-r", "tasks": [
            {"task_id": "plan", "run_id": "rm-run-1"},
        ]},
    ])

    body = admin.req("GET", f"/api/v5/missions/{mid}/graph").json()
    assert body["mission"]["source"] == "v5_research_mission"
    g = body["graph"]
    # steps became task nodes
    assert _node(g, "task", "plan") is not None
    assert _node(g, "task", "retrieve") is not None
    assert _node(g, "task", "verify") is not None
    # mission run_id + supervisor assignment share run-1 → one run node
    assert _node(g, "run", "rm-run-1") is not None
    assert _node(g, "agent", "agent-r") is not None
    assert _edge(g, "run:rm-run-1", "agent:agent-r", "executed_by")
