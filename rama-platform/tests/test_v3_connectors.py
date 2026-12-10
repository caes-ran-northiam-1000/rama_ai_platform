"""Tests for the /api/v3/knowledge/connectors registry.

Covers CRUD, catalog validation, path-traversal rejection, authz
(anonymous / non-admin / CSRF), the cheap ``test`` probe, and JSON-store
persistence. No crawl/sync is exercised — registration only.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import PASSWORD, register


def make_settings(tmp_path: Path):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, frontend_dist=tmp_path / "nodist")) as client:
        admin = register(client, "admin")   # first user -> is_admin
        member = register(client, "member")
        yield client, admin, member, settings


def _create(user, key="local_folder", config=None, name="", enabled=True):
    return user.req("POST", "/api/v3/knowledge/connectors",
                    json={"connector_key": key, "name": name,
                          "config": config if config is not None else {"path": "connectors-src"},
                          "enabled": enabled})


# ---------------------------------------------------------------- catalog ---
def test_list_returns_catalog_and_empty_store(env):
    client, admin, member, _ = env
    r = member.req("GET", "/api/v3/knowledge/connectors")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connectors"] == []
    keys = {t["key"]: t for t in body["types"]}
    assert {"local_folder", "http_url", "webhook_out"} <= set(keys)
    assert keys["webhook_out"]["status"] == "disabled"
    assert keys["local_folder"]["config_schema"]["required"] == ["path"]


# -------------------------------------------------------------------- CRUD ---
def test_crud_local_folder(env, tmp_path):
    client, admin, member, settings = env
    src = settings.data_root / "connectors-src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "doc.txt").write_text("hello")

    r = _create(admin, config={"path": "connectors-src", "recursive": False}, name="My folder")
    assert r.status_code == 201, r.text
    conn = r.json()
    assert conn["connector_key"] == "local_folder"
    assert conn["type"] == "filesystem"
    assert conn["enabled"] is True
    assert conn["config"]["path"] == str(src.resolve())
    cid = conn["id"]
    assert cid.startswith("conn_")

    # listed for any verified user
    r = member.req("GET", "/api/v3/knowledge/connectors")
    assert [c["id"] for c in r.json()["connectors"]] == [cid]

    r = member.req("GET", f"/api/v3/knowledge/connectors/{cid}")
    assert r.status_code == 200 and r.json()["name"] == "My folder"

    r = admin.req("PATCH", f"/api/v3/knowledge/connectors/{cid}",
                  json={"enabled": False, "name": "Renamed"})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False and r.json()["name"] == "Renamed"

    # config change invalidates stale last_test
    admin.req("POST", f"/api/v3/knowledge/connectors/{cid}/test")
    r = admin.req("PATCH", f"/api/v3/knowledge/connectors/{cid}",
                  json={"config": {"path": "connectors-src"}})
    assert r.json()["last_test"] is None

    r = admin.req("DELETE", f"/api/v3/knowledge/connectors/{cid}")
    assert r.status_code == 200
    assert member.req("GET", f"/api/v3/knowledge/connectors/{cid}").status_code == 404
    assert admin.req("DELETE", f"/api/v3/knowledge/connectors/{cid}").status_code == 404


def test_store_persists_to_json(env):
    client, admin, member, settings = env
    _create(admin, config={"path": "persist-src"})
    path = settings.data_root / "connectors.json"
    assert path.is_file()
    data = json.loads(path.read_text())
    assert len(data["connectors"]) == 1
    assert data["connectors"][0]["connector_key"] == "local_folder"


# ------------------------------------------------------- validation / safety ---
def test_path_traversal_and_absolute_escape_rejected(env):
    client, admin, member, settings = env
    for bad in ("../outside", "../../etc", "/etc", "/tmp",
                str(settings.project_root / ".." / "escape")):
        r = _create(admin, config={"path": bad})
        assert r.status_code == 400, (bad, r.text)
        assert "data root" in r.json()["detail"] or "knowledge path" in r.json()["detail"]


def test_missing_and_unknown_config_rejected(env):
    client, admin, member, _ = env
    assert _create(admin, config={}).status_code == 400
    assert _create(admin, config={"path": "x", "bogus": 1}).status_code == 400
    r = _create(admin, key="does_not_exist", config={})
    assert r.status_code == 400


def test_disabled_placeholder_cannot_be_created(env):
    client, admin, member, _ = env
    r = _create(admin, key="webhook_out", config={"url": "https://example.com/hook"})
    assert r.status_code == 400
    assert "disabled" in r.json()["detail"]


def test_http_url_validation(env):
    client, admin, member, _ = env
    assert _create(admin, key="http_url", config={"url": "file:///etc/passwd"}).status_code == 400
    assert _create(admin, key="http_url", config={"url": "ftp://x"}).status_code == 400
    assert _create(admin, key="http_url", config={"url": "notaurl"}).status_code == 400
    r = _create(admin, key="http_url", config={"url": "https://example.com/doc.pdf"})
    assert r.status_code == 201, r.text
    assert r.json()["type"] == "url"


# -------------------------------------------------------------------- test ---
def test_probe_local_folder(env):
    client, admin, member, settings = env
    src = settings.data_root / "probe-src"
    src.mkdir(parents=True, exist_ok=True)
    cid = _create(admin, config={"path": "probe-src"}).json()["id"]

    r = admin.req("POST", f"/api/v3/knowledge/connectors/{cid}/test")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert r.json()["connector"]["last_test"]["ok"] is True

    # member may also run the cheap probe
    assert member.req("POST", f"/api/v3/knowledge/connectors/{cid}/test").status_code == 200


def test_probe_missing_path_reports_failure(env):
    client, admin, member, settings = env
    cid = _create(admin, config={"path": "does-not-exist-yet"}).json()["id"]
    r = admin.req("POST", f"/api/v3/knowledge/connectors/{cid}/test")
    assert r.json()["ok"] is False
    assert "does not exist" in r.json()["detail"]


class _OkHandler(BaseHTTPRequestHandler):
    def do_HEAD(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):  # silence
        pass


def test_probe_http_url_reachable(env):
    client, admin, member, _ = env
    server = HTTPServer(("127.0.0.1", 0), _OkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/doc.pdf"
        cid = _create(admin, key="http_url", config={"url": url}).json()["id"]
        r = admin.req("POST", f"/api/v3/knowledge/connectors/{cid}/test")
        assert r.status_code == 200, r.text
        # SSRF-hardened fetch path blocks loopback/private targets outright;
        # the probe must report that honestly rather than "unreachable".
        body = r.json()
        assert body["ok"] is False
        assert "blocked" in str(body.get("detail", "")).lower()
    finally:
        server.shutdown()
        thread.join(timeout=5)


# ------------------------------------------------------------------ authz ---
def test_anonymous_denied(env):
    client, admin, member, _ = env
    client.cookies.clear()
    assert client.get("/api/v3/knowledge/connectors").status_code == 401
    assert client.post("/api/v3/knowledge/connectors", json={}).status_code == 401


def test_non_admin_cannot_mutate(env):
    client, admin, member, settings = env
    src = settings.data_root / "authz-src"
    src.mkdir(parents=True, exist_ok=True)
    cid = _create(admin, config={"path": "authz-src"}).json()["id"]

    assert _create(member).status_code == 403
    assert member.req("PATCH", f"/api/v3/knowledge/connectors/{cid}",
                      json={"enabled": False}).status_code == 403
    assert member.req("DELETE", f"/api/v3/knowledge/connectors/{cid}").status_code == 403
    # reads stay open to verified members
    assert member.req("GET", "/api/v3/knowledge/connectors").status_code == 200


def test_csrf_required_on_mutations(env):
    client, admin, member, settings = env
    src = settings.data_root / "csrf-src"
    src.mkdir(parents=True, exist_ok=True)
    # member.req always sends CSRF; hit the endpoint without the header
    client.cookies.clear()
    client.cookies.set("rama_session", member.cookie)
    r = client.post("/api/v3/knowledge/connectors",
                    json={"connector_key": "local_folder", "config": {"path": "csrf-src"}})
    assert r.status_code == 403  # CSRF checked before admin check

    # admin without CSRF header also rejected
    client.cookies.clear()
    client.cookies.set("rama_session", admin.cookie)
    r = client.post("/api/v3/knowledge/connectors",
                    json={"connector_key": "local_folder", "config": {"path": "csrf-src"}})
    assert r.status_code == 403
