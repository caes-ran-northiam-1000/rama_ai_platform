"""Bounded lexical retrieval helpers for the local workbench."""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import islice


_STOP_WORDS = frozenset({
    "a", "about", "after", "also", "an", "and", "are", "as", "at", "be",
    "because", "before", "between", "both", "but", "by", "can", "could", "did",
    "do", "does", "for", "from", "how", "if", "in", "into", "is", "it", "its",
    "of", "on", "or", "that", "the", "their", "them", "then", "there", "these",
    "they", "this", "those", "through", "to", "under", "using", "was", "what",
    "when", "where", "which", "while", "who", "why", "with", "would", "your",
    "explain", "describe", "define", "discuss", "compare", "contrast", "analyze",
    "analyse", "examine", "evaluate", "critically", "consider", "relationship",
    "implication", "implications", "difference", "differences", "similarity", "similarities",
})
_CLAUSE_SPLIT = re.compile(
    r"[,;:]|\b(?:and|while|whereas|versus|vs\.?|as\s+well\s+as|compared\s+with)\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|[\r\n]+")
_NEGATION = re.compile(r"\b(?:not|no|never|neither|cannot|can't|without|isn't|aren't|wasn't|weren't)\b", re.I)
_ATTRIBUTION = re.compile(
    r"\b(?P<subject>[\w'-]+(?:\s+[\w'-]+){0,4})\s+"
    r"(?:is|was|were|has been|had been)?\s*"
    r"(?P<relation>written|authored|composed|founded|created|taught|attributed)\s+by\s+"
    r"(?P<agent>[\w'-]+(?:\s+[\w'-]+){0,3})\b",
    re.I,
)
_FACT_STOP_WORDS = frozenset({
    "written", "authored", "composed", "founded", "created", "taught",
    "attributed", "according", "source", "reported", "states", "claims",
    "says", "said", "text", "work", "book", "by", "was", "were", "is",
    "has", "had", "been",
})
_MAX_BENCHMARK_RECORDS = 500
_MAX_BENCHMARK_CASES = 100
_MAX_EVIDENCE_RECORDS = 100
_MAX_TEXT_CHARS = 5000
# Evidence-quality gate for answer evaluation: records below this retrieval
# score never reach the pairwise claim-vs-evidence comparison, and at most
# EVAL_MAX_EVIDENCE records (highest scoring first) are considered. Keeps
# irrelevant low-similarity chunks out of the O(claims x evidence) pass.
EVAL_MIN_EVIDENCE_SCORE = 0.15
EVAL_MAX_EVIDENCE = 48


def _record_score(record: Mapping[str, object]) -> float:
    """Best available relevance signal for a retrieved record (0..1-ish)."""
    best = 0.0
    for key in ("relevance", "vector_score", "score"):
        value = record.get(key)
        if value is None:
            continue
        try:
            best = max(best, float(value))
        except (TypeError, ValueError):
            continue
    return best


def _terms(text: str) -> set[str]:
    return {
        term for term in re.findall(r"[\w'-]+", str(text).casefold(), flags=re.UNICODE)
        if len(term) > 1 and term not in _STOP_WORDS and not term.isdigit()
    }


def question_dimensions(question: str) -> list[dict[str, object]]:
    """Extract a bounded set of explicit, independently searchable question parts."""
    dimensions = []
    seen: set[frozenset[str]] = set()
    clauses = _CLAUSE_SPLIT.split(question)
    if len(clauses) < 2:
        return dimensions
    for clause in clauses:
        keywords = _terms(clause)
        signature = frozenset(keywords)
        if not keywords or signature in seen:
            continue
        seen.add(signature)
        dimensions.append({
            "name": " ".join(clause.split())[:100],
            "query": " ".join(clause.split())[:300],
            "keywords": keywords,
        })
        if len(dimensions) == 5:
            break
    return dimensions


