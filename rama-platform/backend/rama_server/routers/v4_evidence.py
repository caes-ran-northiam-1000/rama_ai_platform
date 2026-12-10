"""v4 evidence ledger + provenance — ``/api/v4/evidence/*``.

Thin adapter over ``rama_server.v4.evidence``:

- ``EvidenceLedgerService`` — append-only, SHA-256 hash-chained evidence
  entries (``<data_root>/v4_evidence.sqlite3``). Entries point at a stable
  object (``claim`` / ``source_version`` / ``mission`` / ``run``), carry a
  locator + content hash, and link to their predecessor by hash.
- ``ProvenanceEnvelope`` / ``verify_envelope`` — reproducibility envelopes
  attached to v4 artifacts; exposed here as a *derived* envelope over the
  ledger entries for an object plus a generic verify endpoint.

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off. Errors use the ``{code, message, request_id}``
envelope via ``v4http.v4_api`` (``ValueError``→400 covers the service's
vocabulary validation; unknown entry ids → explicit 404, never a leak).

The ledger is append-only by contract: there are intentionally no
update/delete routes — corrections are new entries (e.g. ``supersedes``).

Mount (parent-owned)::

    app.include_router(v4_evidence.router)
"""
from __future__ import annotations

from ..data_paths import store_path
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.evidence import (
    ENTRY_TYPES,
    OBJECT_TYPES,
    REVIEW_STATUSES,
    EvidenceLedgerService,
    ProvenanceEnvelope,
    verify_envelope,
)

router = APIRouter(tags=["v4-evidence"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factory (cached — the service holds one RLock-guarded connection)
# ---------------------------------------------------------------------------

def _ledger(request: Request) -> EvidenceLedgerService:
    svc = getattr(request.app.state, "v4_evidence_ledger", None)
    if svc is None:
        path = Path(request.app.state.settings.data_root) / \
            "v4_evidence.sqlite3"
        svc = EvidenceLedgerService(path)
        request.app.state.v4_evidence_ledger = svc
    return svc


def _collab_db(request: Request) -> Path:
    return store_path(request.app.state.settings.data_root, "v4", "v4_collab.sqlite3")


def _visible_workspaces(request: Request, p: Principal,
                        tenant_id: str) -> set[str]:
    """Workspace ids ``p`` may read evidence for (EVD-002).

    Union of collab workspace memberships (``v4_collab.sqlite3``), the
    caller's own ``user.workspace_id`` binding and the shared ``"default"``
    workspace — the same convention as ``v4http.caller_workspaces``.
    """
    ids: set[str] = {"default"}
    raw = p.user.get("workspace_id") if isinstance(p.user, dict) else None
    if raw:
        ids.add(str(raw))
    try:
        from ..v4.collab import _common as collab_common
        ids.update(collab_common.member_workspace_ids(
            _collab_db(request), tenant_id, p.user_id))
    except Exception:  # noqa: BLE001 - membership lookup fails closed
        import logging
        logging.getLogger(__name__).debug(
            "evidence: collab membership lookup failed", exc_info=True)
    return ids


def _entry_visible(request: Request, p: Principal, tenant_id: str,
                   entry: dict) -> bool:
    """Read-scope check for one ledger row (admins: whole tenant)."""
    if p.is_admin:
        return True
    et = entry.get("tenant_id")
    if et is not None and et != tenant_id:
        return False
    if entry.get("owner_id") == p.user_id:
        return True
    ws = entry.get("workspace_id")
    return bool(ws) and ws in _visible_workspaces(request, p, tenant_id)


def _reviewer_role(request: Request, p: Principal, tenant_id: str,
                   workspace_id: str | None) -> str | None:
    """Effective review authority for an entry's workspace scope.

    Tenant admins and workspace ``owner``/``admin`` members may review;
    the entry's own ``owner_id`` may also review entries that carry no
    workspace binding (personal evidence). Returns a role label for the
    audit record, or ``None`` when the caller is not a reviewer.
    """
    if p.is_admin:
        return "admin"
    if workspace_id:
        try:
            from ..v4.collab import _common as collab_common
            role = collab_common.workspace_member_role(
                _collab_db(request), tenant_id, workspace_id, p.user_id)
        except Exception:  # noqa: BLE001 - fails closed
            import logging
            logging.getLogger(__name__).debug(
                "evidence: reviewer role lookup failed", exc_info=True)
            role = None
        if role in {"owner", "admin"}:
            return role
        return None
    return "owner"  # caller checked against entry owner_id by the route


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class EvidenceAppend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_type: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=200)
    entry_type: str = Field(min_length=1, max_length=80)
    locator: dict[str, Any] | None = None
    content_hash: str | None = Field(default=None, max_length=200)
    extraction_method: str = Field(min_length=1, max_length=200)
    extraction_version: str | None = Field(default=None, max_length=200)
    # ``actor`` is intentionally NOT accepted (extra="forbid" rejects it
    # with a 422): actor identity is derived from the authenticated
    # principal only (EVD-001). ``review_status`` is accepted for wire
    # compatibility but only ``"unreviewed"`` is allowed — review
    # transitions go through the reviewer-authorized review endpoint.
    detail: dict[str, Any] | None = None
    review_status: str = Field(default="unreviewed", max_length=40)
    workspace_id: str | None = Field(default=None, max_length=200)


class EvidenceReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=2000)


