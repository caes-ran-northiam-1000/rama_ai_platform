"""FUB-01 — Journey C part 1: source → indexed document → searchable.

Proves the intake→index leg of the knowledge journey end to end through the
public API surface:

1. ``/api/knowledge`` upload path (inline ingest when the sydney job runtime
   is off) — collection create → document upload → ``ready`` →
   ``/api/knowledge/search`` returns the chunk.
2. The same upload with ``sydney_jobs_v1`` on — the document is handed to the
   durable ``sydney.parse_document`` job and still reaches ``ready``.
3. The v5 intake surface (``/api/v5/intake/*``) flag-on for a ``local_doc``
   source — browse/inspect transients, then capture → import → index →
   ``ready`` → searchable.

Existing granular coverage lives in ``test_chat_knowledge.py`` (upload/search),
``test_sydney_jobs_v3.py`` (durable ingest job) and ``test_v5_wp13.py`` (intake
lifecycle/authz); this file asserts the composed journey.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import User, register
from rama_server.app import create_app
from rama_server.settings import load_settings

FACT = ("FUB01 intake journey fact: the Pharping ridge observatory records "
        "monsoon cloud-base heights every night during the pre-monsoon season.")


def _wait_document_ready(u: User, document_id: str, timeout: float = 30.0) -> dict:
    """Poll GET /api/knowledge/documents/{id} until status leaves 'processing'."""
    deadline = time.time() + timeout
    doc: dict = {}
    while time.time() < deadline:
        r = u.req("GET", f"/api/knowledge/documents/{document_id}")
        assert r.status_code == 200, r.text
        doc = r.json()
        if doc.get("status") != "processing":
            return doc
        time.sleep(0.1)
    raise AssertionError(f"document {document_id} never finished ingest: {doc}")


def _collection(u: User, name: str = "fub01-lib") -> str:
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": name, "scope": "personal"})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


def _upload_txt(u: User, collection_id: str, filename: str,
                data: bytes) -> dict:
    r = u.req("POST",
              f"/api/knowledge/collections/{collection_id}/documents",
              files={"file": (filename, data)})
    assert r.status_code == 202, r.text
    return r.json()


def _search(u: User, query: str, collection_id: str) -> dict:
    r = u.req("POST", "/api/knowledge/search",
              json={"query": query, "collection_ids": [collection_id]})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- journey 1

def test_upload_txt_ready_then_searchable(client):
    """Inline ingest path (no sydney flags): source file → ready document
    → retrievable via /api/knowledge/search."""
    u = register(client, "fub01-inline")
    cid = _collection(u)
    doc = _upload_txt(u, cid, "pharping.txt",
                      (FACT + "\n\n" * 20 + "Extra monsoon notes.").encode())
    assert doc["status"] == "processing"

    doc = _wait_document_ready(u, doc["document_id"])
    assert doc["status"] == "ready", doc
    assert doc["chunks"] > 0

    body = _search(u, "Pharping ridge observatory monsoon cloud-base",
                   cid)
    assert body["results"], body
    assert body["results"][0]["document_name"] == "pharping.txt"


# ---------------------------------------------------------------- journey 2

def _sydney_settings(tmp_path: Path):
    """Same flag set as test_sydney_unified.ALL_SYDNEY_FLAGS."""
    from test_sydney_unified import make_sydney_settings
    return make_sydney_settings(tmp_path)


def test_upload_txt_ready_via_sydney_parse_job(tmp_path):
    """Durable path: upload hands ingest to ``sydney.parse_document``; the
    document still reaches ``ready`` and is searchable."""
    app = create_app(_sydney_settings(tmp_path),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        u = register(client, "fub01-syd")
        cid = _collection(u)
        doc = _upload_txt(u, cid, "pharping-syd.txt", FACT.encode())
        assert doc["status"] == "processing"
        assert doc.get("ingest_status") == "queued"
        assert doc.get("job_id")

        # document GET surfaces the durable job alongside doc status
        deadline = time.time() + 30.0
        final: dict = {}
        while time.time() < deadline:
            r = u.req("GET", f"/api/knowledge/documents/{doc['document_id']}")
            assert r.status_code == 200, r.text
            final = r.json()
            job = final.get("job") or {}
            if final.get("status") == "ready" and job.get("status") == "succeeded":
                break
            time.sleep(0.1)
        else:
            raise AssertionError(f"document never reached ready via job: {final}")
        assert final["status"] == "ready"
        assert final["job"]["kind"] == "sydney.parse_document"
        assert final["chunks"] > 0

        body = _search(u, "Pharping ridge observatory", cid)
        assert body["results"], body
        assert body["results"][0]["document_name"] == "pharping-syd.txt"


# ---------------------------------------------------------------- journey 3

V5_FLAGS = {"source_intake_v1": True, "intake_capture_v1": True,
            "intake_import_v1": True, "intake_index_v1": True}


def _v5_app(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": dict(V5_FLAGS),
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return create_app(load_settings(tmp_path / "config.json", tmp_path),
                      frontend_dist=tmp_path / "nodist")


def test_v5_intake_local_doc_capture_import_index(tmp_path):
    """Flag-on v5 intake for a ``local_doc`` source: the five distinct ops —
    browse/inspect stay transient, capture persists a snapshot, import creates
    the knowledge document, index runs the real ingest pipeline → ready →
    searchable."""
    # local_doc must live under an allowed root (data_root or knowledge_paths)
    inbox = tmp_path / "data" / "intake-inbox"
    inbox.mkdir(parents=True)
    src_file = inbox / "pharping-notes.txt"
    src_file.write_text(FACT + "\n\nProvenance: field notebook scan.")

    with TestClient(_v5_app(tmp_path)) as client:
        u = register(client, "fub01-v5")

        # register + transient ops (browse/inspect persist nothing)
        r = u.req("POST", "/api/v5/intake/sources",
                  json={"kind": "local_doc", "uri": str(src_file),
                        "name": "pharping-notes"})
        assert r.status_code == 201, r.text
        src = r.json()
        sid = src["source_id"]
        assert src["status"] == "proposed"

        r = u.req("POST", f"/api/v5/intake/sources/{sid}/browse")
        assert r.status_code == 200 and r.json()["ok"] is True
        r = u.req("POST", f"/api/v5/intake/sources/{sid}/inspect")
        insp = r.json()
        assert r.status_code == 200 and insp["transient"] is True
        assert insp["status"] == "complete" and "Pharping" in insp["text"]

        # capture → import → index
        r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
        assert r.status_code == 200, r.text
        assert r.json()["snapshot"]["version"] == 1

        cid = _collection(u)
        r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
                  json={"collection_id": cid})
        assert r.status_code == 200, r.text
        doc_id = r.json()["document_id"]
        assert r.json()["document_status"] == "processing"

        r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
        assert r.status_code == 200, r.text
        idx = r.json()
        assert idx["ingest"]["status"] == "ready"
        assert idx["ingest"]["chunks"] > 0

        # knowledge-side document reached ready
        doc = _wait_document_ready(u, doc_id)
        assert doc["status"] == "ready" and doc["chunks"] > 0

        # source lifecycle recorded end state
        src = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
        assert src["status"] == "indexed"
        assert src["collection_id"] == cid and src["document_id"] == doc_id

        body = _search(u, "Pharping ridge observatory monsoon", cid)
        assert body["results"], body


def test_v5_intake_master_flag_off_404(tmp_path):
    """Journey requires the flag: with no v5 config the whole surface 404s."""
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    app = create_app(load_settings(tmp_path / "config.json", tmp_path),
                     frontend_dist=tmp_path / "nodist")
    with TestClient(app) as client:
        u = register(client, "fub01-flagoff")
        assert u.req("GET", "/api/v5/intake/sources").status_code == 404
        assert u.req("POST", "/api/v5/intake/sources",
                     json={"kind": "local_doc", "uri": "/tmp/x"}
                     ).status_code == 404