def build_search_queries(question: str, mode: str) -> list[str]:
    """Keep the original question primary and add at most two useful deep-mode clauses."""
    original = " ".join(question.split())[:4000]
    if not original:
        return []
    if mode == "fast":
        return [original]
    queries = [original]
    # distilled keyword query: drop stopwords + vague terms so long phrasings still hit
    _VAGUE = {"we","us","something","someone","thing","things","mean","means","call","called",
              "way","really","much","many","also","just","like","get","got","make","makes","say","says",
              "tell","told","give","take","come","know","think","want","need","feel","seem","seems"}
    distilled = " ".join(t for t in _terms(original) if t not in _VAGUE)
    if distilled and distilled.casefold() != original.casefold() and len(distilled.split()) >= 2:
        queries.append(distilled[:300])
    for dimension in question_dimensions(original):
        query = str(dimension["query"])
        if query.casefold() != original.casefold() and query not in queries:
            queries.append(query)
        if len(queries) == 4:
            break
    return queries


def _record_key(record: Mapping[str, object]) -> str:
    identity = str(record.get("record_id") or record.get("document_id") or "").strip()
    if identity:
        return f"id:{identity}"
    question = " ".join(str(record.get("question") or "").casefold().split())
    text = " ".join(str(record.get("text") or "").casefold().split())
    return f"content:{question}\n{text}"


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[Mapping[str, object]]],
    *,
    k: int = 60,
) -> list[dict]:
    """Fuse ranked result lists without comparing their incompatible raw scores."""
    scores: dict[str, float] = defaultdict(float)
    records: dict[str, dict] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, record in enumerate(ranking, start=1):
            key = _record_key(record)
            if key in seen:
                continue
            seen.add(key)
            records.setdefault(key, dict(record))
            scores[key] += 1.0 / (k + rank)
    return [
        {**records[key], "rrf_score": scores[key]}
        for key in sorted(records, key=lambda item: (-scores[item], item))
    ]


def deduplicate_records(records: Sequence[Mapping[str, object]]) -> list[dict]:
    """Remove repeated IDs and exact repeated question/answer content."""
    selected = []
    seen_ids: set[str] = set()
    seen_content: set[tuple[str, str]] = set()
    for record in records:
        identity = _record_key(record)
        content = (
            " ".join(str(record.get("question") or "").casefold().split()),
            " ".join(str(record.get("text") or "").casefold().split()),
        )
        if identity in seen_ids or content in seen_content:
            continue
        seen_ids.add(identity)
        seen_content.add(content)
        selected.append(dict(record))
    return selected


def record_dimensions(
    record: Mapping[str, object],
    dimensions: Sequence[Mapping[str, object]],
) -> set[str]:
    content = " ".join(str(record.get(field) or "") for field in ("question", "text", "topic", "tags"))
    terms = _terms(content)
    return {
        str(dimension["name"])
        for dimension in dimensions
        if terms.intersection(dimension.get("keywords", set()))
    }


def select_diverse_records(
    records: Sequence[Mapping[str, object]],
    dimensions: Sequence[Mapping[str, object]],
    limit: int,
) -> list[dict]:
    """Prefer the strongest record for an uncovered dimension, then fill by RRF rank."""
    candidates = deduplicate_records(records)
    selected: list[dict] = []
    selected_keys: set[str] = set()
    covered: set[str] = set()
    # precompute each record's dimension coverage once (was O(dims x records))
    coverage = {id(r): record_dimensions(r, dimensions) for r in candidates}
    for dimension in dimensions:
        name = str(dimension["name"])
        candidate = next((
            record for record in candidates
            if name in coverage[id(record)]
            and _record_key(record) not in selected_keys
        ), None)
        if candidate is not None:
            selected.append(candidate)
            selected_keys.add(_record_key(candidate))
            covered.add(name)
        if len(selected) >= limit:
            return selected
    for record in candidates:
        key = _record_key(record)
        if key not in selected_keys:
            selected.append(record)
            selected_keys.add(key)
        if len(selected) >= limit:
            break
    return selected


def assess_coverage(
    records: Sequence[Mapping[str, object]],
    dimensions: Sequence[Mapping[str, object]],
) -> dict:
    covered: set[str] = set()
    for record in records:
        covered.update(record_dimensions(record, dimensions))
    results = {
        str(dimension["name"]): str(dimension["name"]) in covered
        for dimension in dimensions
    }
    missing = [name for name, supported in results.items() if not supported]
    state = "insufficient" if not records else "partial" if missing else "sufficient"
    return {"state": state, "dimensions": results, "missing": missing}


