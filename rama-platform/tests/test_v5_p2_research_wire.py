"""P2 wire tests — V5 research-mission HTTP surface + claim-ledger wiring.

Covers the ``/api/v5/research/missions*`` router (flag ``v5.research_missions``)
and the ``ClaimLedgerService`` injection into ``ResearchMissionRunner``
(``_mission_state`` in ``routers/v4_research.py``):

- mission create → list → get over HTTP;
- ``POST /{id}/run`` enqueues the ``v5.research_mission_run`` Sydney job;
- the worker-driven run persists synthesis claims + claim→evidence links
  into the shared research-domain ``ClaimLedgerService``
  (``v5_evidence.sqlite3``) when ``v5.claim_evidence`` is on;
- ``GET /{id}/job-link`` resolves the mission↔job linkage;
- flag-off → 404; claim-ledger flag off → runner wired with ``None``.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.v4.research.stages import STAGES
from rama_server.v5.research import ResearchMissionRunner


V5_ON = {
    "resource_contracts_v1": True,   # dependency of the two flags below
    "research_missions_v1": True,
    "claim_evidence_v1": True,
}
MISSIONS_ONLY = {
    "resource_contracts_v1": True,
    "research_missions_v1": True,
    # claim_evidence_v1 deliberately OFF
}


def _settings(tmp_path: Path, *, v5: dict | None = None,
              sydney: dict | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": v5 or {}}
    if sydney:
        cfg["sydney"] = sydney
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _build(tmp_path: Path, **kw):
    settings = _settings(tmp_path, **kw)
    app = create_app(settings, frontend_dist=tmp_path / "nodist")
    return settings, app


@pytest.fixture
def env(tmp_path):
    settings, app = _build(tmp_path, v5=dict(V5_ON),
                           sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        yield type("Env", (), {"client": c, "app": app,
                               "settings": settings})()


@pytest.fixture
def admin(env):
    return register(env.client, "admin")


def _create_mission(u, question="What is the mission lifecycle?"):
    r = u.req("POST", "/api/v5/research/missions",
              json={"question": question})
    assert r.status_code == 201, r.text
    return r.json()["mission"]


def _get_mission(u, mission_id):
    r = u.req("GET", f"/api/v5/research/missions/{mission_id}")
    assert r.status_code == 200, r.text
    return r.json()["mission"]


def _fake_executor():
    """Deterministic engine stand-in: completed stages + marker claims."""
    stages = [{"name": n, "status": "completed", "artifacts": {}}
              for n in STAGES]

    async def _exec(request, on_step):
        return {
            "run_id": "run_wire_test",
            "status": "completed",
            "mode": "quick",
            "query": "q",
            "answer": ("Missions move through durable states [S1]. "
                       "Claims link to evidence markers [S1]."),
            "citations": [{"marker": "S1", "title": "Mission docs",
                           "url": "https://example.com/missions",
                           "provenance": "web"}],
            "stages": stages,
            "notes": [],
            "claims_registered": 0,
            "degraded": False,
            "error": None,
        }
    return _exec


def _swap_executor(env):
    """Point the cached mission runner at the fake engine.

    Keeps the app-built runner — including its injected ``claim_ledger`` —
    so the test exercises the production wiring end to end.
    """
    mst = env.app.state.v5_research_state
    runner = mst["runner"]
    assert isinstance(runner, ResearchMissionRunner)
    runner.executor = _fake_executor()
    return runner


def _wait_for(env, u, mission_id, want, timeout=20.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = _get_mission(u, mission_id)
        if last.get("status") == want:
            return last
        time.sleep(0.25)
    raise AssertionError(
        f"mission {mission_id} never reached {want!r}; "
        f"last status={last and last.get('status')}")


# ---------------------------------------------------------------------------
# flag gating
# ---------------------------------------------------------------------------
def test_missions_404_when_flag_off(tmp_path):
    _, app = _build(tmp_path, v5={}, sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        u = register(c, "admin")
        assert u.req("GET", "/api/v5/research/missions").status_code == 404
        assert u.req("POST", "/api/v5/research/missions",
                     json={"question": "q"}).status_code == 404
        assert u.req("GET", "/api/v5/research/missions/x").status_code == 404
        assert u.req("POST", "/api/v5/research/missions/x/run"
                     ).status_code == 404
        assert u.req("GET", "/api/v5/research/missions/x/job-link"
                     ).status_code == 404


def test_missions_require_auth(tmp_path):
    _, app = _build(tmp_path, v5=dict(V5_ON),
                    sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        c.cookies.clear()
        r = c.get("/api/v5/research/missions")
        assert r.status_code == 401


# ---------------------------------------------------------------------------
# claim-ledger wiring (unit-level, through the app cache)
# ---------------------------------------------------------------------------
def test_runner_gets_claim_ledger_when_flag_on(env, admin):
    _create_mission(admin, "ledger check")
    mst = env.app.state.v5_research_state
    ledger = env.app.state.v5_claim_ledger
    assert ledger is not None
    assert ledger.domain == "research"
    assert mst["runner"].claim_ledger is ledger


def test_runner_claim_ledger_none_when_flag_off(tmp_path):
    _, app = _build(tmp_path, v5=dict(MISSIONS_ONLY),
                    sydney={"sydney_jobs_v1": True})
    with TestClient(app) as c:
        u = register(c, "admin")
        r = u.req("POST", "/api/v5/research/missions",
                  json={"question": "no ledger"})
        assert r.status_code == 201, r.text
        mst = app.state.v5_research_state
        assert mst["runner"].claim_ledger is None
        assert getattr(app.state, "v5_claim_ledger", None) is None


# ---------------------------------------------------------------------------
# end-to-end: create → run (job) → claims in ledger → job_link
# ---------------------------------------------------------------------------
def test_mission_create_run_claims_and_job_link(env, admin):
    mission = _create_mission(admin)
    mid = mission["id"]
    assert mission["status"] == "draft"
    assert [s["step"] for s in mission["steps"]] == [
        "plan", "retrieve", "extract", "synthesize", "verify"]

    # list + get
    r = admin.req("GET", "/api/v5/research/missions")
    assert r.status_code == 200
    assert any(m["id"] == mid for m in r.json()["missions"])
    assert _get_mission(admin, mid)["id"] == mid

    # swap in the deterministic engine, then dispatch the run job
    _swap_executor(env)
    r = admin.req("POST", f"/api/v5/research/missions/{mid}/run")
    assert r.status_code == 200, r.text
    body = r.json()
    job = body["job"]
    assert job["kind"] == "v5.research_mission_run"
    assert job["job_id"]

    # the Sydney worker drives runner.run → evidence_ready
    done = _wait_for(env, admin, mid, "evidence_ready")
    stats = (done.get("result") or {}).get("claim_ledger")
    assert stats is not None, "claim ledger stats missing from result"
    assert stats["claims_created"] >= 1
    assert stats["links_added"] >= 1
    assert stats["errors"] == []

    # claims really are in the shared research-domain ledger
    ledger = env.app.state.v5_claim_ledger
    claims = ledger.list_claims()
    assert len(claims) >= stats["claims_created"]
    assert all(c["domain"] == "research" for c in claims)
    assert all(c["origin"] == "model_synthesis" for c in claims)

    # job_link resolves the mission↔job linkage
    r = admin.req("GET", f"/api/v5/research/missions/{mid}/job-link")
    assert r.status_code == 200, r.text
    link = r.json()["job_link"]
    assert link["mission_id"] == mid
    assert link["mission_job_id"] == job["job_id"]
    assert link["mission_job_kind"] == "v5.research_mission_run"
    # worker finished the job
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        link = admin.req(
            "GET", f"/api/v5/research/missions/{mid}/job-link"
        ).json()["job_link"]
        if link["mission_job_status"] in {"succeeded", "failed"}:
            break
        time.sleep(0.25)
    assert link["mission_job_status"] == "succeeded", link


def test_run_rejects_terminal_or_missing_mission(env, admin):
    missing = admin.req("POST", "/api/v5/research/missions/nope/run")
    assert missing.status_code == 404

    mission = _create_mission(admin, "to cancel")
    mid = mission["id"]
    # Drive the mission to a terminal state; a terminal mission cannot run.
    mst = env.app.state.v5_research_state
    mst["store"].transition(mid, "cancelled")
    r = admin.req("POST", f"/api/v5/research/missions/{mid}/run")
    assert r.status_code == 409


def test_research_mission_cancel_endpoint(env, admin):
    mission = _create_mission(admin, "cancel from the Research workspace")
    mid = mission["id"]
    response = admin.req("POST", f"/api/v5/research/missions/{mid}/cancel",
                         json={"note": "User cancelled from Research"})
    assert response.status_code == 200, response.text
    assert response.json()["mission"]["status"] == "cancelled"
    assert _get_mission(admin, mid)["status"] == "cancelled"


def test_research_review_request_uses_existing_approval_flow(env, admin):
    mission = _create_mission(admin, "Review this report")
    mid = mission["id"]
    response = admin.req("POST", f"/api/v5/research/missions/{mid}/approvals",
                         json={"action": "publish", "purpose": "Project review",
                               "consequence": "Approve report publication"})
    assert response.status_code == 201, response.text
    approval = response.json()["approval"]
    assert approval["mission_id"] == mid
    assert approval["action_type"] == "research.publish"
    pending = admin.req("GET", f"/api/v5/research/missions/{mid}/approvals",
                        params={"status": "pending"})
    assert pending.status_code == 200, pending.text
    assert any(item["id"] == approval["id"] for item in pending.json()["approvals"])
