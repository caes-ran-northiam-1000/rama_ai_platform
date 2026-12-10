import asyncio
import json

import numpy as np
import pytest

from rama_server.rag.file_store import (
    FileVectorStore, VectorStoreError, generate_vector_store,
)
from rama_server.data_paths import knowledge_database_path, store_files, store_path


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _make_store(tmp_path, status="complete"):
    data = tmp_path / "data"
    knowledge = data / "knowledge_store"
    vectors_dir = data / "vector_store" / "test-embed"
    knowledge.mkdir(parents=True)
    vectors_dir.mkdir(parents=True)
    _write_jsonl(knowledge / "records.jsonl", [
        {"record_id": "r1", "collection": "global", "kind": "note",
         "title": "Impulse", "tags": "[]", "extensions": "{}",
         "created_at": "2026-01-01"},
        {"record_id": "r2", "collection": "global", "kind": "note",
         "title": "Other", "tags": "[]", "extensions": "{}",
         "created_at": "2026-01-01"},
    ])
    _write_jsonl(knowledge / "chunks.jsonl", [
        {"chunk_id": "c1", "record_id": "r1", "ordinal": 0,
         "locator": "p1", "question": "", "text": "linear and angular impulse"},
        {"chunk_id": "c2", "record_id": "r2", "ordinal": 0,
         "locator": "p1", "question": "", "text": "unrelated text"},
    ])
    _write_jsonl(knowledge / "lineage.jsonl", [
        {"record_id": "r1", "status": "ready", "document_id": "d1",
         "source_uri": "record:r1"},
        {"record_id": "r2", "status": "ready", "document_id": "d2",
         "source_uri": "record:r2"},
    ])
    vectors = np.asarray([[1, 0], [0, 1]], dtype=np.float32)
    np.save(vectors_dir / "vectors.npy", vectors, allow_pickle=False)
    (vectors_dir / "ids.json").write_text(json.dumps(["c1", "c2"]), encoding="utf-8")
    (vectors_dir / "manifest.json").write_text(json.dumps({
        "model": "test-embed", "dimensions": 2, "count": 2, "status": status,
    }), encoding="utf-8")
    return data


def test_active_file_search_fetches_text_by_chunk_id_without_database(tmp_path):
    data = _make_store(tmp_path)
    store = FileVectorStore(data)
    store.activate("test-embed")

    results, info = store.search(["impulse"], [[1, 0]], "test-embed",
                                 ["global"], 5)

    assert results[0]["chunk_id"] == "c1"
    assert results[0]["vector_score"] == pytest.approx(1.0)
    assert results[0]["text"] == "linear and angular impulse"
    assert results[0]["record_id"] == "r1"
    assert info == {"backend": "vector_store", "model": "test-embed",
                    "embedding_mismatch_count": 0}
    assert not (data / "knowledge.sqlite3").exists()


def test_activation_refuses_incomplete_vector_manifest(tmp_path):
    store = FileVectorStore(_make_store(tmp_path, status="incomplete"))

    with pytest.raises(VectorStoreError, match="not complete"):
        store.activate("test-embed")


def test_manual_generation_writes_complete_ordered_vector_store(tmp_path):
    data = _make_store(tmp_path)
    output = data / "generated"

    async def embed_batch(texts):
        return [[1.0, 0.0] if "impulse" in text else [0.0, 1.0]
                for text in texts]

    manifest = asyncio.run(generate_vector_store(
        data / "knowledge_store", output, "manual-model", 2, embed_batch))

    assert manifest["status"] == "complete"
    assert manifest["count"] == 2
    assert json.loads((output / "manual-model" / "ids.json").read_text()) == ["c1", "c2"]
    store = FileVectorStore(data)
    store.vector_root = output
    store.active_path = output / "active.json"
    store.activate("manual-model")
    results, _ = store.search(["impulse"], [[1, 0]], "manual-model", ["global"], 1)
    assert results[0]["chunk_id"] == "c1"


def test_manual_generation_dry_run_does_not_create_output(tmp_path):
    data = _make_store(tmp_path)
    output = data / "generated"

    async def fail_if_called(_texts):
        raise AssertionError("dry-run must not call the embedding backend")

    result = asyncio.run(generate_vector_store(
        data / "knowledge_store", output, "manual-model", 2,
        fail_if_called, dry_run=True))

    assert result["status"] == "dry-run"
    assert not output.exists()


def test_cancelled_generation_never_publishes_a_complete_partial_store(tmp_path):
    data = _make_store(tmp_path)
    output = data / "generated"

    async def cancel_after_first_batch(_texts):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(generate_vector_store(
            data / "knowledge_store", output, "cancelled-model", 2,
            cancel_after_first_batch, batch_size=1))

    target = output / "cancelled-model"
    assert not target.exists()
    staging = list(output.glob(".cancelled-model.building-*"))
    assert len(staging) == 1
    manifest = json.loads((staging[0] / "manifest.json").read_text())
    assert manifest["status"] == "incomplete"


def test_changed_only_generation_reuses_unchanged_chunk_vectors(tmp_path):
    data = _make_store(tmp_path)
    output = data / "generated"
    calls = []

    async def embed_batch(texts):
        calls.append(list(texts))
        return [[float(index + 1), 0.0] for index, _ in enumerate(texts)]

    asyncio.run(generate_vector_store(
        data / "knowledge_store", output, "incremental-model", 2, embed_batch))
    changed_chunks = data / "knowledge_store" / "chunks.jsonl"
    rows = [json.loads(line) for line in changed_chunks.read_text().splitlines()]
    rows[1]["text"] = "updated unrelated text"
    _write_jsonl(changed_chunks, rows)

    result = asyncio.run(generate_vector_store(
        data / "knowledge_store", output, "incremental-model", 2, embed_batch,
        rebuild_changed_only=True))

    assert result["changed"] == 1
    assert result["reused"] == 1
    assert sum(len(call) for call in calls) == 3
    store = output / "incremental-model"
    assert json.loads((store / "ids.json").read_text()) == ["c1", "c2"]
    vectors = np.load(store / "vectors.npy", allow_pickle=False)
    np.testing.assert_array_equal(vectors[0], [1.0, 0.0])
    assert json.loads((store / "manifest.json").read_text())["status"] == "complete"


def test_grouped_paths_activate_only_after_knowledge_store_switch(tmp_path):
    assert store_path(tmp_path, "v4", "v4.sqlite3") == tmp_path / "v4.sqlite3"
    (tmp_path / "knowledge_store").mkdir()
    assert store_path(tmp_path, "v4", "v4.sqlite3") == tmp_path / "v4" / "v4.sqlite3"


def test_grouped_store_discovery_and_archived_knowledge_database(tmp_path):
    legacy = tmp_path / "v5_events.sqlite3"
    legacy.touch()
    assert store_files(tmp_path, "v5", "v5_*.sqlite3") == [legacy]

    (tmp_path / "knowledge_store").mkdir()
    grouped = tmp_path / "v5"
    grouped.mkdir()
    grouped_db = grouped / legacy.name
    grouped_db.touch()
    assert store_files(tmp_path, "v5", "v5_*.sqlite3") == [grouped_db]

    archive = tmp_path / "archive"
    archive.mkdir()
    archived_db = archive / "knowledge.sqlite3"
    archived_db.touch()
    assert knowledge_database_path(tmp_path) == archived_db
