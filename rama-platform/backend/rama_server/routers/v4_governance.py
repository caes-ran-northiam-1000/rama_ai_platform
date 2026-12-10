"""v4 governance/admin HTTP surface — ``/api/v4/governance/*``.

Admin-only read + policy-management surface over
``rama_server.v4.governance``:

- ``GovernanceAdmin`` facade (``admin_api``) — ``overview``, ``health``,
  ``recent_denials``, ``provider_audit_summary``, plus thin pass-throughs
  to the audit / retention / DLP / policy-decision stores.
- ``RetentionService`` — per-class retention policy CRUD, legal holds and
  the sweep engine (``dry_run`` supported; every sweep writes a
  ``v4_retention_sweeps`` audit row).

All routes require ``v4_core_v1`` AND an admin principal (session admin or
api-key with the ``admin`` scope — same checks as
``security.require_admin``, applied after the v4 flag gate).

Mount (parent-owned)::

    from .routers import v4_governance
    app.include_router(v4_governance.governance_router)
"""
from __future__ import annotations

import functools
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.governance import (
    RETENTION_DATA_CLASSES,
    GovernanceAdmin,
    GovernanceError,
)

governance_router = APIRouter(tags=["v4-governance"])
# Convention alias so ``include_router(routers.v4_governance.router)`` works.
router = governance_router


# ---------------------------------------------------------------------------
# auth: v4 flag + admin principal
# ---------------------------------------------------------------------------

def require_v4_admin(request: Request) -> Principal:
    """``v4_core_v1`` flag gate + ``security.require_admin`` semantics."""
    p = v4http.require_v4_user(request)
    if not p.is_admin:
        raise HTTPException(status_code=403,
                            detail="Administrator access required.")
    if p.via == "api_key" and "admin" not in p.scopes:
        raise HTTPException(
            status_code=403,
            detail="API key lacks the 'admin' scope.")
    return p


AdminAuth = Depends(require_v4_admin)


# ---------------------------------------------------------------------------
# error mapping
# ---------------------------------------------------------------------------

