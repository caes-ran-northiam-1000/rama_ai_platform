"""Focused correctness tests for chunking, ingestion, metadata, expansion and migration."""
from __future__ import annotations
import json
from pathlib import Path

import pytest

from . import index as rag_index
from .index import KnowledgeIndex


def test_embed_input_cap_includes_prefix_question_and_long_sentence(monkeypatch):
    # Deterministic word tokenizer keeps this test independent of a local model.
    monkeypatch.setattr(rag_index, "count_tokens", lambda text: len(str(text).split()))
    chunks = rag_index.enforce_embedding_cap([{"text": "word " * 1000, "question": "lookup id", "record_id": "r-1"}],
                                             max_tokens=64)
    assert chunks and all(rag_index.count_tokens(rag_index.build_embedding_text(c)) <= 64 for c in chunks)
    assert all(c["record_id"] == "r-1" for c in chunks)


def test_short_record_groups_keep_all_row_ids(monkeypatch):
    monkeypatch.setattr(rag_index, "count_tokens", lambda text: len(str(text).split()))
    sections = [{"record": True, "record_index": i, "record_id": f"row-{i}", "text": "few words"}
                for i in range(1, 5)]
    grouped = rag_index._group_short_records(sections, 300)
    assert len(grouped) == 1
    assert grouped[0]["record_ids"] == ["row-1", "row-2", "row-3", "row-4"]
    assert grouped[0]["record_indices"] == [1, 2, 3, 4]


def test_add_chunks_placeholder_and_metadata_roundtrip(tmp_path):
    idx = KnowledgeIndex(tmp_path / "db.sqlite3")
    col = idx.create_collection("test", None)
    doc = idx.create_document(col["collection_id"], "rows.csv", "csv", "hash", 10, None)
    chunk = {"text": "row content", "record_ids": ["row-a", "row-b"], "record_indices": [1, 2],
             "token_count": 2, "strategy": "record", "chunk_index": 0}
    assert idx.add_chunks(doc["document_id"], col["collection_id"], [chunk], 2) == 1
    with idx.connect() as conn:
        row = conn.execute("SELECT meta FROM chunks").fetchone()
    assert json.loads(row["meta"])["record_ids"] == ["row-a", "row-b"]


def test_context_expansion_respects_token_budget_and_dedupes(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_index, "count_tokens", lambda text: len(str(text).split()))
    idx = KnowledgeIndex(tmp_path / "db.sqlite3")
    col = idx.create_collection("test", None)
    doc = idx.create_document(col["collection_id"], "small.md", "md", "hash", 100, None)
    chunks = [{"text": f"section number {i}", "token_count": 3, "chunk_index": i} for i in range(4)]
    idx.add_chunks(doc["document_id"], col["collection_id"], chunks, 1)
    with idx.connect() as conn:
        row = conn.execute("SELECT k.*, d.name document_name, d.meta document_meta_json FROM chunks k "
                            "JOIN documents d USING(document_id) WHERE ord=1").fetchone()
    hit = idx._rows_to_records([row])[0]
    expanded = idx.expand_retrieved_chunks([hit, hit], token_budget=7)
    assert len({r["chunk_id"] for r in expanded}) == len(expanded)
    assert sum(rag_index.count_tokens(r.get("display_text") or r["text"]) for r in expanded) <= 7


def test_migration_is_idempotent_and_first_run_safe(tmp_path):
    from .migrate_chunking_schema import migrate_database
    path = tmp_path / "legacy.sqlite3"
    import sqlite3
    with sqlite3.connect(path) as conn:
        conn.executescript("CREATE TABLE documents(document_id TEXT PRIMARY KEY); CREATE TABLE chunks(chunk_id TEXT PRIMARY KEY, ord INTEGER, text TEXT);")
    assert migrate_database(path)
    assert migrate_database(path)
    with sqlite3.connect(path) as conn:
        assert {r[1] for r in conn.execute("PRAGMA table_info(chunks)")} >= {"parent_id", "strategy", "chunk_index", "token_count"}
        assert {r[1] for r in conn.execute("PRAGMA table_info(documents)")} >= {"word_count", "token_count"}
