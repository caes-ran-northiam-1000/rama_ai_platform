from __future__ import annotations

import math
from typing import Iterable


def precision_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    if k <= 0:
        return 0.0
    return sum(1 for x in ranked_ids[:k] if x in relevant_ids) / k


def recall_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    if not relevant_ids:
        return 0.0
    return sum(1 for x in ranked_ids[:k] if x in relevant_ids) / len(relevant_ids)


def reciprocal_rank(ranked_ids: list[str], relevant_ids: set[str]) -> float:
    for i, item in enumerate(ranked_ids, 1):
        if item in relevant_ids:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked_ids: list[str], relevance: dict[str, float], k: int) -> float:
    def dcg(items):
        return sum((2 ** relevance.get(item, 0.0) - 1) / math.log2(i + 2) for i, item in enumerate(items[:k]))
    ideal = sorted(relevance, key=lambda x: relevance[x], reverse=True)[:k]
    denom = dcg(ideal)
    return dcg(ranked_ids[:k]) / denom if denom else 0.0


def evaluate_rankings(cases: Iterable[dict], search_fn, k_values=(1, 3, 5, 10)) -> dict:
    aggregates = {f"precision@{k}": [] for k in k_values}
    aggregates.update({f"recall@{k}": [] for k in k_values})
    aggregates["mrr"] = []
    aggregates.update({f"ndcg@{k}": [] for k in k_values})
    per_case = []
    for case in cases:
        query = case["query"]
        relevant = set(str(x) for x in case.get("relevant_document_ids", []))
        results = search_fn(query)
        ranked = [str(x.get("document_id")) for x in results]
        relevance = {str(k): float(v) for k, v in (case.get("relevance") or {}).items()}
        for did in relevant:
            relevance.setdefault(did, 1.0)
        row = {"query": query, "retrieved": ranked, "relevant": sorted(relevant),
               "mrr": reciprocal_rank(ranked, relevant)}
        aggregates["mrr"].append(row["mrr"])
        for k in k_values:
            p = precision_at_k(ranked, relevant, k)
            r = recall_at_k(ranked, relevant, k)
            n = ndcg_at_k(ranked, relevance, k)
            aggregates[f"precision@{k}"].append(p)
            aggregates[f"recall@{k}"].append(r)
            aggregates[f"ndcg@{k}"].append(n)
            row[f"precision@{k}"] = p
            row[f"recall@{k}"] = r
            row[f"ndcg@{k}"] = n
        per_case.append(row)
    metrics = {name: (sum(values) / len(values) if values else 0.0) for name, values in aggregates.items()}
    return {"cases": len(per_case), "metrics": metrics, "results": per_case}
