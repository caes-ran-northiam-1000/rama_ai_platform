"""Structured synthesis output for V5 research missions.

Consumes the V4 research run result (``v4.research.pipeline`` /
``v4.research.synthesis`` artifacts) and produces the Phase-3 research
artifact shape: a structured answer plus claim→evidence links, ready for
the claim ledger / citation surfaces.

Contract consumption note (WP-16/17): the evidence/claim contract modules
landed in other work packages are not merged into this branch. This module
therefore emits records in the *shape* of ``v5.contracts.EvidenceRecord``
(``claim_urn``/``source_urn``/``locator``/``excerpt``/``status``) and offers
:func:`to_contract_records` which validates them against
``rama_server.v5.contracts.EvidenceRecord`` when pydantic is available —
fixtures/tests pin the shape so a later contract revision can diff against it.
"""
from __future__ import annotations

import hashlib
import re
import time
import uuid
from typing import Any
from collections.abc import Mapping, Sequence

__all__ = [
    "build_synthesis_output",
    "to_contract_records",
    "claim_evidence_links",
    "enrich_citations_from_bundle",
    "preserve_source_version",
    "verification_evidence",
    "answer_verification",
    "VERIFICATION_FLAG",
    "OUTPUT_SCHEMA_VERSION",
]

OUTPUT_SCHEMA_VERSION = "v5.research.synthesis/1"

#: Feature flag gating the WP-17 advisory answer verifier. Mirrored in
#: ``v5.flags`` (``v5.evidence_verification``); kept as a literal here so
#: this module stays importable without the flags registry.
VERIFICATION_FLAG = "v5.evidence_verification"

_CITATION_RE = re.compile(r"\[S(\d+)\]")

# Same shape as ``v5.contracts._URN_RE`` — duplicated locally so this module
# stays importable without pydantic (see module docstring).
_URN_RE = re.compile(r"^rama://([a-z_]+)/([A-Za-z0-9_\-.]+)$")


def _utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _is_rama_urn(value: Any) -> bool:
    """True only for a well-formed ``rama://<type>/<id>`` URN."""
    return isinstance(value, str) and bool(_URN_RE.match(value.strip()))


def _source_version_of(record: Mapping[str, Any]) -> int | None:
    """Coerce a ``source_version``/``version`` field to int, else None."""
    for key in ("source_version", "version"):
        raw = record.get(key)
        if raw is None:
            continue
        try:
            return int(raw)
        except (TypeError, ValueError):
            continue
    return None


def preserve_source_version(link: Mapping[str, Any]) -> int | None:
    """Preserve a source-version hint carried on an evidence link.

    Phase-2 sources are versioned; web/corpus citations rarely carry an
    explicit version, but when the upstream record does (``source_version``
    or ``version`` on the link or its ``provenance`` block) it MUST survive
    into contract records instead of being flattened to ``None``.
    """
    direct = _source_version_of(link)
    if direct is not None:
        return direct
    provenance = link.get("provenance")
    if isinstance(provenance, Mapping):
        return _source_version_of(provenance)
    return None


# Bundle-item fields copied onto citation records by
# :func:`enrich_citations_from_bundle` — the honest source identity that
# ``v4.research`` already resolved (OWIS/knowledge ``source_id``, content
# hash, publisher, lineage) but ``ResearchRunResult.to_dict`` drops.
_BUNDLE_CITATION_FIELDS = (
    "source_id", "content_hash", "publisher", "source_type",
    "content_status", "trust_label", "lineage", "source_version", "version",
)


