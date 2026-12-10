"""WP-13 tests — V5 universal source intake (five distinct actions)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import User, register
from rama_server.app import create_app
from rama_server.settings import load_settings


def _make_app(tmp_path: Path, v5: dict | None = None):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": v5 or {},
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    settings = load_settings(tmp_path / "config.json", tmp_path)
    return create_app(settings, frontend_dist=tmp_path / "nodist")


ALL_FLAGS = {"source_intake_v1": True, "intake_capture_v1": True,
             "intake_import_v1": True, "intake_index_v1": True}
MASTER_ONLY = {"source_intake_v1": True}


@pytest.fixture
def flagged_client(tmp_path):
    with TestClient(_make_app(tmp_path, ALL_FLAGS)) as c:
        yield c


@pytest.fixture
def master_client(tmp_path):
    with TestClient(_make_app(tmp_path, MASTER_ONLY)) as c:
        yield c


@pytest.fixture
def doc_file(tmp_path):
    f = tmp_path / "data" / "inbox" / "notes.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("Rama intake test document.\n\nSecond paragraph about provenance.")
    return f


def _register_source(u: User, uri: str, kind: str = "local_doc", **kw):
    body = {"kind": kind, "uri": str(uri), **kw}
    r = u.req("POST", "/api/v5/intake/sources", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _make_collection(u: User) -> str:
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": "intake-test", "scope": "personal"})
    assert r.status_code == 200, r.text
    return r.json()["collection_id"]


# ------------------------------------------------------------ flag gating --

def test_master_flag_off_404(tmp_path):
    with TestClient(_make_app(tmp_path, {})) as c:
        u = register(c, "noflag")
        r = u.req("GET", "/api/v5/intake/sources")
        assert r.status_code == 404
        r = u.req("POST", "/api/v5/intake/sources",
                  json={"kind": "local_doc", "uri": "/tmp/x"})
        assert r.status_code == 404
        # unauthenticated still 401 — auth dependency runs before flag check
        c.cookies.clear()
        assert c.get("/api/v5/intake/sources").status_code == 401


def test_action_flags_gated_separately(master_client, doc_file):
    """Master on, action flags off → browse/inspect work; capture/import/index 404."""
    u = register(master_client, "masteronly")
    src = _register_source(u, doc_file)
    sid = src["source_id"]

    r = u.req("POST", f"/api/v5/intake/sources/{sid}/browse")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/inspect")
    assert r.status_code == 200 and r.json()["status"] == "complete"

    for action in ("capture", "import", "index"):
        if action == "import":
            r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
                      json={"collection_id": "c1"})
        else:
            r = u.req("POST", f"/api/v5/intake/sources/{sid}/{action}")
        assert r.status_code == 404, (action, r.text)


# ------------------------------------------------------------- lifecycle --

def test_full_lifecycle(flagged_client, doc_file):
    u = register(flagged_client, "lifecycle")
    sha = hashlib.sha256(doc_file.read_bytes()).hexdigest()

    src = _register_source(u, doc_file, name="notes",
                           visibility="private",
                           origin_meta={"campaign": "wp13"})
    sid = src["source_id"]
    assert src["status"] == "proposed" and src["version"] == 0
    assert src["content_hash"] is None and src["fetched_at"] is None
    assert src["visibility"] == "private"
    assert src["origin_meta"]["campaign"] == "wp13"
    # provenance fields exist but are empty pre-capture
    assert "owner_id" in src and "created_by" in src

    # inspect — transient, persists nothing
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/inspect")
    body = r.json()
    assert r.status_code == 200
    assert body["transient"] is True and body["status"] == "complete"
    assert "provenance" in body["text"]
    assert body["truncated"] is False
    src_after = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
    assert src_after["status"] == "proposed"  # inspect changed nothing
    assert src_after["snapshot_count"] == 0

    # capture — versioned snapshot + provenance
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    cap = r.json()
    assert r.status_code == 200, r.text
    snap = cap["snapshot"]
    assert snap["version"] == 1 and snap["method"] == "file_copy"
    assert snap["content_hash"] == sha
    assert snap["bytes"] == doc_file.stat().st_size
    assert snap["fetched_at"]
    prov = cap["provenance"]
    assert prov["origin"] == str(doc_file.resolve()) or prov["origin"].endswith("notes.txt")
    assert prov["content_hash"] == sha and prov["fetched_at"]

    src = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
    assert src["status"] == "captured" and src["version"] == 1
    assert src["content_hash"] == sha and src["fetched_at"]

    # import — requires collection; creates document row, NOT chunks yet
    col_id = _make_collection(u)
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
              json={"collection_id": col_id})
    imp = r.json()
    assert r.status_code == 200, r.text
    assert imp["document_id"] and imp["collection_id"] == col_id
    doc = u.req("GET", f"/api/knowledge/documents/{imp['document_id']}").json()
    assert doc["status"] == "processing"  # imported ≠ indexed

    # index — runs the real ingest pipeline
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    idx = r.json()
    assert r.status_code == 200, r.text
    assert idx["ingest"]["status"] == "ready"
    assert idx["ingest"]["chunks"] > 0

    src = u.req("GET", f"/api/v5/intake/sources/{sid}").json()
    assert src["status"] == "indexed"
    doc = u.req("GET", f"/api/knowledge/documents/{imp['document_id']}").json()
    assert doc["status"] == "ready" and doc["chunks"] > 0

    # idempotent re-index: no duplicate chunks
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.json()["already_indexed"] is True
    doc2 = u.req("GET", f"/api/knowledge/documents/{imp['document_id']}").json()
    assert doc2["chunks"] == doc["chunks"]

    # snapshots endpoint lists version lineage
    snaps = u.req("GET", f"/api/v5/intake/sources/{sid}/snapshots").json()
    assert len(snaps["snapshots"]) == 1
    assert snaps["snapshots"][0]["version"] == 1


def test_ordering_enforced(flagged_client, doc_file):
    """import/index before capture → 409; import before index is required."""
    u = register(flagged_client, "ordering")
    src = _register_source(u, doc_file)
    sid = src["source_id"]
    col_id = _make_collection(u)

    r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
              json={"collection_id": col_id})
    assert r.status_code == 409
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.status_code == 409

    u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.status_code == 409  # captured but not imported


def test_capture_twice_versions(flagged_client, doc_file):
    u = register(flagged_client, "versions")
    src = _register_source(u, doc_file)
    sid = src["source_id"]
    u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.json()["snapshot"]["version"] == 2
    snaps = u.req("GET", f"/api/v5/intake/sources/{sid}/snapshots").json()
    assert [s["version"] for s in snaps["snapshots"]] == [2, 1]


def test_authz_private_and_shared(flagged_client, doc_file):
    u1 = register(flagged_client, "owner1")
    u2 = register(flagged_client, "other2")
    src = _register_source(u1, doc_file, visibility="private")
    sid = src["source_id"]

    # other user cannot see private source (404, not 403)
    r = u2.req("GET", f"/api/v5/intake/sources/{sid}")
    assert r.status_code == 404
    r = u2.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code == 404
    assert all(s["source_id"] != sid for s in
               u2.req("GET", "/api/v5/intake/sources").json()["sources"])

    # Prompt 08 final patch: only private visibility is supported in
    # this release — shared/workspace registration is rejected 422.
    r = u1.req("POST", "/api/v5/intake/sources",
               json={"kind": "local_doc", "uri": str(doc_file),
                     "visibility": "shared"})
    assert r.status_code == 422


def test_api_kind_unsupported_ops(flagged_client):
    u = register(flagged_client, "apiuser")
    # Non-http api origins have no fetch contract — ops stay unsupported.
    src = _register_source(u, "api://internal/feed", kind="api")
    sid = src["source_id"]
    assert src["kind"] == "api" and src["status"] == "proposed"

    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code == 422
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/inspect")
    assert r.status_code == 422
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/browse")
    assert r.status_code == 200 and r.json()["status"] == "unsupported"

    # http(s) api endpoints DO have a fetch contract now — capture/browse
    # route through the hardened fetch path (result depends on network;
    # the contract is that they are not rejected as 'unsupported').
    src2 = _register_source(u, "https://api.example.com/v1/feed", kind="api")
    sid2 = src2["source_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid2}/browse")
    assert r.status_code == 200
    assert r.json().get("status") != "unsupported"


def test_local_doc_outside_roots_rejected(flagged_client, tmp_path):
    u = register(flagged_client, "escape")
    outside = tmp_path / "outside.txt"
    outside.write_text("nope")
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "local_doc", "uri": str(outside)})
    assert r.status_code == 422


def test_url_kind_validates_scheme(flagged_client):
    u = register(flagged_client, "urlval")
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "url", "uri": "file:///etc/passwd"})
    assert r.status_code == 422
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "url", "uri": "http://127.0.0.1:9/x"})
    assert r.status_code == 422  # SSRF guard: loopback rejected
