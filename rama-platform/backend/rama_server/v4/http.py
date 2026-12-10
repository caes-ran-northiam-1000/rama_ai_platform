"""Shared helpers for the /api/v4 HTTP surface (``routers/v4.py``).

Everything here is additive and flag-gated:

- ``v4_flags`` mirrors ``sydney.integration.sydney_flags`` — merges
  ``settings.section("v4")`` over ``DEFAULT_FLAGS``; ``v4_core_v1`` defaults
  OFF and the routers answer 404 while it is off (same posture as the
  sydney feature routers).
- ``error_envelope`` / ``v4_api`` produce the ``{code, message, request_id}``
  error contract for v4 domain errors; ``request_id`` comes from the
  observability contextvar set by ``RequestMetricsMiddleware``.
- ``etag_header`` / ``if_match_version`` bind optimistic concurrency to the
  mission ``version`` column (ETag ``"<version>"``, If-Match precondition).
- Service factories keep all v4 state on dedicated sqlite files under
  ``settings.data_root`` — ``v4.sqlite3`` for missions/approvals/events/
  agents and ``v4_memory.sqlite3`` for scoped memory (the memory module's
  documented default). ``platform_db`` is intentionally NOT used: its
  ``v4_missions``/``v4_approvals`` tables predate the richer column set the
  services require, and ``CREATE TABLE IF NOT EXISTS`` would not reconcile
  the shapes.
"""
from __future__ import annotations

from ..data_paths import store_path
import functools
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from ..observability import current_request_id
from ..security import Principal, require_user

log = logging.getLogger(__name__)

V4_FLAG = "v4_core_v1"

#: Safe defaults — everything opt-in, mirroring sydney/integration.py.
DEFAULT_FLAGS: dict[str, bool] = {
    V4_FLAG: False,
}

_DEFAULT_TENANT = "default"


# ---------------------------------------------------------------------------
# flags / auth
# ---------------------------------------------------------------------------

def v4_flags(settings: Any) -> dict[str, bool]:
    """Merge ``settings.section("v4")`` over the safe defaults."""
    flags = dict(DEFAULT_FLAGS)
    raw = settings.section("v4") if hasattr(settings, "section") else {}
    for key, value in raw.items():
        if key in flags and isinstance(value, bool):
            flags[key] = value
    return flags


def v4_enabled(request: Request) -> bool:
    return bool(v4_flags(request.app.state.settings).get(V4_FLAG))


def require_v4(request: Request) -> None:
    """404 while the flag is off — the surface does not exist."""
    if not v4_enabled(request):
        raise HTTPException(status_code=404, detail="Not found.")


def require_v4_user(request: Request) -> Principal:
    """Flag gate + authenticated principal (session CSRF / api-key scopes)."""
    require_v4(request)
    return require_user(request)


def v4_tenant(request: Request) -> str:
    """Tenant scope for v4 rows; configurable via ``"v4".tenant_id``."""
    raw = request.app.state.settings.section("v4")
    tenant = raw.get("tenant_id") if isinstance(raw, dict) else None
    tenant = str(tenant).strip() if tenant else ""
    return tenant or _DEFAULT_TENANT


def scope_principal(p: Principal, tenant_id: str) -> Any:
    """Map the HTTP ``security.Principal`` onto ``v4.missions._common.Principal``.

    There is no workspace-membership store wired into v4 yet, so
    ``workspace_ids`` stays empty: non-admin principals see their own
    missions/approvals (plus nothing else); admins see the whole tenant.
    ``tenant_id`` comes from the ``"v4"`` config section (default
    ``"default"``).
    """
    from ..v4.missions._common import Principal as V4Principal

    return V4Principal(
        tenant_id=tenant_id,
        user_id=p.user_id,
        workspace_ids=(),
        is_admin=p.is_admin,
    )


def caller_workspaces(p: Principal) -> frozenset[str]:
    """Workspace ids a non-admin principal may access (cross-user scoping).

    There is no workspace-membership store, so the caller's own scope is
    ``user["workspace_id"]`` when set, else ``user_id`` — the same
    convention as ``routers/v4_owis._workspace_id``. ``"default"`` is the
    shared tenant-global workspace (the tenant itself is shared
    ``"default"``); rows with ``workspace_id IS NULL`` are global/shared
    and are handled by callers, not by this set. Anything outside this
    set requires ``p.is_admin``.
    """
    raw = p.user.get("workspace_id") if isinstance(p.user, dict) else None
    own = str(raw).strip() if raw else p.user_id
    return frozenset({own, "default"})


