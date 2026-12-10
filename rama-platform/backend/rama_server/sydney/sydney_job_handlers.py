"""Job handlers for Sydney background work.

These handlers define the work to be performed, not the Rama-specific service
calls. The implementation agent must connect them to Rama's ingestion,
embedding, export, and reindex services.
"""
from __future__ import annotations

from typing import Any
from collections.abc import Mapping


def validate_payload(payload: Mapping[str, Any], required: set[str]) -> None:
    missing = sorted(required - set(payload))
    if missing:
        raise ValueError(f"missing required job fields: {', '.join(missing)}")


def reindex_collection(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    validate_payload(payload, {"collection_id"})
    # TODO: Call Rama's real reindex service.
    # return rama_knowledge.reindex_collection(payload["collection_id"])
    raise NotImplementedError("Connect Rama knowledge reindex service")


def embed_collection(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    validate_payload(payload, {"collection_id"})
    # TODO: Call Rama's embedding backfill service.
    # return rama_embeddings.backfill_collection(payload["collection_id"])
    raise NotImplementedError("Connect Rama embedding service")


def export_user_data(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    validate_payload(payload, {"user_id", "export_path"})
    # TODO: Call Rama's account export service.
    # return rama_accounts.export_user_data(payload["user_id"], payload["export_path"])
    raise NotImplementedError("Connect Rama account export service")


def ingest_document(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    validate_payload(payload, {"collection_id", "document_id", "source_path"})
    # TODO: Call Rama's parser, chunker, indexer, and embedding pipeline.
    # return rama_rag.ingest_document(**payload)
    raise NotImplementedError("Connect Rama document ingestion service")


SYDNEY_JOB_HANDLERS = {
    "sydney.reindex_collection": reindex_collection,
    "sydney.embed_collection": embed_collection,
    "sydney.export_user_data": export_user_data,
    "sydney.ingest_document": ingest_document,
}
