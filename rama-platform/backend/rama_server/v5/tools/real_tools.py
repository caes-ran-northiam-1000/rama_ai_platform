"""V5 real read-only tools — specs, executors, and worker wiring (Part-6).

This module is the *implementation half* of the tool gateway promised by
``v5.tools.gateway``: it registers the first REAL tools as ``ToolSpec`` +
executor pairs and provides the factories that bind a ``Principal`` to a
``ToolCaller`` so an ``AgentWorkerAdapter`` run can dispatch through a
``BoundToolGateway`` (which satisfies the worker ``ToolGateway`` protocol).

Registered tools (all READ side-effect, INTERNAL data-class ceiling):

- ``knowledge.search``  → ``V5IndexService.retrieve_citations``
- ``source.get``        → ``SourceIntakeService.get``
- ``context.retrieve``  → ``ContextService.retrieve``

Every tool's ``capability`` is ``"knowledge:read"`` — the same scope the
HTTP routers require for these surfaces — so API-key principals are mapped
directly onto their granted scopes and session principals (which satisfy
every scope) get the capability set automatically in
:func:`caller_from_principal`.

Defense in depth: the gateway enforces registration/capability/data-class/
approval policy, and the *services themselves* enforce owner scoping
(404-safe ``IndexLifecycleError``/``IntakeError``/``ContextAccessError``).
A caller can never read outside their own scope even when the gateway
policy allows the call — cross-scope attempts surface as service errors,
never as data.

Flag gating: :func:`build_tool_gateway` returns ``None`` unless
``v5.tool_gateway`` is enabled in settings (default OFF, kill-switchable).
Approval gating: when an ``ApprovalService`` is supplied,
:func:`v4_approval_check` bridges the gateway's ``approval_check`` hook to
``ApprovalService.validate_for_execution`` so destructive/approval-gated
specs (none registered yet — the gate is kept for future WRITE/DESTRUCTIVE
tools) re-validate the exact action payload against V4 approvals.
"""
from __future__ import annotations

from ...data_paths import store_path
import logging
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable, Mapping

from ..contracts import DataClass
from ..flags import flag_enabled
from .contracts import SideEffectClass, ToolSpec
from .gateway import (
    BoundToolGateway,
    InMemoryAuditSink,
    InMemoryToolGateway,
    ToolCaller,
    ToolGatewayError,
)

log = logging.getLogger("rama.v5.tools.real")

SCHEMA_VERSION = "v5.tools.real/1"

#: V5 flag gating the whole real-tool surface (default OFF).
TOOL_GATEWAY_FLAG = "v5.tool_gateway"

#: Capability every registered read tool requires — identical to the
#: ``knowledge:read`` API-key scope the owning routers enforce.
KNOWLEDGE_READ = "knowledge:read"

#: Capabilities granted to session principals (they satisfy every scope).
SESSION_CAPABILITIES = frozenset({KNOWLEDGE_READ})


class ToolExecutionError(ToolGatewayError):
    """A registered tool's backend service is unavailable or the call
    failed inside the executor (service errors propagate as-is)."""


# --------------------------------------------------------------------- specs

REAL_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        id="knowledge.search",
        version="1",
        input_schema_ref="v5.tools.schemas/knowledge.search.in/1",
        output_schema_ref="v5.tools.schemas/knowledge.search.out/1",
        capability=KNOWLEDGE_READ,
        data_class_ceiling=DataClass.INTERNAL,
        side_effect=SideEffectClass.READ,
        idempotent=True,
    ),
    ToolSpec(
        id="source.get",
        version="1",
        input_schema_ref="v5.tools.schemas/source.get.in/1",
        output_schema_ref="v5.tools.schemas/source.get.out/1",
        capability=KNOWLEDGE_READ,
        data_class_ceiling=DataClass.INTERNAL,
        side_effect=SideEffectClass.READ,
        idempotent=True,
    ),
    ToolSpec(
        id="context.retrieve",
        version="1",
        input_schema_ref="v5.tools.schemas/context.retrieve.in/1",
        output_schema_ref="v5.tools.schemas/context.retrieve.out/1",
        capability=KNOWLEDGE_READ,
        data_class_ceiling=DataClass.INTERNAL,
        side_effect=SideEffectClass.READ,
        idempotent=True,
    ),
)


