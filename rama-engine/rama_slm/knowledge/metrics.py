"""Small deterministic metrics for ranked knowledge-retrieval benchmarks."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def retrieval_metrics(
    rankings: Mapping[str, Sequence[str]],
    relevant_by_query: Mapping[str, set[str]],
    cutoffs: Sequence[int] = (1, 3, 5, 10),
) -> dict:
    """Return macro-average Precision, Recall, MRR, and nDCG at each cutoff."""
    if not relevant_by_query:
        raise ValueError("At least one labeled benchmark query is required.")
    if any(cutoff < 1 for cutoff in cutoffs):
        raise ValueError("Retrieval metric cutoffs must be positive.")
    result = {f"{metric}@{cutoff}": 0.0 for cutoff in cutoffs for metric in ("precision", "recall", "mrr", "ndcg")}
    for query_id, relevant in relevant_by_query.items():
        if not relevant:
            raise ValueError(f"Benchmark query {query_id!r} has no relevant record IDs.")
        ranked = list(rankings.get(query_id, ()))
        for cutoff in cutoffs:
            top = ranked[:cutoff]
            hits = [record_id for record_id in top if record_id in relevant]
            result[f"precision@{cutoff}"] += len(hits) / cutoff
            result[f"recall@{cutoff}"] += len(hits) / len(relevant)
            first_relevant_rank = next(
                (rank for rank, record_id in enumerate(ranked, start=1) if record_id in relevant),
                None,
            )
            result[f"mrr@{cutoff}"] += (
                1 / first_relevant_rank
                if first_relevant_rank is not None and first_relevant_rank <= cutoff
                else 0.0
            )
            dcg = sum(1 / math.log2(rank + 1) for rank, record_id in enumerate(top, start=1) if record_id in relevant)
            ideal_count = min(len(relevant), cutoff)
            ideal_dcg = sum(1 / math.log2(rank + 1) for rank in range(1, ideal_count + 1))
            result[f"ndcg@{cutoff}"] += dcg / ideal_dcg if ideal_dcg else 0.0
    query_count = len(relevant_by_query)
    return {key: value / query_count for key, value in result.items()}
