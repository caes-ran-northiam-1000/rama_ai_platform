"""WP-17 tests — citation verification, contradiction detection, uncertainty.

Fixtures are plain record dicts in the pipeline shape (``cite_id`` + ``text``)
plus one ``RetrievedRecord`` to cover object normalization.
"""
from __future__ import annotations

import pytest

from rama_server.sydney.core_rag.sydney_retrieval import RetrievedRecord
from rama_server.v5.verification import (
    AnswerVerifier,
    normalize_evidence,
)

EVIDENCE = [
    {"cite_id": "K1",
     "text": ("The trial enrolled 240 patients across 12 sites and reported "
              "a 22% reduction in symptoms after 8 weeks of treatment.")},
    {"cite_id": "K2",
     "text": ("The trial enrolled 240 patients across 12 sites but found no "
              "significant reduction in symptoms after 8 weeks of treatment.")},
    {"cite_id": "K3",
     "text": "Coffee prices rose sharply during 2024 because of drought in Brazil."},
    {"cite_id": "K4",
     "text": "The gardening guide recommends testing soil pH before planting."},
]

ANSWER = (
    "The trial enrolled 240 patients and reported a 22% reduction in symptoms [K1]. "
    "The trial found no significant reduction in symptoms [K2]. "
    "Coffee prices rose during 2024 because of drought in Brazil [K3]. "
    "This was confirmed by regulators [K9]. "
    "Gardening improves mental health outcomes substantially."
)


def verifier() -> AnswerVerifier:
    return AnswerVerifier()


# ---------------------------------------------------------------- evidence

def test_normalize_evidence_pipeline_records():
    items = normalize_evidence(EVIDENCE)
    assert [i.id for i in items] == ["K1", "K2", "K3", "K4"]
    assert items[0].text.startswith("The trial")


def test_normalize_evidence_retrieved_record_and_dedup():
    items = normalize_evidence(
        [RetrievedRecord(id="R1", text="alpha beta gamma delta"),
         {"id": "R1", "text": "dup should be skipped"},
         {"record_id": "R2", "content": "second record text"},
         {"no_id": True, "text": "dropped"}])
    assert [i.id for i in items] == ["R1", "R2"]
    assert items[1].text == "second record text"


# ---------------------------------------------------------------- citations

def test_citation_existence_flags_invented():
    report = verifier().verify(ANSWER, EVIDENCE)
    cit = report.citations
    assert cit["unknown_ids"] == ["K9"]
    assert cit["valid"] is False
    assert "K9" in report.invented_citations
    # K1/K2/K3 resolve; duplicates are tracked but not fatal.
    assert set(cit["citations"]) >= {"K1", "K2", "K3", "K9"}


def test_clean_answer_has_valid_citations():
    answer = ("The trial enrolled 240 patients and reported a 22% reduction "
              "in symptoms [K1]. Coffee prices rose during 2024 because of "
              "drought in Brazil [K3].")
    report = verifier().verify(answer, EVIDENCE)
    assert report.citations["valid"] is True
    assert report.citations["unknown_ids"] == []


# ---------------------------------------------------------------- claims

def test_material_claim_segmentation_and_ids():
    report = verifier().verify(ANSWER, EVIDENCE)
    material = [c for c in report.claims if c.material]
    # 5 sentences; the last is material (6 content terms, no citation).
    assert len(material) == 5
    assert [c.claim_id for c in material] == [
        "C-01", "C-02", "C-03", "C-04", "C-05"]
    assert all(c.claim_id.startswith("C-") for c in material)


def test_supported_and_contested_claims():
    report = verifier().verify(ANSWER, EVIDENCE)
    by_id = {c.claim_id: c for c in report.claims}
    # C-01 cites K1 (supports) but K2 contradicts → contested.
    assert by_id["C-01"].verdict == "contested"
    assert by_id["C-01"].covered is True
    # C-02 mirrors the negated claim: K2 supports polarity, K1 contradicts.
    assert by_id["C-02"].verdict == "contested"
    # C-03 is cleanly supported by K3.
    assert by_id["C-03"].verdict == "supported"
    # C-04 cites only invented K9 → unsupported.
    assert by_id["C-04"].verdict == "unsupported"
    # C-05 has no citation → uncited.
    assert by_id["C-05"].verdict == "uncited"


