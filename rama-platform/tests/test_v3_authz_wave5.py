"""Authorization matrix for the v3/wave-5 endpoint surface.

Covers endpoints added after test_v3_contracts.py / test_authorization_matrix.py:

* Sydney canvas      — GET/PUT canvas, claim evidence, item comments (+delete)
* Sydney intel       — compare / timeline / contradictions / findings
* Sydney orgs        — CRUD, members, org project listing
* Sydney notifications — list / read-all / mark-read
* v3 connectors      — list/get/test (verified) vs create/patch/delete (admin)
* admin monitor      — /api/admin/monitor/observability
* activity logs      — /api/logs/stream?duration=N finite SSE

For every endpoint we assert: anonymous -> 401, member -> expected status,
cross-user -> 404 (never 403/200), CSRF-missing mutation -> 403, and
flag-off -> 404 for the flag-gated Sydney surfaces.

Runtime stays low: one echo-backend app per test, sqlite stores under tmp_path.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.notifications.service import emit_notification

from conftest import register


ALL_FLAGS = {
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
    "sydney_summaries_v1": True,   # compare is LLM-backed -> needs this flag too
    "sydney_canvas_v1": True,
    "sydney_intel_v1": True,
    "sydney_orgs_v1": True,
    "sydney_notifications_v1": True,
}


def make_w5_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(ALL_FLAGS if flags is None else flags)}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def w5_settings(tmp_path):
    return make_w5_settings(tmp_path)


@pytest.fixture
def w5_factory(tmp_path):
    def build(flags: dict | None = None):
        return create_app(make_w5_settings(tmp_path, flags),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def w5_client(w5_settings, tmp_path):
    with TestClient(create_app(w5_settings, frontend_dist=tmp_path / "nodist")) as c:
        yield c


# ---- helpers ---------------------------------------------------------------

def _uid(u) -> str:
    return u.data["user_id"]


def _project(u, title="W5Proj"):
    r = u.req("POST", "/api/sydney/workspace/projects", json={"title": title})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _upload(u, pid, name="d.txt", text=b"wave5 document body"):
    r = u.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
              files={"file": (name, text)})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


def _anon(client: TestClient):
    client.cookies.clear()


def _session_only(u, method, url, **kw):
    """Session cookie WITHOUT X-CSRF-Token (CSRF-missing mutation probe)."""
    u.client.cookies.clear()
    u.client.cookies.set("rama_session", u.cookie)
    return u.client.request(method, url, **kw)


def _canvas_base(pid):
    return f"/api/sydney/workspace/projects/{pid}/canvas"


def _seed_canvas(u, pid):
    """Put two items and one comment; return (claim_id, item_id, comment_id)."""
    r = u.req("PUT", _canvas_base(pid), json={"items": [
        {"id": "claim-1", "type": "claim", "text": "a claim"},
        {"id": "it-1", "type": "note", "text": "a note"},
    ]})
    assert r.status_code == 200, r.text
    r = u.req("POST", f"{_canvas_base(pid)}/items/it-1/comments",
              json={"text": "seed comment"})
    assert r.status_code == 200, r.text
    return "claim-1", "it-1", r.json()["comment"]["id"]


def _create_org(u, name="W5 Org"):
    r = u.req("POST", "/api/sydney/orgs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def _add_member(u, org_id, user_id, role="member"):
    return u.req("POST", f"/api/sydney/orgs/{org_id}/members",
                 json={"user_id": user_id, "role": role})


# ==========================================================================
# 1. ANONYMOUS -> 401 on every new endpoint
# ==========================================================================

def test_anonymous_denied_matrix(w5_client):
    alice = register(w5_client, "w5anon-alice")
    pid = _project(alice)
    _upload(alice, pid, "a.txt", b"doc one text")
    _upload(alice, pid, "b.txt", b"doc two text")
    _seed_canvas(alice, pid)
    org = _create_org(alice)
    oid = org["org_id"]
    emit_notification(w5_client.app.state, _uid(alice), "k", "t")

    conn_path = w5_client.app.state.settings.data_root / "anon-conn"
    conn_path.mkdir(parents=True, exist_ok=True)
    admin = register(w5_client, "w5anon-admin")  # not admin — just a 2nd user
    # create connector store entry requires admin; use a fake id for anon probes
    # (auth runs before lookup, so 401 either way)

    cb = _canvas_base(pid)
    cases = [
        # canvas
        ("GET", cb, {}),
        ("PUT", cb, {"json": {"items": []}}),
        ("POST", f"{cb}/claims/claim-1/evidence", {"json": {"note": "x"}}),
        ("POST", f"{cb}/items/it-1/comments", {"json": {"text": "x"}}),
        ("DELETE", f"{cb}/items/it-1/comments/cmt_x", {}),
        # intel
        ("POST", f"/api/sydney/workspace/projects/{pid}/compare",
         {"json": {"document_ids": []}}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/timeline", {"json": {}}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/contradictions",
         {"json": {}}),
        ("GET", f"/api/sydney/workspace/projects/{pid}/findings", {}),
        # orgs
        ("POST", "/api/sydney/orgs", {"json": {"name": "x"}}),
        ("GET", "/api/sydney/orgs", {}),
        ("GET", f"/api/sydney/orgs/{oid}", {}),
        ("PATCH", f"/api/sydney/orgs/{oid}", {"json": {"name": "x"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}", {}),
        ("GET", f"/api/sydney/orgs/{oid}/projects", {}),
        ("POST", f"/api/sydney/orgs/{oid}/members",
         {"json": {"user_id": _uid(alice), "role": "member"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(alice)}", {}),
        # notifications
        ("GET", "/api/sydney/notifications", {}),
        ("POST", "/api/sydney/notifications/read-all", {}),
        ("POST", "/api/sydney/notifications/ntf_x/read", {}),
        # v3 connectors (auth before lookup -> 401 even for fake ids)
        ("GET", "/api/v3/knowledge/connectors", {}),
        ("POST", "/api/v3/knowledge/connectors",
         {"json": {"connector_key": "local_folder",
                   "config": {"path": "anon-conn"}}}),
        ("GET", "/api/v3/knowledge/connectors/conn_x", {}),
        ("PATCH", "/api/v3/knowledge/connectors/conn_x",
         {"json": {"enabled": False}}),
        ("DELETE", "/api/v3/knowledge/connectors/conn_x", {}),
        ("POST", "/api/v3/knowledge/connectors/conn_x/test", {}),
        # admin monitor + logs stream
        ("GET", "/api/admin/monitor/observability", {}),
        ("GET", "/api/logs/stream?duration=1", {}),
    ]
    _anon(w5_client)
    for method, url, kw in cases:
        r = w5_client.request(method, url, **kw)
        assert r.status_code == 401, f"anon {method} {url} -> {r.status_code}"


# ==========================================================================
# 2. CANVAS
# ==========================================================================

def test_canvas_member_and_cross_user(w5_client):
    alice = register(w5_client, "w5cv-alice")
    bob = register(w5_client, "w5cv-bob")
    pid = _project(alice)
    claim_id, item_id, comment_id = _seed_canvas(alice, pid)

    # member (owner) happy paths — PUT last: it replaces the whole item list
    assert alice.req("GET", _canvas_base(pid)).status_code == 200
    r = alice.req("POST", f"{_canvas_base(pid)}/claims/{claim_id}/evidence",
                  json={"note": "ev"})
    assert r.status_code == 200, r.text
    assert alice.req("POST", f"{_canvas_base(pid)}/items/{item_id}/comments",
                     json={"text": "hi"}).status_code == 200
    assert alice.req("DELETE",
                     f"{_canvas_base(pid)}/items/{item_id}/comments/{comment_id}"
                     ).status_code == 200
    assert alice.req("PUT", _canvas_base(pid),
                     json={"items": [{"type": "note", "text": "n"}]}).status_code == 200

    # cross-user: every canvas route -> 404 (no existence leak)
    for method, url, kw in [
        ("GET", _canvas_base(pid), {}),
        ("PUT", _canvas_base(pid), {"json": {"items": []}}),
        ("POST", f"{_canvas_base(pid)}/claims/{claim_id}/evidence",
         {"json": {"note": "x"}}),
        ("POST", f"{_canvas_base(pid)}/items/{item_id}/comments",
         {"json": {"text": "x"}}),
        ("DELETE", f"{_canvas_base(pid)}/items/{item_id}/comments/{comment_id}", {}),
    ]:
        r = bob.req(method, url, **kw)
        assert r.status_code == 404, f"bob {method} {url} -> {r.status_code}"


def test_canvas_mutations_require_csrf(w5_client):
    alice = register(w5_client, "w5cv-csrf")
    pid = _project(alice)
    claim_id, item_id, comment_id = _seed_canvas(alice, pid)
    cb = _canvas_base(pid)

    for method, url, kw in [
        ("PUT", cb, {"json": {"items": []}}),
        ("POST", f"{cb}/claims/{claim_id}/evidence", {"json": {"note": "x"}}),
        ("POST", f"{cb}/items/{item_id}/comments", {"json": {"text": "x"}}),
        ("DELETE", f"{cb}/items/{item_id}/comments/{comment_id}", {}),
    ]:
        r = _session_only(alice, method, url, **kw)
        assert r.status_code == 403, f"no-CSRF {method} {url} -> {r.status_code}"

    # GET is a safe method: no CSRF needed
    assert _session_only(alice, "GET", cb).status_code == 200


def test_canvas_flag_off_404(w5_factory):
    flags = {k: v for k, v in ALL_FLAGS.items() if k != "sydney_canvas_v1"}
    with TestClient(w5_factory(flags)) as c:
        u = register(c, "w5cv-off")
        pid = _project(u)
        cb = _canvas_base(pid)
        for method, url, kw in [
            ("GET", cb, {}),
            ("PUT", cb, {"json": {"items": []}}),
            ("POST", f"{cb}/claims/x/evidence", {"json": {"note": "x"}}),
            ("POST", f"{cb}/items/x/comments", {"json": {"text": "x"}}),
            ("DELETE", f"{cb}/items/x/comments/c1", {}),
        ]:
            r = u.req(method, url, **kw)
            assert r.status_code == 404, f"flag-off {method} {url} -> {r.status_code}"


# ==========================================================================
# 3. INTEL
# ==========================================================================

def test_intel_member_and_cross_user(w5_client):
    alice = register(w5_client, "w5in-alice")
    bob = register(w5_client, "w5in-bob")
    pid = _project(alice)
    da = _upload(alice, pid, "a.txt", b"The treaty of 1998 established navigation. "
                                 b"In 2001 an arbitration clause was added.")
    db = _upload(alice, pid, "b.txt", b"A separate accord signed in 2003 created "
                                 b"a patrol area reviewed in 2018.")
    base = f"/api/sydney/workspace/projects/{pid}"

    # member happy paths (compare needs >=2 parsed docs -> we uploaded two)
    r = alice.req("POST", f"{base}/compare",
                  json={"document_ids": [da, db]})
    assert r.status_code == 200, r.text
    assert alice.req("POST", f"{base}/timeline", json={}).status_code == 200
    assert alice.req("POST", f"{base}/contradictions", json={}).status_code == 200
    assert alice.req("GET", f"{base}/findings").status_code == 200

    # cross-user -> 404 on all four intel endpoints
    for method, url, kw in [
        ("POST", f"{base}/compare", {"json": {"document_ids": [da, db]}}),
        ("POST", f"{base}/timeline", {"json": {}}),
        ("POST", f"{base}/contradictions", {"json": {}}),
        ("GET", f"{base}/findings", {}),
    ]:
        r = bob.req(method, url, **kw)
        assert r.status_code == 404, f"bob {method} {url} -> {r.status_code}"


def test_intel_mutations_require_csrf(w5_client):
    alice = register(w5_client, "w5in-csrf")
    pid = _project(alice)
    base = f"/api/sydney/workspace/projects/{pid}"

    for method, url, kw in [
        ("POST", f"{base}/compare", {"json": {"document_ids": []}}),
        ("POST", f"{base}/timeline", {"json": {}}),
        ("POST", f"{base}/contradictions", {"json": {}}),
    ]:
        r = _session_only(alice, method, url, **kw)
        assert r.status_code == 403, f"no-CSRF {method} {url} -> {r.status_code}"

    # findings is a GET: safe method
    assert _session_only(alice, "GET", f"{base}/findings").status_code == 200


def test_intel_flag_off_404(w5_factory):
    flags = {k: v for k, v in ALL_FLAGS.items() if k != "sydney_intel_v1"}
    with TestClient(w5_factory(flags)) as c:
        u = register(c, "w5in-off")
        pid = _project(u)
        base = f"/api/sydney/workspace/projects/{pid}"
        for method, url, kw in [
            ("POST", f"{base}/compare", {"json": {}}),
            ("POST", f"{base}/timeline", {"json": {}}),
            ("POST", f"{base}/contradictions", {"json": {}}),
            ("GET", f"{base}/findings", {}),
        ]:
            r = u.req(method, url, **kw)
            assert r.status_code == 404, f"flag-off {method} {url} -> {r.status_code}"


def test_intel_compare_flag_off_but_heuristics_on(w5_factory):
    """compare additionally requires sydney_summaries_v1; the heuristic
    endpoints stay available when only the LLM flag is off."""
    flags = dict(ALL_FLAGS)
    flags["sydney_summaries_v1"] = False
    with TestClient(w5_factory(flags)) as c:
        u = register(c, "w5in-nollm")
        pid = _project(u)
        _upload(u, pid, "a.txt", b"doc a body")
        _upload(u, pid, "b.txt", b"doc b body")
        base = f"/api/sydney/workspace/projects/{pid}"
        assert u.req("POST", f"{base}/compare", json={}).status_code == 404
        assert u.req("POST", f"{base}/timeline", json={}).status_code == 200
        assert u.req("POST", f"{base}/contradictions", json={}).status_code == 200
        assert u.req("GET", f"{base}/findings").status_code == 200


# ==========================================================================
# 4. ORGS
# ==========================================================================

def test_orgs_member_roles_and_cross_user(w5_client):
    owner = register(w5_client, "w5org-owner")
    member = register(w5_client, "w5org-member")
    outsider = register(w5_client, "w5org-outsider")
    org = _create_org(owner, "Wave5 Org")
    oid = org["org_id"]
    assert _add_member(owner, oid, _uid(member), "member").status_code == 200

    # member (plain role): read OK, mutations 403 (role guard, not 404)
    assert member.req("GET", "/api/sydney/orgs").status_code == 200
    assert member.req("GET", f"/api/sydney/orgs/{oid}").status_code == 200
    assert member.req("GET", f"/api/sydney/orgs/{oid}/projects").status_code == 200
    assert member.req("PATCH", f"/api/sydney/orgs/{oid}",
                      json={"name": "Hax"}).status_code == 403
    assert member.req("DELETE", f"/api/sydney/orgs/{oid}").status_code == 403
    assert _add_member(member, oid, _uid(outsider), "member").status_code == 403
    # member cannot remove the owner either
    assert member.req("DELETE",
                      f"/api/sydney/orgs/{oid}/members/{_uid(owner)}"
                      ).status_code == 403

    # outsider (non-member): 404 on EVERYTHING — no existence leak
    for method, url, kw in [
        ("GET", f"/api/sydney/orgs/{oid}", {}),
        ("PATCH", f"/api/sydney/orgs/{oid}", {"json": {"name": "Hax"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}", {}),
        ("GET", f"/api/sydney/orgs/{oid}/projects", {}),
        ("POST", f"/api/sydney/orgs/{oid}/members",
         {"json": {"user_id": _uid(member), "role": "member"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(member)}", {}),
    ]:
        r = outsider.req(method, url, **kw)
        assert r.status_code == 404, f"outsider {method} {url} -> {r.status_code}"

    # outsider's org list does not include the org
    assert all(o["org_id"] != oid
               for o in outsider.req("GET", "/api/sydney/orgs").json()["orgs"])

    # owner sanity: full lifecycle still works
    assert owner.req("GET", f"/api/sydney/orgs/{oid}").status_code == 200
    assert owner.req("GET", f"/api/sydney/orgs/{oid}/projects").status_code == 200


def test_orgs_mutations_require_csrf(w5_client):
    owner = register(w5_client, "w5org-csrf")
    member = register(w5_client, "w5org-csrf-m")
    org = _create_org(owner)
    oid = org["org_id"]
    _add_member(owner, oid, _uid(member), "member")

    for method, url, kw in [
        ("POST", "/api/sydney/orgs", {"json": {"name": "NoCsrf"}}),
        ("PATCH", f"/api/sydney/orgs/{oid}", {"json": {"name": "NoCsrf"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}", {}),
        ("POST", f"/api/sydney/orgs/{oid}/members",
         {"json": {"user_id": _uid(member), "role": "member"}}),
        ("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(member)}", {}),
    ]:
        r = _session_only(owner, method, url, **kw)
        assert r.status_code == 403, f"no-CSRF {method} {url} -> {r.status_code}"

    # GETs are safe
    assert _session_only(owner, "GET", f"/api/sydney/orgs/{oid}").status_code == 200
    assert _session_only(owner, "GET", "/api/sydney/orgs").status_code == 200
    assert _session_only(owner, "GET",
                         f"/api/sydney/orgs/{oid}/projects").status_code == 200


def test_orgs_flag_off_404(w5_factory):
    flags = {k: v for k, v in ALL_FLAGS.items() if k != "sydney_orgs_v1"}
    with TestClient(w5_factory(flags)) as c:
        u = register(c, "w5org-off")
        for method, url, kw in [
            ("POST", "/api/sydney/orgs", {"json": {"name": "x"}}),
            ("GET", "/api/sydney/orgs", {}),
            ("GET", "/api/sydney/orgs/org_x", {}),
            ("PATCH", "/api/sydney/orgs/org_x", {"json": {"name": "x"}}),
            ("DELETE", "/api/sydney/orgs/org_x", {}),
            ("GET", "/api/sydney/orgs/org_x/projects", {}),
            ("POST", "/api/sydney/orgs/org_x/members",
             {"json": {"user_id": "u", "role": "member"}}),
            ("DELETE", "/api/sydney/orgs/org_x/members/u", {}),
        ]:
            r = u.req(method, url, **kw)
            assert r.status_code == 404, f"flag-off {method} {url} -> {r.status_code}"


# ==========================================================================
# 5. NOTIFICATIONS
# ==========================================================================

def test_notifications_member_and_cross_user(w5_client):
    alice = register(w5_client, "w5ntf-alice")
    bob = register(w5_client, "w5ntf-bob")
    nid = emit_notification(w5_client.app.state, _uid(alice),
                            "k", "alice note")["id"]
    emit_notification(w5_client.app.state, _uid(bob), "k", "bob note")

    # member happy paths
    r = alice.req("GET", "/api/sydney/notifications")
    assert r.status_code == 200, r.text
    assert any(n["id"] == nid for n in r.json()["notifications"])
    assert alice.req("POST", f"/api/sydney/notifications/{nid}/read"
                     ).status_code == 200
    assert alice.req("POST", "/api/sydney/notifications/read-all"
                     ).status_code == 200

    # bob cannot see or mutate alice's notification -> 404, not 403/200
    r = bob.req("GET", "/api/sydney/notifications")
    assert all(n["user_id"] == _uid(bob) for n in r.json()["notifications"])
    assert bob.req("POST", f"/api/sydney/notifications/{nid}/read"
                   ).status_code == 404
    # read-all is user-scoped: marks only bob's own rows
    r = bob.req("POST", "/api/sydney/notifications/read-all")
    assert r.status_code == 200


def test_notifications_mutations_require_csrf(w5_client):
    u = register(w5_client, "w5ntf-csrf")
    nid = emit_notification(w5_client.app.state, _uid(u), "k", "t")["id"]
    for url in ("/api/sydney/notifications/read-all",
                f"/api/sydney/notifications/{nid}/read"):
        r = _session_only(u, "POST", url)
        assert r.status_code == 403, f"no-CSRF POST {url} -> {r.status_code}"
    # list is a safe GET
    assert _session_only(u, "GET", "/api/sydney/notifications").status_code == 200


def test_notifications_flag_off_404(w5_factory):
    flags = {k: v for k, v in ALL_FLAGS.items()
             if k != "sydney_notifications_v1"}
    with TestClient(w5_factory(flags)) as c:
        u = register(c, "w5ntf-off")
        for method, url in [
            ("GET", "/api/sydney/notifications"),
            ("POST", "/api/sydney/notifications/read-all"),
            ("POST", "/api/sydney/notifications/ntf_x/read"),
        ]:
            r = u.req(method, url)
            assert r.status_code == 404, f"flag-off {method} {url} -> {r.status_code}"


# ==========================================================================
# 6. V3 CONNECTORS
# ==========================================================================

def _make_connector_dir(settings) -> str:
    src = settings.data_root / "conn-src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "doc.txt").write_text("connector fixture")
    return "conn-src"


def test_connectors_member_admin_anon(w5_client, w5_settings):
    admin = register(w5_client, "w5conn-admin")   # first user -> is_admin
    member = register(w5_client, "w5conn-member")

    rel = _make_connector_dir(w5_settings)
    r = admin.req("POST", "/api/v3/knowledge/connectors",
                  json={"connector_key": "local_folder",
                        "name": "Src", "config": {"path": rel}})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]

    # verified member: list/get/test OK
    assert member.req("GET", "/api/v3/knowledge/connectors").status_code == 200
    r = member.req("GET", f"/api/v3/knowledge/connectors/{cid}")
    assert r.status_code == 200
    r = member.req("POST", f"/api/v3/knowledge/connectors/{cid}/test")
    assert r.status_code == 200, r.text
    assert "ok" in r.json()

    # member mutations -> 403 (admin-only surface)
    assert member.req("POST", "/api/v3/knowledge/connectors",
                      json={"connector_key": "local_folder",
                            "config": {"path": rel}}).status_code == 403
    assert member.req("PATCH", f"/api/v3/knowledge/connectors/{cid}",
                      json={"enabled": False}).status_code == 403
    assert member.req("DELETE",
                      f"/api/v3/knowledge/connectors/{cid}").status_code == 403

    # admin mutations work
    assert admin.req("PATCH", f"/api/v3/knowledge/connectors/{cid}",
                     json={"enabled": False}).status_code == 200
    assert admin.req("DELETE",
                     f"/api/v3/knowledge/connectors/{cid}").status_code == 200


def test_connectors_mutations_require_csrf(w5_client, w5_settings):
    admin = register(w5_client, "w5conn-csrf-admin")
    rel = _make_connector_dir(w5_settings)
    cid = admin.req("POST", "/api/v3/knowledge/connectors",
                    json={"connector_key": "local_folder",
                          "config": {"path": rel}}).json()["id"]

    for method, url, kw in [
        ("POST", "/api/v3/knowledge/connectors",
         {"json": {"connector_key": "local_folder",
                   "config": {"path": rel}}}),
        ("PATCH", f"/api/v3/knowledge/connectors/{cid}",
         {"json": {"enabled": True}}),
        ("DELETE", f"/api/v3/knowledge/connectors/{cid}", {}),
        ("POST", f"/api/v3/knowledge/connectors/{cid}/test", {}),
    ]:
        r = _session_only(admin, method, url, **kw)
        assert r.status_code == 403, f"no-CSRF {method} {url} -> {r.status_code}"


# ==========================================================================
# 7. ADMIN MONITOR OBSERVABILITY
# ==========================================================================

def test_monitor_observability_authz(w5_client):
    admin = register(w5_client, "w5mon-admin")   # first user -> is_admin
    member = register(w5_client, "w5mon-member")
    url = "/api/admin/monitor/observability"

    _anon(w5_client)
    assert w5_client.get(url).status_code == 401

    assert member.req("GET", url).status_code == 403
    r = admin.req("GET", url)
    assert r.status_code == 200, r.text
    assert {"requests", "totals", "tokens"} <= set(r.json())


# ==========================================================================
# 8. LOGS STREAM (finite duration)
# ==========================================================================

def test_logs_stream_member_finite(w5_client):
    register(w5_client, "w5log-admin")
    member = register(w5_client, "w5log-member")

    _anon(w5_client)
    assert w5_client.get("/api/logs/stream?duration=1").status_code == 401

    r = member.req("GET", "/api/logs/stream?duration=5")
    assert r.status_code == 200, r.text
    assert "text/event-stream" in r.headers.get("content-type", "")
    # finite stream: TestClient only returns after the generator ends
    assert "retry:" in r.text