def require_workspace_scope(p: Principal, workspace_id: str | None) -> str | None:
    """Return ``workspace_id`` unchanged, or raise 403 for non-admins who
    name a workspace outside :func:`caller_workspaces`.

    ``None``/empty passes through — callers decide what an unscoped query
    means for their store (global rows vs. all workspaces differ per
    service).
    """
    if not workspace_id or p.is_admin:
        return workspace_id
    if workspace_id not in caller_workspaces(p):
        raise HTTPException(status_code=403,
                            detail="Access to this workspace is denied.")
    return workspace_id


# ---------------------------------------------------------------------------
# error envelope
# ---------------------------------------------------------------------------

def _request_id(request: Request | None) -> str | None:
    try:
        rid = current_request_id()
    except Exception:  # noqa: BLE001 - observability must never break errors
        rid = None
    if not rid and request is not None:
        rid = getattr(getattr(request, "state", None), "request_id", None)
    return rid


def error_envelope(request: Request | None, code: str, message: str) -> dict[str, Any]:
    return {"code": code, "message": message, "request_id": _request_id(request)}


def error_response(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content=error_envelope(request, code, message))


def _exc_map() -> list[tuple[tuple[type[BaseException], ...], int, str]]:
    """Lazily-built (exception classes -> status/code) table, specific first."""
    global _EXC_MAP
    if _EXC_MAP is not None:
        return _EXC_MAP
    entries: list[tuple[tuple[type[BaseException], ...], int, str]] = []
    try:
        from ..v4.missions import _common as mc
        entries += [
            ((mc.NotFoundError, mc.ApprovalNotFoundError), 404, "not_found"),
            ((mc.ForbiddenError,), 403, "forbidden"),
            ((mc.VersionConflictError,), 412, "version_conflict"),
            ((mc.InvalidTransitionError,), 409, "invalid_transition"),
            ((mc.ApprovalStateError,), 409, "approval_state"),
            ((mc.MissionError, mc.ApprovalError), 400, "bad_request"),
        ]
    except Exception:  # noqa: BLE001 - v4.missions is optional at import time
        pass
    try:
        from ..v4.memory.service import MemoryAccessError, MemoryNotFoundError
        entries += [
            ((MemoryNotFoundError,), 404, "not_found"),
            ((MemoryAccessError,), 403, "forbidden"),
        ]
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..v4.events.store import EventStoreError
        entries += [((EventStoreError,), 500, "event_store_error")]
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..v4.agents.manifest import AgentStateError
        from ..v4.agents.runtime import RunDenied
        entries += [
            ((AgentStateError,), 400, "agent_state"),
            ((RunDenied,), 403, "forbidden"),
        ]
    except Exception:  # noqa: BLE001
        pass
    entries += [
        (KeyError, 404, "not_found"),
        (sqlite3.IntegrityError, 409, "conflict"),
        (PermissionError, 403, "forbidden"),
        (ValueError, 400, "bad_request"),
    ]
    _EXC_MAP = entries
    return entries


_EXC_MAP: list[tuple[tuple[type[BaseException], ...], int, str]] | None = None


def domain_error(exc: BaseException) -> tuple[int, str] | None:
    """Map a v4 domain exception to ``(http_status, code)`` or None."""
    for classes, status, code in _exc_map():
        if isinstance(exc, classes):
            return status, code
    return None


def _find_request(args: tuple, kwargs: dict) -> Request | None:
    for value in list(kwargs.values()) + list(args):
        if isinstance(value, Request):
            return value
    return None


