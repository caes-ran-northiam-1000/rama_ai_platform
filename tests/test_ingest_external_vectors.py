import asyncio

from rama_server.rag import ingest


def test_ingestion_indexes_chunks_without_running_embedding_model(tmp_path, monkeypatch):
    source = tmp_path / "source.txt"
    source.write_text("indexed text")

    class Models:
        embedder = object()

        async def embed(self, texts):
            raise AssertionError("RMS ingestion must not generate vectors")

    class Index:
        embeddings = None

        def add_chunks(self, document_id, collection_id, chunks, sections, vectors, model):
            assert document_id == "doc-1"
            assert collection_id == "collection-1"
            assert sections == 1
            assert vectors is None
            assert model is None
            return len(chunks)

        def fail_document(self, document_id, error):
            raise AssertionError(f"Unexpected ingest failure: {error}")

    monkeypatch.setattr(ingest, "parse_file", lambda *_: ("text", [{"text": "indexed text"}]))
    monkeypatch.setattr(
        ingest, "chunk_sections",
        lambda *_: [{"text": "indexed text", "token_count": 2}],
    )
    monkeypatch.setattr(ingest, "enforce_embedding_cap", lambda chunks: chunks)

    result = asyncio.run(ingest.ingest_path(
        Index(), Models(), "external-model", "doc-1", "collection-1",
        source, "source.txt", delete_after=False,
    ))

    assert result["status"] == "ready"
    assert result["chunks"] == 1
    assert result["embedding_status"] == "external"
