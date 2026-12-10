"""v3 contract / authorization / idempotency matrix for the Sydney overlay.

Complements test_sydney_unified.py (feature behaviour) with:

* response-schema contract assertions for the key endpoints,
* an authorization matrix (anonymous -> 401, cross-user -> 404 not 403,
  CSRF-missing mutation -> 403, API-key bearer principals),
* idempotency checks (job enqueue dedupe, store migration reopen).

Runtime is kept low by reusing one app+client per test and the echo model.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register, sse_events


ALL_SYDNEY_FLAGS = {
    "sydney_projects_v1": True,
    "sydney_documents_v1": True,
    "sydney_summaries_v1": True,
    "sydney_treaty_analysis_v1": True,
    "sydney_export_v1": True,
    "sydney_project_refs_v1": True,
    "sydney_project_instructions_v1": True,
    "sydney_conflict_pins_v1": True,
    "sydney_doc_freshness_v1": True,
    "sydney_jobs_v1": True,
    "sydney_rag_v1": True,
}


def make_sydney_settings(tmp_path: Path, flags: dict | None = None):
    cfg = {"paths": {"users_store": "users", "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "sydney": dict(ALL_SYDNEY_FLAGS if flags is None else flags)}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


@pytest.fixture
def syd_factory(tmp_path):
    def build(flags: dict | None = None):
        return create_app(make_sydney_settings(tmp_path, flags),
                          frontend_dist=tmp_path / "nodist")
    return build


@pytest.fixture
def syd_client(syd_factory):
    with TestClient(syd_factory()) as c:
        yield c


# ---- helpers ---------------------------------------------------------------

def _project(u, title="Proj"):
    r = u.req("POST", "/api/sydney/workspace/projects", json={"title": title})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _upload_doc(u, project_id, text="contract matrix document"):
    r = u.req("POST", f"/api/sydney/workspace/projects/{project_id}/documents",
              files={"file": ("doc.txt", text.encode())})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


def _conv(u, question="hello there"):
    """Create a real conversation via chat stream; return (conv_id, events)."""
    r = u.req("POST", "/api/chat/stream", json={"question": question})
    assert r.status_code == 200, r.text
    events = sse_events(r.text)
    return events[-1]["conversation_id"], events


def _anon(client: TestClient):
    """Strip session state so the next request is unauthenticated."""
    client.cookies.clear()


def _session_only(u, method, url, **kw):
    """Session cookie WITHOUT X-CSRF-Token (CSRF-missing mutation probe)."""
    u.client.cookies.clear()
    u.client.cookies.set("rama_session", u.cookie)
    return u.client.request(method, url, **kw)


# ==========================================================================
# 1. CONTRACT TESTS — response schemas
# ==========================================================================

def test_config_contract(syd_client):
    # public endpoint: no auth required, no secrets
    _anon(syd_client)
    r = syd_client.get("/api/sydney/config")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "sydney-1"
    flags = body["flags"]
    assert isinstance(flags, dict) and flags
    assert all(isinstance(v, bool) for v in flags.values())
    for key in ("sydney_projects_v1", "sydney_documents_v1", "sydney_export_v1",
                "sydney_jobs_v1", "sydney_project_refs_v1"):
        assert flags[key] is True


def test_projects_list_and_detail_contract(syd_client):
    alice = register(syd_client, "alice")
    pid = _project(alice, "Contract")
    _project(alice, "Second")

    r = alice.req("GET", "/api/sydney/workspace/projects")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"projects"}
    assert len(body["projects"]) == 2
    for p in body["projects"]:
        assert {"project_id", "user_id", "title", "description",
                "created_at", "updated_at", "archived"} <= set(p)
        assert p["user_id"] == alice.data["user_id"]

    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}")
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["project_id"] == pid
    assert detail["title"] == "Contract"
    assert isinstance(detail["chats"], list) and isinstance(detail["documents"], list)


def test_conversation_tree_contract(syd_client):
    alice = register(syd_client, "alice")
    conv_id, _ = _conv(alice, "tree contract probe")

    r = alice.req("GET", f"/api/conversations/{conv_id}?tree=1")
    assert r.status_code == 200, r.text
    conv = r.json()
    assert conv["id"] == conv_id
    assert isinstance(conv["messages"], list) and conv["messages"]
    for m in conv["messages"]:
        # schema_v2 turn-tree fields
        assert {"id", "parent_id", "role", "text"} <= set(m), m
        assert m["schema_v"] == 2
        assert m["id"].startswith("msg_")
    # parent chain is consistent: every non-root parent_id resolves
    ids = {m["id"] for m in conv["messages"]}
    for m in conv["messages"]:
        if m["parent_id"] is not None:
            assert m["parent_id"] in ids


def test_export_contract(syd_client):
    alice = register(syd_client, "alice")
    conv_id, _ = _conv(alice, "export contract")

    r = alice.req("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
                  json={"format": "md"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert {"name", "url", "format", "bytes", "path"} <= set(body)
    assert body["format"] == "md"
    assert body["name"].endswith(".md")
    assert body["url"].startswith("/api/sydney/workspace/exports/")
    assert body["bytes"] > 0

    # downloadable through the returned url
    r2 = alice.req("GET", body["url"])
    assert r2.status_code == 200
    assert len(r2.content) == body["bytes"]
    assert r2.content.startswith(b"#") or b"export contract" in r2.content

    # exports listing reflects the file
    r3 = alice.req("GET", "/api/sydney/workspace/exports")
    assert r3.status_code == 200
    assert any(e["name"] == body["name"] for e in r3.json()["exports"])


def test_document_status_contract(syd_client):
    alice = register(syd_client, "alice")
    pid = _project(alice)
    did = _upload_doc(alice, pid)

    r = alice.req("GET", f"/api/sydney/workspace/documents/{did}/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert {"document_id", "status", "stage", "progress", "error",
            "knowledge_document_id", "version"} <= set(body)
    assert body["document_id"] == did
    assert body["stage"] in {"uploaded", "parsing", "parsed", "indexing",
                             "indexed", "failed"}
    assert 0.0 <= body["progress"] <= 1.0


def test_project_collections_contract(syd_client):
    alice = register(syd_client, "alice")
    pid = _project(alice)

    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/collections")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"collection_ids", "hidden"}
    assert body == {"collection_ids": [], "hidden": 0}
    assert isinstance(body["collection_ids"], list)
    assert isinstance(body["hidden"], int)


# ==========================================================================
# 2. AUTHZ MATRIX
# ==========================================================================

def test_anonymous_denied_matrix(syd_client):
    """Every protected endpoint -> 401 without a session (or bearer key)."""
    alice = register(syd_client, "alice")
    pid = _project(alice)
    did = _upload_doc(alice, pid)
    conv_id, _ = _conv(alice)

    # public exceptions stay public
    _anon(syd_client)
    assert syd_client.get("/api/sydney/config").status_code == 200
    assert syd_client.get("/api/sydney/health").status_code == 200

    cases = [
        ("GET", "/api/sydney/workspace/projects", {}),
        ("POST", "/api/sydney/workspace/projects", {"json": {"title": "x"}}),
        ("GET", f"/api/sydney/workspace/projects/{pid}", {}),
        ("PATCH", f"/api/sydney/workspace/projects/{pid}", {"json": {"title": "x"}}),
        ("DELETE", f"/api/sydney/workspace/projects/{pid}", {}),
        ("GET", f"/api/sydney/workspace/projects/{pid}/collections", {}),
        ("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
         {"json": {"collection_ids": []}}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/documents",
         {"files": {"file": ("d.txt", b"data")}}),
        ("GET", f"/api/sydney/workspace/documents/{did}/status", {}),
        ("DELETE", f"/api/sydney/workspace/documents/{did}", {}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/chats",
         {"json": {"chat_id": conv_id}}),
        ("POST", f"/api/sydney/workspace/chats/{conv_id}/fork",
         {"json": {"upto_message_id": "msg_x"}}),
        ("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
         {"json": {"format": "md"}}),
        ("GET", "/api/sydney/workspace/exports", {}),
        ("GET", "/api/sydney/workspace/exports/anything.md", {}),
        ("GET", "/api/sydney/jobs", {}),
        ("POST", "/api/sydney/jobs",
         {"json": {"kind": "sydney.export_user_data", "payload": {}}}),
        ("POST", "/api/sydney/jobs/some-job/cancel", {}),
        ("GET", f"/api/conversations/{conv_id}?tree=1", {}),
        ("GET", "/api/conversations", {}),
    ]
    for method, url, kw in cases:
        r = syd_client.request(method, url, **kw)
        assert r.status_code == 401, f"anon {method} {url} -> {r.status_code}"


def test_cross_user_project_denied(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice, "AliceOnly")

    for method, url, kw in [
        ("GET", f"/api/sydney/workspace/projects/{pid}", {}),
        ("PATCH", f"/api/sydney/workspace/projects/{pid}", {"json": {"title": "hijack"}}),
        ("DELETE", f"/api/sydney/workspace/projects/{pid}", {}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/archive",
         {"json": {"archived": True}}),
        ("GET", f"/api/sydney/workspace/projects/{pid}/stats", {}),
        ("GET", f"/api/sydney/workspace/projects/{pid}/notes", {}),
        ("PUT", f"/api/sydney/workspace/projects/{pid}/notes", {"json": {"notes": "x"}}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/ask",
         {"json": {"question": "hi"}}),
        ("POST", f"/api/sydney/workspace/projects/{pid}/export", {}),
    ]:
        r = bob.req(method, url, **kw)
        assert r.status_code == 404, f"bob {method} {url} -> {r.status_code}"

    # bob's own project list does not leak alice's project
    r = bob.req("GET", "/api/sydney/workspace/projects")
    assert all(p["project_id"] != pid for p in r.json()["projects"])


def test_cross_user_document_denied(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice)
    did = _upload_doc(alice, pid)

    # status + delete are owner-scoped -> 404 (no existence leak)
    assert bob.req("GET", f"/api/sydney/workspace/documents/{did}/status").status_code == 404
    assert bob.req("DELETE", f"/api/sydney/workspace/documents/{did}").status_code == 404
    # upload into alice's project -> project lookup fails first -> 404
    r = bob.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                files={"file": ("evil.txt", b"evil")})
    assert r.status_code == 404

    # FIXED: foreign documents now 404 consistently (was 403 leak)
    # document first and map PermissionError -> 403, leaking existence.
    assert bob.req("GET", f"/api/sydney/workspace/documents/{did}").status_code == 404
    assert bob.req("POST", f"/api/sydney/workspace/projects/{pid}/documents/{did}/index"
                   ).status_code == 404
    assert bob.req("GET", f"/api/sydney/workspace/documents/{did}/chunks"
                   ).status_code == 404


def test_cross_user_chat_denied(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    alice_pid = _project(alice)
    conv_id, _ = _conv(alice, "alice private chat")
    alice.req("POST", f"/api/sydney/workspace/projects/{alice_pid}/chats",
              json={"chat_id": conv_id})

    # bob cannot read alice's conversation at all
    assert bob.req("GET", f"/api/conversations/{conv_id}?tree=1").status_code == 404
    assert bob.req("DELETE", f"/api/conversations/{conv_id}").status_code == 404
    # project lookup is user-scoped -> 404
    assert bob.req("GET", f"/api/sydney/workspace/chats/{conv_id}/project").status_code == 404
    # fork + export load the conversation as bob -> 404
    assert bob.req("POST", f"/api/sydney/workspace/chats/{conv_id}/fork",
                   json={"upto_message_id": "msg_x"}).status_code == 404
    assert bob.req("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
                   json={"format": "md"}).status_code == 404
    # bob cannot link chats into alice's project
    bob_conv, _ = _conv(bob, "bob chat")
    assert bob.req("POST", f"/api/sydney/workspace/projects/{alice_pid}/chats",
                   json={"chat_id": bob_conv}).status_code == 404

    # FIXED: add_chat now verifies conversation ownership -> foreign chat 404s.
    bob_pid = _project(bob, "BobProj")
    r = bob.req("POST", f"/api/sydney/workspace/projects/{bob_pid}/chats",
                json={"chat_id": conv_id})
    assert r.status_code == 404, r.text


def test_cross_user_collections_refs_denied(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice)

    assert bob.req("GET", f"/api/sydney/workspace/projects/{pid}/collections"
                   ).status_code == 404
    assert bob.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                   json={"collection_ids": []}).status_code == 404


def test_cross_user_export_download_denied(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    conv_id, _ = _conv(alice, "export me please")
    r = alice.req("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
                  json={"format": "md"})
    name = r.json()["name"]

    # export files live under the owner's dir; bob gets 404 (Path(name).name
    # also blocks traversal)
    assert bob.req("GET", f"/api/sydney/workspace/exports/{name}").status_code == 404
    assert bob.req("GET", "/api/sydney/workspace/exports").json()["exports"] == []
    # path traversal attempt is neutralized by basename handling
    assert bob.req("GET", "/api/sydney/workspace/exports/..%2F..%2Fetc").status_code in (404, 422)
    # alice still downloads fine
    assert alice.req("GET", f"/api/sydney/workspace/exports/{name}").status_code == 200


def test_member_cannot_use_jobs_api(syd_client):
    admin = register(syd_client, "admin")   # first user -> is_admin
    bob = register(syd_client, "bob")

    for method, url, kw in [
        ("GET", "/api/sydney/jobs", {}),
        ("POST", "/api/sydney/jobs",
         {"json": {"kind": "sydney.export_user_data",
                   "payload": {"user_id": "x", "export_path": "/tmp/x.json"}}}),
        ("POST", "/api/sydney/jobs/whatever/cancel", {}),
    ]:
        r = bob.req(method, url, **kw)
        assert r.status_code == 403, f"bob {method} {url} -> {r.status_code}"

    # sanity: admin can list
    assert admin.req("GET", "/api/sydney/jobs").status_code == 200


def test_csrf_required_on_mutations(syd_client):
    """Session cookie without X-CSRF-Token -> 403 on every mutation class."""
    admin = register(syd_client, "admin")   # first user -> is_admin (jobs cases)
    alice = register(syd_client, "alice")
    pid = _project(alice)
    did = _upload_doc(alice, pid)
    conv_id, _ = _conv(alice)

    cases = [
        (alice, "POST", "/api/sydney/workspace/projects", {"json": {"title": "x"}}),
        (alice, "PATCH", f"/api/sydney/workspace/projects/{pid}", {"json": {"title": "y"}}),
        (alice, "DELETE", f"/api/sydney/workspace/projects/{pid}", {}),
        (alice, "POST", f"/api/sydney/workspace/projects/{pid}/archive",
         {"json": {"archived": True}}),
        (alice, "PUT", f"/api/sydney/workspace/projects/{pid}/collections",
         {"json": {"collection_ids": []}}),
        (alice, "POST", f"/api/sydney/workspace/projects/{pid}/chats",
         {"json": {"chat_id": conv_id}}),
        (alice, "POST", f"/api/sydney/workspace/chats/{conv_id}/export",
         {"json": {"format": "md"}}),
        (alice, "POST", f"/api/sydney/workspace/chats/{conv_id}/fork",
         {"json": {"upto_message_id": "msg_x"}}),
        (alice, "DELETE", f"/api/sydney/workspace/documents/{did}", {}),
        (alice, "POST", f"/api/sydney/workspace/projects/{pid}/documents",
         {"files": {"file": ("d.txt", b"data")}}),
        (admin, "POST", "/api/sydney/jobs",
         {"json": {"kind": "sydney.export_user_data", "payload": {}}}),
        (admin, "POST", "/api/sydney/jobs/some-job/cancel", {}),
    ]
    for u, method, url, kw in cases:
        r = _session_only(u, method, url, **kw)
        assert r.status_code == 403, f"no-CSRF {method} {url} -> {r.status_code}"

    # GETs are safe methods: no CSRF needed
    r = _session_only(alice, "GET", "/api/sydney/workspace/projects")
    assert r.status_code == 200


def test_api_key_bearer_access(syd_client):
    """rk_ bearer keys authenticate without a session cookie or CSRF header."""
    alice = register(syd_client, "alice")
    pid = _project(alice, "Keyed")

    r = alice.req("POST", "/api/account/api-keys",
                  json={"name": "v3", "scopes": ["chat"]})
    assert r.status_code == 200, r.text
    raw_key = r.json()["key"]
    assert raw_key.startswith("rk_")

    syd_client.cookies.clear()  # bearer only — no session cookie
    bearer = {"Authorization": f"Bearer {raw_key}"}

    # read works
    r = syd_client.get("/api/sydney/workspace/projects", headers=bearer)
    assert r.status_code == 200, r.text
    assert any(p["project_id"] == pid for p in r.json()["projects"])

    # mutation works WITHOUT X-CSRF-Token (api_key principals skip CSRF)
    r = syd_client.post("/api/sydney/workspace/projects",
                        json={"title": "ViaKey"}, headers=bearer)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "ViaKey"

    # conversations endpoint also accepts the key
    conv_id, _ = _conv(alice)   # back to session for stream creation
    r = syd_client.get(f"/api/conversations/{conv_id}?tree=1", headers=bearer)
    assert r.status_code == 200, r.text


def test_api_key_admin_scope_enforced(syd_client):
    admin = register(syd_client, "admin")   # first user -> is_admin

    # key WITHOUT admin scope cannot touch /api/sydney/jobs even for an admin
    r = admin.req("POST", "/api/account/api-keys",
                  json={"name": "limited", "scopes": ["chat"]})
    limited = r.json()["key"]
    r = admin.req("POST", "/api/account/api-keys",
                  json={"name": "full", "scopes": ["chat", "admin"]})
    full = r.json()["key"]

    syd_client.cookies.clear()
    assert syd_client.get("/api/sydney/jobs",
                          headers={"Authorization": f"Bearer {limited}"}
                          ).status_code == 403
    r = syd_client.get("/api/sydney/jobs",
                       headers={"Authorization": f"Bearer {full}"})
    assert r.status_code == 200, r.text
    assert "jobs" in r.json()

    # non-admin cannot mint an admin-scoped key at all
    bob = register(syd_client, "bob")
    r = bob.req("POST", "/api/account/api-keys",
                json={"name": "sneaky", "scopes": ["admin"]})
    assert r.status_code == 403


# ==========================================================================
# 3. IDEMPOTENCY
# ==========================================================================

def test_job_enqueue_idempotent(syd_client, tmp_path):
    admin = register(syd_client, "admin")   # first user -> is_admin
    export_path = str(tmp_path / "idem_export.json")
    body = {"kind": "sydney.export_user_data",
            "payload": {"user_id": "someone", "export_path": export_path},
            "idempotency_key": "v3-idem-key-1"}

    r1 = admin.req("POST", "/api/sydney/jobs", json=body)
    assert r1.status_code == 200, r1.text
    r2 = admin.req("POST", "/api/sydney/jobs", json=body)
    assert r2.status_code == 200, r2.text
    # same idempotency_key -> same job_id (no duplicate enqueue)
    assert r1.json()["job_id"] == r2.json()["job_id"]

    # a different key enqueues a distinct job
    r3 = admin.req("POST", "/api/sydney/jobs",
                   json={**body, "idempotency_key": "v3-idem-key-2"})
    assert r3.status_code == 200, r3.text
    assert r3.json()["job_id"] != r1.json()["job_id"]

    # exactly one job carries the shared idempotency key
    jobs = admin.req("GET", "/api/sydney/jobs").json()["jobs"]
    matches = [j for j in jobs if j.get("idempotency_key") == "v3-idem-key-1"]
    assert len(matches) == 1


def test_job_store_reopen_idempotent(tmp_path):
    """JobStore._migrate is additive + reruns on reopen without data loss."""
    from rama_server.sydney.platform_hardening.sydney_jobs import JobStore

    db = tmp_path / "jobs.sqlite3"
    store = JobStore(db)
    job = store.enqueue("sydney.export_user_data",
                        {"user_id": "u", "export_path": "/tmp/x.json"},
                        idempotency_key="reopen-key")
    store.set_progress(job.job_id, stage="queued", progress=0.5)
    store.close()

    # reopen -> _migrate() runs again; must be a no-op
    store2 = JobStore(db)
    again = store2.enqueue("sydney.export_user_data",
                           {"user_id": "u", "export_path": "/tmp/x.json"},
                           idempotency_key="reopen-key")
    assert again.job_id == job.job_id          # dedupe still works
    fetched = store2.get(job.job_id)
    assert fetched is not None
    assert fetched.stage == "queued" and fetched.progress == 0.5
    store2.close()
