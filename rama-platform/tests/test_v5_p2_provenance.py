"""P2-02/P2-03 tests — intake→index provenance continuity + hash domains.

Covers:
- v5 intake ``index`` action records a ProvenanceRecord (source_id,
  content_hash, sections_hash, output_hash, parser version, status,
  snapshot_version) in ``v5_parse.sqlite3`` for every indexed document.
- The ``content_hash`` dual-meaning fix: raw-byte sha256 vs canonical-JSON
  sections hash are separate fields/domains.
- Document row metadata carries intake source_id + snapshot version.
- ProvenanceStore round-trip incl. new columns.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import User, register
from rama_server.app import create_app
from rama_server.rag.index import KnowledgeIndex, sha256_file
from rama_server.settings import load_settings
from rama_server.v5.parse import (
    ExtractionStatus,
    ProvenanceStore,
    normalize_file,
    normalize_sections,
    try_normalize_file,
)
from rama_server.v5.parse.models import canonical_json, sha256_text

ALL_FLAGS = {"source_intake_v1": True, "intake_capture_v1": True,
             "intake_import_v1": True, "intake_index_v1": True}


def _make_app(tmp_path: Path):
    cfg = {
        "paths": {"users_store": "users",
                  "feedback_store": "data/feedback/feedback.tsv",
                  "knowledge_store": "corpus"},
        "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
        "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
        "v5": dict(ALL_FLAGS),
    }
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    settings = load_settings(tmp_path / "config.json", tmp_path)
    return create_app(settings, frontend_dist=tmp_path / "nodist")


@pytest.fixture
def client(tmp_path):
    with TestClient(_make_app(tmp_path)) as c:
        yield c


@pytest.fixture
def doc_file(tmp_path):
    f = tmp_path / "data" / "inbox" / "notes.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("Rama P2 provenance document.\n\nSecond paragraph on hashes.")
    return f


def _prov_db(tmp_path: Path) -> Path:
    return tmp_path / "data" / "v5_parse.sqlite3"


def _full_index_flow(u: User, doc_file: Path):
    """register → capture → import → index; returns (source, doc_id)."""
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "local_doc", "uri": str(doc_file), "name": "notes"})
    assert r.status_code == 201, r.text
    sid = r.json()["source_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
    assert r.status_code == 200, r.text
    assert r.json()["snapshot"]["version"] == 1
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": "p2-prov", "scope": "personal"})
    col_id = r.json()["collection_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/import",
              json={"collection_id": col_id})
    assert r.status_code == 200, r.text
    doc_id = r.json()["document_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.status_code == 200, r.text
    assert r.json()["ingest"]["status"] == "ready"
    return sid, doc_id


# ------------------------------------------------------- intake → provenance

def test_intake_index_records_provenance(client, tmp_path, doc_file):
    u = register(client, "provuser")
    sid, doc_id = _full_index_flow(u, doc_file)

    store = ProvenanceStore(_prov_db(tmp_path))
    try:
        row = store.get(doc_id)
        assert row is not None, "index must persist a ProvenanceRecord"
        assert row["source_id"] == sid               # intake source id
        assert row["document_id"] == doc_id
        # content_hash domain = raw snapshot/input bytes (== documents.sha256)
        assert row["content_hash"] == sha256_file(doc_file)
        assert row["content_hash"] == hashlib.sha256(
            doc_file.read_bytes()).hexdigest()
        # parser-output fingerprint — separate field, separate domain
        assert row["sections_hash"] and len(row["sections_hash"]) == 64
        assert row["sections_hash"] != row["content_hash"]
        assert len(row["output_hash"]) == 64
        assert row["output_hash"] != row["content_hash"]
        assert row["parser_name"] == "rama_server.rag.parsers"
        assert row["parser_version"]
        assert row["status"] == ExtractionStatus.COMPLETE.value
        assert row["snapshot_version"] == 1
        assert row["kind"] == "text"
        # full normalized payload persisted for Phase-3 consumers
        assert row["payload"]["normalized"]["schema_version"]
        assert row["payload"]["normalized"]["provenance"]["source_id"] == sid
        # ingest outcome captured alongside
        assert row["payload"]["ingest"]["status"] == "ready"
    finally:
        store.close()


def test_intake_index_idempotent_backfills_provenance(client, tmp_path, doc_file):
    """Second index call is already_indexed and must not duplicate/fail."""
    u = register(client, "idemuser")
    sid, doc_id = _full_index_flow(u, doc_file)
    r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
    assert r.json()["already_indexed"] is True
    store = ProvenanceStore(_prov_db(tmp_path))
    try:
        rows = store.get_by_source_id(sid)
        assert len(rows) == 1  # upsert, not a second row
        assert rows[0]["document_id"] == doc_id
    finally:
        store.close()


def test_document_row_carries_intake_meta(client, tmp_path, doc_file):
    u = register(client, "metateuser")
    sid, doc_id = _full_index_flow(u, doc_file)
    doc = u.req("GET", f"/api/knowledge/documents/{doc_id}").json()
    meta = json.loads(doc["meta"]) if isinstance(doc.get("meta"), str) else doc.get("meta")
    assert meta["v5_intake"] is True
    assert meta["v5_source_id"] == sid
    assert meta["v5_snapshot_version"] == 1
    assert meta["v5_snapshot_id"]


def test_failed_parse_still_records_provenance(tmp_path):
    """try_normalize_file failure path → FAILED provenance, honest status."""
    f = tmp_path / "bad.xyz"
    f.write_bytes(b"\x00\x01\x02")
    doc = try_normalize_file(f, source_id="src-bad", document_id="d-bad",
                             snapshot_version=3)
    assert doc.provenance.status == ExtractionStatus.FAILED
    assert doc.provenance.content_hash == sha256_file(f)  # bytes still hashed
    assert doc.provenance.snapshot_version == 3
    store = ProvenanceStore(tmp_path / "v5_parse.sqlite3")
    try:
        store.record("d-bad", doc.provenance)
        row = store.get("d-bad")
        assert row["status"] == "failed"
        assert row["snapshot_version"] == 3
        assert row["content_hash"] == doc.provenance.content_hash
    finally:
        store.close()


# ------------------------------------------------------------- hash domains

def test_content_hash_is_raw_bytes_not_sections_json(tmp_path):
    f = tmp_path / "h.txt"
    f.write_text("alpha\n\nbeta\n", encoding="utf-8")
    doc = normalize_file(f, source_id="s1")
    p = doc.provenance
    # content_hash = sha256 of raw file bytes
    assert p.content_hash == sha256_file(f)
    # sections_hash = sha256 of canonical JSON of parser sections — a
    # different domain; recompute independently via the parser output
    from rama_server.rag.parsers import parse_file
    _kind, sections = parse_file(f, f.name)
    expected_sections_hash = sha256_text(canonical_json(
        [dict(s) for s in sections]))
    assert p.sections_hash == expected_sections_hash
    assert p.sections_hash != p.content_hash
    # output_hash = sha256 of canonical normalized blocks
    block_payload = [b.model_dump(mode="json") for b in doc.blocks]
    assert p.output_hash == sha256_text(canonical_json(block_payload))
    # all three domains distinct for this input
    assert len({p.content_hash, p.sections_hash, p.output_hash}) == 3


def test_normalize_sections_hash_domains_separated():
    """Adapter path without raw bytes: content_hash stays None (no fake
    byte-hash), sections_hash still fingerprints parser output."""
    sections = [{"text": "one", "page": 1}, {"text": "two", "page": 2}]
    doc = normalize_sections(sections, filename="s.pdf", kind="pdf")
    p = doc.provenance
    assert p.content_hash is None           # NOT the old canonical-json hash
    assert p.sections_hash is not None
    assert len(p.sections_hash) == 64
    assert p.output_hash and p.output_hash != p.sections_hash
    # explicit content_hash still honored when provided
    doc2 = normalize_sections(sections, filename="s.pdf", kind="pdf",
                              content_hash="ab" * 32)
    assert doc2.provenance.content_hash == "ab" * 32
    assert doc2.provenance.sections_hash == p.sections_hash  # same sections


def test_provenance_store_roundtrip_new_fields(tmp_path):
    db = tmp_path / "v5_parse.sqlite3"
    s1 = ProvenanceStore(db)
    prov = {"source_id": "s", "content_hash": "c" * 64,
            "sections_hash": "e" * 64, "output_hash": "o" * 64,
            "parser_name": "p", "parser_version": "1",
            "status": "complete", "snapshot_version": 7, "warnings": []}
    s1.record("d1", prov)
    s1.close()
    s2 = ProvenanceStore(db)  # new instance sees persisted columns
    try:
        row = s2.get("d1")
        assert row["content_hash"] == "c" * 64
        assert row["sections_hash"] == "e" * 64
        assert row["snapshot_version"] == 7
    finally:
        s2.close()


def test_normalized_document_serialization_roundtrip(tmp_path):
    from rama_server.v5.parse.models import NormalizedDocument
    f = tmp_path / "rt.md"
    f.write_text("# T\n\nbody text\n", encoding="utf-8")
    doc = normalize_file(f, source_id="s-rt", snapshot_version=2)
    again = NormalizedDocument.model_validate(json.loads(doc.model_dump_json()))
    assert again.provenance.content_hash == doc.provenance.content_hash
    assert again.provenance.sections_hash == doc.provenance.sections_hash
    assert again.provenance.snapshot_version == 2
    assert again.provenance.output_hash == doc.provenance.output_hash


def test_knowledge_index_meta_column_roundtrip(tmp_path):
    idx = KnowledgeIndex(tmp_path / "k.sqlite3")
    col = idx.create_collection("c", "u1")
    doc = idx.create_document(col["collection_id"], "n.txt", "text",
                              "h" * 64, 5, "u1",
                              meta={"v5_source_id": "src-1",
                                    "v5_snapshot_version": 4})
    got = idx.get_document(doc["document_id"])
    meta = json.loads(got["meta"])
    assert meta["v5_source_id"] == "src-1"
    assert meta["v5_snapshot_version"] == 4
    # rows without meta stay NULL/None — backwards compatible
    doc2 = idx.create_document(col["collection_id"], "m.txt", "text",
                               "i" * 64, 5, "u1")
    assert idx.get_document(doc2["document_id"])["meta"] is None
