"""Cached vector search: same results as a full scan, and writes invalidate the cache."""
import os
import tempfile

import numpy as np

from rama_server.rag import index as index_module
from rama_server.rag.index import KnowledgeIndex

DIM = 8
MODEL = "test-model"


def _insert(conn, table, values):
    info = conn.execute(f"PRAGMA table_info({table})").fetchall()
    row = {}
    for _cid, name, typ, notnull, default, _pk in info:
        if notnull and default is None:
            row[name] = "" if "TEXT" in (typ or "").upper() else 0
    row.update(values)
    cols = ",".join(row)
    marks = ",".join("?" * len(row))
    conn.execute(f"INSERT OR REPLACE INTO {table}({cols}) VALUES({marks})", tuple(row.values()))


def _add_chunk(conn, i: int, collection: str, vector: np.ndarray) -> None:
    rid, cid = f"r{i}", f"c{i}"
    _insert(conn, "ragplus_records", {"record_id": rid, "collection": collection, "title": f"t{i}",
            "kind": "note", "extensions": "{}", "tags": "[]", "created_at": "2026-01-01",
            "updated_at": "2026-01-01", "text": f"text {i}"})
    _insert(conn, "ragplus_lineage", {"record_id": rid, "status": "ready", "language": "en",
            "source_system": "sys", "document_id": f"d{i}", "source_uri": f"src{i}"})
    _insert(conn, "ragplus_chunks", {"chunk_id": cid, "record_id": rid, "ordinal": 0,
            "text": f"text {i}", "question": "", "locator": "", "token_count": 1})
    _insert(conn, "ragplus_vectors", {"chunk_id": cid, "model": MODEL, "dimensions": DIM,
            "vector": vector.astype(np.float32).tobytes()})


def _index_with_corpus(rng) -> KnowledgeIndex:
    index = KnowledgeIndex(os.path.join(tempfile.mkdtemp(), "k.sqlite3"))
    with index.connect() as conn:
        for i in range(40):
            _add_chunk(conn, i, "A" if i % 3 else "B", rng.standard_normal(DIM))
    return index


def _ids(recs):
    return [(record["chunk_id"], round(record["vector_score"], 6)) for record in recs]


def test_cached_search_ranks_like_a_fresh_scan():
    rng = np.random.RandomState(5)
    index = _index_with_corpus(rng)
    query = rng.standard_normal(DIM).tolist()
    first = _ids(index.vector(query, ["A"], MODEL, 10))
    second = _ids(index.vector(query, ["A"], MODEL, 10))
    assert first == second
    assert len(first) == 10
    scores = [score for _, score in first]
    assert scores == sorted(scores, reverse=True)


def test_write_invalidates_cached_matrix():
    rng = np.random.RandomState(9)
    index = _index_with_corpus(rng)
    query = rng.standard_normal(DIM)
    index.vector(query.tolist(), ["A"], MODEL, 3)
    assert index._vec_cache
    with index.connect() as conn:
        _add_chunk(conn, 999, "A", query / np.linalg.norm(query) * 100)
    assert not index._vec_cache
    top = index.vector(query.tolist(), ["A"], MODEL, 3)
    assert top[0]["chunk_id"] == "c999"


def test_unknown_scope_returns_empty():
    rng = np.random.RandomState(1)
    index = _index_with_corpus(rng)
    assert index.vector(rng.standard_normal(DIM).tolist(), ["nope"], MODEL, 5) == []


def test_missing_model_tag_emits_stored_identity(monkeypatch):
    rng = np.random.RandomState(3)
    index = _index_with_corpus(rng)
    events = []
    monkeypatch.setattr(index_module.BUS, "publish",
                        lambda topic, payload=None: events.append((topic, payload)))

    assert index.vector(np.ones(DIM).tolist(), ["A"], "other-model", 5) == []

    topic, payload = next((topic, payload) for topic, payload in events
                          if topic == "vectorstore.embedding_mismatch")
    assert payload["reason"] == "model_identity_mismatch"
    assert payload["expected_model"] == "other-model"
    assert payload["expected_dimensions"] == DIM
    assert {"model": MODEL, "dimensions": DIM, "vector_count": 26} in payload["stored_identities"]


def test_dimension_mismatch_emits_expected_and_stored_dimensions(monkeypatch):
    rng = np.random.RandomState(4)
    index = _index_with_corpus(rng)
    events = []
    monkeypatch.setattr(index_module.BUS, "publish",
                        lambda topic, payload=None: events.append((topic, payload)))

    assert index.vector([1.0, 0.0], ["A"], MODEL, 5) == []

    topic, payload = next((topic, payload) for topic, payload in events
                          if topic == "vectorstore.embedding_mismatch")
    assert payload["reason"] == "query_dimension_mismatch"
    assert payload["expected_model"] == MODEL
    assert payload["expected_dimensions"] == 2
    assert {"model": MODEL, "dimensions": DIM, "vector_count": 26} in payload["stored_identities"]


def test_empty_scope_emits_missing_vectors_diagnostic(monkeypatch):
    index = KnowledgeIndex(os.path.join(tempfile.mkdtemp(), "empty.sqlite3"))
    events = []
    monkeypatch.setattr(index_module.BUS, "publish",
                        lambda topic, payload=None: events.append((topic, payload)))

    assert index.vector(np.ones(DIM).tolist(), ["guest"], MODEL, 5) == []

    topic, payload = next((topic, payload) for topic, payload in events
                          if topic == "vectorstore.embedding_mismatch")
    assert payload["reason"] == "no_vectors_in_scope"
    assert payload["expected_model"] == MODEL
    assert payload["expected_dimensions"] == DIM
    assert payload["stored_identities"] == []
