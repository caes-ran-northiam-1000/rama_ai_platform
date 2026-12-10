"""Sydney connector sync v1 — ``sydney.connector_sync`` job kind.

Covers:
- local_folder sync enqueues ``sydney.parse_document`` (target=knowledge)
  jobs for new/changed files only; second run is idempotent
- per-run caps (CONNECTOR_SYNC_MAX_FILES) and config filters
  (extensions / max_files / max_mb)
- cooperative cancel mid-sync via the job ctx
- http_url sync: mocked fetch -> temp file -> parse job; sha256 fingerprint
  makes reruns skip unchanged content
- gating: sydney_connector_sync_v1 defaults OFF; missing collection_id fails
"""
from __future__ import annotations

import io
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.knowledge.connectors import shared_store
from rama_server.sydney.platform_hardening.sydney_jobs import JobStore

from conftest import register
from test_sydney_unified import ALL_SYDNEY_FLAGS, make_sydney_settings

SYNC_FLAGS = {**ALL_SYDNEY_FLAGS, "sydney_connector_sync_v1": True}


def _wait_job(store: JobStore, job_id: str, want: set[str],
              timeout: float = 20.0):
    deadline = time.time() + timeout
    job = store.get(job_id)
    while time.time() < deadline:
        job = store.get(job_id)
        if job is not None and job.status in want:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached {want}: {job}")


def _parse_jobs(store: JobStore) -> list:
    return store.list_jobs(kind="sydney.parse_document", limit=500)


def _collection(u, name="SyncLib"):
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": name, "scope": "personal"})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _connector(u, key, config, name=""):
    r = u.req("POST", "/api/v3/knowledge/connectors",
              json={"connector_key": key, "name": name, "config": config,
                    "enabled": True})
    assert r.status_code in (200, 201), r.text
    return r.json()


def _enqueue_sync(u, connector_id):
    r = u.req("POST", "/api/sydney/jobs",
              json={"kind": "sydney.connector_sync",
                    "payload": {"connector_id": connector_id}})
    assert r.status_code == 200, r.text
    return r.json()


def _connector_record(u, connector_id):
    r = u.req("GET", f"/api/v3/knowledge/connectors/{connector_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _job_row(store: JobStore, job_id: str) -> dict:
    """Raw sydney_jobs row (result/error are not on the Job dataclass)."""
    row = store._connection.execute(  # noqa: SLF001
        "SELECT status, result, error FROM sydney_jobs WHERE job_id=?",
        (job_id,)).fetchone()
    assert row is not None
    import json as _json
    return {"status": row["status"],
            "result": _json.loads(row["result"] or "{}"),
            "error": row["error"] or ""}


def _run_sync(app, u, connector_id):
    """Enqueue + wait for a connector_sync job; return its result dict."""
    job = _enqueue_sync(u, connector_id)
    _wait_job(app.state.sydney.jobs.store, job["job_id"],
              {"succeeded", "failed", "cancelled"})
    row = _job_row(app.state.sydney.jobs.store, job["job_id"])
    assert row["status"] == "succeeded", row
    return row["result"]


@pytest.fixture
def syd(tmp_path):
    flags = dict(SYNC_FLAGS)
    app = create_app(make_sydney_settings(tmp_path, flags),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        yield app, client


# ---------------------------------------------------------------- local folder

def test_local_folder_sync_enqueues_new_files_only(syd, tmp_path):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin)
    folder = Path(app.state.sydney.data_root) / "conn-src"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("alpha document body")
    (folder / "b.txt").write_text("beta document body")
    (folder / "ignore.bin").write_bytes(b"\x00\x01")  # unsupported ext

    conn = _connector(admin, "local_folder",
                      {"path": "conn-src", "collection_id": cid})
    conn_id = conn["id"]

    result = _run_sync(app, admin, conn_id)
    assert result["added"] == 2 and result["skipped"] == 0, result
    assert result["errors"] == 0

    parse_jobs = _parse_jobs(app.state.sydney.jobs.store)
    assert len(parse_jobs) == 2
    payloads = {j.payload["document_id"]: j.payload for j in parse_jobs}
    for payload in payloads.values():
        assert payload["target"] == "knowledge"
        assert payload["collection_id"] == cid
        assert payload["delete_after"] is False  # source files must survive
        assert payload["document_id"].startswith("conn_")
        assert payload["user_id"]
    paths = {p["file_path"] for p in payloads.values()}
    assert any(p.endswith("a.txt") for p in paths)
    assert any(p.endswith("b.txt") for p in paths)
    assert not any(p.endswith("ignore.bin") for p in paths)

    rec = _connector_record(admin, conn_id)
    assert rec["last_sync"]["added"] == 2
    assert rec["sync_state"]["tracked_files"] == 2

    # second run: nothing changed -> zero new parse jobs
    before = len(_parse_jobs(app.state.sydney.jobs.store))
    result2 = _run_sync(app, admin, conn_id)
    assert result2["added"] == 0
    assert result2["skipped"] == 2
    assert len(_parse_jobs(app.state.sydney.jobs.store)) == before

    # touch one file with different content -> exactly one new parse job
    (folder / "a.txt").write_text("alpha document body v2 changed")
    time.sleep(0.01)
    result3 = _run_sync(app, admin, conn_id)
    assert result3["added"] == 1
    assert result3["skipped"] == 1
    after = _parse_jobs(app.state.sydney.jobs.store)
    assert len(after) == before + 1


def test_local_folder_sync_respects_run_cap(syd):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin, "CapLib")
    folder = Path(app.state.sydney.data_root) / "conn-many"
    folder.mkdir(parents=True)
    for i in range(55):
        (folder / f"f{i:02d}.txt").write_text(f"file number {i} body")
    conn = _connector(admin, "local_folder",
                      {"path": "conn-many", "collection_id": cid})

    result = _run_sync(app, admin, conn["id"])
    assert result["added"] == 50 and result["deferred"] == 5, result

    # deferred files were NOT fingerprinted -> next run picks them up
    result2 = _run_sync(app, admin, conn["id"])
    assert result2["added"] == 5 and result2["deferred"] == 0, result2
    assert result2["skipped"] == 50

    rec = _connector_record(admin, conn["id"])
    assert rec["sync_state"]["tracked_files"] == 55