# ------------------------------------------------------------------ services

@dataclass
class ToolServiceBundle:
    """Live service handles the executors dispatch to.

    Any field may be ``None`` — the corresponding tool then raises
    :class:`ToolExecutionError` (availability is honest, never faked).
    """

    index: Any = None          # V5IndexService
    intake: Any = None         # SourceIntakeService
    context: Any = None        # ContextService
    approvals: Any = None      # v4 ApprovalService (approval-gated specs only)

    @classmethod
    def from_settings(cls, settings: Any, *, index: Any = None,
                      intake: Any = None, context: Any = None,
                      approvals: Any = None) -> "ToolServiceBundle":
        """Build a bundle from app settings, mirroring ``app.py`` paths.

        ``index`` may be a ``KnowledgeIndex`` (wrapped in ``V5IndexService``)
        or a ready ``V5IndexService``; when omitted it is built from
        ``{data_root}/knowledge.sqlite3`` + ``{data_root}/embeddings`` —
        the same pair ``app.py`` uses for ``app.state.index``.
        """
        if index is None and settings is not None:
            try:
                from ...rag.index import KnowledgeIndex
                from ..index_service import V5IndexService
                from ...data_paths import knowledge_database_path, store_path
                ki = KnowledgeIndex(
                    knowledge_database_path(settings.data_root),
                    embed_dir=store_path(settings.data_root, "archive", "embeddings_legacy")
                    if (settings.data_root / "knowledge_store").is_dir()
                    else settings.data_root / "embeddings")
                index = V5IndexService(ki)
            except Exception:  # noqa: BLE001 - index is optional per-tool
                log.warning("v5 tool gateway: knowledge index unavailable",
                            exc_info=True)
                index = None
        elif index is not None and not hasattr(index, "retrieve_citations"):
            from ..index_service import V5IndexService
            index = V5IndexService(index)

        if intake is None and settings is not None:
            try:
                from ..intake.service import SourceIntakeService
                intake = SourceIntakeService.shared(settings)
            except Exception:  # noqa: BLE001
                log.warning("v5 tool gateway: intake service unavailable",
                            exc_info=True)
                intake = None

        if context is None and settings is not None:
            try:
                from ..context.service import ContextService
                context = ContextService(
                    store_path(settings.data_root, "v5", "v5_context.sqlite3"))
            except Exception:  # noqa: BLE001
                log.warning("v5 tool gateway: context service unavailable",
                            exc_info=True)
                context = None

        return cls(index=index, intake=intake, context=context,
                   approvals=approvals)


# ------------------------------------------------------------------ callers

def _principal_get(principal: Any, key: str, default: Any = None) -> Any:
    if isinstance(principal, Mapping):
        return principal.get(key, default)
    return getattr(principal, key, default)