# ---------------------------------------------------------------------------
# entries
# ---------------------------------------------------------------------------

@router.get("/api/v4/evidence/entries")
@v4http.v4_api
def v4_evidence_entries(request: Request,
                        object_type: str | None = Query(default=None,
                                                        max_length=80),
                        object_id: str | None = Query(default=None,
                                                      max_length=200),
                        entry_type: str | None = Query(default=None,
                                                       max_length=80),
                        review_status: str | None = Query(default=None,
                                                          max_length=40),
                        since: str | None = Query(default=None, max_length=64),
                        limit: int = Query(default=500, ge=1, le=5000),
                        p: Principal = Auth) -> dict:
    tenant = v4http.v4_tenant(request)
    if p.is_admin:
        items = _ledger(request).list_entries(
            object_type=object_type, object_id=object_id,
            entry_type=entry_type, review_status=review_status, since=since,
            limit=limit, tenant_id=tenant, include_legacy_tenant=True)
    else:
        items = _ledger(request).list_entries(
            object_type=object_type, object_id=object_id,
            entry_type=entry_type, review_status=review_status, since=since,
            limit=limit, tenant_id=tenant, include_legacy_tenant=True,
            owner_id=p.user_id,
            workspace_ids=_visible_workspaces(request, p, tenant))
    return {"items": items, "count": len(items)}


@router.post("/api/v4/evidence/entries", status_code=201)
@v4http.v4_api
def v4_evidence_append(body: EvidenceAppend, request: Request,
                       p: Principal = Auth) -> dict:
    """Append one hash-chained evidence entry (append-only contract).

    Actor identity and tenant/owner/workspace scope are derived
    server-side; ``review_status`` is always ``unreviewed`` — review
    transitions go through ``POST .../entries/{id}/review``.
    """
    if body.review_status != "unreviewed":
        raise HTTPException(
            status_code=400,
            detail="review_status is always 'unreviewed' on append; use "
                   "POST /api/v4/evidence/entries/{id}/review to transition.")
    tenant = v4http.v4_tenant(request)
    workspace_id = body.workspace_id
    if workspace_id and not p.is_admin:
        # A workspace-bound entry requires membership in that workspace so
        # callers cannot stamp evidence into scopes they cannot read.
        try:
            from ..v4.collab import _common as collab_common
            exists = collab_common.workspace_exists(
                _collab_db(request), tenant, workspace_id)
            role = (collab_common.workspace_member_role(
                _collab_db(request), tenant, workspace_id, p.user_id)
                if exists else None)
        except Exception:  # noqa: BLE001 - fails closed
            exists, role = False, None
        if exists and role is None:
            raise HTTPException(
                status_code=403,
                detail="Not a member of this workspace.")
    actor = {"type": "user", "id": p.user_id}
    return _ledger(request).append(
        body.object_type, body.object_id, body.entry_type,
        locator=body.locator, content_hash=body.content_hash,
        extraction_method=body.extraction_method,
        extraction_version=body.extraction_version, actor=actor,
        detail=body.detail, review_status="unreviewed",
        tenant_id=tenant, workspace_id=workspace_id, owner_id=p.user_id)


@router.get("/api/v4/evidence/entries/{entry_id}")
@v4http.v4_api
def v4_evidence_entry_get(entry_id: str, request: Request,
                          p: Principal = Auth) -> dict:
    tenant = v4http.v4_tenant(request)
    entry = _ledger(request).get(entry_id)
    if entry is None or not _entry_visible(request, p, tenant, entry):
        raise HTTPException(status_code=404, detail="Not found.")
    return entry


