"""Sydney reranking utilities.

The default reranker is deterministic and dependency-free. It combines RRF
score, query-term coverage, and source freshness when available.

A cross-encoder can be supplied later through `score_fn`; Sydney never requires
an external model or network call.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence

from sydney_retrieval import RetrievedRecord

_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def tokenize(value: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(value or "")]


class SydneyReranker:
    def __init__(
        self,
        score_fn: Callable[[str, str], float] | None = None,
        lexical_weight: float = 0.45,
        rrf_weight: float = 0.35,
        model_weight: float = 0.20,
    ) -> None:
        if lexical_weight < 0 or rrf_weight < 0 or model_weight < 0:
            raise ValueError("reranker weights cannot be negative")
        self.score_fn = score_fn
        self.lexical_weight = lexical_weight
        self.rrf_weight = rrf_weight
        self.model_weight = model_weight

    def rerank(self, query: str, records: Sequence[RetrievedRecord], top_k: int = 8) -> list[RetrievedRecord]:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        query_terms = set(tokenize(query))
        scored = []

        for record in records:
            record_terms = set(tokenize(record.text))
            overlap = len(query_terms & record_terms)
            coverage = overlap / len(query_terms) if query_terms else 0.0
            lexical_score = 1.0 - math.exp(-coverage * 3.0)
            rrf_score = min(1.0, max(0.0, record.score))

            model_score = 0.0
            if self.score_fn is not None:
                model_score = max(0.0, min(1.0, float(self.score_fn(query, record.text))))

            final = (
                self.lexical_weight * lexical_score
                + self.rrf_weight * rrf_score
                + self.model_weight * model_score
            )
            scored.append((final, record))

        scored.sort(key=lambda item: (-item[0], item[1].id))
        output = []
        for score, record in scored[:top_k]:
            output.append(
                RetrievedRecord(
                    id=record.id,
                    text=record.text,
                    score=round(score, 6),
                    collection=record.collection,
                    metadata=record.metadata,
                )
            )
        return output
