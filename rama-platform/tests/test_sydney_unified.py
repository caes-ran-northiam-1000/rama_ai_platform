"""Sydney unified-platform backend tests (B1-B8).

Covers the flag-gated workspace/chat/jobs additions: project↔collection refs,
chat→project lookup, done-event message_id, library document AI, export
contract, document/job status, /api/sydney/config + health, and the new
B8 flags (instructions, conflict pins, doc freshness).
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
def syd_client(syd_factory, healthy_disk_usage):
    with TestClient(syd_factory()) as c:
        yield c


def _project(u, title="Proj"):
    r = u.req("POST", "/api/sydney/workspace/projects", json={"title": title})
    assert r.status_code == 200, r.text
    return r.json()["project_id"]


def _knowledge_collection(u, name="Lib"):
    r = u.req("POST", "/api/knowledge/collections", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload_project_doc(u, project_id, text="hello world document"):
    r = u.req("POST", f"/api/sydney/workspace/projects/{project_id}/documents",
              files={"file": ("doc.txt", text.encode())})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


def _wait_doc_stage(u, document_id, want="indexed", timeout=15.0):
    """Poll document status until the durable index job reaches ``want``."""
    import time
    deadline = time.time() + timeout
    body = {}
    while time.time() < deadline:
        r = u.req("GET", f"/api/sydney/workspace/documents/{document_id}/status")
        if r.status_code == 404:
            time.sleep(0.1)
            continue
        assert r.status_code == 200, r.text
        body = r.json()
        if body.get("stage") == want:
            return body
        time.sleep(0.1)
    raise AssertionError(f"document {document_id} never reached stage {want}: {body}")


# ---- B7: config + health -----------------------------------------------------

def test_sydney_config_and_health(syd_client):
    r = syd_client.get("/api/sydney/config")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == "sydney-1"
    assert body["flags"]["sydney_project_refs_v1"] is True
    assert body["flags"]["sydney_projects_v1"] is True

    h = syd_client.get("/api/sydney/health")
    assert h.status_code == 200, h.text
    hb = h.json()
    assert "ready" in hb and "checks" in hb
    assert hb["ready"] is True
    assert hb["checks"]["database"]["ok"] is True


def test_sydney_config_flags_off_by_default(client):
    # default test settings have no sydney section -> opt-in flags off
    body = client.get("/api/sydney/config").json()
    assert body["flags"]["sydney_projects_v1"] is False
    assert body["flags"]["sydney_project_refs_v1"] is False
    u = register(client, "alice")
    assert u.req("GET", "/api/sydney/workspace/projects").status_code == 404


# ---- B1: project ↔ collection references --------------------------------------

def test_project_collection_refs_roundtrip_and_isolation(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    cid = _knowledge_collection(alice, "AliceLib")
    bob_cid = _knowledge_collection(bob, "BobLib")
    pid = _project(alice)

    # empty initially
    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/collections")
    assert r.status_code == 200, r.text
    assert r.json() == {"collection_ids": [], "hidden": 0}

    # link alice's collection
    r = alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                  json={"collection_ids": [cid]})
    assert r.status_code == 200, r.text
    assert r.json()["collection_ids"] == [cid]
    assert r.json()["hidden"] == 0

    # cannot reference bob's private collection
    r = alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                  json={"collection_ids": [bob_cid]})
    assert r.status_code == 404, r.text

    # bob cannot see/touch alice's project refs
    assert bob.req("GET", f"/api/sydney/workspace/projects/{pid}/collections").status_code == 404
    assert bob.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                   json={"collection_ids": []}).status_code == 404

    # CSRF required on the mutation
    r = alice.client.put(
        f"/api/sydney/workspace/projects/{pid}/collections",
        json={"collection_ids": []},
        headers={"Cookie": f"rama_session={alice.cookie}"})
    assert r.status_code == 403, r.text

    # replace semantics: empty clears
    r = alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                  json={"collection_ids": []})
    assert r.json()["collection_ids"] == []


def test_project_refs_flag_off(syd_factory):
    with TestClient(syd_factory({"sydney_projects_v1": True})) as c:
        u = register(c, "alice")
        pid = _project(u)
        assert u.req("GET", f"/api/sydney/workspace/projects/{pid}/collections").status_code == 404
        assert u.req("PUT", f"/api/sydney/workspace/projects/{pid}/collections",
                     json={"collection_ids": []}).status_code == 404


# ---- B2 + B3: chat→project + done message_id ------------------------------------

def test_chat_project_lookup_and_done_message_id(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice, "Research")

    # create a real conversation via chat stream
    r = alice.req("POST", "/api/chat/stream", json={"question": "hello there"})
    assert r.status_code == 200, r.text
    events = sse_events(r.text)
    done = next(e for e in events if e["type"] == "done")
    conv_id = events[-1]["conversation_id"]
    # B3: done carries the persisted assistant message id (schema_v2)
    assert done.get("message_id", "").startswith("msg_")
    conv = alice.req("GET", f"/api/conversations/{conv_id}?tree=1").json()
    ids = {m["id"] for m in conv["messages"]}
    assert done["message_id"] in ids

    # link + lookup
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/chats",
                  json={"chat_id": conv_id})
    assert r.status_code == 200, r.text
    r = alice.req("GET", f"/api/sydney/workspace/chats/{conv_id}/project")
    assert r.status_code == 200, r.text
    assert r.json() == {"project_id": pid, "title": "Research"}

    # unlinked chat + foreign user -> 404
    r2 = alice.req("POST", "/api/chat/stream", json={"question": "another"})
    other_conv = sse_events(r2.text)[-1]["conversation_id"]
    assert alice.req("GET", f"/api/sydney/workspace/chats/{other_conv}/project").status_code == 404
    assert bob.req("GET", f"/api/sydney/workspace/chats/{conv_id}/project").status_code == 404


def test_chat_stream_project_scope_overrides_collection_ids(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice)
    bob_cid = _knowledge_collection(bob, "BobPrivate")

    # client sends a foreign collection id — project scope must bypass the 403
    r = alice.req("POST", "/api/chat/stream",
                  json={"question": "hi", "project_id": pid,
                        "collection_ids": [bob_cid]})
    assert r.status_code == 200, r.text

    # foreign project id -> 404
    bob_pid = _project(bob, "BobProj")
    r = alice.req("POST", "/api/chat/stream",
                  json={"question": "hi", "project_id": bob_pid})
    assert r.status_code == 404, r.text


# ---- B4: library documents -------------------------------------------------------

def test_library_document_summarize_and_treaty(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    cid = _knowledge_collection(alice)
    # ingest a library document (async upload pipeline)
    import time
    r = alice.req("POST", f"/api/knowledge/collections/{cid}/documents",
                  files={"file": ("lib.txt", b"Library document about trade agreements.")})
    assert r.status_code == 202, r.text
    kdoc = r.json()["document_id"]
    for _ in range(100):
        doc = alice.req("GET", f"/api/knowledge/documents/{kdoc}").json()
        if doc["status"] != "processing":
            break
        time.sleep(0.1)
    assert doc["status"] == "ready", doc

    r = alice.req("POST", f"/api/sydney/workspace/library/documents/{kdoc}/summarize",
                  json={"style": "executive", "max_words": 100})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document_id"] == kdoc and "summary" in body

    r = alice.req("POST", f"/api/sydney/workspace/library/documents/{kdoc}/treaty-analysis")
    assert r.status_code == 200, r.text
    assert "analysis" in r.json()

    # bob cannot reach alice's library doc (404, not 403 — no existence leak)
    assert bob.req("POST", f"/api/sydney/workspace/library/documents/{kdoc}/summarize",
                   json={}).status_code == 404
    assert bob.req("POST", f"/api/sydney/workspace/library/documents/{kdoc}/treaty-analysis"
                   ).status_code == 404


# ---- B5: export contract ---------------------------------------------------------

def test_export_response_shape(syd_client):
    alice = register(syd_client, "alice")
    r = alice.req("POST", "/api/chat/stream", json={"question": "export me"})
    conv_id = sse_events(r.text)[-1]["conversation_id"]

    r = alice.req("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
                  json={"format": "md"})
    assert r.status_code == 200, r.text
    body = r.json()
    for key in ("name", "url", "format", "bytes", "path"):
        assert key in body, body
    assert body["format"] == "md" and body["name"].endswith(".md")
    assert body["url"].startswith("/api/sydney/workspace/exports/")
    # downloadable
    r2 = alice.req("GET", body["url"])
    assert r2.status_code == 200 and len(r2.content) == body["bytes"]

    # pdf + docx produce real files
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK")):
        r = alice.req("POST", f"/api/sydney/workspace/chats/{conv_id}/export",
                      json={"format": fmt})
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["name"].endswith(f".{fmt}") and b["bytes"] > 0
        content = alice.req("GET", b["url"]).content
        assert content[:4] == magic or content[:2] == b"PK"

    # project export returns JSON contract too
    pid = _project(alice)
    alice.req("POST", f"/api/sydney/workspace/projects/{pid}/chats",
              json={"chat_id": conv_id})
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/export")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "zip" and body["name"].endswith(".zip")
    assert body["url"].startswith("/api/sydney/workspace/exports/")
    assert alice.req("GET", body["url"]).status_code == 200


# ---- B6: document status + job cancel ---------------------------------------------

def test_document_status_progression(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice)
    did = _upload_project_doc(alice, pid, "status check document")

    r = alice.req("GET", f"/api/sydney/workspace/documents/{did}/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stage"] in {"uploaded", "parsing", "parsed", "indexing", "indexed", "failed"}
    assert 0.0 <= body["progress"] <= 1.0

    # upload parse is now a durable job — wait for parsed before indexing
    _wait_doc_stage(alice, did, want="parsed")
    # index it -> indexed (durable job: poll until the worker finishes)
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents/{did}/index")
    assert r.status_code == 200, r.text
    body = _wait_doc_stage(alice, did)
    assert body["progress"] == 1.0

    # foreign user -> 404
    assert bob.req("GET", f"/api/sydney/workspace/documents/{did}/status").status_code == 404


def test_job_cancel_and_stage_fields(syd_client):
    admin = register(syd_client, "admin")   # first user -> is_admin
    bob = register(syd_client, "bob")

    # enqueue via admin jobs API (kind must exist in handlers)
    r = admin.req("POST", "/api/sydney/jobs",
                  json={"kind": "sydney.export_user_data",
                        "payload": {"user_id": "x", "export_path": "/tmp/x.json"}})
    # workers may pick it up fast; enqueue is still 200/201 either way
    assert r.status_code in (200, 201), r.text

    # find a queued job or accept already-running -> cancel returns 409
    jobs = admin.req("GET", "/api/sydney/jobs").json()["jobs"]
    assert jobs, "expected at least one job"
    job_id = jobs[0]["job_id"]
    # stage/progress fields present on job records (may be null)
    assert "stage" in jobs[0] and "progress" in jobs[0]
    r = admin.req("POST", f"/api/sydney/jobs/{job_id}/cancel")
    assert r.status_code in (200, 409), r.text
    if r.status_code == 200:
        body = r.json()
        # queued jobs cancel outright; running jobs get a cooperative flag
        assert body["status"] in ("cancelled", "running")
        if body["status"] == "running":
            assert body.get("cancel_requested") is True

    # non-admin cannot cancel
    assert bob.req("POST", f"/api/sydney/jobs/{job_id}/cancel").status_code == 403
    # missing job -> 404
    assert admin.req("POST", "/api/sydney/jobs/nope/cancel").status_code == 404


# ---- B8: instructions / conflict pin / freshness -----------------------------------

def test_project_instructions_patch_and_ask(syd_client):
    alice = register(syd_client, "alice")
    pid = _project(alice)

    r = alice.req("PATCH", f"/api/sydney/workspace/projects/{pid}",
                  json={"instructions": "Always answer in bullet points."})
    assert r.status_code == 200, r.text
    assert r.json()["instructions"] == "Always answer in bullet points."

    # ask still works and returns grounded shape
    did = _upload_project_doc(alice, pid, "The treaty lasts five years.")
    alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents/{did}/index")
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/ask",
                  json={"question": "How long does the treaty last?"})
    assert r.status_code == 200, r.text
    assert "answer" in r.json()


def test_conflict_pin_roundtrip(syd_client):
    alice = register(syd_client, "alice")
    bob = register(syd_client, "bob")
    pid = _project(alice)
    did = _upload_project_doc(alice, pid, "pin me")

    r = alice.req("GET", f"/api/sydney/workspace/projects/{pid}/conflict-pin")
    assert r.status_code == 200 and r.json()["conflict_pin"] is None

    r = alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/conflict-pin",
                  json={"document_id": did})
    assert r.status_code == 200, r.text
    assert r.json()["conflict_pin"] == did
    assert alice.req("GET", f"/api/sydney/workspace/projects/{pid}/conflict-pin"
                     ).json()["conflict_pin"] == did

    # ask response surfaces the pin (wait for parse + durable index job first)
    _wait_doc_stage(alice, did, want="parsed")
    alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents/{did}/index")
    _wait_doc_stage(alice, did)
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/ask",
                  json={"question": "pin"})
    assert r.status_code == 200, r.text
    assert r.json().get("conflict_pin") == did

    # clearing + foreign doc rejection
    assert alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/conflict-pin",
                     json={"document_id": None}).json()["conflict_pin"] is None
    bob_pid = _project(bob)
    bob_doc = _upload_project_doc(bob, bob_pid, "bob doc")
    assert alice.req("PUT", f"/api/sydney/workspace/projects/{pid}/conflict-pin",
                     json={"document_id": bob_doc}).status_code == 404
    assert bob.req("GET", f"/api/sydney/workspace/projects/{pid}/conflict-pin"
                   ).status_code == 404


def test_doc_freshness_fields_in_ask(syd_client):
    alice = register(syd_client, "alice")
    pid = _project(alice)
    did = _upload_project_doc(alice, pid, "freshness probe text")
    alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents/{did}/index")
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/ask",
                  json={"question": "freshness probe"})
    assert r.status_code == 200, r.text
    body = r.json()
    for src in body.get("sources", []):
        if "freshness" in src:
            f = src["freshness"]
            assert {"document_id", "version", "sha256", "status", "stale"} <= set(f)
            assert isinstance(f["stale"], bool)


# ---- A2: project instructions in chat stream -------------------------------------

def _spy_on_prompt(app):
    """Capture every message list sent to the model backend."""
    captured: list[list[str]] = []
    backend = app.state.models.backend
    orig = backend.stream

    async def spy(messages, params, cancel):
        captured.append([m.content for m in messages])
        async for chunk in orig(messages, params, cancel):
            yield chunk

    backend.stream = spy
    return captured


def _system_texts(captured):
    return [c for msgs in captured for c in msgs
            if c.startswith("You are Rama") or "PROJECT INSTRUCTIONS" in c
            or "Response contract" in c or "Evidence records" in c]


def test_project_instructions_in_chat_stream_explicit(syd_factory):
    app = syd_factory()
    with TestClient(app) as c:
        alice = register(c, "alice")
        pid = _project(alice)
        r = alice.req("PATCH", f"/api/sydney/workspace/projects/{pid}",
                      json={"instructions": "Always answer in bullet points."})
        assert r.status_code == 200, r.text

        captured = _spy_on_prompt(app)
        r = alice.req("POST", "/api/chat/stream",
                      json={"question": "what is recursion?", "project_id": pid})
        assert r.status_code == 200, r.text
        assert any(e["type"] == "done" for e in sse_events(r.text))
        assert any("Always answer in bullet points." in t for t in _system_texts(captured)), captured


def test_project_instructions_via_linked_conversation(syd_factory):
    app = syd_factory()
    with TestClient(app) as c:
        alice = register(c, "alice")
        pid = _project(alice, "Linked")
        alice.req("PATCH", f"/api/sydney/workspace/projects/{pid}",
                  json={"instructions": "Prefer metric units."})

        # create + link a conversation, then continue it WITHOUT project_id
        r = alice.req("POST", "/api/chat/stream", json={"question": "first"})
        conv_id = sse_events(r.text)[-1]["conversation_id"]
        r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/chats",
                      json={"chat_id": conv_id})
        assert r.status_code == 200, r.text

        captured = _spy_on_prompt(app)
        r = alice.req("POST", "/api/chat/stream",
                      json={"question": "second", "conversation_id": conv_id})
        assert r.status_code == 200, r.text
        assert any("Prefer metric units." in t for t in _system_texts(captured)), captured


def test_project_instructions_flag_off_and_foreign(syd_factory):
    # instructions flag OFF (refs also off so foreign project_id does not 404)
    flags = {k: v for k, v in ALL_SYDNEY_FLAGS.items()
             if k not in {"sydney_project_instructions_v1", "sydney_project_refs_v1"}}
    app = syd_factory(flags)
    with TestClient(app) as c:
        alice = register(c, "alice")
        bob = register(c, "bob")
        pid = _project(alice)
        bob_pid = _project(bob)

        # seed instructions directly via the service (PATCH is flag-gated)
        uid = alice.req("GET", "/api/v3/account/profile").json()["user_id"]
        app.state.sydney.workspace.projects.update_project(
            pid, uid, instructions="SHOULD NOT APPEAR")

        captured = _spy_on_prompt(app)
        r = alice.req("POST", "/api/chat/stream",
                      json={"question": "hi", "project_id": pid})
        assert r.status_code == 200, r.text
        assert not any("SHOULD NOT APPEAR" in t for t in _system_texts(captured))

        # foreign project id -> ignored (no 404 without refs flag, no leak)
        r = alice.req("POST", "/api/chat/stream",
                      json={"question": "hi again", "project_id": bob_pid})
        assert r.status_code == 200, r.text
        assert not any("PROJECT INSTRUCTIONS" in t for t in _system_texts(captured))


# ---- migrations ---------------------------------------------------------------------

def test_project_service_migration_idempotent(tmp_path):
    from rama_server.sydney.workspace.services.projects_service import ProjectService
    db = tmp_path / "p.sqlite3"
    svc = ProjectService(db)
    p = svc.create_project("u1", "T")
    svc.set_collection_refs(p.project_id, "u1", ["col1", "col2"])
    assert svc.list_collection_refs(p.project_id, "u1") == ["col1", "col2"]
    svc.set_conflict_pin(p.project_id, "u1", None)
    svc.update_project(p.project_id, "u1", instructions="inst")
    # reopen -> _migrate runs again, must be a no-op
    svc.close()
    svc2 = ProjectService(db)
    assert svc2.get_instructions(p.project_id, "u1") == "inst"
    assert svc2.list_collection_refs(p.project_id, "u1") == ["col1", "col2"]
    doc = svc2.add_document(p.project_id, "u1", "f.txt", ".txt", 3, "abc")
    svc2.mark_document_indexed(doc, "u1", "kdoc1")
    assert svc2.get_project_document(doc, "u1")["status"] == "indexed"
    assert svc2.document_by_knowledge_id("kdoc1")["document_id"] == doc
    svc2.close()