def caller_from_principal(
    principal: Any,
    *,
    data_class: DataClass = DataClass.INTERNAL,
    capabilities: frozenset[str] | set[str] | None = None,
    extra_scope: Mapping[str, Any] | None = None,
) -> ToolCaller:
    """Map an authenticated ``Principal`` (or principal-like mapping) to a
    ``ToolCaller``.

    - ``principal_id`` = the user's id.
    - ``capabilities`` = the principal's granted scopes for API-key callers
      (``via == "api_key"``); session callers satisfy every scope so they
      receive :data:`SESSION_CAPABILITIES`. An explicit ``capabilities``
      argument overrides both.
    - ``scope`` carries the identity bindings the executors need:
      ``user_id``, ``via``, ``is_admin``, ``tenant_id`` and the optional
      ``session_id`` / ``conversation_id`` / ``project_id`` scope hints
      (read from ``principal.user`` when present, else ``extra_scope``).
    """
    if principal is None:
        raise ToolGatewayError("cannot build a ToolCaller without a principal")
    user = _principal_get(principal, "user", {}) or {}
    if not isinstance(user, Mapping):
        user = {}
    uid = (
        _principal_get(principal, "user_id", None)
        or user.get("user_id")
        or user.get("id")
    )
    if not isinstance(uid, str) or not uid.strip():
        raise ToolGatewayError("principal has no user_id")
    uid = uid.strip()

    via = str(_principal_get(principal, "via", "session") or "session")
    if capabilities is None:
        if via == "api_key":
            raw = _principal_get(principal, "scopes", None) or set()
            capabilities = frozenset(str(s) for s in raw)
        else:
            capabilities = SESSION_CAPABILITIES
    else:
        capabilities = frozenset(str(c) for c in capabilities)

    scope: dict[str, Any] = {
        "user_id": uid,
        "via": via,
        "is_admin": bool(_principal_get(principal, "is_admin", False)
                         or user.get("is_admin")),
        "tenant_id": user.get("tenant_id") or user.get("tenant"),
        "session_id": user.get("session_id"),
        "conversation_id": user.get("conversation_id"),
        "project_id": user.get("project_id"),
    }
    if extra_scope:
        scope.update(dict(extra_scope))
    # scope bindings win over stale user-dict hints when explicitly passed
    if extra_scope:
        for key in ("session_id", "conversation_id", "project_id"):
            if extra_scope.get(key) is not None:
                scope[key] = extra_scope[key]

    return ToolCaller(
        principal_id=uid,
        capabilities=capabilities,
        data_class=data_class,
        scope=scope,
    )


def bind_for_principal(
    gateway: InMemoryToolGateway,
    principal: Any,
    *,
    trace_id: str | None = None,
    **caller_kwargs: Any,
) -> BoundToolGateway:
    """Bind a gateway to a principal — the object an
    ``AgentWorkerAdapter`` consumes as its ``tool_gateway`` port.

    The adapter wraps it in ``ScopedToolGateway`` (tool allowlist +
    cancellation) and implementations receive that scoped view; the bound
    caller/approval/trace ride through every policy check and audit event.
    """
    return gateway.for_caller(
        caller_from_principal(principal, **caller_kwargs),
        trace_id=trace_id,
    )


# ----------------------------------------------------------------- executor

def _caller_user_id(caller: ToolCaller) -> str:
    uid = caller.scope.get("user_id") or caller.principal_id
    return str(uid)


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _exec_knowledge_search(bundle: ToolServiceBundle,
                           caller: ToolCaller,
                           params: Mapping[str, Any] | None) -> dict[str, Any]:
    svc = bundle.index
    if svc is None:
        raise ToolExecutionError(
            "knowledge.search backend (V5IndexService) is unavailable")
    p = dict(params or {})
    query = str(p.get("query") or "").strip()
    if not query:
        raise ToolExecutionError("knowledge.search requires params.query")
    limit = _clamp_int(p.get("limit"), 8, 1, 50)
    candidates = _clamp_int(p.get("candidates"), 40, 1, 200)
    # Optional scope narrowing — always intersected with the caller's
    # authorized retrieval scope inside retrieve_citations (never widens).
    col_ids = p.get("collection_ids")
    scope_ids = ([str(c) for c in col_ids][:50]
                 if isinstance(col_ids, list) else None)
    records, info = svc.retrieve_citations(
        query, _caller_user_id(caller),
        limit=limit, candidates=candidates, collection_ids=scope_ids)
    return {"results": records, "info": info}


