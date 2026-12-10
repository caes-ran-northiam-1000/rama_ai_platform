"""Reference adapter from Rama retrieval services to Sydney retrieval.

The agent must replace the placeholder callables with the real Rama retrieval
service methods. This module defines the stable seam so Sydney does not need to
know Rama's internal database or index implementation.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol, Sequence

from sydney_retrieval import RetrievedRecord, SydneyRetriever
from sydney_query import SydneyQueryPlanner
from sydney_reranker import SydneyReranker
from sydney_conflicts import ConflictDetector


class LexicalSearch(Protocol):
    def __call__(self, query: str, limit: int) -> Sequence[Mapping[str, Any]]: ...


class VectorSearch(Protocol):
    def __call__(self, query: str, limit: int) -> Sequence[Mapping[str, Any]]: ...


class SydneyRagService:
    """High-level retrieval service for the Sydney prototype."""

    def __init__(
        self,
        lexical_search: LexicalSearch,
        vector_search: VectorSearch | None,
        rrf_k: int = 60,
        lexical_limit: int = 40,
        vector_limit: int = 40,
        final_limit: int = 8,
        enable_reranking: bool = True,
        max_query_expansions: int = 2,
        min_overlap_tokens: int = 8,
    ) -> None:
        self.planner = SydneyQueryPlanner(max_expansions=max_query_expansions)
        self.retriever = SydneyRetriever(
            lexical_search=lexical_search,
            vector_search=vector_search,
            rrf_k=rrf_k,
            final_limit=final_limit,
        )
        self.reranker = SydneyReranker() if enable_reranking else None
        self.conflict_detector = ConflictDetector(min_overlap_tokens=min_overlap_tokens)
        self.lexical_limit = lexical_limit
        self.vector_limit = vector_limit
        self.final_limit = final_limit

    def retrieve(
        self,
        query: str,
        conversation_context: str = "",
        top_k: int | None = None,
    ) -> dict[str, Any]:
        plan = self.planner.plan(query, conversation_context)
        records = self.retriever.retrieve(
            query,
            top_k=top_k or self.final_limit,
            lexical_limit=self.lexical_limit,
            vector_limit=self.vector_limit,
        )

        if self.reranker is not None and records:
            records = self.reranker.rerank(
                query,
                records,
                top_k=top_k or self.final_limit,
            )

        conflicts = self.conflict_detector.detect(records)
        return {
            "query_plan": plan.as_dict(),
            "records": [record.as_dict() for record in records],
            "conflicts": [conflict.as_dict() for conflict in conflicts],
            "source_ids": [record.id for record in records],
        }

    def build_context_block(self, records: Sequence[Mapping[str, Any]]) -> str:
        """Create a bounded, explicit source context block for the model."""
        if not records:
            return "No relevant knowledge records were retrieved."

        lines = ["Retrieved knowledge records:"]
        for index, record in enumerate(records, start=1):
            record_id = str(record.get("id") or f"source_{index}")
            text = str(record.get("text") or "").strip()
            lines.append(f"[{record_id}] {text}")
        lines.append(
            "Use only these record IDs in citations. "
            "If the records do not sufficiently answer the question, say so."
        )
        return "\n\n".join(lines)
