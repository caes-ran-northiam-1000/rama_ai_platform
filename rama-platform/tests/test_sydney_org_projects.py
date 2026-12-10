"""Sydney org-shared projects v1 tests (sydney_orgs_v1 + sydney_projects_v1).

Covers: create-with-org_id validation, member read access (project, notes,
docs list, stats, ask), write role matrix (member 403 / org admin+owner OK),
non-member 404 isolation, ``?scope=`` list filter, ``GET /orgs/{id}/projects``,
and flag-off behavior. Private projects remain strictly owner-scoped.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


SHARED_FLAGS = {
    "sydney_orgs_v1": True,
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
}


def make_settings(tmp_path: Path, sydney: dict):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": sydney}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def shared_factory(tmp_path):
    def build(sydney=None):
        return create_app(make_settings(tmp_path, sydney or SHARED_FLAGS),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def client(shared_factory):
    with TestClient(shared_factory()) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


def _org(u, name="Acme"):
    r = u.req("POST", "/api/sydney/orgs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["org_id"]


def _add(owner, org_id, user, role="member"):
    r = owner.req("POST", f"/api/sydney/orgs/{org_id}/members",
                  json={"user_id": _uid(user), "role": role})
    assert r.status_code == 200, r.text


def _project(u, title="Shared", org_id=None):
    body = {"title": title}
    if org_id:
        body["org_id"] = org_id
    r = u.req("POST", "/api/sydney/workspace/projects", json=body)
    assert r.status_code == 200, r.text
    return r.json()


BASE = "/api/sydney/workspace/projects"


# ---- create + validation -----------------------------------------------------

def test_create_org_project(client):
    owner = register(client, "showner")
    member = register(client, "shmember")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")

    proj = _project(owner, "Org Plan", org_id=org_id)
    assert proj["visibility"] == "org"
    assert proj["org_id"] == org_id
    assert proj["user_id"] == _uid(owner)

    # default create stays private
    priv = _project(owner, "Private")
    assert priv["visibility"] == "private"
    assert priv["org_id"] is None


def test_create_org_project_requires_membership(client):
    owner = register(client, "memowner")
    outsider = register(client, "memoutsider")
    org_id = _org(owner)

    # non-member cannot share to the org (404 — org existence not leaked)
    r = outsider.req("POST", BASE, json={"title": "X", "org_id": org_id})
    assert r.status_code == 404
    # nonexistent org also 404
    r = owner.req("POST", BASE, json={"title": "X", "org_id": "org_nope"})
    assert r.status_code == 404
    # visibility='org' without org_id -> 400
    r = owner.req("POST", BASE, json={"title": "X", "visibility": "org"})
    assert r.status_code == 400


def test_private_project_not_shared(client):
    owner = register(client, "privowner")
    member = register(client, "privmember")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")

    proj = _project(owner, "Secret", org_id=None)  # private
    r = member.req("GET", f"{BASE}/{proj['project_id']}")
    assert r.status_code == 404
    r = member.req("GET", f"{BASE}/{proj['project_id']}/notes")
    assert r.status_code == 404


# ---- read access ---------------------------------------------------------------

def _shared_project(client):
    owner = register(client, "rdowner")
    member = register(client, "rdmember")
    admin = register(client, "rdadmin")
    outsider = register(client, "rdoutsider")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")
    _add(owner, org_id, admin, "admin")
    proj = _project(owner, "Shared Doc", org_id=org_id)
    pid = proj["project_id"]
    # owner uploads a document so members have content to read
    up = owner.req("POST", f"{BASE}/{pid}/documents",
                   files={"file": ("notes.txt", b"shared content")})
    assert up.status_code == 200, up.text
    return owner, member, admin, outsider, org_id, pid


def test_member_reads_shared_project(client):
    owner, member, admin, outsider, org_id, pid = _shared_project(client)

    r = member.req("GET", f"{BASE}/{pid}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["visibility"] == "org"
    assert body["org_id"] == org_id
    assert len(body["documents"]) == 1  # owner's doc visible in project scope

    r = member.req("GET", f"{BASE}/{pid}/notes")
    assert r.status_code == 200
    r = member.req("GET", f"{BASE}/{pid}/stats")
    assert r.status_code == 200
    assert r.json()["document_count"] == 1


def test_member_can_ask(client):
    owner, member, admin, outsider, org_id, pid = _shared_project(client)
    r = member.req("POST", f"{BASE}/{pid}/ask",
                   json={"question": "what is this?"})
    assert r.status_code == 200, r.text


def test_nonmember_gets_404_everywhere(client):
    owner, member, admin, outsider, org_id, pid = _shared_project(client)

    for method, url, kw in [
        ("GET", f"{BASE}/{pid}", {}),
        ("GET", f"{BASE}/{pid}/notes", {}),
        ("GET", f"{BASE}/{pid}/stats", {}),
        ("GET", f"{BASE}/{pid}/activity", {}),
        ("PUT", f"{BASE}/{pid}/notes", {"json": {"notes": "x"}}),
        ("PATCH", f"{BASE}/{pid}", {"json": {"title": "hax"}}),
        ("POST", f"{BASE}/{pid}/ask", {"json": {"question": "hi"}}),
        ("POST", f"{BASE}/{pid}/documents",
         {"files": {"file": ("x.txt", b"data")}}),
    ]:
        r = outsider.req(method, url, **kw)
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}"


# ---- write role matrix -----------------------------------------------------------

def test_write_role_matrix(client):
    owner, member, admin, outsider, org_id, pid = _shared_project(client)

    # plain member: reads OK, writes 403
    assert member.req("GET", f"{BASE}/{pid}").status_code == 200
    r = member.req("PUT", f"{BASE}/{pid}/notes", json={"notes": "member note"})
    assert r.status_code == 403
    r = member.req("PATCH", f"{BASE}/{pid}", json={"title": "member edit"})
    assert r.status_code == 403
    r = member.req("POST", f"{BASE}/{pid}/documents",
                   files={"file": ("m.txt", b"member upload")})
    assert r.status_code == 403

    # org admin: writes OK (notes + title + upload)
    r = admin.req("PUT", f"{BASE}/{pid}/notes", json={"notes": "admin note"})
    assert r.status_code == 200, r.text
    r = admin.req("PATCH", f"{BASE}/{pid}", json={"title": "Admin Edit"})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Admin Edit"
    r = admin.req("POST", f"{BASE}/{pid}/documents",
                  files={"file": ("a.txt", b"admin upload")})
    assert r.status_code == 200, r.text

    # owner still full access
    r = owner.req("PUT", f"{BASE}/{pid}/notes", json={"notes": "owner note"})
    assert r.status_code == 200

    # notes persist on the shared project row
    r = member.req("GET", f"{BASE}/{pid}/notes")
    assert r.json()["notes"] == "owner note"


def test_delete_stays_owner_only(client):
    owner, member, admin, outsider, org_id, pid = _shared_project(client)
    # even org admins cannot delete another user's project (404)
    assert admin.req("DELETE", f"{BASE}/{pid}").status_code == 404
    assert member.req("DELETE", f"{BASE}/{pid}").status_code == 404
    assert owner.req("DELETE", f"{BASE}/{pid}").status_code == 200


# ---- list scope filter -----------------------------------------------------------

def test_list_projects_scope(client):
    owner = register(client, "scowner")
    member = register(client, "scmember")
    outsider = register(client, "scoutsider")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")

    shared = _project(owner, "Shared", org_id=org_id)
    private = _project(owner, "Private Mine")
    _project(member, "Member Private")

    def ids(u, scope):
        r = u.req("GET", BASE, params={"scope": scope})
        assert r.status_code == 200, r.text
        return {p["project_id"] for p in r.json()["projects"]}

    # owner: mine = both own projects; org/all include the shared one
    assert ids(owner, "mine") == {shared["project_id"], private["project_id"]}
    assert shared["project_id"] in ids(owner, "org")
    assert shared["project_id"] in ids(owner, "all")

    # member: mine = own only; org/all see the shared project
    assert shared["project_id"] not in ids(member, "mine")
    assert shared["project_id"] in ids(member, "org")
    assert shared["project_id"] in ids(member, "all")

    # outsider: nothing
    assert ids(outsider, "org") == set()
    assert shared["project_id"] not in ids(outsider, "all")

    # invalid scope -> 400
    r = member.req("GET", BASE, params={"scope": "bogus"})
    assert r.status_code == 400


def test_scope_requires_orgs_flag(shared_factory):
    flags = {"sydney_projects_v1": True, "sydney_documents_v1": True}
    with TestClient(shared_factory(flags)) as c:
        u = register(c, "noflag")
        r = u.req("GET", BASE, params={"scope": "org"})
        assert r.status_code == 404
        r = u.req("GET", BASE, params={"scope": "all"})
        assert r.status_code == 404
        # default scope still works
        assert u.req("GET", BASE).status_code == 200


# ---- orgs router listing ---------------------------------------------------------

def test_org_projects_endpoint(client):
    owner = register(client, "opowner")
    member = register(client, "opmember")
    outsider = register(client, "opoutsider")
    org_id = _org(owner)
    _add(owner, org_id, member, "member")

    shared = _project(owner, "In Org", org_id=org_id)
    _project(owner, "Not Shared")  # private — must not appear

    r = member.req("GET", f"/api/sydney/orgs/{org_id}/projects")
    assert r.status_code == 200, r.text
    pids = {p["project_id"] for p in r.json()["projects"]}
    assert pids == {shared["project_id"]}

    # owner sees it too; outsider 404
    r = owner.req("GET", f"/api/sydney/orgs/{org_id}/projects")
    assert r.status_code == 200
    assert outsider.req("GET", f"/api/sydney/orgs/{org_id}/projects").status_code == 404


def test_org_projects_endpoint_flag_off(shared_factory):
    flags = {"sydney_projects_v1": True}
    with TestClient(shared_factory(flags)) as c:
        u = register(c, "orgoff")
        assert u.req("GET", "/api/sydney/orgs").status_code == 404
        assert u.req("GET", "/api/sydney/orgs/org_x/projects").status_code == 404


# ---- cross-org isolation ---------------------------------------------------------

def test_cross_org_isolation(client):
    owner_a = register(client, "xaowner")
    owner_b = register(client, "xbowner")
    member_b = register(client, "xbmember")
    org_a = _org(owner_a, "Org A")
    org_b = _org(owner_b, "Org B")
    _add(owner_b, org_b, member_b, "member")

    proj_a = _project(owner_a, "A Secret", org_id=org_a)

    # member of org B cannot see org A's project
    r = member_b.req("GET", f"{BASE}/{proj_a['project_id']}")
    assert r.status_code == 404
    r = member_b.req("GET", f"/api/sydney/orgs/{org_a}/projects")
    assert r.status_code == 404
    # member_b CAN see org B's (empty) listing
    r = member_b.req("GET", f"/api/sydney/orgs/{org_b}/projects")
    assert r.status_code == 200
    assert r.json()["projects"] == []
