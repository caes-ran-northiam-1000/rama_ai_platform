"""v4 workspace portability HTTP surface — ``/api/v4/portability/*``.

Thin FastAPI adapter over ``rama_server.v4.portability``:

- ``bundle.export_workspace_bundle`` / ``bundle_to_json`` — scoped export
  of a workspace's v4 rows into the ``rama.v4.workspace_bundle`` format.
- ``verify.verify_bundle`` — integrity report (content hash, per-section
  checksums, pk uniqueness, reference warnings).
- ``import_.import_bundle`` — verified import with ``skip`` /
  ``overwrite`` / ``rename`` conflict policies and scope rewriting.

Store resolution mirrors ``v4.portability.jobs._default_dbs`` — the same
defaults the ``v4.portability_export`` / ``v4.portability_import`` job
kinds use (``v4.sqlite3``, ``v4_memory.sqlite3``, ``owis/*.sqlite3`` +
``app.state.platform``). ``dbs`` overrides are intentionally NOT exposed
over HTTP (arbitrary sqlite paths would be a read primitive).

``bundle_path`` values are confined to ``settings.data_root`` — bundles
are expected under ``<data_root>/portability/``.

Gated by ``v4_core_v1`` via ``v4.http`` helpers — 404 while disabled.
Portability domain errors map locally to 400/404.

Mount (parent-owned)::

    from .routers import v4_portability
    app.include_router(v4_portability.portability_router)
"""
from __future__ import annotations

import functools
import re
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..security import Principal
from ..v4 import http as v4http
from ..v4.portability import (
    BundleError,
    PortabilityError,
    bundle_to_json,
    export_workspace_bundle,
    read_bundle,
    verify_bundle,
)

try:  # ``import`` is a keyword-adjacent module name; importlib is required.
    import importlib

    _import_mod = importlib.import_module("rama_server.v4.portability.import")
    import_bundle = _import_mod.import_bundle
except Exception:  # pragma: no cover - import.py always ships together
    import_bundle = None  # type: ignore[assignment]

portability_router = APIRouter(tags=["v4-portability"])
# Convention alias so ``include_router(routers.v4_portability.router)`` works.
router = portability_router

Auth = Depends(v4http.require_v4_user)

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


# ---------------------------------------------------------------------------
# error mapping
# ---------------------------------------------------------------------------

def _port_api(fn):
    """Like ``v4http.v4_api`` but maps the portability domain errors."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except (BundleError, PortabilityError, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail=str(exc) or "bad request") from exc
    return wrapper


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class ExportBody(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=200)
    tenant_id: str | None = Field(default=None, max_length=200)
    include_events: bool = False
    include_deleted: bool = False
    include_all_manifests: bool = False
    frozen: bool = False


class VerifyBody(BaseModel):
    # Exactly one of ``bundle`` (inline dict or JSON text) / ``bundle_path``.
    bundle: dict[str, Any] | str | None = None
    bundle_path: str | None = Field(default=None, max_length=1000)


class ImportBody(BaseModel):
    # Exactly one of ``bundle`` (inline dict or JSON text) / ``bundle_path``.
    bundle: dict[str, Any] | str | None = None
    bundle_path: str | None = Field(default=None, max_length=1000)
    tenant_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    conflict: Literal["skip", "overwrite", "rename"] = "skip"
    actor: str | dict[str, Any] | None = None
    audit: bool = True
    strict_verify: bool = True


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _data_root(request: Request) -> Path:
    return Path(request.app.state.settings.data_root)


def _dbs(request: Request) -> dict[str, Any]:
    """Store specs identical to the portability job handlers' defaults."""
    from ..v4.portability import jobs as portability_jobs

    return portability_jobs._default_dbs(request.app.state, {})


def _confined_bundle_path(request: Request, raw: str) -> Path:
    """Resolve ``raw`` under ``data_root``; refuse escapes / missing files."""
    root = _data_root(request).resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (ValueError, OSError):
        raise HTTPException(
            status_code=400,
            detail="bundle_path must resolve inside the data directory.") \
            from None
    if not resolved.is_file():
        raise HTTPException(status_code=404,
                            detail="bundle file not found.")
    return resolved


