"""Sydney jobs v3 — cooperative cancellation, durable ingestion, progress.

Covers:
- JobStore running-job cancel (cancel_requested flag -> mark_cancelled)
- WorkerPool JobContext: progress updates + mid-run cancellation -> 'cancelled'
  (never 'failed'), idempotent requeue
- API: knowledge upload -> sydney.parse_document job -> document ready;
  document status reflects job stage/progress; job cancel endpoint on a
  running job; workspace index route -> durable job -> indexed status;
  sydney.parse_document target="sydney" writes parsed.json off-request.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.sydney.jobs_runtime import make_handlers
from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.sydney.platform_hardening.sydney_workers import WorkerPool
from rama_server.rag.index import KnowledgeIndex

from conftest import register
from test_sydney_unified import (
    ALL_SYDNEY_FLAGS, _project, _wait_doc_stage, make_sydney_settings)


def test_wildcard_reindex_opens_index_connection_context(tmp_path):
    """Regression: `index.connect()` is a context manager, not a raw connection."""
    class Models:
        def status(self):
            return {"embedding_model": "test-model"}

    app_state = type("AppState", (), {})()
    app_state.index = KnowledgeIndex(tmp_path / "knowledge.sqlite3",
                                     embed_dir=tmp_path / "embeddings")
    app_state.models = Models()
    app_state.accounts = object()
    app_state.settings = type("Settings", (), {"data_root": tmp_path})()
    handler = make_handlers(app_state)["sydney.embed_collection"]
    result = handler({"collection_id": "*"})
    assert result == {"collection_id": "*", "embedded": 0, "model": "test-model"}


def _wait_job(store: JobStore, job_id: str, want: set[str], timeout: float = 15.0) -> object:
    deadline = time.time() + timeout
    job = store.get(job_id)
    while time.time() < deadline:
        job = store.get(job_id)
        if job is not None and job.status in want:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached {want}: {job}")


# ---- JobStore / WorkerPool level ---------------------------------------------

def test_running_job_cancel_marks_cancelled_not_failed(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    store.enqueue("slow", {"n": 50})

    def slow_handler(payload, ctx):
        for i in range(payload["n"]):
            ctx.raise_if_cancelled()
            ctx.set_progress("working", round(i / payload["n"], 3))
            time.sleep(0.02)  # ~1s of work — cancel lands mid-run
        return {"done": payload["n"]}

    pool = WorkerPool(store, {"slow": slow_handler}, workers=1,
                      poll_interval=0.05)
    pool.start()
    try:
        job = _wait_job(store, store.list_jobs()[0].job_id, {"running"})
        # request cancellation while running. The worker may observe the
        # request and mark the job 'cancelled' before cancel() re-reads it,
        # so accept either the cooperative flag on a still-running job or an
        # already-terminal 'cancelled' — then wait for the stable outcome.
        cancelled = store.cancel(job.job_id)
        assert cancelled.status in {"running", "cancelled"}
        assert cancelled.cancel_requested or cancelled.status == "cancelled"
        # handler observes the flag and aborts -> 'cancelled', never 'failed'
        final = _wait_job(store, job.job_id, {"cancelled", "succeeded"})
        assert final.status == "cancelled", final
        assert final.attempts == 1
    finally:
        pool.stop()
        store.close()


def test_queued_cancel_still_immediate(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = store.enqueue("x", {})
    out = store.cancel(job.job_id)
    assert out.status == "cancelled"
    assert store.cancel(job.job_id).status == "cancelled"  # idempotent
    store.close()


def test_progress_updates_visible_on_job(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    store.enqueue("prog", {})

    def handler(payload, ctx):
        ctx.set_progress("stage-a", 0.25)
        ctx.set_progress("stage-b", 0.75)
        return {}

    pool = WorkerPool(store, {"prog": handler}, workers=1, poll_interval=0.05)
    pool.start()
    try:
        job = _wait_job(store, store.list_jobs()[0].job_id, {"succeeded"})
        assert job.stage == "stage-b"
        assert job.progress == 0.75
    finally:
        pool.stop()
        store.close()


def test_idempotent_requeue_returns_same_job(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    a = store.enqueue("k", {"v": 1}, idempotency_key="same")
    b = store.enqueue("k", {"v": 2}, idempotency_key="same")
    assert a.job_id == b.job_id
    assert store.get_by_idempotency("same").job_id == a.job_id
    assert store.get_by_idempotency("missing") is None
    store.close()


def test_single_arg_handler_still_works(tmp_path):
    """Legacy one-argument handlers receive no JobContext."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    store.enqueue("old", {"value": 3})
    pool = WorkerPool(store, {"old": lambda p: {"r": p["value"] * 2}},
                      workers=1, poll_interval=0.05)
    pool.start()
    try:
        job = _wait_job(store, store.list_jobs()[0].job_id, {"succeeded"})
        assert job.status == "succeeded"
    finally:
        pool.stop()
        store.close()