def _bounded_text(value: object, limit: int = _MAX_TEXT_CHARS) -> str:
    return str(value or "")[:limit]


def _record_text(record: Mapping[str, object]) -> str:
    return " ".join(
        _bounded_text(record.get(field), 2000)
        for field in ("claim", "text", "answer", "question")
        if record.get(field)
    )[:_MAX_TEXT_CHARS]


def _record_id(record: Mapping[str, object], index: int) -> str:
    return str(record.get("record_id") or record.get("document_id") or f"record:{index}")


def _take_bounded(values: object, limit: int) -> list:
    if values is None:
        return []
    try:
        return list(islice(values, max(0, limit)))
    except TypeError:
        return []


def _fact_signature(text: str) -> tuple[set[str], bool]:
    tokens = _terms(text)
    anchors = tokens - _FACT_STOP_WORDS
    return anchors, bool(_NEGATION.search(text))


def _attributions(text: str) -> list[tuple[str, str]]:
    return [
        (
            " ".join(_terms(match.group("subject"))),
            " ".join(_terms(match.group("agent"))),
        )
        for match in _ATTRIBUTION.finditer(text[:_MAX_TEXT_CHARS])
    ]


def detect_cross_source_conflicts(
    records: Sequence[Mapping[str, object]],
    *,
    max_records: int = 100,
    max_pairs: int = 2000,
    min_score: float = 0.0,
    min_shared_terms: int = 2,
) -> list[dict]:
    """Report likely cross-source disagreements; outputs are review flags, not truth judgments.

    The bounded lexical checks catch explicit polarity flips, conflicting author
    attributions, and explicitly named provenance disagreements. They deliberately
    do not infer that either source is correct.

    ``min_score`` drops low-relevance records BEFORE the pairwise pass so
    irrelevant chunks never reach the O(n²) comparison; ``min_shared_terms``
    raises the lexical-overlap bar for a pair to be considered at all.
    """
    pool = [r for r in records[:max(0, min(max_records, 500))]
            if _record_score(r) >= min_score]
    # Precompute each record's text signature once — the pairwise loop then
    # only intersects precomputed term sets instead of re-tokenizing O(n²)
    # record texts.
    signed = []
    for index, record in enumerate(pool):
        text = _record_text(record)
        anchors, negated = _fact_signature(text)
        signed.append((record, index, text, anchors, negated, _attributions(text)))
    conflicts: list[dict] = []
    pairs_checked = 0
    for left_pos, (left, left_index, left_text, left_anchors, left_negated,
                   left_attributions) in enumerate(signed):
        left_by_subject = dict(left_attributions)
        for right, right_index, right_text, right_anchors, right_negated, \
                right_attributions in signed[left_pos + 1:]:
            if pairs_checked >= max(0, min(max_pairs, 10000)):
                return conflicts
            if left.get("source_type") == right.get("source_type"):
                continue
            pairs_checked += 1
            shared = left_anchors & right_anchors
            if len(shared) < min_shared_terms:
                continue
            common = sorted(shared)
            base = {
                "record_ids": [_record_id(left, left_index), _record_id(right, right_index)],
                "source_types": [left.get("source_type"), right.get("source_type")],
                "shared_terms": common[:20],
            }
            if left_negated != right_negated and len(shared) >= min_shared_terms:
                conflicts.append({
                    **base,
                    "conflict_type": "polarity_disagreement",
                    "values": [left_text[:300], right_text[:300]],
                })
            left_by_subject = dict(left_attributions)
            right_by_subject = dict(right_attributions)
            for subject in sorted(left_by_subject.keys() & right_by_subject.keys()):
                if left_by_subject[subject] != right_by_subject[subject]:
                    conflicts.append({
                        **base,
                        "conflict_type": "attribution_disagreement",
                        "subject": subject,
                        "values": [left_by_subject[subject], right_by_subject[subject]],
                    })
            for field, conflict_type in (
                ("attribution", "attribution_disagreement"),
                ("source_name", "source_disagreement"),
            ):
                left_value = " ".join(_terms(str(left.get(field) or "")))
                right_value = " ".join(_terms(str(right.get(field) or "")))
                if left_value and right_value and left_value != right_value:
                    conflicts.append({
                        **base,
                        "conflict_type": conflict_type,
                        "field": field,
                        "values": [str(left.get(field)), str(right.get(field))],
                    })
    return conflicts


