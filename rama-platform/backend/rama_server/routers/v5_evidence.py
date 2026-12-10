"""V5 Phase-3 claim ledger HTTP surface — ``/api/v5/claims*``.

Thin adapter over ``rama_server.v5.evidence.ClaimLedgerService``
(``<data_root>/v5_evidence.sqlite3``), gated by the ``v5.claim_evidence``
flag (404 while off — the surface does not exist) and ``require_user``.

Boundary: this router only ever constructs the ``research``-domain
ledger. Personal-knowledge claims (Phase-4 Shelf Notes) are a separate
service instance and are unreachable here by construction.

Error contract mirrors the v5 surface: ``ValueError`` → 400,
``KeyError`` → 404. Claim ids that don't exist in the caller's domain
are indistinguishable from cross-domain ids — existence never leaks.
"""
from __future__ import annotations

from ..data_paths import store_path
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_user
from ..v5.evidence import (
    ASSESSMENT_METHODS,
    CLAIM_ORIGINS,
    CLAIM_STATUSES,
    CLAIM_TYPES,
    EVIDENCE_KINDS,
    EVIDENCE_RELATIONS,
    MATERIALITY_LEVELS,
    RISK_LEVELS,
    SUPPORT_KINDS,
    ClaimLedgerService,
)
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-claims"])

CLAIM_FLAG = "v5.claim_evidence"


