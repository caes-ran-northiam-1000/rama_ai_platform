"""Regression coverage for canonical storage and portable deployment refinements."""
import json
import sqlite3

import numpy as np
import pytest

from .file_store import FileVectorStore, VectorStoreError
from .ragplus import ensure_schema, validate_record


def test_canonical_catalog_is_independent_of_sqlite_catalog(tmp_path):
    root = tmp_path / "data"
    knowledge = root / "knowledge_store"
    vectors = root / "vector_store" / "model-a"
    knowledge.mkdir(parents=True)
    vectors.mkdir(parents=True)
    (root / "vector_store" / "active.json").write_text('{"model":"model-a"}')
    (knowledge / "records.jsonl").write_text('{"record_id":"r1","collection":"c1"}\n')
    store = FileVectorStore(root)
    assert store.collection_ids() == ["c1"]
    assert store.collection_catalog()[0]["collection_id"] == "c1"


def test_canonical_catalog_names_content_and_counts_documents_and_chunks(tmp_path):
    root = tmp_path / "data"
    knowledge = root / "knowledge_store"
    knowledge.mkdir(parents=True)
    cid = "14f18770c3d64b1f8fc97f8eda8e0a66"
    (knowledge / "records.jsonl").write_text(
        json.dumps({"record_id": "r1", "collection": cid}) + "\n"
        + json.dumps({"record_id": "r2", "collection": cid}) + "\n")
    (knowledge / "lineage.jsonl").write_text(
        json.dumps({"record_id": "r1", "source_uri": "feedback.jsonl"}) + "\n"
        + json.dumps({"record_id": "r2", "source_uri": "feedback.jsonl"}) + "\n")
    (knowledge / "chunks.jsonl").write_text(
        json.dumps({"chunk_id": "c1", "record_id": "r1"}) + "\n"
        + json.dumps({"chunk_id": "c2", "record_id": "r2"}) + "\n")
    catalog = FileVectorStore(root).collection_catalog()
    assert catalog == [{
        "collection_id": cid, "owner_id": None, "name": "Feedback Corpus",
        "description": "Feedback records used to inform Rama responses and quality review.",
        "documents": 1, "chunks": 2, "scope": "global",
    }]


def test_citation_trail_names_retrieved_records_only_when_needed():
    from .pipeline import _ensure_citation_trail
    records = [{"cite_id": "K1"}, {"cite_id": "K2"}]
    answer, cited, added = _ensure_citation_trail("A concise answer.", records)
    assert answer.endswith("Sources consulted: [K1] [K2]")
    assert cited == ["K1", "K2"] and added

    answer, cited, added = _ensure_citation_trail("Already grounded [K2].", records)
    assert answer.endswith("Additional sources consulted: [K1]")
    assert cited == ["K2", "K1"] and added

    answer, cited, added = _ensure_citation_trail("Grounded [K1] and [K2].", records)
    assert answer == "Grounded [K1] and [K2]."
    assert cited == ["K1", "K2"] and not added

    answer, cited, added = _ensure_citation_trail("General answer.", [])
    assert answer == "General answer." and cited == [] and not added


def test_vector_store_rejects_broken_record_lineage_and_vector_links(tmp_path):
    root = tmp_path / "data"
    knowledge = root / "knowledge_store"
    model = root / "vector_store" / "m"
    knowledge.mkdir(parents=True)
    model.mkdir(parents=True)
    (root / "vector_store" / "active.json").write_text('{"model":"m"}')
    np.save(model / "vectors.npy", np.ones((1, 2), dtype=np.float32))
    (model / "ids.json").write_text('["missing"]')
    (model / "manifest.json").write_text('{"model":"m","dimensions":2,"count":1,"status":"complete"}')
    (knowledge / "records.jsonl").write_text('{"record_id":"r","collection":"c"}\n')
    (knowledge / "lineage.jsonl").write_text('{"record_id":"r","status":"ready"}\n')
    (knowledge / "chunks.jsonl").write_text('{"chunk_id":"present","record_id":"r"}\n')
    with pytest.raises(VectorStoreError, match="absent from knowledge_store"):
        FileVectorStore(root)._load()


def test_vector_store_reuses_validated_files_until_store_changes(tmp_path, monkeypatch):
    from . import file_store as module
    root = tmp_path / "data"
    knowledge = root / "knowledge_store"
    model = root / "vector_store" / "m"
    knowledge.mkdir(parents=True)
    model.mkdir(parents=True)
    (root / "vector_store" / "active.json").write_text('{"model":"m"}')
    np.save(model / "vectors.npy", np.ones((1, 2), dtype=np.float32))
    (model / "ids.json").write_text('["c1"]')
    (model / "manifest.json").write_text(
        '{"model":"m","dimensions":2,"count":1,"status":"complete"}')
    (knowledge / "records.jsonl").write_text(
        '{"record_id":"r1","collection":"c1"}\n')
    (knowledge / "lineage.jsonl").write_text(
        '{"record_id":"r1","status":"ready"}\n')
    (knowledge / "chunks.jsonl").write_text(
        '{"chunk_id":"c1","record_id":"r1"}\n')
    calls = 0
    original = module._read_jsonl

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(module, "_read_jsonl", counted)
    store = FileVectorStore(root)
    first = store._load()
    second = store._load()
    assert first is second
    assert calls == 3


def test_base_schema_parent_is_optional_and_prompts_are_canonical():
    record = validate_record({"record_id":"r", "collection":"c", "kind":"knowledge_qa",
                              "title":"T", "text":"X", "tags":[],
                              "created_at":"2026-12-09T00:00:00Z",
                              "updated_at":"2026-12-09T00:00:00Z"})
    assert record["schema"] == "rama_universal_base_schema"
    assert record["parent_record_id"] is None
    with sqlite3.connect(":memory:") as conn:
        ensure_schema(conn)
        cols = {r[1] for r in conn.execute("pragma table_info(ragplus_chunks)")}
    assert "prompts" in cols  # legacy question remains migration-compatible


def test_required_runtime_backend_does_not_silently_use_echo():
    from rama_server.llm.manager import ModelManager
    assert "echo backend" not in __import__("inspect").getsource(ModelManager.activate_from_config)
