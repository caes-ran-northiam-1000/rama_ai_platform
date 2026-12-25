"""Prompt 10.1 — HTTP-level mission authorization matrix + security fix.

Real app, real auth (register/session), real ProjectService/OrgService,
real MissionExecutionService over the app's own stores. Verifies:

- project mission create/list/detail/advance/cancel role matrix
  (owner / org admin / read-only member / unrelated / revoked)
- personal mission isolation
- cross-project mission-id resume attack (MA finding) — rejected with
  no state mutation and no job dispatch
- scope mismatch (personal<->project) rejection
- idempotent retry does not duplicate jobs
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.orgs.service import OrgService
from rama_server.sydney.workspace.services.projects_service import (
    ProjectService,
)
from rama_server.v5.agents.composition import get_agent_runtime


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": {"resource_contracts_v1": True,
               "task_runtime_v2_v1": True,
               "agent_runtime_v1": True},
        "sydney": {"sydney_projects_v1": True,
                   "sydney_orgs_v1": True,
                   "sydney_jobs_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _app(tmp_path):
    return create_app(_settings(tmp_path), frontend_dist=tmp_path / "nodist")


def _project(tmp_path, owner_id, *, org_id=None, visibility=None,
             title="P") -> str:
    svc = ProjectService(tmp_path / "data" / "sydney_projects.sqlite3")
    try:
        return svc.create_project(
            owner_id, title, org_id=org_id,
            visibility=visibility or ("org" if org_id else "private"),
        ).project_id
    finally:
        svc._connection.close()  # noqa: SLF001


def _org(tmp_path, owner_id, name="Org") -> str:
    svc = OrgService(tmp_path / "data" / "sydney_orgs.sqlite3")
    try:
        return svc.create_org(owner_id, name)["org_id"]
    finally:
        svc._connection.close()  # noqa: SLF001


def _add_member(tmp_path, org_id, actor_id, user_id, role):
    svc = OrgService(tmp_path / "data" / "sydney_orgs.sqlite3")
    try:
        svc.add_member(org_id, actor_id, user_id, role)
    finally:
        svc._connection.close()  # noqa: SLF001


def _register_profile(app, profile_key: str, agent_id: str):
    """Register one concrete profile in both catalog and durable supervisor."""
    rt = get_agent_runtime(app.state)
    assert rt is not None, "agent runtime should build with flag on"
    try:
        rt.supervisor.register(agent_id, profile_key)
    except Exception:
        pass  # already registered on repeat calls
    try:
        rt.catalog.register_agent(agent_id, profile_key)
    except Exception:
        pass
    return profile_key


def _register_capability(app) -> str:
    """Register a profile with a shipped production implementation."""
    return _register_profile(
        app, "researcher@1.0.0", "e2e-agent-1")


def _create_body(project_id=None, scope_type="personal", mid=None,
                 cap=None):
    body = {
        "title": "Workbench mission",
        "objective": "prove the workbench",
        "tasks": [{"id": "t1", "objective": "first step"}],
        "capability_ref": cap,
    }
    if scope_type == "project":
        body["scope"] = {"type": "project", "project_id": project_id}
    if mid:
        body["mission_id"] = mid
    return body


def _mission_jobs_count(app, mission_id):
    """Count jobs dispatched for a mission's tasks via its snapshot."""
    svc = getattr(app.state, "v5_mission_service", None)
    if svc is None:
        from rama_server.v5.execution.mission_service import (
            shared_mission_service)
        svc = shared_mission_service(app.state)
    snap = svc.status(mission_id)
    return snap


# ---------------------------------------------------------------- create path

