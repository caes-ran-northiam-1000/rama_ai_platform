"""V5 WP-17 — citation verification, contradiction detection and uncertainty
annotations for generated answers.

Phase 3 spec: ``docs/v5/RAMA_V5_PHASE_3_EVIDENCE_CLAIM_VERIFICATION_
RESEARCH_INTEGRITY_SPECIFICATION.md`` — citation integrity (§2.x, §8.7/8.8),
claim-evidence relation taxonomy (§4), contradiction handling (§8.6) and the
uncertainty/language policy (§9).

Design rules honoured here:

- **Advisory only.** This module produces structured annotations; it NEVER
  rewrites, censors or "fixes" answer text. Callers decide what to surface.
- **Existence ≠ support.** A ``[Kn]`` marker that resolves to a retrieved
  record is only *locator-valid*; whether the record's text supports the
  adjacent claim is assessed separately (relation taxonomy, §4).
- **Rule-based v1.** Relation assessment is deterministic lexical/polarity
  heuristics — a proxy for review, not entailment or truth verification.
  Semantic/LLM assessment is a later wave.

Reused machinery (extended, not duplicated):

- ``sydney.core_rag.sydney_citations.CitationValidator`` — the ``[id]``
  existence check (only supplied source IDs may be cited).
- ``sydney.core_rag.sydney_conflicts.ConflictDetector`` — pairwise
  cross-record disagreement candidates.
- ``legacy.retrieval`` lexical helpers (``_terms``/``_NEGATION``/
  ``_SENTENCE_SPLIT``) — same grounding-proxy semantics as
  ``validate_claims_against_evidence``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable, Mapping

from ..legacy import retrieval as _lr
from ..sydney.core_rag.sydney_conflicts import ConflictDetector
from ..sydney.core_rag.sydney_citations import CitationValidator
from ..sydney.core_rag.sydney_retrieval import RetrievedRecord

# Marker syntax identical to the Sydney existence check: [source_id]. The
# RAG pipeline instructs the model to emit [K1]-style ids, which is a subset.
_MARKER_RE = re.compile(r"\[([A-Za-z0-9_:.\-/]+)\]")
_BRACKET_RE = re.compile(r"\[[^\[\]]*\]")

# Relation thresholds (fractions of the claim's content terms found in the
# evidence text). Mirrors validate_claims_against_evidence's 0.6 support bar,
# with a lower partial-support band and a hard minimum shared-term count so
# topical-but-irrelevant chunks cannot count as support.
SUPPORT_COVERAGE = 0.6
PARTIAL_COVERAGE = 0.25
MIN_SHARED_TERMS = 2
MIN_CLAIM_TERMS = 4          # materiality floor for "material factual claim"
MAX_CLAIMS = 20
MAX_EVIDENCE = 64
MAX_SOURCE_CONFLICT_PAIRS = 25

# Relation vocabulary — aligned with spec §4 (UPPER_SNAKE contract names).
REL_SUPPORTS = "SUPPORTS"
REL_PARTIAL = "PARTIALLY_SUPPORTS"
REL_CONTRADICTS = "CONTRADICTS"
REL_INSUFFICIENT = "INSUFFICIENT"
REL_IRRELEVANT = "IRRELEVANT"

_SUPPORTING = frozenset({REL_SUPPORTS, REL_PARTIAL})


def _evidence_id(item: Any) -> str | None:
    """Best-effort source/citation id for a mapping or record object."""
    if isinstance(item, Mapping):
        for key in ("cite_id", "id", "record_id", "source_id"):
            value = item.get(key)
            if value:
                return str(value)
        return None
    for attr in ("cite_id", "id", "record_id", "source_id"):
        value = getattr(item, attr, None)
        if value:
            return str(value)
    return None


def _evidence_text(item: Any) -> str:
    if isinstance(item, Mapping):
        for key in ("text", "content", "snippet", "excerpt"):
            value = item.get(key)
            if value:
                return str(value)
        return ""
    value = getattr(item, "text", None)
    return str(value) if value else ""


def _evidence_meta(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return {k: item.get(k) for k in
                ("document_id", "document_name", "collection_id", "page",
                 "score", "relevance") if item.get(k) is not None}
    meta = getattr(item, "metadata", None)
    out: dict[str, Any] = {}
    if isinstance(meta, Mapping):
        out.update(meta)
    for attr in ("score", "collection"):
        value = getattr(item, attr, None)
        if value is not None:
            out[attr] = value
    return out


@dataclass(frozen=True)
class EvidenceItem:
    """Normalized retrieved-record view for verification."""
    id: str
    text: str
    meta: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "text": self.text[:500], "meta": dict(self.meta)}


def normalize_evidence(
    evidence: Iterable[Any],
    *,
    max_items: int = MAX_EVIDENCE,
) -> list[EvidenceItem]:
    """Normalize pipeline records / RetrievedRecord / mappings to EvidenceItems.

    Items without a resolvable id are dropped — they cannot be cited and
    cannot ground a claim. Order is preserved; the tail is truncated.
    """
    out: list[EvidenceItem] = []
    seen: set[str] = set()
    for item in evidence or []:
        eid = _evidence_id(item)
        if not eid or eid in seen:
            continue
        seen.add(eid)
        out.append(EvidenceItem(id=eid, text=_evidence_text(item),
                                meta=_evidence_meta(item)))
        if len(out) >= max_items:
            break
    return out


def _claim_spans(answer: str) -> list[tuple[int, int, str]]:
    """Split answer into (start, end, text) claim spans.

    Uses the same sentence boundary rule as the legacy grounding proxy
    (``legacy.retrieval._SENTENCE_SPLIT``); spans keep offsets so citation
    markers can be attributed to the sentence that contains them.
    """
    spans: list[tuple[int, int, str]] = []
    pos = 0
    for m in _lr._SENTENCE_SPLIT.finditer(answer or ""):
        seg = answer[pos:m.start()]
        if seg.strip():
            spans.append((pos, m.start(), seg))
        pos = m.end()
    tail = answer[pos:]
    if tail.strip():
        spans.append((pos, len(answer), tail))
    return spans[:MAX_CLAIMS]


def _markers_in(text: str) -> list[str]:
    return [m.strip() for m in _MARKER_RE.findall(text or "")]


def _claim_terms(text: str) -> set[str]:
    """Content terms of a claim with citation markers stripped."""
    return _lr._terms(_BRACKET_RE.sub(" ", text or ""))


def _assess_relation(claim_text: str, evidence_text: str, *,
                     support_coverage: float = SUPPORT_COVERAGE,
                     partial_coverage: float = PARTIAL_COVERAGE,
                     min_shared_terms: int = MIN_SHARED_TERMS
                     ) -> dict[str, Any]:
    """Rule-based claim↔evidence relation (spec §4 vocabulary).

    Deterministic lexical proxy: coverage = share of the claim's content
    terms present in the evidence; polarity disagreement promotes a
    well-overlapping pair to CONTRADICTS. Returns the relation plus the
    audit fields (coverage, shared terms, polarity) so downstream consumers
    can see *why* — never a bare score.
    """
    claim_terms = _claim_terms(claim_text)
    ev_terms = _lr._terms(evidence_text)
    overlap = claim_terms & ev_terms
    coverage = len(overlap) / len(claim_terms) if claim_terms else 0.0
    claim_neg = bool(_lr._NEGATION.search(claim_text or ""))
    ev_neg = bool(_lr._NEGATION.search(evidence_text or ""))
    polarity_mismatch = claim_neg != ev_neg

    if len(overlap) < min_shared_terms:
        relation = REL_IRRELEVANT
    elif coverage >= support_coverage:
        relation = REL_CONTRADICTS if polarity_mismatch else REL_SUPPORTS
    elif coverage >= partial_coverage:
        relation = REL_CONTRADICTS if polarity_mismatch else REL_PARTIAL
    else:
        relation = REL_INSUFFICIENT

    return {
        "relation": relation,
        "coverage": round(coverage, 4),
        "shared_terms": sorted(overlap)[:20],
        "polarity_mismatch": polarity_mismatch,
        "rationale": (
            f"lexical_coverage={coverage:.2f}, shared={len(overlap)} terms, "
            f"polarity_mismatch={polarity_mismatch}"),
    }


@dataclass
class ClaimAssessment:
    """Per-claim verification outcome (maps to spec §3.5 ledger row)."""
    claim_id: str
    text: str
    material: bool
    cited_ids: list[str] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    verdict: str = "not_assessed"
    covered: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "text": self.text.strip()[:300],
            "material": self.material,
            "cited_ids": self.cited_ids,
            "verdict": self.verdict,
            "covered": self.covered,
            "relations": self.relations,
        }


@dataclass
class VerificationReport:
    """Advisory verification output for one answer.

    ``as_dict()`` is the structured annotation payload — attach it to the
    answer/telemetry envelope verbatim. The answer text itself is never
    modified.
    """
    citations: dict[str, Any] = field(default_factory=dict)
    claims: list[ClaimAssessment] = field(default_factory=list)
    contested: list[dict[str, Any]] = field(default_factory=list)
    source_conflicts: dict[str, Any] = field(default_factory=dict)
    uncertainty: dict[str, Any] = field(default_factory=dict)
    annotations: list[dict[str, Any]] = field(default_factory=list)
    method: str = "v5.rule_based_v1"

    # -- convenience views -------------------------------------------------

    @property
    def invented_citations(self) -> list[str]:
        return list(self.citations.get("unknown_ids") or [])

    @property
    def material_claims(self) -> list[ClaimAssessment]:
        return [c for c in self.claims if c.material]

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "citations": self.citations,
            "claims": [c.as_dict() for c in self.claims],
            "contested": self.contested,
            "source_conflicts": self.source_conflicts,
            "uncertainty": self.uncertainty,
            "annotations": self.annotations,
            "advisory_only": True,
        }


# Language-policy wording hints (spec §9.2). Advisory suggestions for the
# composer/UI — never injected into the answer automatically.
_WORDING_CONTESTED = "Sources disagree on the following points; present the conflicting evidence explicitly."
_WORDING_LOW_COVERAGE = "The available sources do not fully establish every material claim; qualify or disclose the gaps."
_WORDING_INVENTED = "Some citation markers do not resolve to retrieved sources; remove or replace them before presenting as grounded."
_WORDING_UNCITED = "Material claims without citations should be qualified as general knowledge or given support."


def _uncertainty_level(coverage: float | None, contested: int,
                       invented: int) -> str:
    if coverage is None:
        return "not_applicable"
    if contested or invented:
        return "elevated" if coverage >= 0.5 else "high"
    if coverage >= 0.8:
        return "low"
    if coverage >= 0.5:
        return "moderate"
    return "high"


class AnswerVerifier:
    """Citation + claim verification service (advisory).

    Parameters
    ----------
    support_coverage / partial_coverage / min_shared_terms:
        Relation thresholds; override for calibration experiments.
    max_claims / max_evidence:
        Bounds keeping verification O(claims × evidence) cheap.
    check_source_conflicts:
        When True, also run the pairwise ``ConflictDetector`` over the
        evidence pool for cross-source disagreement candidates.
    """

    def __init__(self, *,
                 support_coverage: float = SUPPORT_COVERAGE,
                 partial_coverage: float = PARTIAL_COVERAGE,
                 min_shared_terms: int = MIN_SHARED_TERMS,
                 max_claims: int = MAX_CLAIMS,
                 max_evidence: int = MAX_EVIDENCE,
                 check_source_conflicts: bool = True) -> None:
        self.support_coverage = support_coverage
        self.partial_coverage = partial_coverage
        self.min_shared_terms = min_shared_terms
        self.max_claims = max_claims
        self.max_evidence = max_evidence
        self.check_source_conflicts = check_source_conflicts

    # -- public API ---------------------------------------------------------

    def verify(self, answer: str,
               evidence: Iterable[Any] | None) -> VerificationReport:
        """Verify ``answer`` against the retrieved ``evidence`` records.

        ``evidence`` items may be pipeline record dicts (``cite_id``/``text``),
        ``RetrievedRecord`` objects, or plain mappings — see
        :func:`normalize_evidence`.
        """
        answer = answer or ""
        items = normalize_evidence(evidence, max_items=self.max_evidence)
        by_id = {item.id: item for item in items}

        report = VerificationReport()

        # 1) citation existence — reuse the Sydney rule: only supplied IDs.
        #    CitationValidator treats an empty allowlist as "no constraint",
        #    so with zero evidence every marker is invented by definition.
        if by_id:
            existence = CitationValidator(
                allowed_ids=set(by_id), max_citations=self.max_evidence)
            report.citations = existence.validate(answer).as_dict()
        else:
            markers = list(dict.fromkeys(_markers_in(answer)))
            report.citations = {
                "citations": markers,
                "unknown_ids": markers,
                "duplicates": [],
                "malformed": [],
                "valid": not markers,
            }

        # 2) claim segmentation + relation assessment.
        spans = _claim_spans(answer)
        evidence_texts = {i.id: i.text for i in items}
        for idx, (start, end, seg) in enumerate(spans, start=1):
            span = answer[start:end]
            cited = list(dict.fromkeys(_markers_in(span)))
            terms = _claim_terms(span)
            material = len(terms) >= MIN_CLAIM_TERMS or bool(cited)
            assessment = ClaimAssessment(
                claim_id=f"C-{idx:02d}", text=span.strip(),
                material=material, cited_ids=cited)
            if not material:
                assessment.verdict = "non_material"
                report.claims.append(assessment)
                continue
            # relations vs every evidence item (bounded); cited ids that are
            # invented simply produce no relation — flagged via citations.
            for item in items:
                rel = self._relation(span, item.text)
                rel["source_id"] = item.id
                assessment.relations.append(rel)
            self._verdict(assessment, by_id)
            report.claims.append(assessment)

        # 3) contested-claim detection: same claim supported AND contradicted
        #    by *different* sources (spec §8.6 conflict pass).
        for assessment in report.claims:
            if not assessment.material:
                continue
            supporting = sorted({r["source_id"] for r in assessment.relations
                                 if r["relation"] in _SUPPORTING})
            contradicting = sorted({r["source_id"] for r in assessment.relations
                                    if r["relation"] == REL_CONTRADICTS})
            if supporting and contradicting:
                contested = {
                    "claim_id": assessment.claim_id,
                    "claim": assessment.text.strip()[:300],
                    "supporting_sources": supporting,
                    "contradicting_sources": contradicting,
                    "cited_ids": assessment.cited_ids,
                }
                report.contested.append(contested)
                assessment.verdict = "contested"
                # Contested counts as covered only when at least one citation
                # resolves to real evidence (spec §2.x citation-coverage rule).
                assessment.covered = any(
                    c in by_id for c in assessment.cited_ids)

        # 4) cross-source conflict candidates over the evidence pool itself.
        if self.check_source_conflicts and items:
            report.source_conflicts = self._source_conflicts(items)

        # 5) uncertainty summary — coverage-based (spec §9.1/9.2). Coverage
        #    counts material claims with ≥1 supporting relation from a cited
        #    source, or contested claims that are at least cited.
        material = [c for c in report.claims if c.material]
        covered = [c for c in material if c.covered]
        unsupported = [c for c in material
                       if c.verdict in {"unsupported", "contradicted"}]
        uncited = [c for c in material if c.verdict == "uncited"]
        coverage = (len(covered) / len(material)) if material else None
        invented = report.invented_citations
        report.uncertainty = {
            "material_claims": len(material),
            "covered_claims": len(covered),
            "claim_coverage": round(coverage, 4) if coverage is not None else None,
            "contested_claims": len(report.contested),
            "unsupported_claims": len(unsupported),
            "uncited_claims": len(uncited),
            "invented_citations": len(invented),
            "level": _uncertainty_level(coverage, len(report.contested),
                                        len(invented)),
        }

        # 6) advisory annotations — surfaced, never applied to the text.
        report.annotations = self._annotations(report, material,
                                               unsupported, uncited, invented)
        return report

    def verify_answer(self, answer: str,
                      evidence: Iterable[Any] | None) -> dict[str, Any]:
        """Convenience wrapper returning the annotation dict directly."""
        return self.verify(answer, evidence).as_dict()

    # -- internals -----------------------------------------------------------

    def _relation(self, claim_text: str, evidence_text: str) -> dict[str, Any]:
        rel = _assess_relation(
            claim_text, evidence_text,
            support_coverage=self.support_coverage,
            partial_coverage=self.partial_coverage,
            min_shared_terms=self.min_shared_terms)
        return rel

    @staticmethod
    def _verdict(assessment: ClaimAssessment,
                 by_id: Mapping[str, EvidenceItem]) -> None:
        """Claim-level verdict from its relations (spec §3.5 'Final
        treatment' column). Contradiction dominates; cited-but-unresolved
        support is 'unsupported'; no citation at all is 'uncited'."""
        cited_known = [c for c in assessment.cited_ids if c in by_id]
        # Relations restricted to CITED sources decide citation support;
        # uncited evidence only feeds the contested pass.
        cited_set = set(cited_known)
        rels = [r for r in assessment.relations
                if r["source_id"] in cited_set]
        supporting = {r["source_id"] for r in rels
                      if r["relation"] in _SUPPORTING}
        contradicting = {r["source_id"] for r in rels
                         if r["relation"] == REL_CONTRADICTS}
        if contradicting and not supporting:
            assessment.verdict = "contradicted"
        elif any(r["relation"] == REL_SUPPORTS for r in rels):
            assessment.verdict = "supported"
            assessment.covered = True
        elif supporting:
            assessment.verdict = "partially_supported"
            assessment.covered = True
        elif cited_known:
            assessment.verdict = "unsupported"
        elif assessment.cited_ids:
            # cited markers exist but none resolve to supplied evidence
            assessment.verdict = "unsupported"
        else:
            assessment.verdict = "uncited"

    def _source_conflicts(self, items: list[EvidenceItem]) -> dict[str, Any]:
        """Pairwise cross-record disagreement candidates (review aid)."""
        records = [RetrievedRecord(id=i.id, text=i.text) for i in items]
        detector = ConflictDetector(min_overlap_tokens=6,
                                    max_pairs=MAX_SOURCE_CONFLICT_PAIRS * 4)
        pairs = [p.as_dict() for p in detector.detect(records)
                 if p.disagreement_signal]
        return {
            "pairs": pairs[:MAX_SOURCE_CONFLICT_PAIRS],
            "pair_count": len(pairs),
            "method": "lexical_overlap_plus_negation_xor",
            "note": ("Candidate disagreements for human review; overlap plus "
                     "negation markers does not prove either source is wrong."),
        }

    @staticmethod
    def _annotations(report: VerificationReport,
                     material: list[ClaimAssessment],
                     unsupported: list[ClaimAssessment],
                     uncited: list[ClaimAssessment],
                     invented: list[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for cid in invented:
            out.append({"kind": "invented_citation", "citation": cid,
                        "severity": "high",
                        "detail": "Citation marker does not resolve to any "
                                  "retrieved source record."})
        for c in report.contested:
            out.append({"kind": "contested_claim", "claim_id": c["claim_id"],
                        "severity": "medium",
                        "detail": "Claim is supported by some sources and "
                                  "contradicted by others.",
                        "supporting_sources": c["supporting_sources"],
                        "contradicting_sources": c["contradicting_sources"]})
        for c in unsupported[:10]:
            out.append({"kind": "unsupported_claim", "claim_id": c.claim_id,
                        "severity": "medium",
                        "detail": "Cited evidence does not lexically support "
                                  "this claim under the v1 rule check."})
        for c in uncited[:10]:
            out.append({"kind": "uncited_material_claim",
                        "claim_id": c.claim_id, "severity": "low",
                        "detail": "Material claim carries no citation marker."})
        # Language-policy wording hints (spec §9.2) — suggestions only.
        wording: list[str] = []
        if report.contested:
            wording.append(_WORDING_CONTESTED)
        coverage = report.uncertainty.get("claim_coverage")
        if coverage is not None and coverage < 0.8:
            wording.append(_WORDING_LOW_COVERAGE)
        if invented:
            wording.append(_WORDING_INVENTED)
        if uncited:
            wording.append(_WORDING_UNCITED)
        if wording:
            out.append({"kind": "suggested_wording", "severity": "info",
                        "detail": " ".join(wording)})
        return out


__all__ = [
    "AnswerVerifier",
    "ClaimAssessment",
    "EvidenceItem",
    "VerificationReport",
    "normalize_evidence",
    "REL_SUPPORTS",
    "REL_PARTIAL",
    "REL_CONTRADICTS",
    "REL_INSUFFICIENT",
    "REL_IRRELEVANT",
]
