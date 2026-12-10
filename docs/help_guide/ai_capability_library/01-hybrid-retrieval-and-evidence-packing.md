# Hybrid retrieval and evidence packing

**Status:** Reference implementation — source code supplied; explicitly unrun  
**Source:** builder_codes2.md (uploaded 2026-11-27)

## Purpose
RRF, MMR, token-budget packing and retrieval metrics.

## Rama integration review
Reuse existing RAG/Sydney retrieval; this is an algorithm pattern, not a replacement stack. Preserve raw ranks and permissions. Evaluate labelled recall, ranking, diversity, coverage, token budget and latency.

## Adoption and verification gate
Inspect live paths, dependencies, API contracts, authorization, feature flags and tests before adapting. Backend owns durable state and permissions. Keep examples subordinate to the active implementation prompt. Verify with focused tests and proportionate integration evidence; source presence is not production readiness.

## Original source extract (preserved)

~~~text
1. Hybrid retrieval: RRF fusion, MMR diversity, budget packing, metrics

Dense and keyword rankings disagree often. Reciprocal Rank Fusion merges them without needing comparable scores. MMR removes near-duplicate chunks. The packer fills the token budget with the best distinct evidence. The metrics let you tune all of this with numbers.

python
# rama_server/v5/retrieval/hybrid.py
from __future__ import annotations
import hashlib, math
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Sequence

@dataclass(frozen=True, slots=True)
class Hit:
    id: str
    text: str
    score: float = 0.0
    origin: str = ""          # "dense" | "bm25" | "fused"

def rrf(rankings: Sequence[Sequence[Hit]], *, k: int = 60,
        weights: Sequence[float] | None = None) -> list[Hit]:
    """Reciprocal Rank Fusion. Rank-based, so BM25 and cosine scores need no normalisation."""
    weights = weights or [1.0] * len(rankings)
    acc: dict[str, float] = defaultdict(float)
    first: dict[str, Hit] = {}
    for w, ranking in zip(weights, rankings):
        for rank, h in enumerate(ranking, 1):
            acc[h.id] += w / (k + rank)
            first.setdefault(h.id, h)
    return [Hit(first[i].id, first[i].text, s, "fused")
            for i, s in sorted(acc.items(), key=lambda kv: -kv[1])]

def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0

def mmr(cands: Sequence[Hit], vecs: dict[str, Sequence[float]], qvec: Sequence[float],
        *, k: int, lam: float = 0.7) -> list[Hit]:
    """Maximal Marginal Relevance: relevance to the query minus similarity to what is already chosen."""
    pool, chosen = [h for h in cands if h.id in vecs], []
    while pool and len(chosen) < k:
        def value(h: Hit) -> float:
            rel = cosine(qvec, vecs[h.id])
            red = max((cosine(vecs[h.id], vecs[c.id]) for c in chosen), default=0.0)
            return lam * rel - (1 - lam) * red
        best = max(pool, key=value)
        chosen.append(best)
        pool.remove(best)
    return chosen

def pack(hits: Sequence[Hit], *, budget_tokens: int, count: Callable[[str], int]) -> list[Hit]:
    """Greedy fill by rank, skipping exact duplicates. Skips a too-big hit instead of stopping."""
    seen, out, used = set(), [], 0
    for h in hits:
        key = hashlib.sha1(" ".join(h.text.split()).lower().encode()).hexdigest()
        if key in seen:
            continue
        n = count(h.text)
        if used + n > budget_tokens:
            continue
        seen.add(key); out.append(h); used += n
    return out

# ---- evaluation: run these on a labelled set before and after every retrieval change ----
def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    return len(set(ranked[:k]) & relevant) / len(relevant) if relevant else 0.0

def mrr(ranked: Sequence[str], relevant: set[str]) -> float:
    return next((1 / i for i, d in enumerate(ranked, 1) if d in relevant), 0.0)

def ndcg_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    dcg = sum(1 / math.log2(i + 1) for i, d in enumerate(ranked[:k], 1) if d in relevant)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0

Pipeline: dense(q, 50) and bm25(q, 50) → rrf → top 30 → mmr(k=8) → pack. Tune lam, k and the weights against recall_at_k and ndcg_at_k, not by feel.

python
# tests/test_hybrid.py
from rama_server.v5.retrieval.hybrid import Hit, rrf, recall_at_k

def test_rrf_prefers_docs_found_by_both_rankers():
    a = [Hit("x", "x"), Hit("y", "y")]
    b = [Hit("z", "z"), Hit("x", "x")]
    assert rrf([a, b])[0].id == "x"

def test_recall():
    assert recall_at_k(["a", "b", "c"], {"a", "c"}, 2) == 0.5
~~~

## Portability
The pattern can help other AI systems, but Rama-specific paths and helpers are illustrative. Replace them with the host system's canonical contracts, policy and persistence boundaries.
