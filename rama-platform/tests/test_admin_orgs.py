"""Admin org-oversight tests — GET /api/admin/orgs[/{id}].

Read-only platform-admin oversight of user-managed Sydney orgs: member and
org-shared-project counts on the list, full detail (members + shared
projects) on the detail route. Admin session only (no admin key), matching
the monitor console routes. Not gated by ``sydney_orgs_v1``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register

FLAGS = {"sydney_orgs_v1": True, "sydney_projects_v1": True}


@pytest.fixture
def oversight_factory(tmp_path):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": FLAGS}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    settings = load_settings(tmp_path / "config.json", tmp_path)

    def build():
        return create_app(settings, frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def client(oversight_factory):
    with TestClient(oversight_factory()) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


def _org(u, name="Oversight Org"):
    r = u.req("POST", "/api/sydney/orgs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["org_id"]


LIST_URL = "/api/admin/orgs"


# ---- authz -------------------------------------------------------------------

def test_anonymous_gets_401(client):
    assert client.get(LIST_URL).status_code == 401
    assert client.get(f"{LIST_URL}/org_x").status_code == 401


def test_member_gets_403(client):
    # first registered user bootstraps as admin; second is a plain member
    admin = register(client, "ovsadmin")
    member = register(client, "ovsmember")
    assert admin.data["is_admin"] is True
    assert member.data["is_admin"] is False

    assert member.req("GET", LIST_URL).status_code == 403
    assert member.req("GET", f"{LIST_URL}/org_x").status_code == 403


# ---- list ---------------------------------------------------------------------

def test_admin_lists_orgs_with_counts(client):
    admin = register(client, "ovladmin")
    member = register(client, "ovlmember")
    org_id = _org(admin)
    r = admin.req("POST", f"/api/sydney/orgs/{org_id}/members",
                  json={"user_id": _uid(member), "role": "member"})
    assert r.status_code == 200, r.text
    # one org-visible project owned by the admin
    r = admin.req("POST", "/api/sydney/workspace/projects",
                  json={"title": "Shared Plan", "org_id": org_id})
    assert r.status_code == 200, r.text

    r = admin.req("GET", LIST_URL)
    assert r.status_code == 200, r.text
    orgs = r.json()["orgs"]
    assert len(orgs) == 1
    org = orgs[0]
    assert org["org_id"] == org_id
    assert org["name"] == "Oversight Org"
    assert org["owner_id"] == _uid(admin)
    assert org["member_count"] == 2
    assert org["project_count"] == 1
    assert org["created_at"]


def test_list_empty(client):
    admin = register(client, "ovempty")
    r = admin.req("GET", LIST_URL)
    assert r.status_code == 200
    assert r.json() == {"orgs": []}


# ---- detail ---------------------------------------------------------------------

def test_admin_org_detail(client):
    admin = register(client, "ovdadmin")
    member = register(client, "ovdmember")
    org_id = _org(admin, "Detail Org")
    admin.req("POST", f"/api/sydney/orgs/{org_id}/members",
              json={"user_id": _uid(member), "role": "admin"})
    r = admin.req("POST", "/api/sydney/workspace/projects",
                  json={"title": "Shared", "org_id": org_id})
    assert r.status_code == 200, r.text
    project_id = r.json()["project_id"]

    r = admin.req("GET", f"{LIST_URL}/{org_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["org_id"] == org_id
    assert body["name"] == "Detail Org"
    assert body["member_count"] == 2
    assert body["project_count"] == 1

    members = {m["user_id"]: m for m in body["members"]}
    assert set(members) == {_uid(admin), _uid(member)}
    assert members[_uid(member)]["role"] == "admin"
    assert members[_uid(admin)]["role"] == "owner"
    # username enrichment is best-effort but resolves for real users
    assert any(m.get("username") == "ovdmember" for m in body["members"])

    projects = body["projects"]
    assert len(projects) == 1
    assert projects[0]["project_id"] == project_id
    assert projects[0]["visibility"] == "org"
    assert projects[0]["org_id"] == org_id


def test_admin_org_detail_missing_404(client):
    admin = register(client, "ov404")
    r = admin.req("GET", f"{LIST_URL}/org_doesnotexist")
    assert r.status_code == 404


def test_admin_sees_orgs_created_by_others(client):
    """Oversight is platform-wide: an admin who is not a member still sees
    orgs owned by regular users (member_count/project_count included)."""
    admin = register(client, "ovxadmin")
    owner = register(client, "ovxowner")
    org_id = _org(owner, "User Org")
    # owner shares one project to the org
    r = owner.req("POST", "/api/sydney/workspace/projects",
                  json={"title": "User Shared", "org_id": org_id})
    assert r.status_code == 200, r.text

    r = admin.req("GET", f"{LIST_URL}/{org_id}")
    assert r.status_code == 200, r.text
    assert r.json()["owner_id"] == _uid(owner)
    assert r.json()["member_count"] == 1
    assert r.json()["project_count"] == 1