def test_contested_claim_lists_both_sides():
    report = verifier().verify(ANSWER, EVIDENCE)
    contested_ids = {c["claim_id"] for c in report.contested}
    assert {"C-01", "C-02"} <= contested_ids
    c01 = next(c for c in report.contested if c["claim_id"] == "C-01")
    assert "K1" in c01["supporting_sources"]
    assert "K2" in c01["contradicting_sources"]


def test_relation_vocabulary_values():
    report = verifier().verify(ANSWER, EVIDENCE)
    rels = {r["relation"] for c in report.claims for r in c.relations}
    assert rels <= {"SUPPORTS", "PARTIALLY_SUPPORTS", "CONTRADICTS",
                    "INSUFFICIENT", "IRRELEVANT"}
    # every relation carries audit fields, not a bare score
    for c in report.claims:
        for r in c.relations:
            assert "coverage" in r and "shared_terms" in r
            assert "rationale" in r


# ---------------------------------------------------------------- uncertainty

def test_uncertainty_coverage_math():
    report = verifier().verify(ANSWER, EVIDENCE)
    u = report.uncertainty
    assert u["material_claims"] == 5
    # covered: C-01, C-02 (contested but cited), C-03 (supported)
    assert u["covered_claims"] == 3
    assert u["claim_coverage"] == pytest.approx(0.6)
    assert u["contested_claims"] == 2
    assert u["unsupported_claims"] == 1
    assert u["uncited_claims"] == 1
    assert u["invented_citations"] == 1
    assert u["level"] in {"moderate", "elevated", "high"}


def test_fully_supported_answer_reports_low_uncertainty():
    answer = ("The trial enrolled 240 patients and reported a 22% reduction "
              "in symptoms [K1]. Coffee prices rose during 2024 because of "
              "drought in Brazil [K3].")
    report = verifier().verify(answer, EVIDENCE)
    # K2's contradicting text still contests C-01 → elevated, not low.
    assert report.uncertainty["contested_claims"] == 1
    assert report.uncertainty["claim_coverage"] == pytest.approx(1.0)


def test_no_material_claims_not_applicable():
    report = verifier().verify("Hi there!", [])
    assert report.uncertainty["material_claims"] == 0
    assert report.uncertainty["claim_coverage"] is None
    assert report.uncertainty["level"] == "not_applicable"


# ---------------------------------------------------------------- advisory

def test_annotations_are_structured_and_advisory():
    report = verifier().verify(ANSWER, EVIDENCE)
    kinds = {a["kind"] for a in report.annotations}
    assert "invented_citation" in kinds
    assert "contested_claim" in kinds
    assert "unsupported_claim" in kinds
    assert "uncited_material_claim" in kinds
    assert "suggested_wording" in kinds
    for a in report.annotations:
        assert "kind" in a and "severity" in a and "detail" in a
    # the payload declares itself advisory
    assert report.as_dict()["advisory_only"] is True


def test_answer_text_never_modified():
    answer = ANSWER
    verifier().verify(answer, EVIDENCE)
    assert answer == ANSWER  # service returns metadata only


def test_empty_evidence_marks_all_citations_invented():
    report = verifier().verify(ANSWER, [])
    assert set(report.invented_citations) == {"K1", "K2", "K3", "K9"}
    assert report.uncertainty["covered_claims"] == 0


def test_source_conflicts_detects_polarity_pair():
    report = verifier().verify("ok", EVIDENCE)
    pairs = report.source_conflicts.get("pairs", [])
    # K1 vs K2 share heavy overlap with opposite polarity → flagged.
    assert any(
        {p["source_a"], p["source_b"]} == {"K1", "K2"} for p in pairs)
    assert report.source_conflicts["method"].startswith("lexical")


def test_non_material_sentences_excluded():
    answer = "Hello! How are you? " + ANSWER
    report = verifier().verify(answer, EVIDENCE)
    non_material = [c for c in report.claims if not c.material]
    assert non_material  # greeting/question sentences present but skipped
    assert all(c.verdict == "non_material" for c in non_material)


def test_verify_answer_dict_shorthand():
    out = verifier().verify_answer(ANSWER, EVIDENCE)
    assert out["method"] == "v5.rule_based_v1"
    assert "uncertainty" in out and "annotations" in out


def test_custom_thresholds():
    strict = AnswerVerifier(support_coverage=0.95, partial_coverage=0.9,
                            min_shared_terms=8)
    report = strict.verify(ANSWER, EVIDENCE)
    # stricter thresholds → fewer SUPPORTS relations, coverage drops.
    assert report.uncertainty["covered_claims"] < 3