# ---- API level ----------------------------------------------------------------

@pytest.fixture
def syd_app(tmp_path):
    app = create_app(make_sydney_settings(tmp_path),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as c:
        yield app, c


def test_knowledge_upload_enqueues_parse_job(syd_app):
    app, client = syd_app
    admin = register(client, "admin")
    r = admin.req("POST", "/api/knowledge/collections",
                  json={"name": "Lib", "scope": "personal"})
    assert r.status_code == 200, r.text
    cid = r.json()["collection_id"]

    r = admin.req("POST", f"/api/knowledge/collections/{cid}/documents",
                  files={"file": ("notes.txt", b"durable ingestion test document")})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "processing"
    assert body["ingest_status"] == "queued"
    assert body["job_id"]

    # document status reflects the queued/running job; wait until both the
    # document is ready AND the ingest job has fully succeeded
    kdoc = body["document_id"]
    seen_job = False
    deadline = time.time() + 20
    doc = {}
    while time.time() < deadline:
        doc = admin.req("GET", f"/api/knowledge/documents/{kdoc}").json()
        if doc.get("job"):
            seen_job = True
            assert doc["job"]["kind"] == "sydney.parse_document"
            assert doc["job"]["status"] in (
                "queued", "running", "succeeded", "cancelled")
        if doc["status"] == "ready" and doc.get("job", {}).get("status") == "succeeded":
            break
        time.sleep(0.1)
    assert doc["status"] == "ready", doc
    assert seen_job
    assert doc["job"]["status"] == "succeeded"
    # ingest_path reported real progress milestones on the job
    assert doc["job"]["progress"] is not None


def test_cancel_endpoint_flags_running_job(syd_app):
    app, client = syd_app
    admin = register(client, "admin")
    store = app.state.sydney.jobs.store
    job = store.enqueue(
        "sydney.export_user_data",
        {"user_id": "missing-user", "export_path": "/tmp/never.json"},
        idempotency_key="cancel-me")
    # claim it ourselves so the pool cannot grab it mid-test
    claimed = store.claim("test-manual")
    assert claimed is not None and claimed.job_id == job.job_id

    r = admin.req("POST", f"/api/sydney/jobs/{job.job_id}/cancel")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "running"
    assert body["cancel_requested"] is True
    # the flag is durable in the store
    assert store.is_cancel_requested(job.job_id) is True
    store.mark_cancelled(job.job_id, "test cleanup")


def test_workspace_index_route_uses_durable_job(syd_app):
    app, client = syd_app
    alice = register(client, "alice")
    pid = _project(alice, "Durable")
    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("d.txt", b"index me please")})
    assert r.status_code == 200, r.text
    did = r.json()["document_id"]
    # upload parse is durable now: wait for parsed.json before indexing
    _wait_doc_stage(alice, did, want="parsed")

    r = alice.req("POST",
                  f"/api/sydney/workspace/projects/{pid}/documents/{did}/index")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] is True
    assert body["job_id"]

    status = _wait_doc_stage(alice, did)
    assert status["stage"] == "indexed" and status["progress"] == 1.0

    # alice registered first -> admin; a second user is not
    bob = register(client, "bob")
    assert bob.req("GET", "/api/sydney/jobs").status_code == 403
    r = alice.req("GET", "/api/sydney/jobs")
    assert r.status_code == 200
    kinds = {j["kind"] for j in r.json()["jobs"]}
    assert "sydney.index_document" in kinds


# ---- sydney.parse_document (durable upload-parse stage) ----------------------

def _sydney_project_doc(app, u, tmp_path, filename="notes.txt",
                        content=b"durable parse stage document"):
    """Create a project + document row + source file; return ids for enqueue."""
    pid = _project(u, "Parse Stage")
    uid = u.req("GET", "/api/v3/account/profile").json()["user_id"]
    ws = app.state.sydney.workspace
    src = tmp_path / filename
    src.write_bytes(content)
    did = ws.projects.add_document(
        project_id=pid, user_id=uid, filename=filename,
        media_type="upload", size_bytes=len(content),
        sha256="0" * 64, metadata={})
    return pid, did, uid, src


