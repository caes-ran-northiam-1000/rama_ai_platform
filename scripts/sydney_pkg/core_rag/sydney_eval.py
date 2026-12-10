"""Retrieval and answer evaluation harness for Sydney.

The metrics are engineering diagnostics. They do not establish factual
correctness; use human-reviewed gold labels for that purpose.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .sydney_retrieval import RetrievedRecord


@dataclass(frozen=True)
class EvalCase:
    query: str
    relevant_ids: set[str]

    @classmethod
    def from_row(cls, row: dict) -> "EvalCase":
        relevant = row.get("relevant_ids") or row.get("relevant_id") or []
        if isinstance(relevant, str):
            relevant = [relevant]
        return cls(
            query=str(row.get("query") or ""),
            relevant_ids={str(value) for value in relevant},
        )


@dataclass(frozen=True)
class RetrievalMetrics:
    queries: int
    recall_at_k: float
    precision_at_k: float
    mrr: float

    def as_dict(self) -> dict:
        return {
            "queries": self.queries,
            "recall_at_k": round(self.recall_at_k, 4),
            "precision_at_k": round(self.precision_at_k, 4),
            "mrr": round(self.mrr, 4),
        }


def evaluate_retrieval(
    cases: Iterable[EvalCase],
    retrieve_fn,
    k: int = 5,
) -> RetrievalMetrics:
    if k <= 0:
        raise ValueError("k must be positive")
    recalls, precisions, reciprocal_ranks = [], [], []
    count = 0

    for case in cases:
        if not case.query or not case.relevant_ids:
            continue
        results = retrieve_fn(case.query, top_k=k)
        ids = [record.id for record in results][:k]
        relevant = case.relevant_ids
        hits = sum(1 for rid in ids if rid in relevant)
        recalls.append(hits / len(relevant))
        precisions.append(hits / k)
        rr = 0.0
        for rank, rid in enumerate(ids, start=1):
            if rid in relevant:
                rr = 1.0 / rank
                break
        reciprocal_ranks.append(rr)
        count += 1

    if count == 0:
        return RetrievalMetrics(0, 0.0, 0.0, 0.0)
    return RetrievalMetrics(
        queries=count,
        recall_at_k=sum(recalls) / count,
        precision_at_k=sum(precisions) / count,
        mrr=sum(reciprocal_ranks) / count,
    )


def load_cases(path: str | Path) -> list[EvalCase]:
    cases = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            cases.append(EvalCase.from_row(json.loads(line)))
    return cases
