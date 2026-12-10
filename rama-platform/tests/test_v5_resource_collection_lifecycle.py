"""WP-03 regression: direct resource resolution respects collection lifecycle."""
from __future__ import annotations

import pytest

from rama_server.rag.index import KnowledgeIndex
from rama_server.v5.resources import ResolutionError, resolve


class _Principal:
    user_id = "owner-1"


def _request(index: KnowledgeIndex):
    class State:
        pass

    class App:
        pass

    class Request:
        pass

    request = Request()
    request.app = App()
    request.app.state = State()
    request.app.state.index = index
    return request


@pytest.mark.parametrize("collection_status", ["archived", "deleted", "purged", "unknown"])
def test_document_resolution_denies_non_active_collection(
    tmp_path, collection_status: str
) -> None:
    index = KnowledgeIndex(tmp_path / f"{collection_status}.sqlite3")
    collection = index.create_collection("Scoped", owner_id="owner-1")
    document = index.create_document(
        collection["collection_id"], "source.txt", "text", "sha-" + collection_status, 10, "owner-1"
    )
    index.set_collection_status(collection["collection_id"], collection_status)

    with pytest.raises(ResolutionError):
        resolve(
            _request(index),
            f"rama://document/{document['document_id']}",
            _Principal(),
        )


def test_document_resolution_allows_active_collection(tmp_path) -> None:
    index = KnowledgeIndex(tmp_path / "active.sqlite3")
    collection = index.create_collection("Scoped", owner_id="owner-1")
    document = index.create_document(
        collection["collection_id"], "source.txt", "text", "sha-active", 10, "owner-1"
    )

    result = resolve(
        _request(index),
        f"rama://document/{document['document_id']}",
        _Principal(),
    )
    assert result.ref.id == document["document_id"]
    assert result.source_status == "processing"


def test_legacy_null_collection_status_defaults_active(tmp_path) -> None:
    index = KnowledgeIndex(tmp_path / "legacy.sqlite3")
    collection = index.create_collection("Legacy", owner_id="owner-1")
    document = index.create_document(
        collection["collection_id"], "source.txt", "text", "sha-legacy", 10, "owner-1"
    )
    # Adapter-shaped legacy row: status omitted/NULL defaults to active.
    class LegacyIndex:
        def get_document(self, document_id):
            return index.get_document(document_id)

        def get_collection(self, collection_id):
            row = index.get_collection(collection_id)
            return {**row, "status": None} if row else None

    result = resolve(
        _request(LegacyIndex()),
        f"rama://document/{document['document_id']}",
        _Principal(),
    )
    assert result.ref.id == document["document_id"]