def enrich_citations_from_bundle(
    citations: Sequence[Mapping[str, Any]],
    evidence_bundle: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Merge ``evidence_bundle`` item identity onto run citations.

    ``ResearchRunResult.to_dict`` flattens bundle items down to
    ``marker/title/url/provenance/snippet_only/fetch_status`` — losing the
    source identity (``source_id``, ``content_hash``, ``lineage``) the
    bundle actually resolved. This rejoins them by ``[Sn]`` marker so
    downstream claim→evidence links carry honest refs instead of
    fabricated URNs. Citations keep precedence for fields they already
    define; bundle fields only fill gaps.
    """
    enriched = [dict(c) for c in citations if isinstance(c, Mapping)]
    if not evidence_bundle:
        return enriched
    items: dict[str, Mapping[str, Any]] = {}
    for group in ("web", "corpus"):
        for item in evidence_bundle.get(group) or []:
            if isinstance(item, Mapping) and item.get("marker"):
                items[str(item["marker"])] = item
    if not items:
        return enriched
    for cit in enriched:
        marker = str(cit.get("marker") or "")
        item = items.get(marker)
        if item is None:
            continue
        for key in _BUNDLE_CITATION_FIELDS:
            if key not in cit and item.get(key) is not None:
                cit[key] = item[key]
    return enriched


def _marker_links(text: str, citations: Sequence[Mapping[str, Any]],
                  *, run_id: str) -> list[dict[str, Any]]:
    """Map ``[Sn]`` markers in a claim to citation records.

    ``source_urn`` is set ONLY when the citation carries a genuine
    ``rama://`` URN — web/corpus sources have no rama identity, so their
    honest refs are ``source_url``/``source_id`` (never a fabricated
    digest URN).
    """
    by_marker = {str(c.get("marker")): c for c in citations
                 if isinstance(c, Mapping)}
    links: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in _CITATION_RE.finditer(text or ""):
        marker = f"S{m.group(1)}"
        if marker in seen:
            continue
        seen.add(marker)
        cit = by_marker.get(marker) or {}
        url = str(cit.get("url") or "")
        raw_urn = cit.get("source_urn")
        links.append({
            "marker": marker,
            "source_urn": (str(raw_urn).strip()
                           if _is_rama_urn(raw_urn) else None),
            "source_url": url or None,
            "source_id": cit.get("source_id"),
            "content_hash": cit.get("content_hash"),
            "publisher": cit.get("publisher"),
            "source_type": cit.get("source_type"),
            "source_version": _source_version_of(cit),
            "title": cit.get("title"),
            "provenance": cit.get("provenance"),
            "snippet_only": bool(cit.get("snippet_only")),
            "fetch_status": cit.get("fetch_status"),
            "lineage": (dict(cit["lineage"])
                        if isinstance(cit.get("lineage"), Mapping) else {}),
            "locator": {"marker": marker, "run_id": run_id},
        })
    return links


def claim_evidence_links(claims: Sequence[Mapping[str, Any]],
                         citations: Sequence[Mapping[str, Any]],
                         *, run_id: str = "") -> list[dict[str, Any]]:
    """Attach resolved evidence links to each claim record.

    ``claims`` items carry ``text`` and ``markers`` (from the V4 pipeline's
    claim extraction). Each returned claim gains ``evidence`` — the resolved
    per-marker links — so claim↔evidence is explicit, not implied by marker
    text alone.
    """
    out: list[dict[str, Any]] = []
    for c in claims:
        if not isinstance(c, Mapping):
            continue
        text = str(c.get("text") or "")
        markers = [str(m) for m in (c.get("markers") or [])]
        out.append({
            "claim_id": c.get("claim_id"),
            "text": text,
            "markers": markers,
            "persisted": bool(c.get("persisted")),
            "evidence": _marker_links(text, citations, run_id=run_id),
        })
    return out


def _verification(run_result: Mapping[str, Any]) -> dict[str, Any]:
    """Pull the V4 validation artifacts out of the run result stages."""
    stages = run_result.get("stages") or []
    report: dict[str, Any] = {}
    support: dict[str, Any] = {}
    claims_artifacts: dict[str, Any] = {}
    for rec in stages:
        if not isinstance(rec, Mapping):
            continue
        name = rec.get("name")
        arts = rec.get("artifacts") or {}
        if name == "validation":
            # validate_citations report is stored wholesale as artifacts
            report = {k: v for k, v in arts.items()
                      if k not in {"abort_status", "abort_reason"}}
        if name == "persistence":
            claims_artifacts = dict(arts)
    # claim_support summary lives in artifacts too; stages only expose a
    # subset — fall back to whatever the caller merged into the result.
    for key in ("citation_report", "claim_support"):
        if key in run_result:
            if key == "citation_report":
                report = dict(run_result[key])
            else:
                support = dict(run_result[key])
    # The v4 validation stage embeds support_summary inside the citation
    # report — surface it as claim_support when nothing richer was passed.
    if not support and isinstance(report, dict):
        summary = report.get("support_summary")
        if isinstance(summary, dict):
            support = dict(summary)
    return {
        "citation_report": report or None,
        "claim_support": support or None,
        "claims_registered": run_result.get("claims_registered")
            or claims_artifacts.get("claims_registered"),
    }


def build_synthesis_output(
    mission: Mapping[str, Any],
    run_result: Mapping[str, Any],
    *,
    claims: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build the Phase-3 research artifact for a completed mission run.

    ``run_result`` is the dict form of ``v4.research`` ``ResearchRunResult``
    (or an executor-compatible equivalent). ``claims`` optionally supplies
    the persisted-claim records (``artifacts.claims`` equivalent); when
    absent they are recovered from the run's stage artifacts is not
    possible post-hoc, so callers should pass the executor's claim list.
    """
    run_id = str(run_result.get("run_id") or mission.get("run_id") or "")
    citations = [dict(c) for c in (run_result.get("citations") or [])
                 if isinstance(c, Mapping)]
    claim_links = claim_evidence_links(claims or [], citations, run_id=run_id)
    verification = _verification(run_result)

    answer = str(run_result.get("answer") or "")
    limitations: list[str] = []
    report = verification.get("citation_report") or {}
    if report.get("unresolved"):
        limitations.append(
            f"unresolved citation markers: {report['unresolved']}")
    if report.get("snippet_only_markers"):
        limitations.append(
            "some claims rest on snippet/metadata-only sources")
    support = verification.get("claim_support") or {}
    if support.get("unsupported") or support.get("unverifiable"):
        limitations.append(
            "some claims lack heuristic source support "
            "(lexical check — not entailment)")
    if run_result.get("status") not in {"completed", "succeeded"}:
        limitations.append(f"run status: {run_result.get('status')}")

    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "mission_id": mission.get("id"),
        "run_id": run_id or None,
        "question": mission.get("question"),
        "mode": run_result.get("mode"),
        "status": run_result.get("status"),
        "answer": answer,
        "citations": citations,
        "claims": claim_links,
        "verification": verification,
        "limitations": limitations,
        "notes": list(run_result.get("notes") or []),
        "degraded": bool(run_result.get("degraded")),
        "generated_at": _utcnow(),
    }


