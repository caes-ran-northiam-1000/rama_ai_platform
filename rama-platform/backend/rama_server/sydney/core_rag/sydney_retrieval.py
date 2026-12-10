"""Sydney hybrid retrieval adapter.

This module fuses lexical and semantic retrieval results without replacing the
existing Rama retrieval services. It uses Reciprocal Rank Fusion (RRF), which
is stable when lexical and vector scores use incompatible scales.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Callable, Iterable, Mapping, Sequence


@dataclass(frozen=True)
class RetrievedRecord:
    id: str
    text: str
    score: float = 0.0
    collection: str = "default"
    metadata: Mapping[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "text": self.text,
            "score": self.score,
            "collection": self.collection,
            "metadata": dict(self.metadata),
        }


class SydneyRetriever:
    """Fuse lexical and vector retrieval using reciprocal rank fusion."""

    def __init__(
        self,
        lexical_search: Callable[[str, int], Sequence[Mapping]],
        vector_search: Callable[[str, int], Sequence[Mapping]] | None = None,
        rrf_k: int = 60,
        lexical_weight: float = 0.35,
        semantic_weight: float = 0.65,
        final_limit: int = 8,
    ) -> None:
        if rrf_k <= 0:
            raise ValueError("rrf_k must be positive")
        if final_limit <= 0:
            raise ValueError("final_limit must be positive")
        if lexical_weight < 0 or semantic_weight < 0:
            raise ValueError("retrieval weights cannot be negative")
        self.lexical_search = lexical_search
        self.vector_search = vector_search
        self.rrf_k = rrf_k
        self.lexical_weight = lexical_weight
        self.semantic_weight = semantic_weight
        self.final_limit = final_limit

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        lexical_limit: int = 40,
        vector_limit: int = 40,
    ) -> list[RetrievedRecord]:
        query = (query or "").strip()
        if not query:
            return []
        limit = top_k or self.final_limit

        lexical = self._normalize(self.lexical_search(query, lexical_limit))
        semantic = []
        if self.vector_search is not None:
            semantic = self._normalize(self.vector_search(query, vector_limit))

        fused: dict[str, float] = {}
        records: dict[str, RetrievedRecord] = {}

        for rank, record in enumerate(lexical, start=1):
            contribution = self.lexical_weight / (self.rrf_k + rank)
            fused[record.id] = fused.get(record.id, 0.0) + contribution
            records[record.id] = record

        for rank, record in enumerate(semantic, start=1):
            contribution = self.semantic_weight / (self.rrf_k + rank)
            fused[record.id] = fused.get(record.id, 0.0) + contribution
            if record.id not in records:
                records[record.id] = record

        ranked_ids = sorted(fused, key=lambda rid: (-fused[rid], rid))
        output = []
        for rid in ranked_ids[:limit]:
            record = records[rid]
            output.append(
                RetrievedRecord(
                    id=record.id,
                    text=record.text,
                    score=round(fused[rid], 6),
                    collection=record.collection,
                    metadata=record.metadata,
                )
            )
        return output

    @staticmethod
    def _normalize(rows: Iterable[Mapping]) -> list[RetrievedRecord]:
        records: dict[str, RetrievedRecord] = {}
        for row in rows or []:
            rid = str(row.get("id") or "").strip()
            text = str(row.get("text") or row.get("content") or "").strip()
            if not rid or not text:
                continue
            if rid in records:
                continue
            records[rid] = RetrievedRecord(
                id=rid,
                text=text,
                score=float(row.get("score") or 0.0),
                collection=str(row.get("collection") or "default"),
                metadata=dict(row.get("metadata") or {}),
            )
        return list(records.values())