def _load_bundle_arg(request: Request, bundle: Any,
                     bundle_path: str | None) -> Any:
    has_bundle = bundle is not None
    has_path = bool(bundle_path)
    if has_bundle == has_path:
        raise HTTPException(
            status_code=400,
            detail="provide exactly one of 'bundle' or 'bundle_path'.")
    if has_path:
        return read_bundle(_confined_bundle_path(request, bundle_path))
    if isinstance(bundle, str):
        # Inline JSON text (verify/import both accept this form).
        return bundle
    return bundle


def _filename(workspace_id: str) -> str:
    safe = _SAFE_NAME.sub("-", workspace_id).strip("-.") or "workspace"
    return f"rama-workspace-{safe}.json"


# ---------------------------------------------------------------------------
# export / verify / import
# ---------------------------------------------------------------------------

@portability_router.post("/api/v4/portability/export")
@_port_api
def portability_export(body: ExportBody, request: Request,
                       p: Principal = Auth) -> Response:
    """Export a workspace bundle; returns the bundle JSON as a download."""
    tenant_id = body.tenant_id or v4http.v4_tenant(request)
    bundle = export_workspace_bundle(
        _dbs(request),
        tenant_id=tenant_id,
        workspace_id=body.workspace_id,
        include_events=body.include_events,
        include_deleted=body.include_deleted,
        include_all_manifests=body.include_all_manifests,
        frozen=body.frozen,
    )
    text = bundle_to_json(bundle)
    return Response(
        content=text,
        media_type="application/json",
        headers={
            "Content-Disposition":
                f'attachment; filename="{_filename(body.workspace_id)}"',
            "X-Bundle-Content-Hash": str(bundle.get("content_hash") or ""),
            "X-Bundle-Format-Version":
                str(bundle.get("format_version") or ""),
        },
    )


@portability_router.post("/api/v4/portability/import")
@_port_api
def portability_import(body: ImportBody, request: Request,
                       p: Principal = Auth) -> dict:
    """Import a bundle (inline or ``bundle_path`` under data_root).

    Scope columns are rewritten to ``tenant_id``/``workspace_id`` (default:
    the bundle's source scope). Returns the import report — ``ok`` is False
    when strict verification fails; per-section counts live under
    ``counts``.
    """
    if import_bundle is None:  # pragma: no cover
        raise HTTPException(status_code=503,
                            detail="portability import unavailable")
    bundle = _load_bundle_arg(request, body.bundle, body.bundle_path)
    # Actor is ALWAYS derived from the authenticated principal. A
    # client-supplied ``body.actor`` is accepted for wire compatibility but
    # ignored — otherwise any user could forge the audit trail (F1).
    actor: dict[str, Any] = {"user_id": p.user_id, "via": p.via,
                             "kind": "user"}
    if body.actor is not None:
        actor["client_actor_ignored"] = True
    return import_bundle(
        bundle,
        _dbs(request),
        tenant_id=body.tenant_id,
        workspace_id=body.workspace_id,
        conflict=body.conflict,
        actor=actor,
        audit=body.audit,
        strict_verify=body.strict_verify,
    )


@portability_router.get("/api/v4/portability/verify")
@_port_api
def portability_verify_get(request: Request,
                           bundle_path: str | None = Query(default=None,
                                                            max_length=1000),
                           p: Principal = Auth) -> dict:
    """Verify a bundle file (``?bundle_path=`` under data_root)."""
    if not bundle_path:
        raise HTTPException(
            status_code=400,
            detail="query parameter 'bundle_path' is required.")
    bundle = read_bundle(_confined_bundle_path(request, bundle_path))
    return verify_bundle(bundle)


@portability_router.post("/api/v4/portability/verify")
@_port_api
def portability_verify_post(body: VerifyBody, request: Request,
                            p: Principal = Auth) -> dict:
    """Verify an inline bundle (dict or JSON text) or ``bundle_path``."""
    bundle = _load_bundle_arg(request, body.bundle, body.bundle_path)
    return verify_bundle(bundle)


__all__ = ["portability_router", "router"]