def test_local_folder_config_filters(syd):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin, "FilterLib")
    folder = Path(app.state.sydney.data_root) / "conn-filter"
    folder.mkdir(parents=True)
    (folder / "keep.txt").write_text("keep me")
    (folder / "drop.md").write_text("drop me")
    conn = _connector(admin, "local_folder",
                      {"path": "conn-filter", "collection_id": cid,
                       "extensions": ["txt"], "max_files": 10, "max_mb": 1})
    assert conn["config"]["extensions"] == [".txt"]

    result = _run_sync(app, admin, conn["id"])
    assert result["added"] == 1 and result["skipped"] == 0, result
    names = [j.payload["filename"]
             for j in _parse_jobs(app.state.sydney.jobs.store)]
    assert names == ["keep.txt"]


def test_local_folder_sync_cancel_mid_run(syd, monkeypatch):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin, "CancelLib")
    folder = Path(app.state.sydney.data_root) / "conn-cancel"
    folder.mkdir(parents=True)
    for i in range(60):
        (folder / f"c{i:02d}.txt").write_text(f"cancel file {i}")
    conn = _connector(admin, "local_folder",
                      {"path": "conn-cancel", "collection_id": cid})

    # slow each enqueued parse job so the cancel lands mid-loop
    orig_enqueue = JobStore.enqueue

    def slow_enqueue(self, *a, **k):
        time.sleep(0.05)
        return orig_enqueue(self, *a, **k)

    monkeypatch.setattr(JobStore, "enqueue", slow_enqueue)

    job = _enqueue_sync(admin, conn["id"])
    running = _wait_job(app.state.sydney.jobs.store, job["job_id"],
                        {"running"})
    out = app.state.sydney.jobs.store.cancel(running.job_id)
    assert out.cancel_requested is True
    final = _wait_job(app.state.sydney.jobs.store, job["job_id"],
                      {"cancelled", "succeeded"}, timeout=30.0)
    assert final.status == "cancelled", final

    rec = _connector_record(admin, conn["id"])
    assert rec["last_sync"]["cancelled"] is True
    # only the files enqueued before the cancel were fingerprinted
    assert rec["last_sync"]["added"] < 50
    assert rec["sync_state"]["tracked_files"] == rec["last_sync"]["added"]


# ------------------------------------------------------------------- http url

def _mock_fetch(body: bytes, content_type: str = "text/plain",
                filename: str | None = "remote.txt"):
    """Fake safe_fetch.fetch_url_to_file — connector fetches route through
    the hardened OWIS fetcher, not urllib.request.urlopen."""
    import hashlib
    from rama_server.v5.intake import safe_fetch as _sf

    def _fetch(url, dest_dir, **kw):
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        name = filename or "remote.txt"
        path = dest / name
        path.write_bytes(body)
        return _sf.SafeFetchResult(
            status="fetched", requested_url=url, final_url=url,
            status_code=200, mime=content_type, content_type=content_type,
            path=path, filename=name, size=len(body),
            sha256=hashlib.sha256(body).hexdigest())
    return _fetch


_FETCH_TARGET = "rama_server.v5.intake.safe_fetch.fetch_url_to_file"