def validate_claims_against_evidence(
    claims: Sequence[str],
    evidence: Sequence[Mapping[str, object]],
    *,
    minimum_coverage: float = 0.6,
) -> dict:
    """Check lexical support for bounded claims; this is a grounding proxy, not fact verification."""
    threshold = max(0.0, min(float(minimum_coverage), 1.0))
    sources = list(evidence[:_MAX_EVIDENCE_RECORDS])
    prepared = [
        (item, _terms(_record_text(item)), _record_text(item))
        for item in sources
    ]
    results = []
    for raw_claim in claims[:20]:
        claim = _bounded_text(raw_claim, 1000)
        claim_terms = _terms(claim)
        matches = []
        for evidence_index, (item, evidence_terms, evidence_text) in enumerate(prepared):
            overlap = claim_terms & evidence_terms
            coverage = len(overlap) / max(1, len(claim_terms))
            claim_negated = bool(_NEGATION.search(claim))
            evidence_negated = bool(_NEGATION.search(evidence_text))
            if len(claim_terms) >= 2 and coverage >= threshold and claim_negated == evidence_negated:
                matches.append({
                    "record_id": _record_id(item, evidence_index),
                    "coverage": round(coverage, 4),
                    "matched_terms": sorted(overlap)[:20],
                })
        results.append({
            "claim": claim,
            "supported": bool(matches),
            "supporting_evidence": matches,
        })
    count = len(results)
    supported = sum(bool(item["supported"]) for item in results)
    return {
        "claims": results,
        "supported_count": supported,
        "claim_count": count,
        "support_rate": supported / count if count else None,
        "assessment_type": "automated_lexical_proxy_not_truth_verification",
    }


def run_retrieval_benchmark(
    cases: Sequence[Mapping[str, object]],
    records: Sequence[Mapping[str, object]],
    *,
    source_mode: str,
    limit: int = 10,
) -> dict:
    """Run a deterministic lexical benchmark against fixture gold IDs."""
    source_types = {
        "canonical_only": {"canonical"},
        "trusted_feedback_only": {"trusted_feedback"},
        "combined": {"canonical", "trusted_feedback"},
    }
    if source_mode not in source_types:
        raise ValueError(f"unsupported source_mode: {source_mode}")
    candidate_records = [
        item for item in records[:_MAX_BENCHMARK_RECORDS]
        if item.get("source_type") in source_types[source_mode]
    ]
    bounded_limit = max(1, min(int(limit), 50))
    case_results = []
    for case in cases[:_MAX_BENCHMARK_CASES]:
        query = _bounded_text(case.get("query"), 1000)
        query_terms = _terms(query)
        ranked = []
        for index, item in enumerate(candidate_records):
            item_terms = _terms(_record_text(item))
            overlap = query_terms & item_terms
            score = len(overlap) / max(1, len(query_terms))
            if score:
                ranked.append((score, _record_id(item, index), index, item))
        ranked.sort(key=lambda result: (-result[0], result[1], result[2]))
        retrieved = ranked[:bounded_limit]
        retrieved_ids = [_record_id(item, index) for _, _, index, item in retrieved]
        expected = {str(value) for value in _take_bounded(case.get("expected_ids"), 100)}
        hits = [identity for identity in retrieved_ids if identity in expected]
        first_rank = next(
            (rank for rank, identity in enumerate(retrieved_ids, 1) if identity in expected),
            None,
        )
        case_results.append({
            "query": query,
            "expected_ids": sorted(expected),
            "retrieved_ids": retrieved_ids,
            "precision": len(hits) / len(retrieved_ids) if retrieved_ids else 0.0,
            "recall": len(hits) / len(expected) if expected else 0.0,
            "reciprocal_rank": 1 / first_rank if first_rank else 0.0,
            "hit": bool(hits),
        })
    case_count = len(case_results)
    return {
        "source_mode": source_mode,
        "case_count": case_count,
        "metrics": {
            "precision": sum(item["precision"] for item in case_results) / case_count if case_count else 0.0,
            "recall": sum(item["recall"] for item in case_results) / case_count if case_count else 0.0,
            "mrr": sum(item["reciprocal_rank"] for item in case_results) / case_count if case_count else 0.0,
            "hit_rate": sum(item["hit"] for item in case_results) / case_count if case_count else 0.0,
        },
        "cases": case_results,
        "label_basis": "deterministic_fixture_gold_ids",
    }