def test_parse_document_sydney_target_writes_parsed_json(syd_app, tmp_path):
    app, client = syd_app
    alice = register(client, "alice")
    pid, did, uid, src = _sydney_project_doc(app, alice, tmp_path)

    jobs = app.state.sydney.jobs
    job = jobs.enqueue(
        "sydney.parse_document",
        {"target": "sydney", "document_id": did, "user_id": uid,
         "file_path": str(src), "filename": "notes.txt"},
        idempotency_key=f"sydney.parse_document:{did}")
    final = _wait_job(jobs.store, job["job_id"], {"succeeded", "failed"})
    assert final.status == "succeeded", final

    ws = app.state.sydney.workspace
    parsed = ws._load_parsed(did, uid)  # noqa: SLF001
    assert "durable parse stage document" in parsed["text"]
    assert parsed["filename"] == "notes.txt"

    # document status flows uploaded -> parsing -> parsed(ready)
    r = alice.req("GET", f"/api/sydney/workspace/documents/{did}/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["stage"] == "parsed"
    # the durable job is done, so it no longer surfaces on the status payload
    assert body["job"] is None
    done = jobs.store.get_by_idempotency(f"sydney.parse_document:{did}")
    assert done is not None and done.status == "succeeded"


def test_parse_document_idempotent_requeue(syd_app, tmp_path):
    app, client = syd_app
    alice = register(client, "alice")
    pid, did, uid, src = _sydney_project_doc(app, alice, tmp_path)

    jobs = app.state.sydney.jobs
    payload = {"target": "sydney", "document_id": did, "user_id": uid,
               "file_path": str(src), "filename": "notes.txt"}
    key = f"sydney.parse_document:{did}"
    a = jobs.enqueue("sydney.parse_document", payload, idempotency_key=key)
    b = jobs.enqueue("sydney.parse_document", payload, idempotency_key=key)
    assert a["job_id"] == b["job_id"]
    _wait_job(jobs.store, a["job_id"], {"succeeded", "failed"})


def test_parse_document_cancel_mid_parse(syd_app, tmp_path, monkeypatch):
    app, client = syd_app
    alice = register(client, "alice")
    pid, did, uid, src = _sydney_project_doc(app, alice, tmp_path)

    # slow the parser so the cancel lands mid-parse
    import rama_server.rag.parsers as parsers
    import time as _time

    def slow_parse(path, filename):
        _time.sleep(3.0)
        return "text", [{"text": "slow parsed body"}]

    monkeypatch.setattr(parsers, "parse_file", slow_parse)

    jobs = app.state.sydney.jobs
    job = jobs.enqueue(
        "sydney.parse_document",
        {"target": "sydney", "document_id": did, "user_id": uid,
         "file_path": str(src), "filename": "notes.txt"},
        idempotency_key=f"sydney.parse_document:{did}-cancel")
    running = _wait_job(jobs.store, job["job_id"], {"running"})
    out = jobs.store.cancel(running.job_id)
    assert out.cancel_requested is True
    final = _wait_job(jobs.store, job["job_id"], {"cancelled", "succeeded"})
    assert final.status == "cancelled", final

    # parse never completed -> no parsed.json, doc back to a retryable state
    ws = app.state.sydney.workspace
    with pytest.raises(KeyError):
        ws._load_parsed(did, uid)  # noqa: SLF001
    row = ws.projects.get_project_document(did, uid)
    assert row["status"] in ("uploaded", "parsing")


def test_parse_document_knowledge_target_runs_ingest(syd_app):
    """target=knowledge drives the full ingest pipeline on the job worker."""
    app, client = syd_app
    admin = register(client, "admin")
    r = admin.req("POST", "/api/knowledge/collections",
                  json={"name": "PD", "scope": "personal"})
    cid = r.json()["collection_id"]

    r = admin.req("POST", f"/api/knowledge/collections/{cid}/documents",
                  files={"file": ("pd.txt", b"parse document knowledge body")})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["job_id"] and body["ingestion"] == "queued"

    jobs = app.state.sydney.jobs
    final = _wait_job(jobs.store, body["job_id"], {"succeeded", "failed"})
    assert final.status == "succeeded", final
    assert final.kind == "sydney.parse_document"
    # ingest_path progress milestones were recorded on the job
    assert final.progress is not None

    doc = admin.req("GET",
                    f"/api/knowledge/documents/{body['document_id']}").json()
    assert doc["status"] == "ready"
    assert doc["job"]["kind"] == "sydney.parse_document"


# ---- workspace document upload -> durable parse -------------------------------

def test_workspace_upload_enqueues_parse_job(syd_app):
    """Project document upload returns queued + enqueues sydney.parse_document;
    document_status reflects the parse job and parsed.json lands off-request."""
    app, client = syd_app
    alice = register(client, "alice")
    pid = _project(alice, "Upload Parse")

    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("up.txt", b"workspace durable upload body")})
    assert r.status_code == 200, r.text
    body = r.json()
    # additive queued response; legacy keys still present
    assert body["document_id"] and body["project_id"] == pid
    assert body["filename"] == "up.txt"
    assert body["accepted"] is True and body["status"] == "queued"
    assert body["parse_status"] == "queued"
    assert body["job_id"] and body["job_status"] in ("queued", "running")
    did = body["document_id"]

    jobs = app.state.sydney.jobs
    # status endpoint surfaces the in-flight parse job as stage 'parsing'
    st = alice.req("GET",
                   f"/api/sydney/workspace/documents/{did}/status").json()
    assert st["stage"] in ("parsing", "parsed")
    if st["job"] is not None:
        assert st["job"]["kind"] == "sydney.parse_document"

    # worker finishes: status ready / stage parsed, parsed.json written
    status = _wait_doc_stage(alice, did, want="parsed")
    assert status["status"] == "ready"
    ws = app.state.sydney.workspace
    uid = alice.req("GET", "/api/v3/account/profile").json()["user_id"]
    parsed = ws._load_parsed(did, uid)  # noqa: SLF001
    assert "workspace durable upload body" in parsed["text"]
    assert parsed["filename"] == "up.txt"

    done = jobs.store.get_by_idempotency(
        f"sydney.parse_document:{did}:sydney")
    assert done is not None and done.status == "succeeded"
    assert done.payload["target"] == "sydney"
    assert done.payload["document_id"] == did
    assert done.payload["user_id"] == uid
    # the temp source file persisted under data_root for the worker
    assert done.payload["file_path"]