def v4_api(fn):
    """Route decorator: translate v4 domain errors into the error envelope.

    ``HTTPException`` passes through untouched (auth/flag/validation errors
    keep the platform ``{"detail": ...}`` shape); anything unmapped is
    re-raised so genuine bugs stay 500s.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - mapped below
            mapped = domain_error(exc)
            if mapped is None:
                raise
            status, code = mapped
            request = _find_request(args, kwargs)
            return error_response(request, status, code, str(exc) or code)
    return wrapper


# ---------------------------------------------------------------------------
# ETag / If-Match (mission ``version`` column)
# ---------------------------------------------------------------------------

def etag_header(version: int) -> str:
    return f'"{int(version)}"'


def if_match_version(request: Request) -> int | None:
    """Parse ``If-Match`` into an expected version.

    Returns ``None`` when the header is absent or ``*`` (any current version).
    Raises 400 on a malformed header; the service turns a stale version into
    a 412 ``version_conflict``.
    """
    raw = request.headers.get("if-match")
    if raw is None:
        return None
    value = raw.strip()
    if value == "*":
        return None
    if value[:2].lower() == "w/":
        value = value[2:].strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    if value[:1].lower() == "v":
        value = value[1:]
    try:
        return int(value)
    except ValueError:
        raise HTTPException(status_code=400,
                            detail="Malformed If-Match header.") from None


# ---------------------------------------------------------------------------
# service factories (all state under settings.data_root)
# ---------------------------------------------------------------------------

def v4_db_path(request: Request) -> Path:
    """Dedicated v4 store: missions/approvals/events/agents."""
    return Path(request.app.state.settings.data_root) / "v4.sqlite3"


def v4_memory_db_path(request: Request) -> Path:
    """Scoped-memory store (module-documented default file name)."""
    return store_path(request.app.state.settings.data_root, "v4", "v4_memory.sqlite3")


@contextmanager
def mission_service(request: Request) -> Iterator[Any]:
    """Per-request ``MissionService`` (owns+closes its sqlite connection)."""
    from ..v4.missions import MissionService

    with MissionService(v4_db_path(request)) as svc:
        yield svc


@contextmanager
def approval_service(request: Request) -> Iterator[Any]:
    """Per-request ``ApprovalService`` (owns+closes its sqlite connection)."""
    from ..v4.missions import ApprovalService

    with ApprovalService(v4_db_path(request)) as svc:
        yield svc


def event_store(request: Request) -> Any:
    """Cached ``EventStore`` over ``v4.sqlite3`` (same file missions emit to)."""
    store = getattr(request.app.state, "v4_event_store", None)
    if store is None:
        from ..v4.events import EventStore

        store = EventStore.for_path(v4_db_path(request))
        request.app.state.v4_event_store = store
    return store


def memory_service(request: Request) -> Any:
    """Cached ``ScopedMemoryService`` over ``v4_memory.sqlite3``."""
    svc = getattr(request.app.state, "v4_memory_service", None)
    if svc is None:
        from ..v4.memory.service import ScopedMemoryService

        svc = ScopedMemoryService(v4_memory_db_path(request))
        request.app.state.v4_memory_service = svc
    return svc


def agent_runtime(request: Request) -> dict[str, Any] | None:
    """Cached ``{manifests, runs, runner}`` or None when v4.agents is unusable.

    The router maps ``None`` to 503 ``feature_unavailable``.
    """
    cached = getattr(request.app.state, "v4_agent_runtime", "unset")
    if cached != "unset":
        return cached
    try:
        from ..v4.agents import AgentManifestStore, AgentRunner
        from ..v4.agents.runtime import AgentRunStore

        path = v4_db_path(request)
        manifests = AgentManifestStore(path)
        runs = AgentRunStore(path)
        rt = {
            "manifests": manifests,
            "runs": runs,
            "runner": AgentRunner(manifest_store=manifests, run_store=runs),
        }
    except Exception:  # noqa: BLE001 - agents are an optional slice
        log.warning("v4 agent runtime unavailable", exc_info=True)
        rt = None
    request.app.state.v4_agent_runtime = rt
    return rt


def org_role(request: Request, user_id: str, org_id: str) -> str | None:
    """Best-effort org membership lookup (``owner|admin|member`` or None).

    Uses the sydney org registry directly — the ``sydney_orgs_v1`` router
    flag gates the HTTP surface, not the store. Returns None when the store
    is unavailable or the user is not a member (callers must 404, not leak).
    """
    try:
        from ..sydney.orgs.service import OrgService

        svc = getattr(request.app.state, "v4_org_service", None)
        if svc is None:
            svc = OrgService(
                store_path(request.app.state.settings.data_root, "sydney", "sydney_orgs.sqlite3"))
            request.app.state.v4_org_service = svc
        row = svc._member_role(org_id, user_id)
        return str(row) if row else None
    except Exception:  # noqa: BLE001 - membership check fails closed
        log.debug("v4 org membership lookup failed", exc_info=True)
        return None


def memory_actor(p: Principal, *, org_id: str | None = None,
                 project_id: str | None = None,
                 request: Request | None = None) -> dict[str, Any]:
    """Build the actor mapping ``ScopedMemoryService`` expects.

    ``role`` drives the shared-scope write matrix: platform admins map to
    ``admin``; regular users map to ``editor`` (can write project/org items
    bound to their claimed scope). Org membership is verified through the
    sydney org registry when ``org_id`` is supplied — non-members get a
    ``forbidden`` error rather than a silently-empty scope.
    """
    role = "admin" if p.is_admin else "editor"
    if org_id:
        member_role = org_role(request, p.user_id, org_id) if request else None
        if member_role is None and not p.is_admin:
            from ..v4.memory.service import MemoryAccessError

            raise MemoryAccessError("Actor is not a member of this organization.")
        role = {"owner": "admin", "admin": "admin"}.get(member_role or "", "viewer") \
            if not p.is_admin else "admin"
    return {
        "user_id": p.user_id,
        "org_id": org_id,
        "project_id": project_id,
        "session_id": None,
        "role": role,
    }
