"""Bridge: V5 research-mission synthesis claims → ``ClaimLedgerService``.

The mission runner produces claim records (``text`` + ``[Sn]`` citation
markers + resolved evidence links) that historically stayed in the mission
artifact with ``claim_id=None`` / ``persisted=False`` — never reaching the
Phase-3 claim ledger (``v5.evidence.claims.ClaimLedgerService``). This
module persists them:

- one ledger claim per synthesis claim (``domain="research"``,
  ``origin="model_synthesis"``, ``research_artifact_id=<mission_id>``);
- one ``v5_claim_links`` row per citation marker, using the spec §4
  relation taxonomy — mapped from the V4 ``validate_claim_support``
  heuristic verdict when available (``heuristic_supported`` →
  ``supports``, ``heuristic_partial`` → ``partially_supports``,
  unsupported/unverifiable → ``insufficient``), else ``supports`` with
  ``assessment_method=None`` (a citation assertion, NOT an assessed
  verdict — the claim stays ``asserted``; nothing here transitions
  status);
- full provenance on every link: ``mission_id``, ``run_id``, marker,
  source URL/``source_id``/``content_hash``, citation provenance,
  snippet/fetch status.

Honesty rules honoured here:

- claim ids are deterministic (``rc_<sha256(mission|run|idx|text)>``) so a
  re-persist of the same mission reuses rows instead of duplicating;
- per-claim and per-link failures are isolated and reported in the
  returned stats — persistence NEVER fails the mission run;
- links only ever point at evidence declared ``evidence_domain="research"``
  (the ledger enforces the research ≠ personal boundary itself).
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import MutableMapping
from typing import Any
from collections.abc import Mapping, Sequence

from ..evidence.claims import (
    DOMAIN_RESEARCH,
    ClaimLedgerService,
)

log = logging.getLogger(__name__)

__all__ = ["persist_synthesis_claims", "claim_id_for", "evidence_id_for"]

# V4 claim-support heuristic verdict → V5 spec §4 relation.
# ``heuristic_unsupported``/``unverifiable`` are NOT "contradicts" — the
# lexical check cannot establish contradiction, only absence of detected
# support, so they map to ``insufficient``.
_VERDICT_RELATION = {
    "heuristic_supported": "supports",
    "heuristic_partial": "partially_supports",
    "heuristic_unsupported": "insufficient",
    "heuristic_unverifiable": "insufficient",
}

_MARKER_RE = re.compile(r"\[S\d+\]")
_WS_RE = re.compile(r"\s+")


def _norm_text(text: str) -> str:
    """Marker-stripped, whitespace-collapsed claim text for matching."""
    return _WS_RE.sub(" ", _MARKER_RE.sub(" ", text or "")).strip()


def claim_id_for(mission_id: str, run_id: str, index: int,
                 text: str) -> str:
    """Deterministic ledger claim id — stable across re-persists."""
    digest = hashlib.sha256(
        f"{mission_id}|{run_id}|{index}|{_norm_text(text)}".encode()
    ).hexdigest()[:24]
    return f"rc_{digest}"


def evidence_id_for(link: Mapping[str, Any]) -> str | None:
    """Honest evidence identifier for ``v5_claim_links.evidence_id``.

    Prefers the source's own identity (``source_id`` → genuine
    ``rama://`` URN → canonical URL); falls back to the citation marker
    namespaced by provenance so the link still resolves to *something*
    real (the run's citation record).
    """
    source_id = str(link.get("source_id") or "").strip()
    if source_id:
        return f"src:{source_id}"
    urn = str(link.get("source_urn") or "").strip()
    if urn:
        return f"urn:{urn}"
    url = str(link.get("source_url") or "").strip()
    if url:
        return f"url:{url}"
    marker = str(link.get("marker") or "").strip()
    if marker:
        prov = str(link.get("provenance") or "web")
        return f"{prov}:{marker}"
    return None


def _support_checks(run_data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Per-claim heuristic verdicts from the run's validation artifacts."""
    report = run_data.get("citation_report")
    if isinstance(report, Mapping) and report.get("claim_checks"):
        return [c for c in report["claim_checks"]
                if isinstance(c, Mapping)]
    for rec in run_data.get("stages") or []:
        if not isinstance(rec, Mapping) or rec.get("name") != "validation":
            continue
        arts = rec.get("artifacts") or {}
        checks = arts.get("claim_checks")
        if checks:
            return [c for c in checks if isinstance(c, Mapping)]
    return []


def _match_support_check(claim_text: str,
                         checks: Sequence[Mapping[str, Any]]
                         ) -> Mapping[str, Any] | None:
    """Find the heuristic check for a claim (normalized text equality)."""
    norm = _norm_text(claim_text)
    if not norm:
        return None
    for check in checks:
        if _norm_text(str(check.get("claim") or "")) == norm:
            return check
    # Truncated/near matches: claim_checks stores claim[:500].
    for check in checks:
        cnorm = _norm_text(str(check.get("claim") or ""))
        if cnorm and (norm.startswith(cnorm) or cnorm.startswith(norm)):
            return check
    return None


def _relation_for(claim_text: str, link: Mapping[str, Any],
                  checks: Sequence[Mapping[str, Any]]
                  ) -> tuple[str, dict[str, Any]]:
    """Resolve (relation, assessment kwargs) for one claim→source link."""
    check = _match_support_check(claim_text, checks)
    if check is not None:
        verdict = str(check.get("verdict") or "")
        relation = _VERDICT_RELATION.get(verdict, "insufficient")
        kwargs: dict[str, Any] = {
            "assessment_method": "rules",
            "assessment_version": "v4.claim_support_heuristic/1",
            "rationale": (f"lexical claim-support verdict "
                          f"{verdict!r} (not entailment)"),
        }
        overlap = check.get("overlap")
        try:
            kwargs["confidence"] = float(overlap) \
                if overlap is not None else None
        except (TypeError, ValueError):
            kwargs["confidence"] = None
        if kwargs["confidence"] is None:
            kwargs.pop("confidence")
        best = check.get("best_marker")
        if best and str(best) != str(link.get("marker") or ""):
            kwargs["rationale"] += f"; best_marker={best}"
        return relation, kwargs
    # No assessment available: the citation asserts support but nothing
    # verified it — record the assertion honestly, unassessed.
    return "supports", {
        "rationale": ("answer cites this source via "
                      f"[{link.get('marker') or '?'}]; support not assessed"),
    }


def _evidence_kind(link: Mapping[str, Any]) -> str:
    prov = str(link.get("provenance") or "").lower()
    if prov == "corpus":
        return "source_record"
    return "external_record"


def persist_synthesis_claims(
    ledger: ClaimLedgerService,
    *,
    mission: Mapping[str, Any],
    run_data: Mapping[str, Any],
    claims: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Persist synthesis claims + claim→evidence links into the ledger.

    Mutates each claim dict in ``claims``: on success sets ``claim_id`` to
    the ledger id and ``persisted=True`` (consumed downstream by
    ``synthesis.build_synthesis_output`` / ``to_contract_records`` for
    real ``rama://claim/<id>`` URNs). Per-claim failures leave the claim
    untouched (``persisted`` stays falsy — honest).

    Returns a stats dict recorded on the mission result under
    ``result["claim_ledger"]``.
    """
    stats: dict[str, Any] = {
        "domain": getattr(ledger, "domain", DOMAIN_RESEARCH),
        "claims_total": 0,
        "claims_created": 0,
        "claims_reused": 0,
        "links_added": 0,
        "links_skipped": 0,
        "errors": [],
    }
    mission_id = str(mission.get("id") or "")
    run_id = str(run_data.get("run_id") or mission.get("run_id") or "")
    owner_id = mission.get("owner_id") or None
    workspace_id = mission.get("workspace_id") or None
    asserted_by = f"research-mission:{mission_id or 'unknown'}"
    checks = _support_checks(run_data)

    for index, claim in enumerate(claims):
        if not isinstance(claim, MutableMapping):
            continue
        text = str(claim.get("text") or "").strip()
        if not text:
            continue
        stats["claims_total"] += 1
        try:
            cid = claim_id_for(mission_id, run_id, index, text)
            # An executor-supplied id that already exists in THIS ledger
            # wins (idempotent re-persist of v4-registered claims).
            supplied = str(claim.get("claim_id") or "").strip()
            if supplied and ledger.get_claim(supplied) is not None:
                cid = supplied
            if ledger.get_claim(cid) is not None:
                stats["claims_reused"] += 1
            else:
                ledger.create_claim(
                    text,
                    domain=DOMAIN_RESEARCH,
                    claim_type="other",
                    origin="model_synthesis",
                    research_artifact_id=mission_id or None,
                    asserted_by=asserted_by,
                    asserted_by_kind="service",
                    owner_id=owner_id,
                    workspace_id=workspace_id,
                    claim_id=cid,
                )
                stats["claims_created"] += 1
            claim["claim_id"] = cid
            claim["persisted"] = True

            for link in claim.get("evidence") or []:
                if not isinstance(link, Mapping):
                    continue
                evidence_id = evidence_id_for(link)
                if not evidence_id:
                    stats["links_skipped"] += 1
                    continue
                relation, assess = _relation_for(text, link, checks)
                prov = {
                    "mission_id": mission_id or None,
                    "run_id": run_id or None,
                    "marker": link.get("marker"),
                    "source_url": link.get("source_url"),
                    "source_id": link.get("source_id"),
                    "citation_provenance": link.get("provenance"),
                    "content_hash": link.get("content_hash"),
                    "snippet_only": bool(link.get("snippet_only")),
                    "fetch_status": link.get("fetch_status"),
                    "upstream_claim_id": supplied or None,
                    "synthesis_schema": "v5.research.synthesis/1",
                }
                locator = dict(link.get("locator") or {})
                locator.setdefault("marker", link.get("marker"))
                locator.setdefault("run_id", run_id or None)
                try:
                    ledger.link_evidence(
                        cid,
                        evidence_id,
                        relation,
                        evidence_kind=_evidence_kind(link),
                        evidence_domain=DOMAIN_RESEARCH,
                        scope=None,
                        support_kind=("partial" if link.get("snippet_only")
                                      else "direct"),
                        rationale=assess.get("rationale"),
                        assessor=asserted_by,
                        assessor_kind="service",
                        assessment_method=assess.get("assessment_method"),
                        assessment_version=assess.get("assessment_version"),
                        confidence=assess.get("confidence"),
                        locator=locator,
                        provenance={k: v for k, v in prov.items()
                                    if v is not None},
                    )
                    stats["links_added"] += 1
                except ValueError as exc:
                    # Duplicate link (claim_id, evidence_id, relation) —
                    # expected on idempotent re-persist; anything else is
                    # a contract violation worth reporting.
                    if "duplicate link" in str(exc):
                        stats["links_skipped"] += 1
                    else:
                        stats["errors"].append(
                            {"claim_id": cid, "evidence_id": evidence_id,
                             "error": f"{type(exc).__name__}: {exc}"})
        except Exception as exc:  # noqa: BLE001 - per-claim isolation
            stats["errors"].append(
                {"index": index, "error": f"{type(exc).__name__}: {exc}"})
            log.warning("claim ledger persist failed for claim %d: %s",
                        index, exc)
    return stats
