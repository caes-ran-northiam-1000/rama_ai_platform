"""Internal-corpus retrieval adapter for the v4 research pipeline (RES-002).

The deep-research pipeline historically only accepted corpus evidence
when a caller manually injected ``extra["corpus_sources"]``. This module
provides the first-class adapter: a ``corpus_search`` callable (wired by
the HTTP layer to the knowledge index / answer pipeline) plus the pure
record->source conversion that preserves corpus provenance
(collection / document / chunk / locator / score) separately from web
provenance.

Honesty notes:

- Corpus hits are *internal* evidence — they are labelled
  ``provenance="corpus"`` / ``trust_label="internal_corpus"`` end to end
  and never merge into the web group.
- Chunk text is real extracted content, so hits are NOT snippet-only;
  they are still bounded excerpts (``content_status="chunk_excerpt"``)
  and carry their retrieval score + backend in ``lineage`` for
  reproducibility.
- Permission enforcement happens where the callable is built (the router
  resolves ``visible_collection_ids`` for the requesting principal); the
  pipeline only sees already-authorized collection ids carried in
  ``ResearchRequest.extra["corpus_collection_ids"]``.
"""
from __future__ import annotations

from typing import Any
from collections.abc import Mapping

__all__ = [
    "corpus_record_to_source",
    "corpus_source_key",
    "dedupe_corpus_sources",
]


def corpus_source_key(src: Mapping[str, Any]) -> str:
    """Stable dedup key for a corpus source (chunk > document > url)."""
    lineage = src.get("lineage") or {}
    for key in ("chunk_id", "record_id", "document_id"):
        value = lineage.get(key) or src.get("source_id")
        if value:
            return f"corpus:{key}:{value}"
    return f"corpus:url:{src.get('url') or src.get('title') or ''}"


def corpus_record_to_source(record: Mapping[str, Any],
                            *, retrieved_at: str | None = None) -> dict[str, Any]:
    """Convert one knowledge-index/answer-pipeline record into the
    ``corpus_sources`` dict shape consumed by
    :func:`synthesis.build_evidence_bundle`.

    Accepted record keys (all optional, defensive): ``record_id``,
    ``chunk_id``, ``document_id``, ``document_name``, ``collection_id``,
    ``page``, ``heading``, ``question``, ``text``, ``rrf_score``,
    ``bm25_score``, ``vector_score``, ``relevance``, ``source``.
    """
    text = str(record.get("text") or record.get("content") or "")
    doc_name = str(record.get("document_name") or record.get("title")
                   or "untitled corpus document")
    heading = record.get("heading")
    title = f"{doc_name} — {heading}" if heading else doc_name
    collection_id = str(record.get("collection_id") or "")
    document_id = str(record.get("document_id") or "")
    chunk_id = str(record.get("chunk_id") or record.get("record_id") or "")
    # Stable pseudo-URL keeps the evidence item addressable without
    # pretending corpus chunks are fetchable web resources.
    url = (f"corpus://{collection_id}/{document_id}"
           f"{'#' + chunk_id if chunk_id else ''}")
    lineage = {
        "retrieval": "knowledge_index",
        "collection_id": collection_id or None,
        "document_id": document_id or None,
        "chunk_id": chunk_id or None,
        "record_id": record.get("record_id"),
        "page": record.get("page"),
        "heading": heading,
        "question": record.get("question") or None,
        "source": record.get("source") or record.get("source_type"),
    }
    for score_key in ("rrf_score", "bm25_score", "vector_score",
                      "relevance", "score"):
        value = record.get(score_key)
        if value is not None:
            try:
                lineage[score_key] = float(value)
            except (TypeError, ValueError):
                pass
    return {
        "url": url,
        "title": title,
        "publisher": None,
        "author": None,
        "source_type": "corpus",
        "content_status": "chunk_excerpt",
        "fetch_status": "not_applicable",
        "snippet_only": False,
        "source_id": chunk_id or f"corpus:{document_id or collection_id}",
        "content_hash": None,
        "retrieved_at": retrieved_at,
        "lineage": {k: v for k, v in lineage.items() if v is not None},
        # The chunk text rides in ``snippet``: build_evidence_bundle turns
        # it into a labelled excerpt span when no fetch text exists.
        "snippet": text[:8000],
    }


def dedupe_corpus_sources(sources: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """First-wins dedup by :func:`corpus_source_key`, order preserved."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        key = corpus_source_key(src)
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(src))
    return out