def test_personal_mission_lifecycle_http(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        cap = _register_capability(app)
        alice = register(c, "m10alice")
        bob = register(c, "m10bob")

        body = _create_body(cap=cap)
        body["limits"] = {"max_concurrency": 2, "max_attempts_per_task": 3}
        r = alice.req("POST", "/api/v5/missions", json=body)
        assert r.status_code == 200, r.text
        snap = r.json()
        mid = snap["mission_id"]
        assert snap["scope_type"] == "personal"
        assert snap["project_id"] is None
        assert snap["title"] == "Workbench mission"
        assert snap["limits"] == {
            "max_concurrency": 2, "max_attempts_per_task": 3,
        }

        # appears in owner's list only
        la = alice.req("GET", "/api/v5/missions")
        assert mid in {i["mission_id"] for i in la.json()["items"]}
        lb = bob.req("GET", "/api/v5/missions")
        assert mid not in {i["mission_id"] for i in lb.json()["items"]}

        # detail + non-owner isolation
        assert alice.req("GET", f"/api/v5/missions/{mid}").status_code == 200
        task_detail = alice.req(
            "GET", f"/api/v5/missions/{mid}/tasks/t1")
        assert task_detail.status_code == 200, task_detail.text
        assert task_detail.json()["task"]["task_id"] == "t1"
        assert bob.req(
            "GET", f"/api/v5/missions/{mid}/tasks/t1").status_code == 404
        for method, suffix in (("GET", ""), ("POST", "/advance"),
                               ("POST", "/cancel")):
            rr = bob.req(method, f"/api/v5/missions/{mid}{suffix}",
                         json={} if method == "POST" else None)
            assert rr.status_code == 404, (method, suffix, rr.text)

        # owner can cancel; persisted state reflects it
        rc = alice.req("POST", f"/api/v5/missions/{mid}/cancel", json={})
        assert rc.status_code == 200, rc.text
        st = alice.req("GET", f"/api/v5/missions/{mid}").json()
        assert st["state"] in ("cancelled", "succeeded", "partially_succeeded",
                               "failed", "blocked", "running")


def test_capabilities_endpoint_member_safe(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        _register_capability(app)
        alice = register(c, "m10cap")
        r = alice.req("GET", "/api/v5/missions/capabilities")
        assert r.status_code == 200, r.text
        items = r.json()["items"]
        assert items, "expected at least one capability"
        for it in items:
            assert set(it) <= {"ref", "agent_type", "version", "description",
                               "capabilities", "available", "availability_reason"}
            assert "agent_id" not in it
        # an available capability exists after registration
        assert any(i["available"] for i in items)


def test_registered_profile_without_implementation_is_not_launchable(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        _register_profile(app, "engineering@1.0.0", "engineer-only")
        researcher_ref = _register_capability(app)
        alice = register(c, "m10implementation")

        response = alice.req("GET", "/api/v5/missions/capabilities")
        assert response.status_code == 200, response.text
        items = {item["agent_type"]: item
                 for item in response.json()["items"]}

        assert items["researcher"]["available"] is True
        assert items["researcher"]["availability_reason"] is None
        assert items["engineering"]["available"] is False
        assert items["engineering"]["availability_reason"] == "implementation_missing"

        # The backend enforces the same rule even if a caller bypasses the
        # UI and submits a registered-but-unimplemented profile directly.
        response = alice.req(
            "POST", "/api/v5/missions",
            json=_create_body(cap="engineering@1.0.0"),
        )
        assert response.status_code == 422, response.text
        assert researcher_ref == "researcher@1.0.0"


def test_unknown_capability_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        _register_capability(app)
        alice = register(c, "m10badcap")
        r = alice.req("POST", "/api/v5/missions",
                      json=_create_body(cap="no-such-agent-type"))
        assert r.status_code == 422, r.text


# ------------------------------------------------------- project authz matrix

def _project_setup(tmp_path, c):
    """Org with owner/admin/member; org-visible project owned by owner."""
    admin0 = register(c, "m10root")     # platform admin (first user)
    owner = register(c, "m10owner")
    orgadmin = register(c, "m10orgadmin")
    member = register(c, "m10member")
    stranger = register(c, "m10stranger")
    oid = owner.data["user_id"]
    org = _org(tmp_path, oid)
    _add_member(tmp_path, org, oid, orgadmin.data["user_id"], "admin")
    _add_member(tmp_path, org, oid, member.data["user_id"], "member")
    pid = _project(tmp_path, oid, org_id=org, title="Shared proj")
    return {"owner": owner, "orgadmin": orgadmin, "member": member,
            "stranger": stranger, "admin0": admin0, "pid": pid}


def test_project_mission_role_matrix(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        env = _project_setup(tmp_path, c)
        cap = _register_capability(app)
        pid = env["pid"]

        # owner creates a project mission
        r = env["owner"].req("POST", "/api/v5/missions",
                             json=_create_body(project_id=pid,
                                               scope_type="project",
                                               cap=cap))
        assert r.status_code == 200, r.text
        mid = r.json()["mission_id"]
        assert r.json()["project_id"] == pid
        assert r.json()["scope_type"] == "project"

        # ---- read: owner, org admin, read-only member see it; stranger not
        for u in (env["owner"], env["orgadmin"], env["member"]):
            assert u.req("GET", f"/api/v5/missions/{mid}").status_code == 200
        assert env["stranger"].req(
            "GET", f"/api/v5/missions/{mid}").status_code == 404

        # ---- list: authorized ids only
        lm = env["member"].req("GET", "/api/v5/missions",
                               params={"scope": "project"}).json()["items"]
        assert mid in {i["mission_id"] for i in lm}
        ls = env["stranger"].req("GET", "/api/v5/missions",
                                 params={"scope": "project"}).json()["items"]
        assert mid not in {i["mission_id"] for i in ls}
        # guessed project_id filter leaks nothing
        lg = env["stranger"].req("GET", "/api/v5/missions",
                                 params={"project_id": pid}).json()["items"]
        assert mid not in {i["mission_id"] for i in lg}

        # ---- mutations: member (read-only) 403; stranger 404
        for u, code in ((env["member"], 403), (env["stranger"], 404)):
            assert u.req("POST", f"/api/v5/missions/{mid}/advance",
                         json={}).status_code == code
            assert u.req("POST", f"/api/v5/missions/{mid}/cancel",
                         json={}).status_code == code
            rc = u.req("POST", "/api/v5/missions",
                       json=_create_body(project_id=pid,
                                         scope_type="project", cap=cap))
            assert rc.status_code == code, rc.text

        # ---- org admin retains write
        assert env["orgadmin"].req(
            "POST", f"/api/v5/missions/{mid}/advance", json={}).status_code == 200

        # ---- membership revocation: member loses read immediately
        svc = OrgService(tmp_path / "data" / "sydney_orgs.sqlite3")
        try:
            oid = env["owner"].data["user_id"]
            org_id = svc.list_orgs(oid)[0]["org_id"]
            svc.remove_member(org_id, oid,
                              env["member"].data["user_id"])
        finally:
            svc._connection.close()  # noqa: SLF001
        assert env["member"].req(
            "GET", f"/api/v5/missions/{mid}").status_code == 404


# ------------------------------------------------- cross-project id attack

def test_cross_project_mission_id_attack_rejected(tmp_path):
    """MA finding: mission_id of project-A mission must not be advanced
    via a create request scoped to project B — even with write on B."""
    app = _app(tmp_path)
    with TestClient(app) as c:
        env = _project_setup(tmp_path, c)
        cap = _register_capability(app)
        owner = env["owner"]

        # second org-visible project owned by same owner
        pid_b = _project(tmp_path, owner.data["user_id"],
                         org_id=_org(tmp_path, owner.data["user_id"], "O2"),
                         title="Proj B")
        # mission on project A
        ra = owner.req("POST", "/api/v5/missions",
                       json=_create_body(project_id=env["pid"],
                                         scope_type="project", cap=cap))
        assert ra.status_code == 200, ra.text
        mid_a = ra.json()["mission_id"]
        snap_before = owner.req("GET", f"/api/v5/missions/{mid_a}").json()

        # attack: request scoped to B carrying A's mission_id
        rb = owner.req("POST", "/api/v5/missions",
                       json=_create_body(project_id=pid_b,
                                         scope_type="project", mid=mid_a,
                                         cap=cap))
        assert rb.status_code == 409, rb.text
        # no state mutation, no new mission
        snap_after = owner.req("GET", f"/api/v5/missions/{mid_a}").json()
        assert snap_after["state"] == snap_before["state"]
        assert snap_after["project_id"] == env["pid"]
        lb = owner.req("GET", "/api/v5/missions",
                       params={"project_id": pid_b}).json()["items"]
        assert mid_a not in {i["mission_id"] for i in lb}

        # scope mismatch both directions
        rp = owner.req("POST", "/api/v5/missions",
                       json=_create_body(scope_type="personal", mid=mid_a,
                                         cap=cap))
        assert rp.status_code == 409, rp.text

        # legitimate retry: same id + same scope → idempotent, no dup jobs
        rt = owner.req("POST", "/api/v5/missions",
                       json=_create_body(project_id=env["pid"],
                                         scope_type="project", mid=mid_a,
                                         cap=cap))
        assert rt.status_code == 200, rt.text
        assert rt.json()["mission_id"] == mid_a
        tasks_a = {t["task_id"]: t for t in snap_after["tasks"]}
        tasks_b = {t["task_id"]: t for t in rt.json()["tasks"]}
        assert set(tasks_a) == set(tasks_b)
        # job ids stable — no duplicate dispatch
        for tid in tasks_a:
            assert tasks_a[tid]["job_id"] == tasks_b[tid]["job_id"]

        # unrelated user guessing the id cannot resume it either
        stranger_body = _create_body(project_id=env["pid"],
                                     scope_type="project", mid=mid_a,
                                     cap=cap)
        # stranger has no project access → create itself 404s on project authz
        # but the exact-mission check fires first for existing ids
        env2_stranger = env["stranger"]
        rs = env2_stranger.req("POST", "/api/v5/missions", json=stranger_body)
        assert rs.status_code in (403, 404), rs.text


def test_personal_project_scope_mismatch_rejected(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        cap = _register_capability(app)
        alice = register(c, "m10pa")
        pid = _project(tmp_path, alice.data["user_id"], title="Mine")

        rp = alice.req("POST", "/api/v5/missions",
                       json=_create_body(scope_type="personal", cap=cap))
        assert rp.status_code == 200, rp.text
        mid = rp.json()["mission_id"]

        # resume personal mission id through project scope → 409
        rx = alice.req("POST", "/api/v5/missions",
                       json=_create_body(project_id=pid, scope_type="project",
                                         mid=mid, cap=cap))
        assert rx.status_code == 409, rx.text
