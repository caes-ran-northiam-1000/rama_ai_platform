import json
import tempfile
from pathlib import Path

from sydney_retrieval import RetrievedRecord, SydneyRetriever
from sydney_reranker import SydneyReranker
from sydney_citations import CitationValidator
from sydney_query import SydneyQueryPlanner
from sydney_conflicts import ConflictDetector
from sydney_eval import EvalCase, evaluate_retrieval


def lexical_search(query, limit):
    rows = [
        {"id": "a1", "text": "Brahman is ultimate reality in Vedanta.", "score": 0.9},
        {"id": "a2", "text": "Atman refers to the inner self.", "score": 0.4},
    ]
    return rows[:limit]


def vector_search(query, limit):
    rows = [
        {"id": "a2", "text": "Atman refers to the inner self.", "score": 0.8},
        {"id": "a3", "text": "Vedanta examines consciousness and liberation.", "score": 0.7},
    ]
    return rows[:limit]


def test_hybrid_retrieval_fuses_rankings():
    retriever = SydneyRetriever(
        lexical_search=lexical_search,
        vector_search=vector_search,
        final_limit=3,
    )
    results = retriever.retrieve("What is Brahman?")
    ids = [record.id for record in results]
    # RRF: a2 is lexical-rank2 + vector-rank1 → outscores a1 (lexical-rank1 only)
    assert ids[0] == "a2"
    assert "a1" in ids
    assert len(results) == 3


def test_reranker_prefers_query_coverage():
    retriever = SydneyRetriever(
        lexical_search=lambda q, n: [],
        vector_search=lambda q, n: [],
    )
    records = [
        RetrievedRecord(id="r1", text="Brahman is ultimate reality."),
        RetrievedRecord(id="r2", text="Cooking requires heat."),
    ]
    reranker = SydneyReranker()
    ranked = reranker.rerank("What is Brahman?", records, top_k=2)
    assert ranked[0].id == "r1"


def test_citation_validator_rejects_unknown_ids():
    validator = CitationValidator(allowed_ids={"a1", "a2"})
    report = validator.validate("Brahman is ultimate reality. [a1] [bad-id]")
    assert report.citations == ["a1", "bad-id"]
    assert report.unknown_ids == ["bad-id"]
    assert not report.valid


def test_query_planner_bounds_expansions():
    planner = SydneyQueryPlanner(max_expansions=2)
    plan = planner.plan("What is Brahman?", conversation_context="Vedanta consciousness")
    assert plan.normalized == "What is Brahman?"
    assert len(plan.expansions) <= 2


def test_conflict_detector_flags_negation_difference():
    records = [
        RetrievedRecord(id="s1", text="Free will exists and is compatible with causality."),
        RetrievedRecord(id="s2", text="Free will does not exist because causality determines action."),
    ]
    conflicts = ConflictDetector(min_overlap_tokens=3).detect(records)
    assert conflicts
    assert conflicts[0].disagreement_signal is True


def test_retrieval_metrics():
    cases = [EvalCase(query="Brahman", relevant_ids={"a1"})]
    metrics = evaluate_retrieval(
        cases,
        lambda q, top_k: [RetrievedRecord(id="a1", text="Brahman")],
        k=1,
    )
    assert metrics.recall_at_k == 1.0
    assert metrics.precision_at_k == 1.0
    assert metrics.mrr == 1.0
