"""V5 P2 audit — Lane-5 G1 claim IDOR + G3 context project-scope.

G1: ``/api/v5/claims*`` by-id operations now enforce the same owner scoping
as ``list_claims`` (owner_id match OR admin; cross-owner → 404 so claim
existence never leaks). G3: ``project_id`` on ``/api/v5/context*`` is
caller-declared — the router now verifies project membership against
``sydney_projects.sqlite3`` (owner or org-share member) before the id can
scope context items.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.workspace.services.projects_service import (
    ProjectService,
)


def _settings(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": {"resource_contracts_v1": True,
               "claim_evidence_v1": True,
               "context_memory_v1": True},
        "sydney": {"sydney_orgs_v1": True},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path):
    app = create_app(_settings(tmp_path), frontend_dist=tmp_path / "nodist")
    return TestClient(app)


def _mk_claim(u, text="claim"):
    r = u.req("POST", "/api/v5/claims", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()["claim"]


# --------------------------------------------------------------------- G1

def test_claim_by_id_cross_user_denied(tmp_path):
    """Any authed user could previously read/mutate any claim by id."""
    with _client(tmp_path) as c:
        admin = register(c, "p2admin")   # first user → is_admin
        alice = register(c, "p2alice")
        bob = register(c, "p2bob")
        claim = _mk_claim(alice, "alice's claim")
        cid = claim["claim_id"]

        # alice links evidence so link-scoped routes have something to hit
        r = alice.req("POST", f"/api/v5/claims/{cid}/links", json={
            "evidence_id": "ev-1", "evidence_kind": "passage",
            "relation": "supports"})
        assert r.status_code == 200, r.text
        link_id = r.json()["link"]["link_id"]

        # --- bob: every by-id op on alice's claim → 404 (no existence leak)
        assert bob.req("GET", f"/api/v5/claims/{cid}").status_code == 404
        assert bob.req("GET", f"/api/v5/claims/{cid}/events").status_code == 404
        assert bob.req("GET", f"/api/v5/claims/{cid}/summary").status_code == 404
        assert bob.req("GET", f"/api/v5/claims/{cid}/links").status_code == 404
        assert bob.req("POST", f"/api/v5/claims/{cid}/status",
                       json={"to_status": "supported"}).status_code == 404
        assert bob.req("POST", f"/api/v5/claims/{cid}/links", json={
            "evidence_id": "ev-x", "evidence_kind": "passage",
            "relation": "supports"}).status_code == 404
        assert bob.req("DELETE", f"/api/v5/evidence-links/{link_id}",
                       json={}).status_code == 404

        # reverse lookup must not leak alice's claim to bob
        r = bob.req("GET", "/api/v5/evidence-links?evidence_id=ev-1")
        assert r.status_code == 200
        assert all(x["claim_id"] != cid for x in r.json()["claims"])

        # bob's list view never contained it either (pre-existing behaviour)
        r = bob.req("GET", "/api/v5/claims")
        assert all(x["claim_id"] != cid for x in r.json()["claims"])

        # --- owner still works end-to-end
        assert alice.req("GET", f"/api/v5/claims/{cid}").status_code == 200
        assert alice.req("POST", f"/api/v5/claims/{cid}/status",
                         json={"to_status": "supported"}).status_code == 200

        # --- admin bypass: read + mutate alice's claim
        assert admin.req("GET", f"/api/v5/claims/{cid}").status_code == 200
        assert admin.req("POST", f"/api/v5/claims/{cid}/status",
                         json={"to_status": "contested"}).status_code == 200
        r = admin.req("GET", "/api/v5/evidence-links?evidence_id=ev-1")
        assert any(x["claim_id"] == cid for x in r.json()["claims"])

        # owner can still remove the link
        assert alice.req("DELETE", f"/api/v5/evidence-links/{link_id}",
                         json={}).status_code == 200


def test_claim_reverse_lookup_owner_scoping(tmp_path):
    """Two users cite the same evidence id; each sees only their own claims."""
    with _client(tmp_path) as c:
        register(c, "p2admin2")          # first user → is_admin (not under test)
        alice = register(c, "p2a2")
        bob = register(c, "p2b2")
        ca = _mk_claim(alice, "a")
        cb = _mk_claim(bob, "b")
        for u, cid in ((alice, ca["claim_id"]), (bob, cb["claim_id"])):
            r = u.req("POST", f"/api/v5/claims/{cid}/links", json={
                "evidence_id": "shared-ev", "evidence_kind": "source_record",
                "relation": "contextualizes"})
            assert r.status_code == 200, r.text
        ra = alice.req("GET", "/api/v5/evidence-links?evidence_id=shared-ev")
        ids_a = {x["claim_id"] for x in ra.json()["claims"]}
        assert ca["claim_id"] in ids_a and cb["claim_id"] not in ids_a
        rb = bob.req("GET", "/api/v5/evidence-links?evidence_id=shared-ev")
        ids_b = {x["claim_id"] for x in rb.json()["claims"]}
        assert cb["claim_id"] in ids_b and ca["claim_id"] not in ids_b


# --------------------------------------------------------------------- G3

def _make_project(tmp_path, user_id: str, title="P") -> str:
    """Create a private sydney project owned by ``user_id``."""
    svc = ProjectService(tmp_path / "data" / "sydney_projects.sqlite3")
    try:
        return svc.create_project(user_id, title).project_id
    finally:
        svc._connection.close()  # noqa: SLF001 - test cleanup


def test_context_project_id_membership_enforced(tmp_path):
    """Caller-declared project_id must resolve to a project the caller
    belongs to — otherwise project-scoped items leak across users."""
    with _client(tmp_path) as c:
        alice = register(c, "p2ca")
        bob = register(c, "p2cb")
        pid = _make_project(tmp_path, alice.data["user_id"], "alice-proj")

        # alice plants a project-scoped item
        r = alice.req("POST", "/api/v5/context/items", json={
            "content": "project decision: use sqlite", "kind": "commitment",
            "scope": "project", "project_id": pid})
        assert r.status_code == 201, r.text

        # bob declaring alice's project_id → 404 on every project-scoped route
        assert bob.req("GET", "/api/v5/context/items",
                       params={"project_id": pid}).status_code == 404
        assert bob.req("GET", "/api/v5/context/retrieve",
                       params={"project_id": pid}).status_code == 404
        assert bob.req("POST", "/api/v5/context/items", json={
            "content": "intrusion", "kind": "fact", "scope": "project",
            "project_id": pid}).status_code == 404

        # alice (owner) works
        r = alice.req("GET", "/api/v5/context/retrieve",
                      params={"project_id": pid})
        assert r.status_code == 200
        assert any("sqlite" in i["content"] for i in r.json()["items"])

        # unknown project id → 404 for everyone (existence never leaks)
        assert alice.req("GET", "/api/v5/context/items",
                         params={"project_id": "nope"}).status_code == 404


def test_context_project_id_org_member_allowed(tmp_path):
    """Org-visible project: org members may bind context to it."""
    with _client(tmp_path) as c:
        alice = register(c, "p2oa")
        bob = register(c, "p2ob")
        # alice creates an org and adds bob (any user may own an org)
        r = alice.req("POST", "/api/sydney/orgs", json={"name": "O"})
        assert r.status_code == 200, r.text
        org_id = r.json()["org_id"]
        r = alice.req("POST", f"/api/sydney/orgs/{org_id}/members",
                      json={"user_id": bob.data["user_id"],
                            "role": "member"})
        assert r.status_code == 200, r.text

        svc = ProjectService(tmp_path / "data" / "sydney_projects.sqlite3")
        try:
            proj = svc.create_project(alice.data["user_id"], "shared",
                                      visibility="org", org_id=org_id)
        finally:
            svc._connection.close()  # noqa: SLF001

        # bob is an org member → may scope context to the shared project
        r = bob.req("POST", "/api/v5/context/items", json={
            "content": "shared note", "kind": "fact", "scope": "project",
            "project_id": proj.project_id})
        assert r.status_code == 201, r.text