def require_claim_ledger(request: Request) -> None:
    """404 while the flag is off — flags gate availability, not authz."""
    if not flag_enabled(request.app.state.settings, CLAIM_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


# ---------------------------------------------------------------------------
# service factory (cached — one RLock-guarded connection per app)
# ---------------------------------------------------------------------------

def _ledger(request: Request) -> ClaimLedgerService:
    svc = getattr(request.app.state, "v5_claim_ledger", None)
    if svc is None:
        svc = ClaimLedgerService(store_path(
            request.app.state.settings.data_root, "v5", "v5_evidence.sqlite3"))
        request.app.state.v5_claim_ledger = svc
    return svc


def _actor(p: Principal) -> str:
    user = p.user if isinstance(p.user, dict) else {}
    return str(user.get("username") or user.get("user_id")
               or getattr(p, "user_id", None) or "unknown")


def _owner_id(p: Principal) -> str:
    """Owner key used at claim creation — keep in sync with ``create_claim``."""
    return str(getattr(p, "user_id", "") or _actor(p))


def _claim_for_actor(request: Request, claim_id: str,
                     p: Principal) -> dict[str, Any]:
    """Fetch a claim and enforce owner scoping on by-id operations.

    ``list_claims`` already filters to the caller's ``owner_id``; every
    by-id route must apply the same rule or any authenticated user could
    read/mutate anyone's claim by guessing its id. Admins bypass. A
    cross-owner id returns 404 — identical to a missing id — so claim
    existence never leaks across owners (same posture as the domain
    boundary documented above).
    """
    claim = _ledger(request).get_claim(claim_id)
    if claim is None:
        raise HTTPException(404, "Claim not found.")
    if not p.is_admin and claim.get("owner_id") != _owner_id(p):
        raise HTTPException(404, "Claim not found.")
    return claim


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class ClaimCreate(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    claim_type: str = "other"
    scope: str | None = None
    time_scope: str | None = None
    materiality: str = "unknown"
    risk_level: str | None = None
    origin: str = "manual"
    research_artifact_id: str | None = None
    workspace_id: str | None = None


class StatusTransition(BaseModel):
    to_status: str
    reason: str | None = None


class EvidenceLinkCreate(BaseModel):
    evidence_id: str = Field(min_length=1, max_length=500)
    evidence_kind: str
    relation: str
    evidence_domain: str | None = None   # defaults to claim domain server-side
    scope: str | None = None
    support_kind: str | None = None
    rationale: str | None = None
    assessment_method: str | None = None
    assessment_version: str | None = None
    confidence: float | None = None
    locator: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)


class LinkRemove(BaseModel):
    reason: str | None = None


# ---------------------------------------------------------------------------
# vocab endpoints (clients need the legal values to build forms)
# ---------------------------------------------------------------------------

@router.get("/api/v5/evidence/vocab")
def evidence_vocab(request: Request,
                   p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    return {
        "claim_statuses": sorted(CLAIM_STATUSES),
        "claim_types": sorted(CLAIM_TYPES),
        "claim_origins": sorted(CLAIM_ORIGINS),
        "materiality": sorted(MATERIALITY_LEVELS),
        "risk_levels": sorted(RISK_LEVELS),
        "relations": sorted(EVIDENCE_RELATIONS),
        "evidence_kinds": sorted(EVIDENCE_KINDS),
        "support_kinds": sorted(SUPPORT_KINDS),
        "assessment_methods": sorted(ASSESSMENT_METHODS),
        "schema_version": "v5.contracts/1",
    }


# ---------------------------------------------------------------------------
# claims
# ---------------------------------------------------------------------------

@router.post("/api/v5/claims")
def create_claim(body: ClaimCreate, request: Request,
                 p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    try:
        claim = _ledger(request).create_claim(
            body.text,
            claim_type=body.claim_type,
            scope=body.scope,
            time_scope=body.time_scope,
            materiality=body.materiality,
            risk_level=body.risk_level,
            origin=body.origin,
            research_artifact_id=body.research_artifact_id,
            asserted_by=_actor(p),
            asserted_by_kind="user",
            owner_id=_owner_id(p),
            workspace_id=body.workspace_id,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"claim": claim, "schema_version": "v5.contracts/1"}


@router.get("/api/v5/claims")
def list_claims(request: Request,
                status: str | None = None,
                claim_type: str | None = None,
                materiality: str | None = None,
                research_artifact_id: str | None = None,
                limit: int = Query(200, ge=1, le=1000),
                p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    claims = _ledger(request).list_claims(
        status=status, claim_type=claim_type, materiality=materiality,
        research_artifact_id=research_artifact_id,
        owner_id=str(getattr(p, "user_id", "") or ""), limit=limit)
    return {"claims": claims, "count": len(claims),
            "schema_version": "v5.contracts/1"}


@router.get("/api/v5/claims/{claim_id}")
def get_claim(claim_id: str, request: Request,
              p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    claim = _claim_for_actor(request, claim_id, p)
    return {"claim": claim, "schema_version": "v5.contracts/1"}


@router.post("/api/v5/claims/{claim_id}/status")
def transition_claim(claim_id: str, body: StatusTransition,
                     request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    _claim_for_actor(request, claim_id, p)
    try:
        claim = _ledger(request).transition_status(
            claim_id, body.to_status,
            actor=_actor(p), actor_kind="user", reason=body.reason)
    except KeyError:
        raise HTTPException(404, "Claim not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"claim": claim, "schema_version": "v5.contracts/1"}


@router.get("/api/v5/claims/{claim_id}/events")
def claim_events(claim_id: str, request: Request,
                 p: Principal = Depends(require_user)) -> dict:
    """Append-only provenance trail: assertion + every status transition."""
    require_claim_ledger(request)
    _claim_for_actor(request, claim_id, p)
    return {"events": _ledger(request).list_events(claim_id),
            "schema_version": "v5.contracts/1"}


@router.get("/api/v5/claims/{claim_id}/summary")
def claim_summary(claim_id: str, request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    _claim_for_actor(request, claim_id, p)
    return {"summary": _ledger(request).claim_evidence_summary(claim_id),
            "schema_version": "v5.contracts/1"}


# ---------------------------------------------------------------------------
# evidence links
# ---------------------------------------------------------------------------

@router.post("/api/v5/claims/{claim_id}/links")
def link_evidence(claim_id: str, body: EvidenceLinkCreate,
                  request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    _claim_for_actor(request, claim_id, p)
    try:
        link = _ledger(request).link_evidence(
            claim_id, body.evidence_id, body.relation,
            evidence_kind=body.evidence_kind,
            evidence_domain=body.evidence_domain,
            scope=body.scope,
            support_kind=body.support_kind,
            rationale=body.rationale,
            assessor=_actor(p),
            assessor_kind="user",
            assessment_method=body.assessment_method,
            assessment_version=body.assessment_version,
            confidence=body.confidence,
            locator=body.locator,
            provenance=body.provenance,
        )
    except KeyError:
        raise HTTPException(404, "Claim not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"link": link, "schema_version": "v5.contracts/1"}


@router.get("/api/v5/claims/{claim_id}/links")
def list_links(claim_id: str, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    require_claim_ledger(request)
    _claim_for_actor(request, claim_id, p)
    links = _ledger(request).list_links(claim_id=claim_id)
    return {"links": links, "count": len(links),
            "schema_version": "v5.contracts/1"}


@router.delete("/api/v5/evidence-links/{link_id}")
def unlink_evidence(link_id: str, request: Request,
                    body: LinkRemove | None = Body(default=None),
                    p: Principal = Depends(require_user)) -> dict:
    """Remove a link — recorded in the claim's event trail, never silent."""
    require_claim_ledger(request)
    link = _ledger(request).get_link(link_id)
    if link is None:
        raise HTTPException(404, "Evidence link not found.")
    # owner-scoped via the parent claim — a link is only as visible as
    # the claim it belongs to (cross-owner → 404, no existence leak)
    _claim_for_actor(request, link["claim_id"], p)
    removed = _ledger(request).unlink_evidence(
        link_id, actor=_actor(p),
        reason=body.reason if body else None)
    if not removed:
        raise HTTPException(404, "Evidence link not found.")
    return {"removed": True, "link_id": link_id,
            "schema_version": "v5.contracts/1"}


@router.get("/api/v5/evidence-links")
def links_for_evidence(evidence_id: str, request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    """Reverse lookup: which claims cite this evidence record."""
    require_claim_ledger(request)
    claims = _ledger(request).claims_for_evidence(evidence_id)
    if not p.is_admin:
        owner = _owner_id(p)
        claims = [c for c in claims if c.get("owner_id") == owner]
    return {"claims": claims, "count": len(claims),
            "schema_version": "v5.contracts/1"}


# ---------------------------------------------------------------------------
# claim → evidence lineage (Plan 12 / P3-WP03)
#
# Read-only composition over the EXISTING owners: the claim ledger (this
# router's domain boundary + ``_claim_for_actor`` owner check), the shared
# ``V5IndexService`` and ``SourceIntakeService`` via ``build_resolvers``,
# and ``LineageService`` for bounded, honest resolution. No new store, no
# new authz path — every resolver delegates to its owning service.
# ---------------------------------------------------------------------------

_LINEAGE_LIMITS = None  # built lazily; bounded for UI use


def _lineage_limits():
    global _LINEAGE_LIMITS
    if _LINEAGE_LIMITS is None:
        from ..v5.evidence.lineage import LineageLimits
        _LINEAGE_LIMITS = LineageLimits(
            max_links_per_claim=100,
            max_claims_per_source=100,
            max_targets_per_source=200,
            max_chain_depth=3,
            max_source_snapshots=50,
            max_document_chunks=200,
        )
    return _LINEAGE_LIMITS


def _lineage_service(request: Request, p: Principal):
    from ..v5.evidence.lineage import LineageService, build_resolvers
    from ..v5.index_service import V5IndexService
    from ..v5.intake.service import SourceIntakeService

    claims = _ledger(request)
    index = getattr(request.app.state, "v5_index_service", None)
    if index is None:
        index = V5IndexService(request.app.state.index)
        request.app.state.v5_index_service = index
    try:
        intake = SourceIntakeService.shared(request.app.state.settings)
    except Exception:  # noqa: BLE001 - intake off → source resolvers absent
        intake = None
    limits = _lineage_limits()
    resolvers = build_resolvers(
        index_service=index, intake=intake, claims=claims,
        user_id=p.user_id, principal=p, limits=limits)
    return LineageService(claims=claims, resolvers=resolvers,
                          limits=limits)


def _decode_evidence_id(evidence_id: str) -> tuple[str, str | None]:
    """Decode the research ledger's own evidence-id namespacing.

    ``v5/research/ledger.py:evidence_id_for`` stores ``src:<id>``,
    ``urn:<rama://…>``, ``url:<…>`` and ``<provenance>:<marker>`` forms.
    These prefixes are OUR contract — decoding them is not guessing an
    identifier. Returns ``(id_for_resolver, forced_kind_or_None)``.
    ``url:``/marker forms have no backing resolver and pass through
    unchanged so they report ``no_resolver``/``unresolved`` honestly.
    """
    eid = str(evidence_id or "")
    if eid.startswith("urn:") and eid[4:].lower().startswith("rama://"):
        return eid[4:], None
    if eid.startswith("src:"):
        return eid[4:], "source_record"
    return eid, None


def _safe_claim(claim: dict[str, Any]) -> dict[str, Any]:
    keys = ("claim_id", "domain", "text", "claim_type", "status", "scope",
            "time_scope", "materiality", "risk_level", "origin",
            "research_artifact_id", "asserted_by", "asserted_by_kind",
            "asserted_at", "owner_id", "workspace_id",
            "created_at", "updated_at")
    return {k: claim.get(k) for k in keys if k in claim}


def _safe_target(target: dict[str, Any] | None) -> dict[str, Any] | None:
    """Allowlist projection of a normalized lineage target.

    The raw ``record`` is NEVER returned — it can contain service-internal
    fields, filesystem paths, or (for claim-kind targets) another claim's
    text. Only bounded display metadata is exposed.
    """
    if not isinstance(target, dict):
        return None
    kind = target.get("kind")
    out: dict[str, Any] = {
        "kind": kind,
        "id": target.get("id"),
        "version": target.get("version"),
        "content_hash": target.get("content_hash"),
    }
    # Claim-kind targets expose identity only — never the nested claim
    # record (cross-owner privacy boundary).
    if kind == "claim":
        return out
    record = target.get("record")
    display: dict[str, Any] = {}
    if isinstance(record, dict):
        for src_key, dst_key in (
            ("title", "title"), ("name", "title"),
            ("document_name", "title"), ("document_id", "document_id"),
            ("citation_id", "citation_id"), ("cite_id", "citation_id"),
            ("source_id", "source_id"), ("source_urn", "source_urn"),
            ("collection_id", "collection_id"),
        ):
            val = record.get(src_key)
            if val is not None and dst_key not in display:
                display[dst_key] = val
        # bounded excerpt only — never unbounded source content
        for key in ("text", "excerpt", "snippet", "content"):
            val = record.get(key)
            if isinstance(val, str) and val.strip():
                display["excerpt"] = val[:600]
                break
    if display:
        out["display"] = display
    return out


def _safe_link(link: dict[str, Any]) -> dict[str, Any]:
    keys = ("link_id", "claim_id", "domain", "evidence_id", "evidence_kind",
            "evidence_domain", "relation", "scope", "support_kind",
            "rationale", "assessor", "assessor_kind", "assessment_method",
            "assessment_version", "confidence", "locator", "provenance",
            "created_at", "updated_at")
    out = {k: link.get(k) for k in keys if k in link}
    # locator/provenance are user-authored metadata — keep but bound size
    for k in ("locator", "provenance"):
        v = out.get(k)
        if isinstance(v, dict) and len(json.dumps(v)) > 4000:
            out[k] = {"_truncated": True}
    return out


@router.get("/api/v5/claims/{claim_id}/lineage")
def claim_lineage(claim_id: str, request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    """Claim → evidence → resolved-source inspection (read-only).

    Root claim goes through ``_claim_for_actor`` (owner/admin, 404 without
    existence leak). Each evidence link is resolved through the existing
    ``LineageService`` resolvers — owner-service authz, honest
    ``resolved``/``unresolved``/``no_resolver``/``invalid_urn`` outcomes.
    The response is a bounded, allowlisted projection — never raw
    resolver records.
    """
    require_claim_ledger(request)
    claim = _claim_for_actor(request, claim_id, p)

    lineage = _lineage_service(request, p)
    try:
        resolved = lineage.resolve_claim(claim_id)
    except Exception:  # noqa: BLE001 - resolution failure is data, not 500
        resolved = {"claim_id": claim_id, "domain": claim.get("domain"),
                    "claim": claim, "links": [],
                    "summary": {"total": 0, "resolved": 0, "unresolved": 0,
                                "no_resolver": 0, "invalid_urn": 0},
                    "truncated": False,
                    "resolution_error": True}

    links_out = []
    for link in resolved.get("links") or []:
        safe = _safe_link(link)
        # Re-resolve with our namespaced ids decoded to the id form the
        # owning resolver understands (contract decoding, not guessing).
        raw_eid = str(link.get("evidence_id") or "")
        decoded, forced_kind = _decode_evidence_id(raw_eid)
        kind = forced_kind or link.get("evidence_kind")
        res = lineage.resolve_evidence_ref(decoded, kind)
        safe["resolution"] = res.get("resolution")
        safe["resolution_detail"] = res.get("detail")
        safe["target"] = _safe_target(res.get("target"))
        safe["target_id"] = res.get("target_id")
        safe["target_kind"] = res.get("target_kind")
        links_out.append(safe)

    return {
        "claim": _safe_claim(resolved.get("claim") or claim),
        "links": links_out,
        "summary": resolved.get("summary") or {},
        "truncated": bool(resolved.get("truncated")),
        "schema_version": "v5.contracts/1",
    }
