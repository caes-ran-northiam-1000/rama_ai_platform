"""Sydney organizations v1 tests (sydney_orgs_v1 flag).

Covers org CRUD, membership roles/guards, cross-org 404 isolation, and
flag-off behavior. Orgs are a membership registry only — no project
sharing wiring exists yet (deferred).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


@pytest.fixture
def orgs_settings(tmp_path):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": {"sydney_orgs_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def orgs_factory(tmp_path, orgs_settings):
    def build():
        return create_app(orgs_settings, frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def orgs_client(orgs_factory):
    with TestClient(orgs_factory()) as c:
        yield c


def _uid(u) -> str:
    return u.data["user_id"]


def _create_org(u, name="Acme"):
    r = u.req("POST", "/api/sydney/orgs", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


def _add(u, org_id, user_id, role="member"):
    return u.req("POST", f"/api/sydney/orgs/{org_id}/members",
                 json={"user_id": user_id, "role": role})


# ---- auth + flag ------------------------------------------------------------

def test_orgs_require_auth(client):
    assert client.get("/api/sydney/orgs").status_code == 401


def test_orgs_flag_off_404(client):
    # default settings: no sydney section -> sydney_orgs_v1 off
    u = register(client, "orguser")
    assert u.req("GET", "/api/sydney/orgs").status_code == 404
    assert u.req("POST", "/api/sydney/orgs", json={"name": "X"}).status_code == 404


def test_orgs_mutation_requires_csrf(orgs_client):
    u = register(orgs_client, "csrfuser")
    orgs_client.cookies.clear()
    orgs_client.cookies.set("rama_session", u.cookie)
    r = orgs_client.post("/api/sydney/orgs", json={"name": "NoCsrf"})
    assert r.status_code == 403


# ---- CRUD --------------------------------------------------------------------

def test_create_and_list_org(orgs_client):
    u = register(orgs_client, "owner1")
    org = _create_org(u, "North Org")
    assert org["name"] == "North Org"
    assert org["org_id"].startswith("org_")
    assert org["my_role"] == "owner"
    assert org["owner_id"] == _uid(u)
    assert org["members"][0]["role"] == "owner"

    r = u.req("GET", "/api/sydney/orgs")
    assert r.status_code == 200
    orgs = r.json()["orgs"]
    assert len(orgs) == 1
    assert orgs[0]["org_id"] == org["org_id"]
    assert orgs[0]["role"] == "owner"


def test_create_org_empty_name_400(orgs_client):
    u = register(orgs_client, "noname")
    r = u.req("POST", "/api/sydney/orgs", json={"name": "   "})
    assert r.status_code == 400


def test_get_org_detail_members(orgs_client):
    owner = register(orgs_client, "detowner")
    member = register(orgs_client, "detmember")
    org = _create_org(owner, "Detail Org")
    oid = org["org_id"]

    r = _add(owner, oid, _uid(member), "member")
    assert r.status_code == 200, r.text

    r = owner.req("GET", f"/api/sydney/orgs/{oid}")
    assert r.status_code == 200
    body = r.json()
    assert body["my_role"] == "owner"
    assert {m["user_id"] for m in body["members"]} == {_uid(owner), _uid(member)}
    roles = {m["user_id"]: m["role"] for m in body["members"]}
    assert roles[_uid(member)] == "member"
    # username enrichment is best-effort but should resolve for real users
    assert any(m.get("username") == "detmember" for m in body["members"])


def test_rename_org(orgs_client):
    u = register(orgs_client, "renamer")
    org = _create_org(u)
    r = u.req("PATCH", f"/api/sydney/orgs/{org['org_id']}", json={"name": "Renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Renamed"


def test_delete_org_owner_only(orgs_client):
    owner = register(orgs_client, "delowner")
    admin = register(orgs_client, "deladmin")
    org = _create_org(owner)
    oid = org["org_id"]
    assert _add(owner, oid, _uid(admin), "admin").status_code == 200

    # admin cannot delete
    r = admin.req("DELETE", f"/api/sydney/orgs/{oid}")
    assert r.status_code == 403
    # owner can
    r = owner.req("DELETE", f"/api/sydney/orgs/{oid}")
    assert r.status_code == 200
    assert r.json()["deleted"] is True
    # gone for everyone
    assert owner.req("GET", f"/api/sydney/orgs/{oid}").status_code == 404
    assert admin.req("GET", "/api/sydney/orgs").json()["orgs"] == []


# ---- membership + role guards -------------------------------------------------

def test_member_cannot_mutate(orgs_client):
    owner = register(orgs_client, "mgmtowner")
    member = register(orgs_client, "mgmtmember")
    outsider = register(orgs_client, "mgmtoutsider")
    org = _create_org(owner)
    oid = org["org_id"]
    assert _add(owner, oid, _uid(member), "member").status_code == 200

    # member can read
    assert member.req("GET", f"/api/sydney/orgs/{oid}").status_code == 200
    # ...but cannot add members, rename, or delete
    r3 = register(orgs_client, "mgmtthird")
    assert _add(member, oid, _uid(r3), "member").status_code == 403
    assert member.req("PATCH", f"/api/sydney/orgs/{oid}",
                      json={"name": "Hax"}).status_code == 403
    assert member.req("DELETE", f"/api/sydney/orgs/{oid}").status_code == 403
    # non-member gets 404 (not 403) on everything
    assert outsider.req("GET", f"/api/sydney/orgs/{oid}").status_code == 404
    assert _add(outsider, oid, _uid(member)).status_code == 404
    assert outsider.req("DELETE", f"/api/sydney/orgs/{oid}").status_code == 404


def test_admin_guards(orgs_client):
    owner = register(orgs_client, "adowner")
    admin = register(orgs_client, "adadmin")
    third = register(orgs_client, "adthird")
    org = _create_org(owner)
    oid = org["org_id"]
    assert _add(owner, oid, _uid(admin), "admin").status_code == 200

    # admin CAN add a plain member and rename
    assert _add(admin, oid, _uid(third), "member").status_code == 200
    assert admin.req("PATCH", f"/api/sydney/orgs/{oid}",
                     json={"name": "AdminRenamed"}).status_code == 200
    # admin CANNOT grant owner role (escalation guard)
    fourth = register(orgs_client, "adfourth")
    r = _add(admin, oid, _uid(fourth), "owner")
    assert r.status_code == 403
    # admin CANNOT remove the owner
    r = admin.req("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(owner)}")
    assert r.status_code == 403
    # owner CAN grant owner role to another user
    assert _add(owner, oid, _uid(fourth), "owner").status_code == 200


def test_add_member_guards(orgs_client):
    owner = register(orgs_client, "dupowner")
    member = register(orgs_client, "dupmember")
    org = _create_org(owner)
    oid = org["org_id"]

    # duplicate add -> 400
    assert _add(owner, oid, _uid(member)).status_code == 200
    r = _add(owner, oid, _uid(member))
    assert r.status_code == 400
    # unknown user -> 404
    r = _add(owner, oid, "usr_doesnotexist")
    assert r.status_code == 404
    # invalid role -> 422 (pydantic)
    r = owner.req("POST", f"/api/sydney/orgs/{oid}/members",
                  json={"user_id": _uid(member), "role": "superuser"})
    assert r.status_code == 422


def test_self_removal_blocked(orgs_client):
    owner = register(orgs_client, "selfowner")
    member = register(orgs_client, "selfmember")
    org = _create_org(owner)
    oid = org["org_id"]
    assert _add(owner, oid, _uid(member), "member").status_code == 200

    # v1: no leave-org — self-removal blocked for members AND owners
    r = member.req("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(member)}")
    assert r.status_code == 400
    r = owner.req("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(owner)}")
    assert r.status_code == 400
    # owner can still remove the member
    r = owner.req("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(member)}")
    assert r.status_code == 200
    assert r.json()["removed"] is True
    # removing a non-member -> 404
    r = owner.req("DELETE", f"/api/sydney/orgs/{oid}/members/{_uid(member)}")
    assert r.status_code == 404


def test_remove_member_cross_org_404(orgs_client):
    owner_a = register(orgs_client, "orgaowner")
    owner_b = register(orgs_client, "orgbowner")
    org_a = _create_org(owner_a, "Org A")
    org_b = _create_org(owner_b, "Org B")

    # owner_b is not a member of org_a: detail + mutations all 404
    assert owner_b.req("GET", f"/api/sydney/orgs/{org_a['org_id']}").status_code == 404
    assert _add(owner_b, org_a["org_id"], _uid(owner_a)).status_code == 404
    r = owner_b.req("DELETE", f"/api/sydney/orgs/{org_a['org_id']}/members/{_uid(owner_a)}")
    assert r.status_code == 404
    assert owner_b.req("PATCH", f"/api/sydney/orgs/{org_a['org_id']}",
                       json={"name": "Hijack"}).status_code == 404
    assert owner_b.req("DELETE", f"/api/sydney/orgs/{org_a['org_id']}").status_code == 404
    # org_b untouched
    assert owner_b.req("GET", f"/api/sydney/orgs/{org_b['org_id']}").status_code == 200


def test_multiple_orgs_per_user(orgs_client):
    u = register(orgs_client, "multi")
    a = _create_org(u, "Org One")
    b = _create_org(u, "Org Two")
    orgs = u.req("GET", "/api/sydney/orgs").json()["orgs"]
    assert {o["org_id"] for o in orgs} == {a["org_id"], b["org_id"]}
    assert all(o["role"] == "owner" for o in orgs)