def test_http_url_sync_fetch_and_skip_unchanged(syd, monkeypatch):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin, "HttpLib")
    body = b"remote document body for connector sync"
    monkeypatch.setattr(_FETCH_TARGET, _mock_fetch(body))

    conn = _connector(admin, "http_url",
                      {"url": "http://example.com/docs/remote.txt",
                       "collection_id": cid})
    conn_id = conn["id"]

    result = _run_sync(app, admin, conn_id)
    assert result["added"] == 1 and result["skipped"] == 0, result

    parse_jobs = _parse_jobs(app.state.sydney.jobs.store)
    assert len(parse_jobs) == 1
    payload = parse_jobs[0].payload
    assert payload["target"] == "knowledge"
    assert payload["collection_id"] == cid
    assert payload["filename"] == "remote.txt"
    assert payload["file_path"].endswith(".txt")
    assert payload["delete_after"] is True  # temp fetch file is consumed
    assert payload["document_id"].startswith("conn_")

    rec = _connector_record(admin, conn_id)
    assert rec["last_sync"]["added"] == 1
    assert rec["sync_state"]["tracked_files"] == 1

    # identical body -> sha256 fingerprint matches -> skipped, no new job
    result2 = _run_sync(app, admin, conn_id)
    assert result2["added"] == 0
    assert result2["skipped"] == 1
    assert len(_parse_jobs(app.state.sydney.jobs.store)) == 1

    # changed body -> re-enqueued under the same stable document_id
    monkeypatch.setattr(_FETCH_TARGET, _mock_fetch(b"remote document body v2 changed"))
    result3 = _run_sync(app, admin, conn_id)
    assert result3["added"] == 1
    jobs = _parse_jobs(app.state.sydney.jobs.store)
    assert len(jobs) == 2
    assert jobs[0].payload["document_id"] == jobs[1].payload["document_id"]


def test_http_url_sync_rejects_bad_content_type(syd, monkeypatch):
    app, client = syd
    admin = register(client, "admin")
    cid = _collection(admin, "BadHttpLib")
    monkeypatch.setattr(_FETCH_TARGET, _mock_fetch(b"\x89PNG\r\n", "image/png", "x.png"))
    conn = _connector(admin, "http_url",
                      {"url": "http://example.com/x.png",
                       "collection_id": cid})
    job = _enqueue_sync(admin, conn["id"])
    _wait_job(app.state.sydney.jobs.store, job["job_id"],
              {"succeeded", "failed", "cancelled"})
    row = _job_row(app.state.sydney.jobs.store, job["job_id"])
    assert row["status"] == "failed"
    assert "content type" in row["error"].lower()


# -------------------------------------------------------------------- gating

def test_connector_sync_disabled_by_default(tmp_path):
    """Without sydney_connector_sync_v1 the job kind fails fast."""
    flags = dict(ALL_SYDNEY_FLAGS)  # no connector_sync flag -> OFF
    app = create_app(make_sydney_settings(tmp_path, flags),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        admin = register(client, "admin")
        cid = _collection(admin, "OffLib")
        folder = Path(app.state.sydney.data_root) / "conn-off"
        folder.mkdir(parents=True)
        (folder / "a.txt").write_text("off by default")
        conn = _connector(admin, "local_folder",
                          {"path": "conn-off", "collection_id": cid})
        job = _enqueue_sync(admin, conn["id"])
        _wait_job(app.state.sydney.jobs.store, job["job_id"],
                  {"succeeded", "failed", "cancelled"})
        row = _job_row(app.state.sydney.jobs.store, job["job_id"])
        assert row["status"] == "failed"
        assert "sydney_connector_sync_v1" in row["error"]


def test_connector_sync_requires_collection_id(syd):
    app, client = syd
    admin = register(client, "admin")
    folder = Path(app.state.sydney.data_root) / "conn-nocid"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_text("no collection")
    conn = _connector(admin, "local_folder", {"path": "conn-nocid"})
    job = _enqueue_sync(admin, conn["id"])
    _wait_job(app.state.sydney.jobs.store, job["job_id"],
              {"succeeded", "failed", "cancelled"})
    row = _job_row(app.state.sydney.jobs.store, job["job_id"])
    assert row["status"] == "failed"
    assert "collection_id" in row["error"]


def test_connector_sync_unknown_connector_fails(syd):
    app, client = syd
    admin = register(client, "admin")
    job = _enqueue_sync(admin, "conn_doesnotexist")
    _wait_job(app.state.sydney.jobs.store, job["job_id"],
              {"succeeded", "failed", "cancelled"})
    row = _job_row(app.state.sydney.jobs.store, job["job_id"])
    assert row["status"] == "failed"


def test_connector_sync_rejects_webhook_placeholder(syd):
    """webhook_out cannot even be created; a hand-crafted record would fail."""
    app, client = syd
    admin = register(client, "admin")
    store = shared_store(app.state.sydney.data_root)
    cid = _collection(admin, "WhLib")
    # inject a disabled-type record directly (create() rejects it)
    record = store.create("local_folder", "tmp",
                          {"path": ".", "collection_id": cid}, True,
                          "tester", app.state.sydney.settings)
    store._find(record["id"])["connector_key"] = "webhook_out"  # noqa: SLF001
    store._save()  # noqa: SLF001
    job = _enqueue_sync(admin, record["id"])
    _wait_job(app.state.sydney.jobs.store, job["job_id"],
              {"succeeded", "failed", "cancelled"})
    row = _job_row(app.state.sydney.jobs.store, job["job_id"])
    assert row["status"] == "failed"
    assert "does not support sync" in row["error"]