def _exec_source_get(bundle: ToolServiceBundle,
                     caller: ToolCaller,
                     params: Mapping[str, Any] | None) -> dict[str, Any]:
    svc = bundle.intake
    if svc is None:
        raise ToolExecutionError(
            "source.get backend (SourceIntakeService) is unavailable")
    p = dict(params or {})
    source_id = str(p.get("source_id") or "").strip()
    if not source_id:
        raise ToolExecutionError("source.get requires params.source_id")
    # Intake authorizes via ``getattr(principal, 'user_id')`` — a minimal
    # shim carries exactly the caller's bound identity; owner/visibility
    # scoping stays inside the service (404-safe).
    shim = SimpleNamespace(user_id=_caller_user_id(caller))
    rec = svc.get(source_id, shim)
    out: dict[str, Any] = {"source": rec}
    # Optional bounded full-text read from the CAPTURED snapshot —
    # include_content=true opts in; default stays metadata-only.
    if p.get("include_content"):
        content_fn = getattr(svc, "content", None)
        if callable(content_fn):
            out["content"] = content_fn(source_id, shim)
        else:
            out["content"] = {
                "action": "content", "source_id": source_id,
                "status": "unsupported",
                "error": "source content retrieval unavailable"}
    return out


def _context_actor(caller: ToolCaller,
                   params: Mapping[str, Any]) -> dict[str, Any]:
    """Mirror ``routers/v5_context._actor`` — role is admin/editor only;
    scope bindings come from the bound caller, params may narrow further."""
    scope = caller.scope or {}
    return {
        "user_id": _caller_user_id(caller),
        "role": "admin" if scope.get("is_admin") else "editor",
        "project_id": params.get("project_id") or scope.get("project_id"),
        "session_id": params.get("session_id") or scope.get("session_id"),
        "conversation_id": (params.get("conversation_id")
                            or scope.get("conversation_id")),
        "org_id": scope.get("org_id"),
    }


def _exec_context_retrieve(bundle: ToolServiceBundle,
                           caller: ToolCaller,
                           params: Mapping[str, Any] | None) -> dict[str, Any]:
    svc = bundle.context
    if svc is None:
        raise ToolExecutionError(
            "context.retrieve backend (ContextService) is unavailable")
    p = dict(params or {})
    actor = _context_actor(caller, p)
    return svc.retrieve(
        actor,
        session_id=actor.get("session_id"),
        conversation_id=actor.get("conversation_id"),
        project_id=actor.get("project_id"),
        include_proposed=bool(p.get("include_proposed", False)),
        include_disputed=bool(p.get("include_disputed", False)),
        query=p.get("query"),
        limit=_clamp_int(p.get("limit"), 50, 1, 200),
    )


_EXECUTORS: dict[str, Callable[[ToolServiceBundle, ToolCaller,
                                Mapping[str, Any] | None], Any]] = {
    "knowledge.search": _exec_knowledge_search,
    "source.get": _exec_source_get,
    "context.retrieve": _exec_context_retrieve,
}


def make_executor(bundle: ToolServiceBundle) -> Callable[..., Any]:
    """Gateway ``executor`` callback dispatching on ``spec.id``."""
    def _execute(spec: ToolSpec, caller: ToolCaller,
                 params: Mapping[str, Any] | None,
                 approval: Any) -> Any:
        fn = _EXECUTORS.get(spec.id)
        if fn is None:
            raise ToolExecutionError(f"no executor for tool {spec.id!r}")
        return fn(bundle, caller, params)
    return _execute


# -------------------------------------------------------------------- checks

def capability_check(capability: str, caller: ToolCaller) -> bool | str:
    """Default capability gate: the caller must hold the spec's capability.

    ``caller_from_principal`` maps API-key scopes 1:1 and grants session
    principals the read set, so this is a pure membership check — deployment
    availability is enforced honestly by the executors (missing backend →
    ``ToolExecutionError``), never by pretending a capability exists.
    """
    if capability in caller.capabilities:
        return True
    return f"capability {capability!r} not granted to {caller.principal_id!r}"


