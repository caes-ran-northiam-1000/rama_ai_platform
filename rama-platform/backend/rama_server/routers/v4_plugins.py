"""v4 plugin/connector ecosystem — ``/api/v4/plugins/*``.

Thin adapter over ``rama_server.v4.plugins``:

- ``PluginRegistry`` — sqlite-backed manifest registry
  (``<data_root>/v4_plugins.sqlite3``) with lifecycle
  ``draft → reviewed → enabled → disabled → deprecated``; the
  ``draft → reviewed`` gate enforces ``PluginManifest.review_checklist``.
- ``PluginManifest`` / ``validate_manifest`` — manifest contract
  validation (identity, semver, capabilities, scopes, egress, secrets,
  budgets, compatibility, signature).
- ``grants_for`` — deny-by-default capability grants intersected with an
  optional ``GrantPolicy`` ceiling.

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off. Lifecycle mutations (register / transition /
enable / disable / deprecate) are admin-only — plugins are
deployment-level trust objects. Reads are open to any v4 user.

Errors use the ``{code, message, request_id}`` envelope: a local
decorator maps ``PluginStateError``→409 ``invalid_transition`` and
``ManifestError``→400 ``invalid_manifest`` *inside* ``v4http.v4_api``
(which still owns ``KeyError``→404 / ``ValueError``→400 fallbacks).

Mount (parent-owned)::

    app.include_router(v4_plugins.router)
"""
from __future__ import annotations

import functools
from pathlib import Path
from typing import Any
from collections.abc import Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.plugins import (
    ManifestError,
    PluginRegistry,
    PluginStateError,
    grants_for,
)

