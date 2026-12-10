import pytest

from adapters.response_pipeline import (
    build_generation_context,
    should_abstain,
    validate_generated_answer,
)
from adapters.retrieval_adapter import SydneyRagService


def lexical_search(query, limit):
    return [
        {"id": "know_001", "text": "Brahman is ultimate reality in Vedanta.", "score": 0.9},
        {"id": "know_002", "text": "Atman is the inner self.", "score": 0.4},
    ][:limit]


def vector_search(query, limit):
    return [
        {"id": "know_002", "text": "Atman is the inner self.", "score": 0.8},
        {"id": "know_003", "text": "Vedanta examines consciousness and liberation.", "score": 0.7},
    ][:limit]


def test_rag_service_returns_sources_and_conflicts():
    service = SydneyRagService(
        lexical_search=lexical_search,
        vector_search=vector_search,
        final_limit=3,
    )
    result = service.retrieve("What is Brahman?")
    assert result["source_ids"][0] == "know_001"
    assert result["records"]
    assert isinstance(result["conflicts"], list)


def test_generation_context_includes_supplied_ids_only():
    records = [{"id": "know_001", "text": "Brahman is ultimate reality."}]
    context = build_generation_context("What is Brahman?", records)
    assert "[know_001]" in context
    assert "Never invent citations" in context


def test_unknown_citation_is_rejected():
    records = [{"id": "know_001", "text": "Brahman is ultimate reality."}]
    report = validate_generated_answer("Brahman is ultimate reality. [unknown]", records)
    assert report["delivery_allowed"] is False
    assert report["citation_report"]["unknown_ids"] == ["unknown"]


def test_valid_citation_is_allowed():
    records = [{"id": "know_001", "text": "Brahman is ultimate reality."}]
    report = validate_generated_answer("Brahman is ultimate reality. [know_001]", records)
    assert report["delivery_allowed"] is True
    assert report["citation_report"]["valid"] is True


def test_abstention_when_no_sources():
    assert should_abstain([], minimum_sources=1) is True
    records = [{"id": "a", "text": "x", "score": 0.9}]
    assert should_abstain(records, minimum_sources=1, minimum_score=0.5) is False


def test_placeholder_bridge_requires_explicit_connection():
    from adapters.rama_service_bridge import RamaSydneyBridge

    bridge = RamaSydneyBridge(None, {"sydney_rag_v1": True})
    with pytest.raises(NotImplementedError):
        bridge.prepare_generation("What is Brahman?")
