from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

from rama_server.rag.index import KnowledgeIndex, chunk_sections
from rama_server.rag.ragplus import RAGPLUS_CHUNKING, upsert_chunk, validate_record


def _index(tmp_path):
    return KnowledgeIndex(tmp_path / "knowledge.sqlite3")


def _write(index, collection, name="guide.md", text="Rama retrieval uses records and citations.",
           vectors=None, model="embed-a", meta=None):
    digest = hashlib.sha256(text.encode()).hexdigest()
    doc = index.create_document(collection, name, "md", digest, len(text), None, meta=meta)
    chunks = [{"text": text, "chunk_index": 0, "token_count": 8, "heading": "Guide",
               "tags": [" RAG ", "rag", "Knowledge"], "record_index": 0,
               "record_fields": {"topic": "retrieval"}}]
    index.add_chunks(doc["document_id"], collection, chunks, 1, vectors, model if vectors else None)
    return doc


def test_validator_normalizes_tags_and_rejects_bad_kind():
    rec = validate_record({"record_id": "r1", "collection": "c1", "kind": "note_1", "title": "T",
                           "text": "x", "tags": [" RAG ", "rag", "Index"], "created_at": "now",
                           "updated_at": "now", "extensions": {"csv": {"n": 3}}})
    assert rec["tags"] == ["rag", "index"]
    assert rec["extensions"]["csv"]["n"] == 3
    with pytest.raises(ValueError):
        validate_record({**rec, "kind": "Bad Kind"})


def test_chunking_uses_single_ragplus_configuration_and_hard_cap():
    assert RAGPLUS_CHUNKING == {"target_tokens": 800, "max_tokens": 1024, "overlap_tokens": 100}
    chunks = chunk_sections([{"text": " ".join(["token"] * 1300)}])
    assert len(chunks) > 1
    assert max(c["token_count"] for c in chunks) <= RAGPLUS_CHUNKING["max_tokens"]


def test_record_ids_are_stable_for_reimport_and_extensions_round_trip(tmp_path):
    index = _index(tmp_path)
    collection = index.create_collection("c", None)["collection_id"]
    doc = _write(index, collection, meta={"source": "fixture", "custom": {"x": [1, 2]}})
    with index.connect() as conn:
        first = conn.execute("SELECT record_id,extensions FROM ragplus_records").fetchone()
    index.delete_document(doc["document_id"])
    _write(index, collection, meta={"source": "fixture", "custom": {"x": [1, 2]}})
    with index.connect() as conn:
        second = conn.execute("SELECT record_id,extensions FROM ragplus_records").fetchone()
    assert first["record_id"] == second["record_id"]
    assert json.loads(second["extensions"])["rms_ingest"]["document"]["custom"]["x"] == [1, 2]


def test_reimport_is_idempotent_metadata_keeps_chunks_text_change_rebuilds(tmp_path):
    index = _index(tmp_path)
    collection = index.create_collection("c", None)["collection_id"]
    doc = _write(index, collection)
    with index.connect() as conn:
        before = conn.execute("SELECT record_id,revision FROM ragplus_lineage").fetchone()
        rid = before["record_id"]
        chunk_id = conn.execute("SELECT chunk_id FROM ragplus_chunks WHERE record_id=?", (rid,)).fetchone()[0]
        upsert_chunk(conn, record_id=rid, collection=collection, kind="md", title="Renamed",
                     text="Rama retrieval uses records and citations.", tags=["RAG"], extensions={"x": {"ok": True}},
                     status="ready", language="en", source_system="rms_ingest", original_id=None,
                     document_id=doc["document_id"], source_uri="guide.md", revision=1, locator="chunk:0", token_count=8)
        assert conn.execute("SELECT chunk_id FROM ragplus_chunks WHERE record_id=?", (rid,)).fetchone()[0] == chunk_id
        upsert_chunk(conn, record_id=rid, collection=collection, kind="md", title="Renamed",
                     text="Updated source text.", tags=["RAG"], extensions={"x": {"ok": True}},
                     status="ready", language="en", source_system="rms_ingest", original_id=None,
                     document_id=doc["document_id"], source_uri="guide.md", revision=1, locator="chunk:0", token_count=3)
        after = conn.execute("SELECT revision,content_sha256 FROM ragplus_lineage WHERE record_id=?", (rid,)).fetchone()
        assert after["revision"] == 2
        assert after["content_sha256"] == hashlib.sha256(b"Updated source text.").hexdigest()


def test_vector_search_separates_models_and_filters_collection_and_status(tmp_path):
    index = _index(tmp_path)
    allowed = index.create_collection("allowed", None)["collection_id"]
    hidden = index.create_collection("other", None)["collection_id"]
    _write(index, allowed, "a.md", "alpha source", [[1.0, 0.0]], "model-a")
    _write(index, allowed, "b.md", "beta source", [[0.0, 1.0]], "model-b")
    _write(index, hidden, "c.md", "alpha hidden", [[1.0, 0.0]], "model-a")
    assert len(index.vector([1.0, 0.0], [allowed], "model-a")) == 1
    assert index.vector([1.0, 0.0], [allowed], "missing-model") == []
    with index.connect() as conn:
        conn.execute("UPDATE ragplus_lineage SET status='archived' WHERE source_uri='a.md'")
    assert index.vector([1.0, 0.0], [allowed], "model-a") == []


def test_ready_fts_search_and_delete_cleanup(tmp_path):
    index = _index(tmp_path)
    collection = index.create_collection("c", None)["collection_id"]
    doc = _write(index, collection, text="distinctive retrieval phrase")
    hits = index.bm25("distinctive retrieval", [collection])
    assert hits and hits[0]["record_id"] and hits[0]["locator"]
    index.delete_document(doc["document_id"])
    with index.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ragplus_records").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ragplus_chunks").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ragplus_vectors").fetchone()[0] == 0
    assert index.bm25("distinctive retrieval", [collection]) == []


def test_legacy_projection_migration_idempotent(tmp_path):
    index = _index(tmp_path)
    collection = index.create_collection("c", None)["collection_id"]
    doc = index.create_document(collection, "old.txt", "text", "oldhash", 3, None)
    with index.connect() as conn:
        conn.execute("DELETE FROM ragplus_migrations WHERE migration_key='legacy_chunks_to_ragplus_v1'")
        conn.execute("INSERT INTO chunks(chunk_id,document_id,collection_id,ord,text,meta,token_count) VALUES(?,?,?,?,?,?,?)",
                     (f"{doc['document_id']}:0", doc["document_id"], collection, 0, "legacy migration phrase", "{}", 3))
        conn.execute("UPDATE documents SET status='ready' WHERE document_id=?", (doc["document_id"],))
        from rama_server.rag.ragplus import migrate_legacy
        assert migrate_legacy(conn) == 1
        assert migrate_legacy(conn) == 0
    assert index.bm25("legacy migration", [collection])


def test_trusted_feedback_records_without_token_counts_index_cleanly(tmp_path):
    from rama_server.rag.ingest import sync_trusted_feedback

    index = _index(tmp_path)
    result = sync_trusted_feedback(index, [{"feedback_id": "fb-test", "question": "What is Rama?",
                                            "correct_answer": "A test answer", "rating": 5}])
    assert result["records"] == 1
    with index.connect() as conn:
        doc = conn.execute("SELECT status,chunks,token_count FROM documents WHERE name='trusted_feedback.tsv'").fetchone()
        assert tuple(doc) == ("ready", 1, 11)
        assert conn.execute("SELECT COUNT(*) FROM ragplus_records").fetchone()[0] == 1
