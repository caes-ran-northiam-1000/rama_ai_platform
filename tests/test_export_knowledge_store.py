import json
import sqlite3
from pathlib import Path

import pytest

from scripts.export_knowledge_store import export_knowledge_store


def _create_indexed_db(path: Path, count: int) -> None:
    from rama_server.rag.ragplus import ensure_schema

    with sqlite3.connect(path) as conn:
        ensure_schema(conn)
        for i in range(count):
            record_id = f"record-{i}"
            conn.execute(
                "INSERT INTO ragplus_records(record_id, collection, kind, title, text, tags, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (record_id, "collection-1", "text", f"title-{i}", f"text-{i}", "[]", "now", "now"),
            )
            conn.execute(
                "INSERT INTO ragplus_lineage(record_id, status, source_system, content_sha256) "
                "VALUES (?, 'ready', 'test', ?)",
                (record_id, f"hash-{i}"),
            )
            conn.execute(
                "INSERT INTO ragplus_chunks(chunk_id, record_id, ordinal, locator, question, text, token_count) "
                "VALUES (?, ?, 0, 'chunk:0', '', ?, 1)",
                (f"chunk-{i}", record_id, f"text-{i}"),
            )


def test_export_replaces_only_knowledge_files_when_requested(tmp_path):
    database = tmp_path / "knowledge.sqlite3"
    output = tmp_path / "knowledge_store"
    output.mkdir()
    extra = output / "keep.txt"
    extra.write_text("untouched")
    _create_indexed_db(database, 5)

    assert export_knowledge_store(database, output) == {
        "records": 5, "chunks": 5, "lineage": 5,
    }
    initial_chunks = [json.loads(line) for line in (output / "chunks.jsonl").read_text().splitlines()]
    assert len(initial_chunks) == 5

    with pytest.raises(FileExistsError):
        export_knowledge_store(database, output)

    database.unlink()
    _create_indexed_db(database, 6)
    assert export_knowledge_store(database, output, replace=True) == {
        "records": 6, "chunks": 6, "lineage": 6,
    }
    replaced_chunks = [json.loads(line) for line in (output / "chunks.jsonl").read_text().splitlines()]
    assert len(replaced_chunks) == 6
    assert replaced_chunks[-1]["chunk_id"] == "chunk-5"
    assert extra.read_text() == "untouched"


def test_export_supports_an_empty_index(tmp_path):
    database = tmp_path / "knowledge.sqlite3"
    output = tmp_path / "knowledge_store"
    _create_indexed_db(database, 0)

    assert export_knowledge_store(database, output) == {
        "records": 0, "chunks": 0, "lineage": 0,
    }
    assert all(
        (output / name).is_file() and (output / name).read_text() == ""
        for name in ("records.jsonl", "chunks.jsonl", "lineage.jsonl")
    )