def verification_evidence(run_result: Mapping[str, Any]
                          ) -> list[dict[str, Any]]:
    """Project the run's ``evidence_bundle`` into ``AnswerVerifier`` input.

    Bundle items carry ``[Sn]`` ``marker`` ids (not ``cite_id``); the
    verifier's marker regex accepts ``S1``-style ids verbatim, so each item
    becomes ``{"cite_id": marker, "text": <span text>, ...}``. Evidence
    text is the concatenated labelled spans (fetched content) falling back
    to the item title — snippet-only sources honestly verify against what
    was actually retrieved, nothing more.
    """
    bundle = run_result.get("evidence_bundle") or {}
    if not isinstance(bundle, Mapping):
        return []
    out: list[dict[str, Any]] = []
    for group in ("web", "corpus"):
        for item in bundle.get(group) or []:
            if not isinstance(item, Mapping):
                continue
            marker = item.get("marker")
            if not marker:
                continue
            span_texts = [
                str(s.get("text") or "")
                for s in (item.get("spans") or [])
                if isinstance(s, Mapping) and s.get("text")]
            text = " ".join(t for t in span_texts if t).strip()
            if not text:
                text = str(item.get("title") or "")
            out.append({
                "cite_id": str(marker),
                "text": text,
                "meta": {
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "provenance": item.get("provenance") or group,
                    "source_id": item.get("source_id"),
                    "snippet_only": bool(item.get("snippet_only")),
                },
            })
    return out