def test_workspace_upload_parse_cancel(syd_app, monkeypatch):
    """Cooperative cancel lands mid-parse via the job ctx: job -> cancelled,
    document back to a retryable state, no parsed.json written."""
    app, client = syd_app
    alice = register(client, "alice")
    pid = _project(alice, "Upload Cancel")

    # slow the parser so the cancel lands mid-parse
    import rama_server.rag.parsers as parsers
    import time as _time

    def slow_parse(path, filename):
        _time.sleep(3.0)
        return "text", [{"text": "slow upload body"}]

    monkeypatch.setattr(parsers, "parse_file", slow_parse)

    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("slow.txt", b"cancel me please")})
    assert r.status_code == 200, r.text
    body = r.json()
    did = body["document_id"]

    jobs = app.state.sydney.jobs
    running = _wait_job(jobs.store, body["job_id"], {"running"})
    out = jobs.store.cancel(running.job_id)
    assert out.cancel_requested is True
    final = _wait_job(jobs.store, running.job_id, {"cancelled", "succeeded"})
    assert final.status == "cancelled", final

    ws = app.state.sydney.workspace
    uid = alice.req("GET", "/api/v3/account/profile").json()["user_id"]
    with pytest.raises(KeyError):
        ws._load_parsed(did, uid)  # noqa: SLF001
    row = ws.projects.get_project_document(did, uid)
    assert row["status"] in ("uploaded", "parsing")


def test_workspace_upload_parse_idempotent_key(syd_app):
    """Re-enqueueing with the route's idempotency key returns the same job."""
    app, client = syd_app
    alice = register(client, "alice")
    pid = _project(alice, "Upload Idem")

    r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                  files={"file": ("idem.txt", b"idempotent upload body")})
    assert r.status_code == 200, r.text
    body = r.json()
    did = body["document_id"]

    jobs = app.state.sydney.jobs
    key = f"sydney.parse_document:{did}:sydney"
    again = jobs.enqueue(
        "sydney.parse_document",
        {"target": "sydney", "document_id": did, "user_id": "nobody",
         "file_path": "/nonexistent", "filename": "idem.txt"},
        idempotency_key=key)
    assert again["job_id"] == body["job_id"]
    stored = jobs.store.get_by_idempotency(key)
    assert stored is not None
    assert stored.payload["document_id"] == did
    _wait_job(jobs.store, body["job_id"], {"succeeded", "failed"})


def test_workspace_upload_inline_when_jobs_disabled(tmp_path):
    """sydney_jobs_v1 off -> legacy synchronous parse_upload response."""
    flags = dict(ALL_SYDNEY_FLAGS)
    flags["sydney_jobs_v1"] = False
    app = create_app(make_sydney_settings(tmp_path, flags),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        alice = register(client, "alice")
        pid = _project(alice, "Inline Upload")
        r = alice.req("POST", f"/api/sydney/workspace/projects/{pid}/documents",
                      files={"file": ("i.txt", b"inline parse body")})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "parsed"
        assert body["kind"] and body["chars"] > 0
        assert "job_id" not in body and "accepted" not in body
        did = body["document_id"]
        st = alice.req("GET",
                       f"/api/sydney/workspace/documents/{did}/status").json()
        assert st["stage"] == "parsed"