def _gov_api(fn):
    """Like ``v4http.v4_api`` but maps governance domain errors."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except GovernanceError as exc:
            raise HTTPException(
                status_code=400, detail=str(exc) or "bad request") from exc
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return wrapper


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class RetentionPolicyBody(BaseModel):
    retention_days: int | None = Field(default=None, ge=0)
    action: Literal["delete", "expire"] = "delete"
    enabled: bool = True
    respect_legal_hold: bool = True
    description: str = Field(default="", max_length=500)


class SweepBody(BaseModel):
    data_class: str | None = Field(default=None, max_length=40)
    dry_run: bool = False
    triggered_by: str | None = Field(default=None, max_length=200)


class HoldBody(BaseModel):
    object_type: str = Field(min_length=1, max_length=80)
    object_id: str = Field(min_length=1, max_length=300)
    reason: str = Field(default="", max_length=1000)
    held_by: str | None = Field(default=None, max_length=200)


# ---------------------------------------------------------------------------
# service factory
# ---------------------------------------------------------------------------

@contextmanager
def _admin(request: Request) -> Iterator[GovernanceAdmin]:
    """Per-request ``GovernanceAdmin`` over ``settings.data_root``."""
    with GovernanceAdmin(data_root=request.app.state.settings.data_root) as adm:
        yield adm


# ---------------------------------------------------------------------------
# overview / health / audit
# ---------------------------------------------------------------------------

@governance_router.get("/api/v4/governance/overview")
@_gov_api
def governance_overview(request: Request,
                        since: str | None = Query(default=None,
                                                   max_length=64),
                        p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.overview(since=since)


@governance_router.get("/api/v4/governance/health")
@_gov_api
def governance_health(request: Request,
                      p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.health()


@governance_router.get("/api/v4/governance/audit")
@_gov_api
def governance_audit(request: Request,
                     actor: str | None = Query(default=None, max_length=200),
                     object_type: str | None = Query(default=None,
                                                     max_length=80),
                     object_id: str | None = Query(default=None,
                                                   max_length=300),
                     event_type: str | None = Query(default=None,
                                                    max_length=120),
                     source: str | None = Query(default=None, max_length=40),
                     since: str | None = Query(default=None, max_length=64),
                     until: str | None = Query(default=None, max_length=64),
                     limit: int = Query(default=200, ge=1, le=1000),
                     p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.audit_query(actor=actor, object_type=object_type,
                                object_id=object_id, event_type=event_type,
                                source=source, since=since, until=until,
                                limit=limit)
    return {"items": items, "count": len(items)}


@governance_router.get("/api/v4/governance/audit/export")
@_gov_api
def governance_audit_export(request: Request,
                            fmt: Literal["json", "csv"] = Query(default="json"),
                            actor: str | None = Query(default=None,
                                                      max_length=200),
                            object_type: str | None = Query(default=None,
                                                            max_length=80),
                            object_id: str | None = Query(default=None,
                                                          max_length=300),
                            event_type: str | None = Query(default=None,
                                                           max_length=120),
                            source: str | None = Query(default=None,
                                                       max_length=40),
                            since: str | None = Query(default=None,
                                                      max_length=64),
                            until: str | None = Query(default=None,
                                                      max_length=64),
                            limit: int = Query(default=1000, ge=1, le=1000),
                            p: Principal = AdminAuth) -> Response:
    with _admin(request) as adm:
        text = adm.audit_export(fmt=fmt, actor=actor,
                                object_type=object_type, object_id=object_id,
                                event_type=event_type, source=source,
                                since=since, until=until, limit=limit)
    media = "text/csv; charset=utf-8" if fmt == "csv" else "application/json"
    return Response(content=text, media_type=media,
                    headers={"Content-Disposition":
                             f'attachment; filename="rama-audit.{fmt}"'})


@governance_router.get("/api/v4/governance/denials")
@_gov_api
def governance_denials(request: Request,
                       limit: int = Query(default=50, ge=1, le=500),
                       since: str | None = Query(default=None,
                                                  max_length=64),
                       p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.recent_denials(limit=limit, since=since)


@governance_router.get("/api/v4/governance/providers")
@_gov_api
def governance_providers(request: Request,
                         since: str | None = Query(default=None,
                                                    max_length=64),
                         limit: int = Query(default=500, ge=1, le=1000),
                         p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.provider_audit_summary(since=since, limit=limit)


# ---------------------------------------------------------------------------
# policy decisions
# ---------------------------------------------------------------------------

@governance_router.get("/api/v4/governance/policy-decisions")
@_gov_api
def governance_policy_decisions(
        request: Request,
        source: str | None = Query(default=None, max_length=40),
        outcome: str | None = Query(default=None, max_length=20),
        actor_id: str | None = Query(default=None, max_length=200),
        workspace_id: str | None = Query(default=None, max_length=200),
        tenant_id: str | None = Query(default=None, max_length=200),
        tool_id: str | None = Query(default=None, max_length=120),
        provider: str | None = Query(default=None, max_length=120),
        since: str | None = Query(default=None, max_length=64),
        until: str | None = Query(default=None, max_length=64),
        limit: int = Query(default=200, ge=1, le=1000),
        p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.policy_decisions(
            source=source, outcome=outcome, actor_id=actor_id,
            workspace_id=workspace_id, tenant_id=tenant_id,
            tool_id=tool_id, provider=provider,
            since=since, until=until, limit=limit)
    return {"items": items, "count": len(items)}


@governance_router.get("/api/v4/governance/policy-decisions/{decision_id}")
@_gov_api
def governance_policy_decision_get(decision_id: str, request: Request,
                                  p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        row = adm.decisions.get(decision_id)
    if row is None:
        raise HTTPException(status_code=404,
                            detail=f"decision {decision_id!r} not found")
    return row


# ---------------------------------------------------------------------------
# retention: policies / holds / sweeps
# ---------------------------------------------------------------------------

@governance_router.get("/api/v4/governance/retention/policies")
@_gov_api
def governance_retention_policies(request: Request,
                                  p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.retention.list_policies()
    return {"items": items, "count": len(items)}


@governance_router.put("/api/v4/governance/retention/policies/{data_class}")
@_gov_api
def governance_retention_policy_upsert(
        data_class: str, body: RetentionPolicyBody, request: Request,
        p: Principal = AdminAuth) -> dict:
    if data_class not in RETENTION_DATA_CLASSES:
        raise HTTPException(
            status_code=400,
            detail=f"unknown retention class {data_class!r}; expected one "
                   f"of {list(RETENTION_DATA_CLASSES)}")
    with _admin(request) as adm:
        return adm.retention.upsert_policy(
            data_class,
            retention_days=body.retention_days,
            action=body.action,
            enabled=body.enabled,
            respect_legal_hold=body.respect_legal_hold,
            description=body.description,
        )


@governance_router.delete("/api/v4/governance/retention/policies/{data_class}")
@_gov_api
def governance_retention_policy_delete(data_class: str, request: Request,
                                       p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        deleted = adm.retention.delete_policy(data_class)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"no retention policy for class {data_class!r}")
    return {"deleted": True, "data_class": data_class}


@governance_router.get("/api/v4/governance/retention/status")
@_gov_api
def governance_retention_status(request: Request,
                                p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.retention_status()


@governance_router.get("/api/v4/governance/retention/sweeps")
@_gov_api
def governance_retention_sweeps(request: Request,
                                data_class: str | None = Query(default=None,
                                                               max_length=40),
                                limit: int = Query(default=100, ge=1,
                                                   le=500),
                                p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.retention.sweep_history(data_class=data_class,
                                            limit=limit)
    return {"items": items, "count": len(items)}


@governance_router.post("/api/v4/governance/retention/sweep")
@_gov_api
def governance_retention_sweep(body: SweepBody, request: Request,
                               p: Principal = AdminAuth) -> dict:
    """Run a retention sweep (``dry_run=true`` reports without deleting)."""
    payload: dict[str, Any] = {
        "dry_run": body.dry_run,
        "triggered_by": body.triggered_by or p.user_id,
    }
    if body.data_class:
        payload["class"] = body.data_class
    with _admin(request) as adm:
        return adm.run_retention_sweep(payload)


@governance_router.get("/api/v4/governance/retention/holds")
@_gov_api
def governance_retention_holds(request: Request,
                               object_type: str | None = Query(default=None,
                                                                max_length=80),
                               limit: int = Query(default=500, ge=1, le=1000),
                               p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.retention.active_holds(object_type=object_type,
                                           limit=limit)
    return {"items": items, "count": len(items)}


@governance_router.post("/api/v4/governance/retention/holds",
                        status_code=201)
@_gov_api
def governance_retention_hold_place(body: HoldBody, request: Request,
                                    p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.retention.place_hold(
            body.object_type, body.object_id,
            reason=body.reason, held_by=body.held_by or p.user_id)


@governance_router.delete("/api/v4/governance/retention/holds")
@_gov_api
def governance_retention_hold_release(request: Request,
                                      object_type: str = Query(...,
                                                               max_length=80),
                                      object_id: str = Query(...,
                                                             max_length=300),
                                      p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        released = adm.retention.release_hold(
            object_type, object_id, released_by=p.user_id)
    return {"released": released, "object_type": object_type,
            "object_id": object_id}


# ---------------------------------------------------------------------------
# DLP findings
# ---------------------------------------------------------------------------

@governance_router.get("/api/v4/governance/dlp/findings")
@_gov_api
def governance_dlp_findings(request: Request,
                            context: str | None = Query(default=None,
                                                        max_length=80),
                            actor_id: str | None = Query(default=None,
                                                         max_length=200),
                            blocked_only: bool = Query(default=False),
                            since: str | None = Query(default=None,
                                                       max_length=64),
                            limit: int = Query(default=200, ge=1, le=1000),
                            p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        items = adm.dlp_findings(context=context, actor_id=actor_id,
                                 blocked_only=blocked_only, since=since,
                                 limit=limit)
    return {"items": items, "count": len(items)}


@governance_router.get("/api/v4/governance/dlp/stats")
@_gov_api
def governance_dlp_stats(request: Request,
                         since: str | None = Query(default=None,
                                                    max_length=64),
                         p: Principal = AdminAuth) -> dict:
    with _admin(request) as adm:
        return adm.dlp_stats(since=since)


__all__ = ["governance_router", "router", "require_v4_admin"]