router = APIRouter(tags=["v4-plugins"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# domain-error envelope (runs inside v4_api so its codes win)
# ---------------------------------------------------------------------------

def _domain_api(fn: Callable) -> Callable:
    """Translate plugin exceptions into the v4 error envelope."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except PluginStateError as exc:
            request = v4http._find_request(args, kwargs)
            return v4http.error_response(request, 409, "invalid_transition",
                                         str(exc) or "invalid_transition")
        except ManifestError as exc:
            request = v4http._find_request(args, kwargs)
            return v4http.error_response(request, 400, "invalid_manifest",
                                         str(exc) or "invalid_manifest")
    return wrapper


# ---------------------------------------------------------------------------
# service factory + helpers
# ---------------------------------------------------------------------------

def _registry(request: Request) -> PluginRegistry:
    """Cached ``PluginRegistry`` over ``<data_root>/v4_plugins.sqlite3``."""
    reg = getattr(request.app.state, "v4_plugin_registry", None)
    if reg is None:
        path = Path(request.app.state.settings.data_root) / \
            "v4_plugins.sqlite3"
        reg = PluginRegistry(path)
        request.app.state.v4_plugin_registry = reg
    return reg


def _require_admin(p: Principal) -> None:
    if not p.is_admin:
        raise HTTPException(status_code=403,
                            detail="Plugin lifecycle changes require admin.")


def _manifest_dict(manifest: Any) -> dict[str, Any]:
    data = manifest.to_dict()
    data["state"] = manifest.review_status
    return data


def _grants_dict(grants: Any) -> dict[str, Any]:
    return {
        "plugin_id": grants.plugin_id,
        "version": grants.version,
        "grants": {
            cap: {
                "capability": g.capability,
                "scopes": sorted(g.scopes),
                "data_reads": sorted(g.data_reads),
                "data_writes": sorted(g.data_writes),
                "egress": sorted(g.egress),
                "secrets": sorted(g.secrets),
            }
            for cap, g in grants.grants.items()
        },
    }


def _get_or_404(reg: PluginRegistry, plugin_id: str) -> Any:
    manifest = reg.get(plugin_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return manifest


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class TransitionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str | None = Field(default=None, max_length=40)
    target: str | None = Field(default=None, max_length=40)
    state: str | None = Field(default=None, max_length=40)
    review_notes: str | None = Field(default=None, max_length=5000)


class GrantsPolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# manifests — list / validate / register
# ---------------------------------------------------------------------------

@router.get("/api/v4/plugins/manifests")
@v4http.v4_api
@_domain_api
def v4_plugins_list(request: Request,
                    state: str | None = Query(default=None, max_length=40),
                    kind: str | None = Query(default=None, max_length=80),
                    p: Principal = Auth) -> dict:
    items = [_manifest_dict(m)
             for m in _registry(request).list(state=state, kind=kind)]
    return {"items": items, "count": len(items)}


@router.post("/api/v4/plugins/manifests/validate")
@v4http.v4_api
@_domain_api
def v4_plugins_validate(request: Request,
                        manifest: dict[str, Any] = Body(..., embed=False),
                        p: Principal = Auth) -> dict:
    """Validate a manifest without persisting (dry-run register)."""
    m = _registry(request).validate(manifest)
    return {"valid": True, "manifest": _manifest_dict(m)}


@router.post("/api/v4/plugins/manifests", status_code=201)
@v4http.v4_api
@_domain_api
def v4_plugins_register(request: Request,
                        manifest: dict[str, Any] = Body(..., embed=False),
                        p: Principal = Auth) -> dict:
    """Validate + store a manifest (admin-only; lands as ``draft``)."""
    _require_admin(p)
    m = _registry(request).register(manifest)
    return _manifest_dict(m)


@router.get("/api/v4/plugins/manifests/{plugin_id}")
@v4http.v4_api
@_domain_api
def v4_plugins_get(plugin_id: str, request: Request,
                   p: Principal = Auth) -> dict:
    return _manifest_dict(_get_or_404(_registry(request), plugin_id))


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------

@router.post("/api/v4/plugins/manifests/{plugin_id}/transition")
@v4http.v4_api
@_domain_api
def v4_plugins_transition(plugin_id: str, body: TransitionBody,
                          request: Request, p: Principal = Auth) -> dict:
    target = body.to or body.target or body.state
    if not target:
        raise HTTPException(status_code=400,
                            detail="'to' (or 'target'/'state') is required.")
    _require_admin(p)
    m = _registry(request).transition(plugin_id, target,
                                      review_notes=body.review_notes)
    return _manifest_dict(m)


@router.post("/api/v4/plugins/manifests/{plugin_id}/review")
@v4http.v4_api
@_domain_api
def v4_plugins_review(plugin_id: str, request: Request,
                      review_notes: str | None = Query(default=None,
                                                       max_length=5000),
                      p: Principal = Auth) -> dict:
    _require_admin(p)
    m = _registry(request).mark_reviewed(plugin_id,
                                         review_notes=review_notes)
    return _manifest_dict(m)


@router.post("/api/v4/plugins/manifests/{plugin_id}/enable")
@v4http.v4_api
@_domain_api
def v4_plugins_enable(plugin_id: str, request: Request,
                      p: Principal = Auth) -> dict:
    _require_admin(p)
    m = _registry(request).enable(plugin_id)
    return _manifest_dict(m)


@router.post("/api/v4/plugins/manifests/{plugin_id}/disable")
@v4http.v4_api
@_domain_api
def v4_plugins_disable(plugin_id: str, request: Request,
                       p: Principal = Auth) -> dict:
    _require_admin(p)
    m = _registry(request).disable(plugin_id)
    return _manifest_dict(m)


@router.post("/api/v4/plugins/manifests/{plugin_id}/deprecate")
@v4http.v4_api
@_domain_api
def v4_plugins_deprecate(plugin_id: str, request: Request,
                         review_notes: str | None = Query(default=None,
                                                          max_length=5000),
                         p: Principal = Auth) -> dict:
    _require_admin(p)
    m = _registry(request).deprecate(plugin_id, review_notes=review_notes)
    return _manifest_dict(m)


# ---------------------------------------------------------------------------
# grants
# ---------------------------------------------------------------------------

@router.get("/api/v4/plugins/manifests/{plugin_id}/grants")
@v4http.v4_api
@_domain_api
def v4_plugins_grants(plugin_id: str, request: Request,
                      p: Principal = Auth) -> dict:
    """Effective capability grants under the default (unrestricted) policy."""
    reg = _registry(request)
    _get_or_404(reg, plugin_id)
    grants = reg.grants_for(plugin_id)
    if grants is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return _grants_dict(grants)


@router.post("/api/v4/plugins/manifests/{plugin_id}/grants")
@v4http.v4_api
@_domain_api
def v4_plugins_grants_policy(plugin_id: str, request: Request,
                             body: GrantsPolicyBody | None = None,
                             p: Principal = Auth) -> dict:
    """Effective grants under an explicit ``GrantPolicy`` ceiling.

    The policy can narrow but never widen the manifest's declared
    capabilities/scopes/egress (deny-by-default).
    """
    reg = _registry(request)
    manifest = _get_or_404(reg, plugin_id)
    policy = (body.policy if body else None)
    return _grants_dict(grants_for(manifest, policy))


# ---------------------------------------------------------------------------
# review queue / runnable set (discovery helpers)
# ---------------------------------------------------------------------------

@router.get("/api/v4/plugins/pending_review")
@v4http.v4_api
@_domain_api
def v4_plugins_pending(request: Request, p: Principal = Auth) -> dict:
    """Drafts whose review checklist is fully satisfied."""
    items = [_manifest_dict(m)
             for m in _registry(request).pending_review()]
    return {"items": items, "count": len(items)}


@router.get("/api/v4/plugins/runnable")
@v4http.v4_api
@_domain_api
def v4_plugins_runnable(request: Request, p: Principal = Auth) -> dict:
    """Manifests in a runnable state (``enabled``)."""
    items = [_manifest_dict(m) for m in _registry(request).runnable()]
    return {"items": items, "count": len(items)}
