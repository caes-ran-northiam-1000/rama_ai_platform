"""Cross-user authorization tests for the v4 HTTP surface (audit F2–F5).

Tenant is shared ``"default"`` for every principal, so isolation must come
from owner/workspace columns:

- F2 automation: ``v4_workflows.created_by`` — non-admins only reach
  workflows they created; runs inherit workflow ownership.
- F3 graph: ``v4g_nodes.workspace_id`` — non-admins confined to
  ``{user.workspace_id or user_id, "default"}`` + global (NULL) nodes.
- F4 temporal: ``v4t_facts.workspace_id`` — same workspace confinement;
  non-admin writes without an explicit workspace are stamped with the
  caller's own workspace (never silently tenant-global).
- F5 repro: ``v4_repro_records.owner_id`` — enforced on every
  read/action; enforced on create (non-admins cannot claim an owner).

Users: the FIRST registered account becomes admin (``is_admin``); two
further registrations are regular members used as user A / user B.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v4": {"v4_core_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        yield c


@pytest.fixture
def users(client):
    """(admin, alice, bob) — alice/bob are regular members."""
    admin = register(client, "authzadmin")
    alice = register(client, "authzalice")
    bob = register(client, "authzbob")
    return admin, alice, bob


def _post(user, url, **kw):
    return user.req("POST", url, **kw)


def _wf(workflow_id: str) -> dict:
    return {
        "workflow_id": workflow_id,
        "name": workflow_id,
        "version": "1.0.0",
        "trigger": {"type": "manual"},
        "actions": [{"type": "web.search",
                     "input": {"query": "authz test"},
                     "permission_scope": ["web:read"]}],
        "enabled": True,
    }


# ==========================================================================
# F2 — automation workflows + runs
# ==========================================================================

def test_f2_workflow_crud_cross_user_denied(client, users):
    _, alice, bob = users
    r = _post(alice, "/api/v4/automation/workflows",
              json=_wf("wf-alice"))
    assert r.status_code == 201, r.text

    # reads/writes as bob -> 404 (no existence leak)
    assert bob.req("GET", "/api/v4/automation/workflows/wf-alice") \
        .status_code == 404
    assert _post(bob, "/api/v4/automation/workflows/wf-alice/run",
                 json={}).status_code == 404
    assert bob.req("PUT", "/api/v4/automation/workflows/wf-alice",
                   json=_wf("wf-alice")).status_code == 404
    assert _post(bob,
                 "/api/v4/automation/workflows/wf-alice/enable") \
        .status_code == 404
    assert _post(bob,
                 "/api/v4/automation/workflows/wf-alice/disable") \
        .status_code == 404
    assert bob.req("DELETE",
                   "/api/v4/automation/workflows/wf-alice") \
        .status_code == 404
    assert bob.req("GET",
                   "/api/v4/automation/workflows/wf-alice/runs") \
        .status_code == 404

    # list is filtered to owned workflows
    items = bob.req("GET", "/api/v4/automation/workflows").json()["items"]
    assert all(w.get("created_by") == bob.data["user_id"]
               for w in items)
    assert not any(w["workflow_id"] == "wf-alice" for w in items)

    # owner still sees it
    assert alice.req("GET",
                     "/api/v4/automation/workflows/wf-alice") \
        .status_code == 200


def test_f2_patch_denied_and_run_history_scoped(client, users):
    admin, alice, bob = users
    _post(alice, "/api/v4/automation/workflows", json=_wf("wf-run"))
    r = _post(alice,
              "/api/v4/automation/workflows/wf-run/run", json={})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]

    # PATCH as bob -> 404
    assert bob.req("PATCH", "/api/v4/automation/workflows/wf-run",
                   json={"enabled": False}).status_code == 404

    # run get/steps as bob -> 404
    assert bob.req("GET", f"/api/v4/automation/runs/{run_id}") \
        .status_code == 404
    assert bob.req("GET", f"/api/v4/automation/runs/{run_id}/steps") \
        .status_code == 404

    # global run list excludes foreign workflows for non-admins
    items = bob.req("GET", "/api/v4/automation/runs").json()["items"]
    assert all(r.get("workflow_id") != "wf-run" for r in items)

    # admin retains full visibility
    assert admin.req("GET", f"/api/v4/automation/runs/{run_id}") \
        .status_code == 200
    assert admin.req("GET",
                     "/api/v4/automation/workflows/wf-run") \
        .status_code == 200


# ==========================================================================
# F3 — knowledge graph workspace scoping
# ==========================================================================

def _rebuild(admin, workspace_id: str, marker: str) -> dict:
    r = _post(admin, "/api/v4/graph/rebuild", json={
        "workspace_id": workspace_id,
        "clear": True,
        "documents": [{"id": f"doc-{marker}", "title": marker,
                       "text": f"{marker} mentions quokkapillar and zanzibar."}],
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_f3_graph_workspace_scoping(client, users):
    admin, alice, bob = users
    ws = "ws-alice-private"
    _rebuild(admin, ws, "aliceprivate")

    # foreign workspace reads -> 403
    assert bob.req("GET", "/api/v4/graph",
                   params={"workspace_id": ws}).status_code == 403
    assert bob.req("GET", "/api/v4/graph/nodes",
                   params={"workspace_id": ws}).status_code == 403
    assert bob.req("GET", "/api/v4/graph/stats",
                   params={"workspace_id": ws}).status_code == 403
    assert bob.req("GET", "/api/v4/graph/contradictions",
                   params={"workspace_id": ws}).status_code == 403

    # shared "default" workspace stays readable
    r = bob.req("GET", "/api/v4/graph/stats",
                params={"workspace_id": "default"})
    assert r.status_code == 200, r.text

    # unscoped list endpoints resolve to "default" for non-admins —
    # foreign-workspace nodes must not appear
    r = bob.req("GET", "/api/v4/graph/nodes")
    assert r.status_code == 200, r.text
    assert all(n.get("workspace_id") in (None, "default")
               for n in r.json()["items"])

    # node-by-id: grab a foreign-workspace node id as admin, then bob 404s
    r = admin.req("GET", "/api/v4/graph/nodes",
                  params={"workspace_id": ws, "q": "aliceprivate"})
    assert r.status_code == 200 and r.json()["items"], r.text
    node_id = r.json()["items"][0]["id"]
    assert bob.req("GET", f"/api/v4/graph/nodes/{node_id}") \
        .status_code == 404
    # admin still reads it
    assert admin.req("GET", f"/api/v4/graph/nodes/{node_id}") \
        .status_code == 200

    # traverse into a foreign workspace is denied/scoped
    r = bob.req("GET", "/api/v4/graph/traverse",
                params={"node_id": node_id, "workspace_id": ws})
    assert r.status_code in (403, 404), r.text


# ==========================================================================
# F4 — temporal facts workspace scoping
# ==========================================================================

def _fact(subject: str, workspace_id: str | None = None) -> dict:
    body = {"subject": subject, "predicate": "status",
            "object": "active", "source_ref": f"test://{subject}"}
    if workspace_id is not None:
        body["workspace_id"] = workspace_id
    return body


def test_f4_temporal_cross_user_denied(client, users):
    admin, _, bob = users
    ws = "ws-tenant-private"   # written by admin; off-limits to members
    r = _post(admin, "/api/v4/temporal/facts", json=_fact("s1", ws))
    assert r.status_code == 201, r.text
    rec = r.json()
    row_id, fact_id = rec["id"], rec["fact_id"]

    # foreign workspace filter -> 403
    assert bob.req("GET", "/api/v4/temporal/facts",
                   params={"workspace_id": ws}).status_code == 403

    # single-row read/history/writes -> 404
    assert bob.req("GET", f"/api/v4/temporal/facts/{row_id}") \
        .status_code == 404
    assert bob.req("GET",
                   f"/api/v4/temporal/facts/{row_id}/history") \
        .status_code == 404
    assert _post(bob, f"/api/v4/temporal/facts/{row_id}/correct",
                 json={"object": "hacked"}).status_code == 404
    assert _post(bob, f"/api/v4/temporal/facts/{row_id}/retract",
                 json={}).status_code == 404

    # unscoped list/as_of/dependents must not leak the foreign fact
    items = bob.req("GET", "/api/v4/temporal/facts").json()["items"]
    assert all(i.get("subject") != "s1" for i in items)
    r = bob.req("GET", "/api/v4/temporal/as_of",
                params={"world_time": "2021-01-01T00:00:00+00:00"})
    assert all(i.get("subject") != "s1" for i in r.json()["items"])
    r = bob.req("GET", "/api/v4/temporal/dependents",
                params={"source_ref": "test://s1"})
    assert r.json()["count"] == 0

    # revision_log without fact_id is admin-only for non-admins; with a
    # foreign fact_id -> 404
    assert bob.req("GET", "/api/v4/temporal/revision_log") \
        .status_code == 403
    assert bob.req("GET", "/api/v4/temporal/revision_log",
                   params={"fact_id": fact_id}).status_code == 404

    # bob cannot write into the foreign workspace either
    assert _post(bob, "/api/v4/temporal/facts",
                 json=_fact("s2", ws)).status_code == 403

    # admin retains full access
    assert admin.req("GET", f"/api/v4/temporal/facts/{row_id}") \
        .status_code == 200


def test_f4_temporal_unscoped_write_gets_own_workspace(client, users):
    _, alice, bob = users
    bob_uid = bob.data["user_id"]

    # non-admin write with no workspace_id -> stamped with caller's scope
    r = _post(bob, "/api/v4/temporal/facts", json=_fact("bobfact"))
    assert r.status_code == 201, r.text
    assert r.json()["workspace_id"] == bob_uid

    # ...and alice cannot see it in her unscoped view
    items = alice.req("GET", "/api/v4/temporal/facts").json()["items"]
    assert all(i.get("subject") != "bobfact" for i in items)
    # but bob can, via his own workspace filter
    r = bob.req("GET", "/api/v4/temporal/facts",
                params={"workspace_id": bob_uid})
    assert any(i.get("subject") == "bobfact" for i in r.json()["items"])


# ==========================================================================
# F5 — reproducibility records owner_id
# ==========================================================================

def test_f5_repro_owner_enforced(client, users):
    _, alice, bob = users
    r = _post(alice, "/api/v4/repro/records",
              json={"kind": "generic", "label": "alice-run"})
    assert r.status_code == 201, r.text
    record = r.json()
    rid = record.get("record_id") or record.get("id")
    assert record.get("owner_id") == alice.data["user_id"]

    # bob cannot read/diff/intervene/replay/validate alice's record
    assert bob.req("GET", f"/api/v4/repro/records/{rid}") \
        .status_code == 404
    assert _post(bob, f"/api/v4/repro/records/{rid}/intervention",
                 json={"note": "hijack"}).status_code == 404
    assert _post(bob, f"/api/v4/repro/records/{rid}/exact_replay",
                 json={"run": {}}).status_code == 404
    assert _post(bob,
                 f"/api/v4/repro/records/{rid}/repeat_updated",
                 json={"run": {}}).status_code == 404
    assert bob.req("GET",
                   f"/api/v4/repro/records/{rid}/validation") \
        .status_code == 404
    r = bob.req("GET", "/api/v4/repro/records/diff",
                params={"from": rid, "to": rid})
    assert r.status_code == 404

    # non-admin cannot forge owner_id on create
    r = _post(bob, "/api/v4/repro/records",
              json={"kind": "generic", "label": "forged",
                    "owner_id": alice.data["user_id"]})
    assert r.status_code == 201, r.text
    assert r.json().get("owner_id") == bob.data["user_id"]

    # list is owner-filtered for non-admins
    items = bob.req("GET", "/api/v4/repro/records").json()["items"]
    assert all(i.get("owner_id") in (None, bob.data["user_id"])
               for i in items)
    assert not any(i.get("record_id") == rid or i.get("id") == rid
                   for i in items)

    # owner + admin retain access
    assert alice.req("GET", f"/api/v4/repro/records/{rid}") \
        .status_code == 200