def v4_approval_check(approvals: Any, *,
                      tenant_id: str | None = None) -> Callable[..., Any]:
    """Bridge the gateway ``approval_check`` hook to V4
    ``ApprovalService.validate_for_execution``.

    The approval token may be any non-empty value (presence is enforced by
    the gateway); when it is a mapping, ``token["tenant_id"]`` overrides the
    tenant. The action under validation is ``v5.tool.<spec.id>`` with the
    call params as the payload — approvals are bound to the exact payload
    hash, so a forged/repurposed token cannot be replayed for different
    params. Returns ``True`` on a valid grant, a deny-reason string
    otherwise.
    """
    from ...v4.missions._common import Principal as V4Principal
    from ...v4.missions.approvals import ApprovalError

    def _check(spec: ToolSpec, caller: ToolCaller, approval: Any,
               params: Mapping[str, Any] | None) -> bool | str:
        tenant = tenant_id
        if isinstance(approval, Mapping) and approval.get("tenant_id"):
            tenant = str(approval["tenant_id"])
        if not tenant:
            tenant = str(caller.scope.get("tenant_id") or "default")
        principal = V4Principal(
            tenant_id=tenant,
            user_id=caller.principal_id,
            is_admin=bool(caller.scope.get("is_admin")),
        )
        try:
            approvals.validate_for_execution(
                principal,
                action_type=f"v5.tool.{spec.id}",
                action_payload=dict(params or {}),
                tenant_id=tenant,
            )
        except ApprovalError as exc:
            return f"approval validation failed: {exc}"
        except Exception as exc:  # noqa: BLE001 - fail closed
            return f"approval validation error: {exc}"
        return True
    return _check


# -------------------------------------------------------------------- factory

def build_tool_gateway(
    *,
    settings: Any = None,
    services: ToolServiceBundle | None = None,
    specs: tuple[ToolSpec, ...] | list[ToolSpec] = REAL_TOOL_SPECS,
    audit_sink: Any = None,
    capability_check_fn: Callable[..., Any] | None = capability_check,
    authz_check: Callable[..., Any] | None = None,
    approval_check_fn: Callable[..., Any] | None = None,
) -> InMemoryToolGateway | None:
    """Build the real-tool ``InMemoryToolGateway`` — flag-gated.

    Returns ``None`` when ``settings`` is provided and ``v5.tool_gateway``
    is disabled. With settings supplied and the flag enabled, strict policy
    mode requires explicit capability and resource-authorization callbacks
    plus an external (non-in-memory) audit sink. Approval-gated specs also
    require a validator backed by the V4 ApprovalService. Missing dependencies
    raise ``GatewayConfigurationError`` and prevent dispatch. ``settings=None``
    is reserved for isolated tests and explicit non-production harnesses.

    ``approval_check_fn`` defaults to :func:`v4_approval_check` when an
    ``ApprovalService`` is present; production actions never rely on token
    presence alone.
    """
    if settings is not None and not flag_enabled(settings, TOOL_GATEWAY_FLAG):
        return None

    bundle = services
    if bundle is None:
        bundle = (ToolServiceBundle.from_settings(settings)
                  if settings is not None else ToolServiceBundle())

    approvals = bundle.approvals if bundle else None
    approval_fn = approval_check_fn
    if approval_fn is None and approvals is not None:
        approval_fn = v4_approval_check(approvals)

    return InMemoryToolGateway(
        specs,
        capability_check=capability_check_fn,
        authz_check=authz_check,
        approval_check=approval_fn,
        audit_sink=audit_sink if audit_sink is not None else InMemoryAuditSink(),
        executor=make_executor(bundle) if bundle else None,
        strict_policy=settings is not None,
    )


__all__ = [
    "KNOWLEDGE_READ",
    "REAL_TOOL_SPECS",
    "SCHEMA_VERSION",
    "SESSION_CAPABILITIES",
    "TOOL_GATEWAY_FLAG",
    "ToolExecutionError",
    "ToolServiceBundle",
    "bind_for_principal",
    "build_tool_gateway",
    "caller_from_principal",
    "capability_check",
    "make_executor",
    "v4_approval_check",
]
