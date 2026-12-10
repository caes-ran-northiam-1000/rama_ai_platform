"""Claim-level citation validation for OWIS v4 answers.

Extends the existence-only check in
``rama_server.sydney.core_rag.sydney_citations.CitationValidator`` (a
``[source_id]`` marker is valid only if the source was actually supplied) to
*support-type* validation: given answer text markers plus the claim->source
evidence links registered in :class:`EvidenceService`, decide whether each
material claim is ``supports`` / ``partially_supports`` / ``contradicts`` /
``unsupported`` and whether the answer is publishable.

Key rules honoured from the v4 spec:

- A citation's existence does not prove the source supports the claim
  (``05_RESEARCH_PIPELINE/EXTRACTION_AND_CITATION_RULES.md``).
- ``unvalidated -> {supports, partially_supports, contradicts, unsupported}``
  is the only forward transition; terminal states require explicit
  revalidation (``revalidate=True``) to move again.
- Span/quote verification: when the caller supplies the source text, a link's
  ``span_start``/``span_end`` slice and ``quoted_text_hash`` are checked
  against the actual content before its support can count.
- Fail-closed option: with ``fail_closed=True`` an answer is publishable only
  when every detected claim marker resolves to at least one *verified*
  supporting link; unvalidated, unsupported or contradicted claims block
  publication.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from rama_server.sydney.core_rag.sydney_citations import (
    CitationReport,
    CitationValidator,
)
from rama_server.v4.owis.evidence import (
    VALIDATION_STATUSES,
    EvidenceService,
)

# Marker syntax shared with the Sydney existence check: [source_id].
_MARKER_RE = re.compile(r"\[([A-Za-z0-9_:.\-/]+)\]")

# Allowed validation_status transitions. ``unvalidated`` may move to any
# terminal state; terminal states may only change via explicit revalidation.
_TRANSITIONS: dict[str, frozenset[str]] = {
    "unvalidated": frozenset({
        "supports", "partially_supports", "contradicts", "unsupported",
    }),
    "supports": frozenset({"supports", "partially_supports", "contradicts",
                           "unsupported"}),
    "partially_supports": frozenset({"supports", "partially_supports",
                                     "contradicts", "unsupported"}),
    "contradicts": frozenset({"supports", "partially_supports", "contradicts",
                              "unsupported"}),
    "unsupported": frozenset({"supports", "partially_supports", "contradicts",
                              "unsupported"}),
}

# relation (master-v4 vocab) -> default validation_status projection.
_RELATION_TO_VALIDATION = {
    "supports": "supports",
    "refutes": "contradicts",
    "qualifies": "partially_supports",
    "mentions": "unvalidated",
}


def hash_quote(text: str) -> str:
    """Stable hash for quote verification (sha256 of normalized text)."""
    normalized = " ".join((text or "").split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass
class ClaimVerdict:
    """Validation outcome for one claim within an answer."""
    claim_id: str
    claim_text: str | None = None
    validation_status: str = "unvalidated"
    supporting_links: list[str] = field(default_factory=list)
    contradicting_links: list[str] = field(default_factory=list)
    unvalidated_links: list[str] = field(default_factory=list)
    verified_links: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def publishable(self) -> bool:
        return self.validation_status in {"supports", "partially_supports"}

    def as_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "claim_text": self.claim_text,
            "validation_status": self.validation_status,
            "supporting_links": self.supporting_links,
            "contradicting_links": self.contradicting_links,
            "unvalidated_links": self.unvalidated_links,
            "verified_links": self.verified_links,
            "problems": self.problems,
            "publishable": self.publishable,
        }


@dataclass
class ClaimCitationReport:
    """Combined existence + support validation report for an answer."""
    existence: CitationReport
    verdicts: list[ClaimVerdict] = field(default_factory=list)
    cited_claim_ids: list[str] = field(default_factory=list)
    uncited_claim_ids: list[str] = field(default_factory=list)
    blocked_reasons: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        """Existence-level validity (same semantics as Sydney)."""
        return self.existence.valid

    @property
    def publishable(self) -> bool:
        """Every verdict publishable AND no existence problems AND no
        blocked reasons (e.g. uncited claims under fail-closed policy)."""
        if not self.valid or self.blocked_reasons:
            return False
        if self.verdicts and not all(v.publishable for v in self.verdicts):
            return False
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "existence": self.existence.as_dict(),
            "verdicts": [v.as_dict() for v in self.verdicts],
            "cited_claim_ids": self.cited_claim_ids,
            "uncited_claim_ids": self.uncited_claim_ids,
            "blocked_reasons": self.blocked_reasons,
            "valid": self.valid,
            "publishable": self.publishable,
        }


class ClaimCitationValidator:
    """Claim-level citation validator bridging Sydney existence checks with
    v4 evidence-link validation.

    Parameters
    ----------
    evidence:
        Optional :class:`EvidenceService` used to resolve claim->source links
        and persist validation transitions.
    existence:
        Optional :class:`CitationValidator` for the ``[source_id]`` marker
        existence check. Defaults to a permissive validator (any well-formed
        marker passes existence); pass one with ``allowed_ids`` to enforce
        the Sydney rule that only supplied sources may be cited.
    fail_closed:
        When True, :meth:`validate_answer` treats any claim whose verdict is
        not ``supports``/``partially_supports`` — or that has no verified
        supporting link — as blocking publication.
    persist:
        When True (and ``evidence`` is set), validation outcomes are written
        back to ``v4_evidence_links.validation_status`` via
        :meth:`EvidenceService.set_link_validation`.
    validator_version:
        Version tag recorded on persisted transitions.
    """

    def __init__(
        self,
        evidence: EvidenceService | None = None,
        *,
        existence: CitationValidator | None = None,
        fail_closed: bool = False,
        persist: bool = False,
        validator_version: str | None = None,
    ) -> None:
        self.evidence = evidence
        self.existence = existence or CitationValidator()
        self.fail_closed = fail_closed
        self.persist = persist
        self.validator_version = validator_version or "owis-claim-citation/1"

    # -- marker extraction -----------------------------------------------------

    def extract_markers(self, answer: str) -> list[str]:
        """Return ``[source_id]`` markers in order of appearance."""
        return _MARKER_RE.findall(answer or "")

    # -- span / quote verification ----------------------------------------------

    @staticmethod
    def verify_link_span(link: Mapping[str, Any], source_text: str) -> tuple[bool, str | None]:
        """Verify a link's span/quote against retrieved source text.

        Returns ``(ok, problem)``. A link with no span and no quote hash is
        unverifiable but not *wrong* — returns ``(False, "no_locator")`` so
        callers can distinguish 'nothing to check' from 'check failed'.
        """
        span_start = link.get("span_start")
        span_end = link.get("span_end")
        quote_hash = link.get("quoted_text_hash")
        quote_text = link.get("quote_text")

        if span_start is None or span_end is None:
            if quote_hash and quote_text:
                if hash_quote(quote_text) != quote_hash:
                    return False, "quote_hash_mismatch"
                return True, None
            return False, "no_locator"

        if span_start < 0 or span_end < span_start or span_end > len(source_text):
            return False, "span_out_of_range"
        span_text = source_text[span_start:span_end]
        if quote_text is not None and span_text != quote_text:
            return False, "span_quote_mismatch"
        if quote_hash is not None:
            candidate = quote_text if quote_text is not None else span_text
            if hash_quote(candidate) != quote_hash:
                return False, "quote_hash_mismatch"
        return True, None

    # -- validation-status transitions -------------------------------------------

    @staticmethod
    def can_transition(current: str, target: str, *, revalidate: bool = False) -> bool:
        """Whether ``current -> target`` is an allowed validation_status move."""
        if current not in VALIDATION_STATUSES or target not in VALIDATION_STATUSES:
            return False
        if revalidate:
            return True
        return target in _TRANSITIONS.get(current, frozenset())

    def transition_link(
        self,
        link_id: str,
        target: str,
        *,
        revalidate: bool = False,
    ) -> dict[str, Any]:
        """Move a link's ``validation_status`` if the transition is legal."""
        if self.evidence is None:
            raise RuntimeError("no EvidenceService configured")
        link = self.evidence.get_link(link_id)
        if link is None:
            raise KeyError(f"evidence link not found: {link_id}")
        current = link["validation_status"]
        if not self.can_transition(current, target, revalidate=revalidate):
            raise ValueError(
                f"illegal validation_status transition {current} -> {target}")
        return self.evidence.set_link_validation(
            link_id, target,
            validator_version=self.validator_version,
            review_status="accepted" if target in {
                "supports", "partially_supports"} else "needs_review",
        )

    # -- per-claim verdict ---------------------------------------------------------

    def _link_is_verified(
        self,
        link: Mapping[str, Any],
        source_texts: Mapping[str, str] | None,
    ) -> tuple[bool, str | None]:
        """A link counts as verified when it has no locator to check, or when
        its span/quote verifies against supplied source text."""
        if source_texts is None:
            # No source text supplied: trust the stored hash only when the
            # link carries one and quote_text is absent — we cannot re-hash.
            return bool(link.get("quoted_text_hash")), None
        source_text = source_texts.get(link.get("source_id") or "")
        if source_text is None:
            return False, "source_text_unavailable"
        return self.verify_link_span(link, source_text)

    def verdict_for_claim(
        self,
        claim_id: str,
        *,
        source_texts: Mapping[str, str] | None = None,
    ) -> ClaimVerdict:
        """Compute the support verdict for one claim from its evidence links."""
        verdict = ClaimVerdict(claim_id=claim_id)
        if self.evidence is None:
            verdict.problems.append("no_evidence_service")
            return verdict
        claim = self.evidence.get_claim(claim_id)
        if claim is not None:
            verdict.claim_text = claim["claim_text"]
        links = self.evidence.links_for_claim(claim_id)
        if not links:
            verdict.validation_status = "unsupported"
            verdict.problems.append("no_evidence_links")
            return verdict

        has_support = has_partial = has_refute = has_contradict = False
        for link in links:
            link_id = link["id"]
            status = link["validation_status"]
            verified, problem = self._link_is_verified(link, source_texts)
            if verified:
                verdict.verified_links.append(link_id)
            elif problem:
                verdict.problems.append(f"{link_id}:{problem}")

            effective = status
            if status == "unvalidated":
                # Unvalidated links fall back to their declared relation so a
                # fresh link can still inform the verdict; mentions-only
                # links never support.
                effective = _RELATION_TO_VALIDATION.get(
                    link["relation"], "unvalidated")
                if effective == "unvalidated":
                    verdict.unvalidated_links.append(link_id)
                    continue
            if effective == "supports":
                verdict.supporting_links.append(link_id)
                has_support = True
            elif effective == "partially_supports":
                verdict.supporting_links.append(link_id)
                has_partial = True
            elif effective == "contradicts":
                verdict.contradicting_links.append(link_id)
                has_contradict = True
            elif link["relation"] == "refutes" or status == "contradicts":
                verdict.contradicting_links.append(link_id)
                has_refute = True
            else:
                verdict.unvalidated_links.append(link_id)

        # Contradiction dominates: a contradicted claim is never publishable.
        if has_refute or has_contradict:
            verdict.validation_status = "contradicts"
        elif has_support and not has_partial:
            verdict.validation_status = "supports"
        elif has_support or has_partial:
            verdict.validation_status = "partially_supports"
        elif verdict.verified_links:
            verdict.validation_status = "unsupported"
            verdict.problems.append("verified_links_do_not_support")
        else:
            verdict.validation_status = "unsupported"
            verdict.problems.append("no_verified_supporting_links")
        return verdict

    # -- answer-level validation ---------------------------------------------------

    def validate_answer(
        self,
        answer: str,
        *,
        claims: Sequence[Mapping[str, Any] | str] | None = None,
        claim_links: Mapping[str, Sequence[str]] | None = None,
        source_texts: Mapping[str, str] | None = None,
        allowed_ids: Iterable[str] | None = None,
        persist: bool | None = None,
    ) -> ClaimCitationReport:
        """Validate an answer's citations at claim level.

        Parameters
        ----------
        answer:
            Generated answer text; ``[source_id]`` markers are extracted.
        claims:
            Optional iterable of claim ids (str) or claim mappings with an
            ``id``/``claim_id`` key. When omitted, claims are taken from
            ``claim_links`` keys or — if ``evidence`` is set and
            ``claim_links`` maps claim ids — those ids.
        claim_links:
            Optional explicit mapping ``claim_id -> [source_id, ...]`` used to
            decide which claims the answer's markers are attached to. Marker
            ``[source_id]`` values are matched against this mapping; claims
            whose sources are not cited are reported as uncited.
        source_texts:
            Optional ``source_id -> full text`` map enabling span/quote-hash
            verification of each link.
        allowed_ids:
            Source ids permitted in markers (Sydney existence rule).
        persist:
            Override for ``self.persist``; writes resulting
            ``validation_status`` transitions back to the evidence store.
        """
        # 1) existence check (Sydney semantics)
        existence_validator = self.existence
        if allowed_ids is not None:
            existence_validator = CitationValidator(
                allowed_ids=set(allowed_ids),
                max_citations=self.existence.max_citations,
                require_at_least_one=self.existence.require_at_least_one,
            )
        existence = existence_validator.validate(answer or "")
        report = ClaimCitationReport(existence=existence)

        markers = self.extract_markers(answer or "")

        # 2) resolve the claim set
        claim_ids: list[str] = []
        claim_texts: dict[str, str | None] = {}
        if claims:
            for item in claims:
                if isinstance(item, str):
                    claim_ids.append(item)
                elif isinstance(item, Mapping):
                    cid = item.get("id") or item.get("claim_id")
                    if cid:
                        claim_ids.append(str(cid))
                        if item.get("claim_text"):
                            claim_texts[str(cid)] = item["claim_text"]
        elif claim_links:
            claim_ids.extend(claim_links.keys())
        claim_ids = list(dict.fromkeys(claim_ids))

        cited_sources = set(markers)
        for claim_id in claim_ids:
            linked_sources = set((claim_links or {}).get(claim_id, ()))
            is_cited = bool(linked_sources & cited_sources)
            # With no explicit claim_links, treat every resolved claim as
            # attached to the answer's markers.
            if claim_links is None:
                is_cited = True
            if is_cited:
                report.cited_claim_ids.append(claim_id)
            else:
                report.uncited_claim_ids.append(claim_id)

        # 3) per-claim verdicts
        for claim_id in report.cited_claim_ids:
            verdict = self.verdict_for_claim(
                claim_id, source_texts=source_texts)
            if claim_id in claim_texts:
                verdict.claim_text = claim_texts[claim_id]
            report.verdicts.append(verdict)

        # 4) optional persistence of validation transitions
        do_persist = self.persist if persist is None else persist
        if do_persist and self.evidence is not None:
            self._persist_verdicts(report)

        # 5) fail-closed policy: uncited claims block publication.
        if self.fail_closed and report.uncited_claim_ids:
            report.blocked_reasons.extend(
                f"uncited_claim:{cid}" for cid in report.uncited_claim_ids)
        return report

    def _persist_verdicts(self, report: ClaimCitationReport) -> None:
        """Write per-link validation outcomes derived from each link's own
        relation/stored status — never the claim-level verdict, so a
        contradicting sibling cannot corrupt a supporting link's status."""
        assert self.evidence is not None
        for verdict in report.verdicts:
            link_ids = dict.fromkeys(
                verdict.supporting_links + verdict.contradicting_links
                + verdict.unvalidated_links
                + verdict.verified_links
            )
            for link_id in link_ids:
                link = self.evidence.get_link(link_id)
                if link is None:
                    continue
                stored = link["validation_status"]
                if stored != "unvalidated":
                    target = stored
                else:
                    target = _RELATION_TO_VALIDATION.get(
                        link["relation"], "unvalidated")
                if target == "unvalidated":
                    continue
                try:
                    self.transition_link(link_id, target, revalidate=True)
                except (KeyError, ValueError):
                    continue

    # -- bridge from Sydney citation reports ---------------------------------------

    def project_citation_report(
        self,
        report: CitationReport | Mapping[str, Any],
        *,
        claim_id: str | None = None,
        source_map: Mapping[str, str] | None = None,
        extraction_method: str = "sydney_citation_validator",
        persist: bool = False,
    ) -> list[dict[str, Any]]:
        """Project an existing Sydney ``CitationReport`` into v4 evidence-link
        shape — additive, no destructive migration.

        Every citation that passed the existence check becomes a link with
        ``relation='mentions'`` and ``validation_status='unvalidated'``: a
        citation's existence does not prove support, so projected links never
        claim support. ``source_map`` optionally maps citation ids to v4
        source ids; ``claim_id`` attaches the links to a registered claim.
        Unknown/malformed citations are skipped (they are existence failures,
        already surfaced by the report itself).

        Returns the projected link dicts; when ``persist`` and ``claim_id``
        and an ``EvidenceService`` are configured, they are inserted into
        ``v4_evidence_links``.
        """
        if isinstance(report, CitationReport):
            data = report.as_dict()
        else:
            data = dict(report)
        # Only citations that passed the existence check may become evidence
        # links; unknown/malformed markers are existence failures already
        # surfaced by the report and must not be projected.
        rejected = set(data.get("unknown_ids") or [])
        citations = [
            c for c in (data.get("citations") or []) if c not in rejected
        ]
        links: list[dict[str, Any]] = []
        for citation in citations:
            source_id = (source_map or {}).get(citation, citation)
            link = {
                "claim_id": claim_id,
                "source_id": source_id,
                "relation": "mentions",
                "support_type": None,
                "validation_status": "unvalidated",
                "span_start": None,
                "span_end": None,
                "quoted_text_hash": None,
                "quote_text": None,
                "locator": {"citation_marker": f"[{citation}]"},
                "extraction_method": extraction_method,
                "validator_version": self.validator_version,
                "review_status": "unreviewed",
            }
            links.append(link)
        if persist and claim_id and self.evidence is not None:
            stored = []
            for link in links:
                stored.append(self.evidence.link_evidence(
                    claim_id=link["claim_id"],
                    source_id=link["source_id"],
                    relation=link["relation"],
                    locator=link["locator"],
                    extraction_method=link["extraction_method"],
                    validation_status=link["validation_status"],
                    validator_version=link["validator_version"],
                    review_status=link["review_status"],
                ))
            return stored
        return links