def _answer_claims(answer: str) -> list[str]:
    return [
        sentence.strip()[:1000]
        for sentence in _SENTENCE_SPLIT.split(_bounded_text(answer, 10000))
        if _terms(sentence)
    ][:20]


def evaluate_answer_quality(
    answer: str,
    evidence: Sequence[Mapping[str, object]],
    *,
    gold_claim_labels: Sequence[bool] | None = None,
    expected_points: Sequence[str] | None = None,
    min_evidence_score: float = 0.0,
    max_evidence: int = _MAX_EVIDENCE_RECORDS,
) -> dict:
    """Evaluate measurable answer proxies and optional human-annotated reference labels.

    ``min_evidence_score``/``max_evidence`` gate which retrieved chunks reach
    the claim-vs-evidence comparison: low-relevance records are dropped before
    pairing and the survivors are capped to the highest-scoring ``max_evidence``
    so irrelevant chunks cannot dominate the O(claims x evidence) pass.
    """
    claims = _answer_claims(answer)
    if min_evidence_score > 0.0 or max_evidence < _MAX_EVIDENCE_RECORDS:
        scored = [e for e in evidence if _record_score(e) >= min_evidence_score]
        scored.sort(key=_record_score, reverse=True)
        evidence = scored[:max(0, max_evidence)]
    grounding = validate_claims_against_evidence(claims, evidence)
    # Precompute claim signatures once — the pairwise consistency loop then
    # only intersects precomputed term sets (was O(n²) re-tokenization).
    claim_sigs = [_fact_signature(claim) for claim in claims]
    contradictions = 0
    possible_pairs = 0
    for left_index, (left_terms, left_negated) in enumerate(claim_sigs):
        for right_terms, right_negated in claim_sigs[left_index + 1:]:
            if len(left_terms & right_terms) >= 2:
                possible_pairs += 1
                contradictions += left_negated != right_negated
    labels = _take_bounded(gold_claim_labels, len(claims))
    expected = _take_bounded(expected_points, 100)
    answer_terms = _terms(answer[:60000])   # long-form answers exceed 10k chars
    matched_points = sum(
        bool(point_terms := _terms(_bounded_text(point, 1000)))
        and len(point_terms & answer_terms) / len(point_terms) >= 0.5
        for point in expected
    )
    return {
        "claim_count": len(claims),
        "metrics": {
            "grounding": {
                "score": grounding["support_rate"],
                "kind": "automated_proxy",
                "method": "lexical_claim_evidence_overlap_with_negation_check",
            },
            "correctness": {
                "score": sum(labels) / len(labels) if labels else None,
                "kind": "human_gold_labels",
                "labeled_claim_count": len(labels),
            },
            "completeness": {
                "score": matched_points / len(expected) if expected else None,
                "kind": "automated_proxy_against_human_gold_reference_points",
                "matched_points": matched_points,
                "expected_point_count": len(expected),
            },
            "consistency": {
                "score": 1 - contradictions / possible_pairs if possible_pairs else 1.0,
                "kind": "automated_proxy",
                "contradiction_pairs": contradictions,
                "comparable_pairs": possible_pairs,
            },
        },
        "claim_validation": grounding,
        "caveat": (
            "Automated overlap and consistency heuristics do not establish truth; "
            "correctness requires human gold labels, and completeness uses annotated reference points."
        ),
    }