def answer_verification(run_result: Mapping[str, Any], *,
                        verifier: Any | None) -> dict[str, Any]:
    """Advisory WP-17 verification block for the mission ``result`` payload.

    ``verifier`` is an ``AnswerVerifier``-compatible object (``.verify``
    returning a report with ``.as_dict()``) injected by the runner when
    ``v5.evidence_verification`` is enabled; ``None`` means the flag is
    off and the block reports ``{"status": "disabled"}`` honestly.

    Advisory only — the answer text is never modified. Verification
    failures degrade to ``{"status": "error"}`` and never fail the
    mission.
    """
    if verifier is None:
        return {"status": "disabled", "flag": VERIFICATION_FLAG}
    try:
        verify_fn = getattr(verifier, "verify", None)
        if not callable(verify_fn):
            return {"status": "disabled", "flag": VERIFICATION_FLAG,
                    "detail": "no AnswerVerifier.verify callable"}
        report = verify_fn(
            str(run_result.get("answer") or ""),
            verification_evidence(run_result))
        data = (report.as_dict() if hasattr(report, "as_dict")
                else dict(report))
        return {"status": "completed", "flag": VERIFICATION_FLAG, **data}
    except Exception as exc:  # noqa: BLE001 - advisory must not fail runs
        return {"status": "error", "flag": VERIFICATION_FLAG,
                "error": f"{type(exc).__name__}: {exc}"}


def to_contract_records(output: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Project claim→evidence links into EvidenceRecord-shaped dicts.

    Each emitted record mirrors ``v5.contracts.EvidenceRecord`` fields
    (``id``, ``claim_urn``, ``source_urn``, ``locator``, ``excerpt``,
    ``status``) closely enough that ``EvidenceRecord.model_validate`` can
    consume it once WP-16/17 contracts are merged. ``excerpt`` is left
    ``None`` — excerpts live on the run's evidence bundle, not duplicated
    here. Records are dicts (not model instances) so this module stays
    importable without pydantic.
    """
    records: list[dict[str, Any]] = []
    for claim in output.get("claims") or []:
        if not isinstance(claim, Mapping):
            continue
        # URN contract: ``rama://<type>/<id>`` — the id is ONE path
        # segment. Prefer the claim's real ledger id (single segment by
        # construction); fall back to a content hash for unpersisted
        # claims. Mission/run provenance is NOT encoded in the URN — it
        # lives on the claim row / link provenance.
        claim_key = _claim_urn_segment(claim)
        claim_urn = f"rama://claim/{claim_key}"
        for link in claim.get("evidence") or []:
            if not isinstance(link, Mapping):
                continue
            source_ref = _honest_source_ref(link)
            if not source_ref:
                continue
            locator = link.get("locator") or {}
            records.append({
                "id": f"ev_{uuid.uuid4().hex[:16]}",
                "claim_urn": claim_urn,
                "source_urn": source_ref,
                "source_version": preserve_source_version(link),
                "locator": (locator.get("marker")
                            or link.get("marker")),
                "excerpt": None,
                "status": ("supplied" if link.get("snippet_only")
                           else "cited"),
                "retrieved_at": output.get("generated_at"),
                "schema_version": "v5.contracts/1",
                # extras preserved for downstream consumers
                "marker": link.get("marker"),
                "source_url": link.get("source_url"),
                "source_id": link.get("source_id"),
                "ref_kind": _ref_kind(link, source_ref),
                "provenance": link.get("provenance"),
            })
    return records


def _claim_urn_segment(claim: Mapping[str, Any]) -> str:
    """Single-segment claim id for ``rama://claim/<id>``.

    A ledger-backed ``claim_id`` is used verbatim when it already matches
    the URN id charset; anything else (missing, or containing characters
    the URN contract rejects such as ``/``) falls back to a deterministic
    content hash — never a multi-segment path.
    """
    claim_id = str(claim.get("claim_id") or "").strip()
    if claim_id and _URN_RE.match(f"rama://claim/{claim_id}"):
        return claim_id
    return hashlib.sha256(
        str(claim.get("text") or "").encode()).hexdigest()[:16]


def _honest_source_ref(link: Mapping[str, Any]) -> str | None:
    """Strongest honest source reference for an evidence link.

    Order: a genuine ``rama://`` URN → canonical ``source_url`` (https or
    ``corpus://`` pseudo-URL) → declared ``source_id``. Never fabricates a
    ``rama://source/web_<digest>``-style identity — external sources are
    referenced by what they actually are.
    """
    urn = link.get("source_urn")
    if _is_rama_urn(urn):
        return str(urn).strip()
    url = str(link.get("source_url") or "").strip()
    if url:
        return url
    source_id = str(link.get("source_id") or "").strip()
    return source_id or None


def _ref_kind(link: Mapping[str, Any], source_ref: str) -> str:
    if _is_rama_urn(source_ref):
        return "urn"
    if str(link.get("source_id") or "") == source_ref:
        return "source_id"
    return "url"
