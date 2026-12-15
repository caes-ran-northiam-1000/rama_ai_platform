"""HTTP contract tests for the mounted ``/api/v4/*`` routers.

Covers the routers wired in ``rama_server.app.create_app``
(``routers/v4*.py``): missions/approvals/events/memory/agents (``v4.py``),
OWIS web surface (``v4_owis.py`` — gated by ``owis_v1``), knowledge graph,
collab, analysis, repro, learning, evidence, temporal, plugins, automation,
governance and portability.

Flag posture (mirrors ``v4.http.v4_flags`` / ``v4_owis._owis_flags``):

- ``v4_core_v1`` (``"v4"`` config section) gates every ``v4http.require_v4_user``
  router — 404 while OFF.
- ``owis_v1`` (``"owis"`` config section) gates ``/api/v4/web/*`` — 404 while OFF.

Auth: ``require_v4_user`` = flag gate + ``security.require_user`` (401 anon,
CSRF on session mutations); OWIS uses ``require_owis_user`` (``owis_v1``
flag gate FIRST → 404, then the same verified-auth 401/403 chain).
Governance adds an admin check (403
non-admin). Session cookies/CSRF come from ``conftest.register``.

All state lands under ``settings.data_root`` (tmp_path) — each v4 store is a
dedicated sqlite file, so tests are isolated per app instance.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def _settings(tmp_path: Path, *, v4: bool = False, owis: bool = False):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
    }
    if v4:
        cfg["v4"] = {"v4_core_v1": True}
    if owis:
        cfg["owis"] = {"owis_v1": True}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _app(tmp_path: Path, **flags):
    return create_app(_settings(tmp_path, **flags),
                      frontend_dist=tmp_path / "nodist")


@pytest.fixture
def off_client(tmp_path):
    """App with both feature flags OFF (defaults)."""
    with TestClient(_app(tmp_path)) as c:
        yield c


@pytest.fixture
def on_client(tmp_path):
    """App with ``v4_core_v1`` + ``owis_v1`` enabled."""
    with TestClient(_app(tmp_path, v4=True, owis=True)) as c:
        yield c


@pytest.fixture
def users(on_client):
    """First registered user is admin; second is a regular member."""
    admin = register(on_client, "v4admin")
    member = register(on_client, "v4member")
    return admin, member


def _post(client, user, url, **kw):
    return user.req("POST", url, **kw)


# ==========================================================================
# 1. flag OFF -> 404 (surface does not exist)
# ==========================================================================

OFF_ROUTES = [
    ("GET", "/api/v4/health"),
    ("GET", "/api/v4/missions"),
    ("GET", "/api/v4/graph/stats"),
    ("GET", "/api/v4/governance/overview"),
    ("POST", "/api/v4/temporal/facts"),
    ("GET", "/api/v4/evidence/entries"),
    ("GET", "/api/v4/plugins/manifests"),
    ("GET", "/api/v4/analysis/templates"),
    ("POST", "/api/v4/portability/export"),
]

# OWIS routes gate on the ``owis_v1`` flag BEFORE auth
# (``require_owis_user``), so anonymous callers get 404 — same posture as
# the ``v4_core`` routers. Both anon and authenticated flag-off contracts
# are asserted below.
OFF_OWIS_ROUTES = [
    ("POST", "/api/v4/web/search"),
    ("POST", "/api/v4/web/fetch"),
    ("GET", "/api/v4/web/sources"),
    ("GET", "/api/v4/web/searches"),
]


@pytest.fixture
def off_member(off_client):
    """Authenticated non-admin user on the flag-off app."""
    return register(off_client, "offmember")


@pytest.mark.parametrize("method,url", OFF_ROUTES)
def test_v4_flag_off_returns_404(off_client, method, url):
    r = off_client.request(method, url, json={} if method == "POST" else None)
    assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:200]}"


@pytest.mark.parametrize("method,url", OFF_OWIS_ROUTES)
def test_owis_flag_off_returns_404_authenticated(off_member, method, url):
    r = off_member.req(method, url, json={"query": "q", "url": "https://e.com"})
    assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:200]}"


def test_owis_flag_off_anon_gets_404(off_client):
    """Flag-before-auth ordering on OWIS routes: anonymous callers get 404
    when ``owis_v1`` is off — consistent with ``v4_core`` routers (F7 fix)."""
    r = off_client.post("/api/v4/web/search", json={"query": "q"})
    assert r.status_code == 404


# ==========================================================================
# 2. auth: anonymous -> 401 on key routes (flag ON)
# ==========================================================================

ANON_ROUTES = [
    ("GET", "/api/v4/health"),
    ("GET", "/api/v4/missions"),
    ("POST", "/api/v4/missions"),
    ("GET", "/api/v4/graph/stats"),
    ("GET", "/api/v4/analysis/templates"),
    ("POST", "/api/v4/web/search"),
    ("POST", "/api/v4/web/fetch"),
    ("GET", "/api/v4/temporal/facts"),
    ("GET", "/api/v4/evidence/entries"),
    ("GET", "/api/v4/plugins/manifests"),
    ("GET", "/api/v4/governance/overview"),
    ("POST", "/api/v4/portability/export"),
]


@pytest.mark.parametrize("method,url", ANON_ROUTES)
def test_v4_anon_gets_401(on_client, method, url):
    on_client.cookies.clear()
    r = on_client.request(method, url,
                          json={"title": "t", "goal": "g", "query": "q",
                                "url": "https://example.com",
                                "workspace_id": "ws"}
                          if method == "POST" else None)
    assert r.status_code == 401, f"{method} {url} -> {r.status_code}: {r.text[:200]}"


def test_v4_health_authenticated(on_client, users):
    admin, _ = users
    r = admin.req("GET", "/api/v4/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["api"] == "v4"
    assert body["enabled"] is True
    assert body["tenant_id"] == "default"


# ==========================================================================
# 3. happy paths
# ==========================================================================

def test_mission_create_plan_transition(on_client, users):
    admin, _ = users
    r = _post(admin, admin, "/api/v4/missions",
              json={"title": "Contract mission", "goal": "prove the v4 API"})
    assert r.status_code == 201, r.text
    mission = r.json()
    mid = mission["id"]
    assert mission["status"] == "draft"
    assert r.headers.get("etag")

    r = admin.req("GET", f"/api/v4/missions/{mid}")
    assert r.status_code == 200 and r.json()["id"] == mid

    # plan: draft -> planned -> awaiting_approval + plan artifact + approval
    r = _post(admin, admin, f"/api/v4/missions/{mid}/plan", json={})
    assert r.status_code == 200, r.text
    planned = r.json()
    assert planned["mission"]["status"] == "awaiting_approval"
    assert planned.get("plan")
    assert planned.get("plan_hash")

    # awaiting_approval -> running is a legal transition
    r = _post(admin, admin, f"/api/v4/missions/{mid}/transition",
              json={"to": "running", "note": "go"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "running"

    # illegal transition -> 409 invalid_transition envelope
    r = _post(admin, admin, f"/api/v4/missions/{mid}/transition",
              json={"to": "done"})
    assert r.status_code == 409, r.text
    assert r.json().get("code") == "invalid_transition"


def test_workflow_create_and_run(on_client, users):
    admin, _ = users
    wf = {
        "workflow_id": "wf-smoke",
        "name": "smoke",
        "version": "1.0.0",
        "trigger": {"type": "manual"},
        "actions": [
            {"type": "web.search",
             "input": {"query": "contract test"},
             "permission_scope": ["web:read"]},
        ],
        "enabled": True,
    }
    r = _post(admin, admin, "/api/v4/automation/workflows", json=wf)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["workflow_id"] == "wf-smoke"

    r = _post(admin, admin, "/api/v4/automation/workflows/wf-smoke/run",
              json={"payload": {"k": "v"}})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run.get("run_id"), run
    assert run.get("status") in {"succeeded", "awaiting_approval", "failed"}

    r = admin.req("GET", "/api/v4/automation/workflows/wf-smoke/runs")
    assert r.status_code == 200
    assert r.json()["count"] >= 1


def test_graph_nodes_and_stats(on_client, users):
    admin, _ = users
    r = admin.req("GET", "/api/v4/graph/nodes")
    assert r.status_code == 200, r.text
    assert set(r.json()) >= {"items", "count"}

    r = admin.req("GET", "/api/v4/graph/stats")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body, dict)

    # bad node type vocabulary -> 400 envelope
    r = admin.req("GET", "/api/v4/graph/nodes?type=bogus")
    assert r.status_code == 400
    assert r.json().get("code") == "bad_request"


def test_analysis_templates(on_client, users):
    admin, _ = users
    r = admin.req("GET", "/api/v4/analysis/templates")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body, (dict, list))


def test_memory_decisions_create(on_client, users):
    """POST /api/v4/memory/decisions — decision-record create contract."""
    _, member = users
    r = _post(member, member, "/api/v4/memory/decisions",
              json={"title": "Pick a database",
                    "question": "sqlite or postgres?",
                    "scope": "personal"})
    # Contract expectation: 201 + decision record.
    assert r.status_code == 201, r.text
    body = r.json()
    assert body.get("title") == "Pick a database"


def test_temporal_fact_add_and_as_of(on_client, users):
    admin, _ = users
    r = _post(admin, admin, "/api/v4/temporal/facts", json={
        "subject": "mission:m-1",
        "predicate": "status",
        "object": "running",
        "valid_from": "2020-01-01T00:00:00+00:00",
        "source_ref": "test://v4-router",
    })
    assert r.status_code == 201, r.text
    fact = r.json()
    assert fact.get("subject") == "mission:m-1"

    # as_of requires world_time
    r = admin.req("GET", "/api/v4/temporal/as_of")
    assert r.status_code == 400

    r = admin.req("GET", "/api/v4/temporal/as_of",
                  params={"world_time": "2021-06-01T00:00:00+00:00",
                          "subject": "mission:m-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] >= 1
    assert any(i.get("predicate") == "status" for i in body["items"])


def test_evidence_append_and_verify(on_client, users):
    admin, _ = users
    r = _post(admin, admin, "/api/v4/evidence/entries", json={
        "object_type": "claim",
        "object_id": "claim-1",
        "entry_type": "supports",
        "locator": {"page": 1},
        "extraction_method": "manual",
        "review_status": "unreviewed",
    })
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry.get("entry_id")
    assert entry.get("entry_hash")

    r = admin.req("GET", "/api/v4/evidence/verify")
    assert r.status_code == 200, r.text
    assert r.json().get("ok") is True

    # vocabulary endpoint documents the contract
    r = admin.req("GET", "/api/v4/evidence/vocab")
    assert r.status_code == 200
    assert "claim" in r.json()["object_types"]


def test_plugin_manifest_validate(on_client, users):
    _, member = users
    manifest = {
        "id": "test.connector",
        "version": "1.0.0",
        "kind": "connector",
        "capabilities": ["read"],
        "scopes": ["knowledge:read"],
    }
    r = _post(member, member, "/api/v4/plugins/manifests/validate",
              json=manifest)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("valid") is True
    assert body["manifest"]["id"] == "test.connector"

    # invalid manifest -> 400 invalid_manifest envelope
    r = _post(member, member, "/api/v4/plugins/manifests/validate",
              json={"id": "BAD ID", "version": "not-semver"})
    assert r.status_code == 400, r.text
    assert r.json().get("code") == "invalid_manifest"


def test_portability_export_empty_workspace(on_client, users):
    admin, _ = users
    r = _post(admin, admin, "/api/v4/portability/export",
              json={"workspace_id": "ws-empty"})
    assert r.status_code == 200, r.text
    bundle = r.json()
    assert bundle.get("format") == "rama.v4.workspace_bundle" or \
        "workspace_bundle" in str(bundle.get("format", "")) or \
        bundle.get("format_version")
    assert r.headers.get("x-bundle-content-hash")


def test_governance_admin_only(on_client, users):
    admin, member = users
    # non-admin authenticated user -> 403
    r = member.req("GET", "/api/v4/governance/overview")
    assert r.status_code == 403, r.text

    r = member.req("GET", "/api/v4/governance/dlp/stats")
    assert r.status_code == 403, r.text

    # admin -> 200
    r = admin.req("GET", "/api/v4/governance/overview")
    assert r.status_code == 200, r.text
    assert isinstance(r.json(), dict)


def test_governance_flag_off_still_404(off_client):
    r = off_client.get("/api/v4/governance/health")
    assert r.status_code == 404


def test_memory_item_create(on_client, users):
    """Scoped-memory create (``routers/v4.py`` memory routes)."""
    _, member = users
    r = _post(member, member, "/api/v4/memory",
              json={"content": "likes green tea", "scope": "personal"})
    assert r.status_code == 201, r.text
    item = r.json()
    assert item.get("content") == "likes green tea"

def test_memory_search_endpoint_returns_ranked_visible_items(on_client, users):
    _, member = users
    first = member.req("POST", "/api/v4/memory", json={
        "content": "Rama AI uses provider adapters and capability-based model routing.",
        "scope": "personal",
    })
    second = member.req("POST", "/api/v4/memory", json={
        "content": "Rama stores durable user preferences and knowledge.",
        "scope": "personal",
    })
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    response = member.req("GET", "/api/v4/memory/search", params={"q": "provider adapters"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["items"][0]["memory_id"] == first.json()["memory_id"]
    assert body["items"][0]["search_score"] > 0

