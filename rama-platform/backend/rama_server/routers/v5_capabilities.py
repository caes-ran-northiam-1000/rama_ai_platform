"""V5 capability-registry HTTP surface — ``GET /api/v5/capabilities`` and
the startup host snapshot at ``GET /api/v5/capabilities/host``.

Additive, flag-gated (``v5.capability_registry`` → 404 while off),
auth-required. Read-only introspection: the registry AGGREGATES live
subsystem state (model gateway/managers, V4 provider registry, compute
ops, intake connectors) — it never duplicates or invents capabilities.

Auth/scope: ``knowledge:read`` for API keys (session users unaffected) —
same convention as the other read surfaces. Flags gate availability only,
never authz; per-capability ``enabled`` reflects the owning surface's
flags, resolved against live settings at request time.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_scope
from ..v5.capabilities import build_capability_registry
from ..v5.flags import v5_flag_enabled

log = logging.getLogger("rama.v5.capabilities")

router = APIRouter(prefix="/api/v5/capabilities", tags=["v5-capabilities"])

CAP_FLAG = "v5.capability_registry"
read_dep = require_scope("knowledge:read")


def _v4_provider_registry(request: Request) -> Any:
    """The live V4 ProviderRegistry, or None.

    Uses the already-built OWIS bundle when present; otherwise attempts the
    canonical lazy builder (same singleton the OWIS routes use). Any
    failure degrades to None — the registry then simply omits V4 provider
    capabilities rather than 500ing or inventing them.
    """
    state = getattr(request.app.state, "owis_state", None)
    if state is None:
        try:
            from .v4_owis import _owis_state
            state = _owis_state(request)
        except Exception:  # noqa: BLE001 - introspection must not 500
            log.warning("v4 provider registry unavailable for "
                        "capability listing", exc_info=True)
            return None
    if isinstance(state, dict):
        return state.get("provider_registry")
    return None


def _registry(request: Request):
    """Build a fresh snapshot per request — NEVER cache on ``app.state``.

    The registry captures live subsystem objects whose transport truth can
    change under it: ``ModelManager.activate()`` swaps ``backend`` /
    ``embedder`` (locality follows ``backend.is_local``), and the OWIS
    provider registry can gain providers. A cached snapshot would report
    stale locality/capabilities after any such swap (MA finding #3).

    Rebuild is cheap: it registers a bounded set of specs (model path +
    compute allowlist + connector catalog + declared-only set) — no I/O,
    no model loads. ``_v4_provider_registry`` reuses the already-cached
    ``app.state.owis_state`` bundle, so it stays cheap too.
    """
    st = request.app.state
    return build_capability_registry(
        manager=getattr(st, "models", None),
        gateway=getattr(st, "v5_gateway", None),
        v4_provider_registry=_v4_provider_registry(request))


@router.get("")
def list_capabilities(request: Request,
                      p: Principal = Depends(read_dep)) -> dict:
    """Aggregated capability catalog. ``status`` is honest:
    ``available`` = implemented + reachable, ``declared-only`` = specified
    but no runtime (rerank/transcribe/browser session today)."""
    if not v5_flag_enabled(request.app.state.settings, CAP_FLAG):
        raise HTTPException(404, "Not Found")
    return _registry(request).to_dict(request.app.state.settings)


@router.get("/host")
def host_resources(request: Request,
                   p: Principal = Depends(read_dep)) -> dict:
    """Privacy-conscious hardware snapshot collected during server startup."""
    if not v5_flag_enabled(request.app.state.settings, CAP_FLAG):
        raise HTTPException(404, "Not Found")
    resources = getattr(request.app.state, "host_resources", None)
    if not isinstance(resources, dict):
        raise HTTPException(503, "Host resource discovery is not available.")
    return {"schema_version": "v1.host-resources", "resources": resources}