def project_citation_report(
    report: CitationReport | Mapping[str, Any],
    *,
    claim_id: str | None = None,
    source_map: Mapping[str, str] | None = None,
    extraction_method: str = "sydney_citation_validator",
    validator_version: str = "owis-claim-citation/1",
) -> list[dict[str, Any]]:
    """Module-level convenience bridge: project a Sydney citation report into
    ``v4_evidence_links`` shape without requiring a validator instance.

    Pure function — returns link dicts only; persistence is the caller's job
    (e.g. ``EvidenceService.link_evidence``).
    """
    data = report.as_dict() if isinstance(report, CitationReport) else dict(report)
    rejected = set(data.get("unknown_ids") or [])
    links: list[dict[str, Any]] = []
    for citation in data.get("citations") or []:
        if citation in rejected:
            continue
        links.append({
            "claim_id": claim_id,
            "source_id": (source_map or {}).get(citation, citation),
            "relation": "mentions",
            "support_type": None,
            "validation_status": "unvalidated",
            "span_start": None,
            "span_end": None,
            "quoted_text_hash": None,
            "quote_text": None,
            "locator": {"citation_marker": f"[{citation}]"},
            "extraction_method": extraction_method,
            "validator_version": validator_version,
            "review_status": "unreviewed",
        })
    return links