@router.post("/api/v4/evidence/entries/{entry_id}/review", status_code=201)
@v4http.v4_api
def v4_evidence_entry_review(entry_id: str, body: EvidenceReview,
                             request: Request,
                             p: Principal = Auth) -> dict:
    """Reviewer-authorized review transition (EVD-001).

    Append-only contract: the transition is recorded as a NEW ledger entry
    pointing at the same object, with ``detail.review_of`` set to the
    reviewed entry, the decision in ``review_status``, and the reviewer
    identity taken from the authenticated principal. Reviewers are tenant
    admins, workspace ``owner``/``admin`` members, or the entry owner for
    unscoped (personal) entries.
    """
    if body.decision not in REVIEW_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"decision must be one of {sorted(REVIEW_STATUSES)}")
    tenant = v4http.v4_tenant(request)
    svc = _ledger(request)
    target = svc.get(entry_id)
    if target is None or not _entry_visible(request, p, tenant, target):
        raise HTTPException(status_code=404, detail="Not found.")
    ws_id = target.get("workspace_id")
    role = _reviewer_role(request, p, tenant, ws_id)
    if role is None and not (ws_id is None
                             and target.get("owner_id") == p.user_id):
        raise HTTPException(
            status_code=403,
            detail="Review requires an authorized reviewer.")
    actor = {"type": "user", "id": p.user_id, "reviewer_role": role or "owner"}
    detail = dict(target.get("detail") or {})
    detail.update({
        "review_of": entry_id,
        "review_decision": body.decision,
        "review_reason": body.reason,
    })
    return svc.append(
        target["object_type"], target["object_id"], target["entry_type"],
        locator={"review_of": entry_id},
        content_hash=target.get("content_hash"),
        extraction_method="evidence.review",
        extraction_version="v1",
        actor=actor, detail=detail, review_status=body.decision,
        tenant_id=target.get("tenant_id") or tenant,
        workspace_id=ws_id, owner_id=target.get("owner_id") or p.user_id)


# ---------------------------------------------------------------------------
# chain integrity
# ---------------------------------------------------------------------------

@router.get("/api/v4/evidence/verify")
@v4http.v4_api
def v4_evidence_verify(request: Request, p: Principal = Auth) -> dict:
    """Recompute the full hash chain genesis→head."""
    return _ledger(request).verify_chain()


@router.get("/api/v4/evidence/head")
@v4http.v4_api
def v4_evidence_head(request: Request, p: Principal = Auth) -> dict:
    svc = _ledger(request)
    return {"head": svc.head(), "count": svc.count()}


# ---------------------------------------------------------------------------
# provenance envelopes
# ---------------------------------------------------------------------------

@router.get("/api/v4/evidence/provenance")
@v4http.v4_api
def v4_evidence_provenance(request: Request,
                           object_type: str = Query(min_length=1,
                                                    max_length=80),
                           object_id: str = Query(min_length=1,
                                                  max_length=200),
                           p: Principal = Auth) -> dict:
    """Provenance envelope derived from the ledger entries for an object.

    Summarizes the evidence chain segment: entry ids become
    ``source_version_ids``, the ledger head + per-entry hashes land in
    ``content_hashes``, and the envelope hash covers the whole body —
    tampering with the recorded provenance is detectable via
    ``POST /api/v4/evidence/provenance/verify``.
    """
    tenant = v4http.v4_tenant(request)
    svc = _ledger(request)
    entries = [e for e in svc.entries_for_object(object_type, object_id)
               if _entry_visible(request, p, tenant, e)]
    env = ProvenanceEnvelope.create(
        artifact_type="evidence_object",
        artifact_id=f"{object_type}:{object_id}",
        source_version_ids=[e["entry_id"] for e in entries],
        actor={"type": "system", "id": "v4.evidence.ledger"},
        content_hashes={
            "ledger_head": svc.head(),
            "entry_count": str(len(entries)),
            **{f"entry:{e['entry_id']}": e["entry_hash"] for e in entries},
        },
    )
    return env.to_dict()


@router.post("/api/v4/evidence/provenance/verify")
@v4http.v4_api
def v4_evidence_provenance_verify(request: Request,
                                  envelope: dict[str, Any] = Body(...,
                                                                   embed=False),
                                  p: Principal = Auth) -> dict:
    """Verify an arbitrary provenance envelope (dict or JSON string)."""
    try:
        result = verify_envelope(envelope)
    except Exception as exc:  # noqa: BLE001 - unparseable input is a 400
        raise HTTPException(
            status_code=400,
            detail=f"Invalid provenance envelope: {exc}") from None
    return {"ok": bool(result.get("ok")), "reasons": result.get("reasons", [])}


# ---------------------------------------------------------------------------
# vocabulary (discovery helpers — cheap, read-only)
# ---------------------------------------------------------------------------

@router.get("/api/v4/evidence/vocab")
@v4http.v4_api
def v4_evidence_vocab(request: Request, p: Principal = Auth) -> dict:
    return {
        "object_types": sorted(OBJECT_TYPES),
        "entry_types": sorted(ENTRY_TYPES),
        "review_statuses": sorted(REVIEW_STATUSES),
    }
