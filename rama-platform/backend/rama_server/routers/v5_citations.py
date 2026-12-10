"""V5 citation resolution HTTP surface — ``GET /api/v5/citations/{cite_id}``.

P2-07: repeatable, authorized resolution of the stable ``cite_id`` minted by
``V5IndexService.retrieve_citations`` (== ``KnowledgeIndex`` chunk id,
``"<document_id>:<ord>"``). Chat ``[K#]`` markers are per-turn ephemeral
labels — clients map them through the persisted ``sources`` records to the
stable ``cite_id``/``chunk_id`` and then call this endpoint.

Contract:

- Flag-gated on ``v5.citations`` (404 while off — the surface does not
  exist) and requires an authenticated principal.
- Owner/visibility authz is enforced inside ``V5IndexService``: denied,
  missing, deleted, archived and not-ready sources are ALL reported as
  ``resolution_status="source_unavailable"`` — existence never leaks.
  Malformed cite_ids (including ephemeral ``K#`` labels) are
  ``unsupported_reference`` because they assert nothing about storage.
- Enrichment is best-effort and never fails the request: ``source_version``
  comes from the intake snapshot that imported the document (``None`` for
  documents that did not arrive via intake — knowledge documents are
  unversioned at the index layer), and ``claim_ids`` lists research-domain
  claim-ledger links whose ``evidence_id`` is this citation (only while
  ``v5.claim_evidence`` is enabled).
- ``?version=N`` pins a snapshot version: when the resolved source has no
  versioned provenance or a different version the answer is
  ``version_unavailable`` (``resolved=false``) — never a silent latest.
"""
from __future__ import annotations

from ..data_paths import store_path
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..security import Principal, require_user
from ..v5 import events as v5_events
from ..v5.flags import flag_enabled
from ..v5.index_service import V5IndexService

router = APIRouter(tags=["v5-citations"])

CITATION_FLAG = "v5.citations"
CLAIM_FLAG = "v5.claim_evidence"


def _require_flag(request: Request) -> None:
    """404 while the flag is off — flags gate availability, not authz."""
    if not flag_enabled(request.app.state.settings, CITATION_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


def _index_service(request: Request) -> V5IndexService:
    svc = getattr(request.app.state, "v5_index_service", None)
    if svc is None:
        svc = V5IndexService(request.app.state.index)
        request.app.state.v5_index_service = svc
    return svc


def _intake_version(request: Request, document_id: str) -> int | None:
    """Snapshot version of the intake source that imported this document.

    Best-effort: intake disabled/missing/errors → ``None`` (unversioned).
    """
    try:
        from ..v5.intake.service import SourceIntakeService
        svc = SourceIntakeService.shared(request.app.state.settings)
        src = svc.store.find_source_by_document(document_id)
        if src is None:
            return None
        ver = src.get("version")
        return int(ver) if ver is not None else None
    except Exception:  # noqa: BLE001 - enrichment must never fail resolve
        return None


def _claim_ids(request: Request, cite_id: str, source_urn: str) -> list[str]:
    """Research-domain claim ids linking this citation as evidence.

    Best-effort and flag-gated: claim ledger off/unavailable → ``[]``.
    The ledger is domain-scoped — personal-knowledge claims can never
    appear here (Phase-3/Phase-4 boundary is enforced in the service).
    """
    try:
        if not flag_enabled(request.app.state.settings, CLAIM_FLAG):
            return []
        from ..v5.evidence import ClaimLedgerService
        ledger = getattr(request.app.state, "v5_claim_ledger", None)
        if ledger is None:
            ledger = ClaimLedgerService(store_path(
                request.app.state.settings.data_root, "v5", "v5_evidence.sqlite3"))
            request.app.state.v5_claim_ledger = ledger
        ids: list[str] = []
        for evidence_id in (cite_id, source_urn):
            for link in ledger.list_links(evidence_id=evidence_id,
                                          limit=200):
                cid = link.get("claim_id")
                if cid and cid not in ids:
                    ids.append(cid)
        return ids
    except Exception:  # noqa: BLE001 - enrichment must never fail resolve
        return []


@router.get("/api/v5/citations/{cite_id}")
def resolve_citation(cite_id: str, request: Request,
                     version: int | None = Query(default=None, ge=1),
                     p: Principal = Depends(require_user)) -> dict[str, Any]:
    """Resolve a stable citation id to its source record.

    Always 200 with a ``ResolvedCitation`` body for authenticated callers —
    resolution failure is DATA (``resolved=false`` +
    ``resolution_status``), not an HTTP error, so clients can render
    "source unavailable" inline. Auth failures still 401; flag-off 404s.
    """
    _require_flag(request)
    detail = _index_service(request).resolve_citation_detail(
        cite_id, user_id=p.user_id)

    if detail.get("resolved"):
        doc_id = detail.get("document_id")
        src_version = _intake_version(request, doc_id) if doc_id else None
        detail["source_version"] = src_version
        if version is not None and src_version != version:
            # Pinned version we cannot honor — honest failure, not a silent
            # latest. Fields stay populated for diagnostics; resolved=False.
            detail["resolved"] = False
            detail["resolution_status"] = "version_unavailable"
        else:
            detail["claim_ids"] = _claim_ids(
                request, detail["citation_id"], detail["source_urn"])
            # Best-effort domain event — feeds /api/v5/activity. Emitted
            # only on a fully resolved citation (version pin honored);
            # never raises, never changes the response.
            v5_events.emit_event(
                getattr(request.app.state, "platform", None),
                event_type="v5.citation.resolved",
                object_type="v5_citation",
                object_id=detail.get("citation_id") or cite_id,
                actor=v5_events.user_actor(
                    p.user_id, is_admin=p.is_admin),
                payload={
                    "cite_id": cite_id,
                    "citation_id": detail.get("citation_id"),
                    "document_id": doc_id,
                    "source_urn": detail.get("source_urn"),
                    "source_version": src_version,
                    "resolution_status": detail.get("resolution_status"),
                },
                correlation_id=detail.get("citation_id") or cite_id,
            )

    return {**detail, "schema_version": "v5.contracts/1"}
