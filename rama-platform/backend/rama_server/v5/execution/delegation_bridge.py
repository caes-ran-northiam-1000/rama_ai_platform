"""Delegation → mission-task bridge (Plan 14 WP-03 + continuation).

``DelegationEngine.delegate()`` validates authority, narrows the child
context and records the parent/child edge — but performs NO execution.
This module is the single integration point that turns a
:class:`~rama_server.v5.agents.delegation_engine.DelegatedTask` into a
real ``TaskNode`` inside the authoritative mission graph, after which
the existing ``MissionExecutionService.advance()`` dispatch path
(JobStore → ``v5.task`` → canonical AgentRuntime) executes it.

Continuation additions:
- The FULL narrowed grant is serialized into the task payload
  (``permitted_tool_ids``, ``authorized_resources``, ``budget``,
  ``delegation_depth``, ``parameters``, ``trace_id``,
  ``parent_task_id``) — the exact fields ``task_handler`` rehydrates
  into ``AgentTaskContext``. Engine validation alone is not enough;
  the executing child must receive the persisted grant.
- ``ensure_parent_registered`` derives a parent's ``DelegationAuthority``
  from its executing ``AgentTaskContext`` + resolved catalog profile —
  trusted sources only, never payload claims. Re-registration is
  idempotent for equal/narrower grants and REJECTS widening.
- ``delegate_child_task`` reconciles ``DuplicateTaskError``: an existing
  delegation with the same stable identity is resumed (mission node
  re-inserted via the idempotent ``add_task``) instead of stranding;
  conflicting same-id requests are rejected.

Boundaries preserved:
- The engine owns delegation validation/authority; it never dispatches.
- ``MissionExecutionService.add_task`` owns graph validation, dedupe
  (task_id PK + scope-bound fingerprint) and dispatch eligibility.
- The delegation store holds relationships/authority snapshots ONLY —
  never JobStore payloads or a second task lifecycle.
"""

from __future__ import annotations

from typing import Any
from collections.abc import Iterable, Mapping

from ..agents.context import AgentTaskContext
from ..agents.delegation import DelegationAuthority, DelegationRequest
from ..agents.delegation_engine import (
    DelegatedTask,
    DelegationEngine,
    DelegationError,
    DelegationNode,
    DuplicateTaskError,
)
from .graph import TaskNode
from .mission_service import MissionExecutionService


def _authority_covers(stored: DelegationAuthority,
                      requested: DelegationAuthority) -> bool:
    """True when ``requested`` grants nothing ``stored`` lacks — every
    bounded dimension of the new registration must be a subset of (or
    equal to) the persisted one. Used to make parent re-registration
    idempotent without opening a widening path."""
    return (
        requested.agent_id == stored.agent_id
        and requested.agent_type == stored.agent_type
        and requested.capabilities <= stored.capabilities
        and requested.tool_ids <= stored.tool_ids
        and requested.domains <= stored.domains
        and requested.max_delegation_depth <= stored.max_delegation_depth
        and requested.max_child_agents <= stored.max_child_agents
        and _budget_covers(stored.budget, requested.budget)
    )


def _budget_covers(stored: Any, requested: Any) -> bool:
    """``requested`` budget must not exceed ``stored`` on any bounded
    dimension. ``None`` field = unbounded in that dimension."""
    if stored is None:
        return requested is None
    if requested is None:
        return False
    for dim in ("max_steps", "max_duration_seconds", "max_cost"):
        s = getattr(stored, dim, None)
        r = getattr(requested, dim, None)
        if r is not None and (s is None or r > s):
            return False
    return True


def ensure_parent_registered(
    delegation_engine: DelegationEngine,
    parent_context: AgentTaskContext,
    *,
    agent_id: str,
    profile: Any,
) -> DelegationNode:
    """Register (or idempotently confirm) the executing parent's
    delegation node from TRUSTED sources only.

    ``agent_id`` is the catalog-registered agent identity resolved by the
    caller from the canonical runtime; ``profile`` is the catalog
    ``AgentProfile`` — never values lifted from the task payload.
    The resulting ``DelegationAuthority`` is the *intersection* of the
    profile's declared envelope and the context's actual narrowed
    grants (tools/resources already intersected upstream).

    Re-registration semantics: an existing node whose stored authority
    covers the derived one is returned unchanged (narrower/equal is
    fine); a derived authority that exceeds the stored grant raises
    ``DelegationDenied`` — a parent cannot widen itself by re-registering.
    """
    authority = DelegationAuthority(
        agent_id=agent_id,
        agent_type=str(getattr(profile, "agent_type", "") or ""),
        capabilities=frozenset(getattr(profile, "capabilities", ()) or ()),
        tool_ids=frozenset(
            set(getattr(profile, "tool_ids", ()) or ())
            & set(parent_context.permitted_tool_ids or ())),
        domains=frozenset(getattr(profile, "domains", ()) or ()),
        max_delegation_depth=int(
            getattr(profile, "max_delegation_depth", 0) or 0),
        max_child_agents=int(
            getattr(profile, "max_child_agents", 0) or 0),
        budget=parent_context.budget,
    )
    existing = delegation_engine.node(parent_context.task_id)
    if existing is not None:
        if _authority_covers(existing.authority, authority):
            return existing
        from ..agents.delegation import DelegationDenied
        raise DelegationDenied(
            ["parent re-registration would widen persisted authority"])
    return delegation_engine.register_task(
        parent_context.task_id,
        agent_id=agent_id,
        authority=authority,
        parent_task_id=parent_context.parent_task_id,
        delegation_depth=parent_context.delegation_depth,
    )


def _payload_for(delegated: DelegatedTask,
                 objective: str | None) -> dict[str, Any]:
    """Serialize the narrowed child grant into the task payload — the
    exact keys ``task_handler`` rehydrates into ``AgentTaskContext``.
    Only validated, non-secret fields; the payload is a *grant record*,
    revalidated at the handler boundary, never an authority source."""
    spec = delegated.spec
    ctx = delegated.context
    payload: dict[str, Any] = {
        "objective": spec.objective or objective or "",
        "agent_id": spec.agent_id,
        "agent_type": spec.agent_type,
        "agent_profile_key": spec.agent_profile_key,
        "delegation": {
            "delegation_id": spec.child_task_id,
            "parent_task_id": spec.parent_task_id,
            "delegation_depth": spec.delegation_depth,
        },
        # --- narrowed execution grant (task_handler contract) ---
        "parent_task_id": spec.parent_task_id,
        "permitted_tool_ids": sorted(ctx.permitted_tool_ids or ()),
        "delegation_depth": int(ctx.delegation_depth or 0),
        "parameters": dict(ctx.parameters or {}),
    }
    if ctx.authorized_resources:
        payload["authorized_resources"] = [
            (r.model_dump() if hasattr(r, "model_dump") else dict(r))
            for r in ctx.authorized_resources]
    if ctx.budget is not None:
        payload["budget"] = (
            ctx.budget.model_dump()
            if hasattr(ctx.budget, "model_dump") else dict(ctx.budget))
    if ctx.trace_id:
        payload["trace_id"] = ctx.trace_id
    return payload


def _node_from_stored(node: DelegationNode) -> TaskNode:
    """Rebuild the mission ``TaskNode`` for an already-persisted
    delegation (recovery path). Uses the stored authority snapshot —
    the SAME narrowed grant the engine validated — never request data."""
    auth = node.authority
    payload: dict[str, Any] = {
        "objective": node.objective,
        "agent_id": node.agent_id,
        "agent_type": node.agent_type,
        "delegation": {
            "delegation_id": node.task_id,
            "parent_task_id": node.parent_task_id,
            "delegation_depth": node.delegation_depth,
        },
        "parent_task_id": node.parent_task_id,
        "permitted_tool_ids": sorted(auth.tool_ids or ()),
        "delegation_depth": int(node.delegation_depth or 0),
        "parameters": dict(node.parameters or {}),
    }
    if node.authorized_resources:
        payload["authorized_resources"] = [
            (r.model_dump() if hasattr(r, "model_dump") else dict(r))
            for r in node.authorized_resources]
    if auth.budget is not None:
        payload["budget"] = (
            auth.budget.model_dump()
            if hasattr(auth.budget, "model_dump") else dict(auth.budget))
    return TaskNode(id=node.task_id, kind="agent.task",
                    payload=payload, idempotent=True)


def _verify_retry(
    delegation_engine: DelegationEngine,
    stored: DelegationNode,
    parent_context: AgentTaskContext,
    request: DelegationRequest,
    *,
    objective: str | None,
    child_task_id: str,
    authorized_resources: Iterable[Any] | None,
    parameters: Mapping[str, object] | None,
    mission_id: str,
) -> None:
    """Complete retry-identity check (Plan 14 closeout WP-C).

    A repeated child task id reconciles ONLY when the incoming request
    reproduces the canonical fingerprint persisted at creation. Legacy
    records without a fingerprint cannot prove identity — they fail
    closed. Any mismatch raises ``DelegationError`` before mutation.
    """
    if stored.parent_task_id != parent_context.task_id:
        raise DelegationError(
            f"conflicting delegation retry for child task "
            f"{stored.task_id!r}: stored parent "
            f"{stored.parent_task_id!r} != {parent_context.task_id!r}")
    if stored.request_fingerprint is None:
        raise DelegationError(
            f"delegation {stored.task_id!r} predates request "
            "fingerprinting; retry identity cannot be verified — "
            "refusing automatic reuse")
    try:
        incoming = delegation_engine.request_fingerprint(
            parent_context,
            request,
            objective=objective,
            child_task_id=child_task_id,
            authorized_resources=authorized_resources,
            parameters=parameters,
            mission_id=mission_id,
        )
    except DelegationError:
        raise
    except Exception as exc:  # noqa: BLE001 - unresolvable request
        raise DelegationError(
            f"cannot establish retry identity for delegation "
            f"{stored.task_id!r}: {exc}") from exc
    if incoming != stored.request_fingerprint:
        raise DelegationError(
            f"conflicting delegation retry for child task "
            f"{stored.task_id!r}: request fingerprint mismatch "
            "(objective/parameters/grant/parent/agent/depth differ)")


def delegate_child_task(
    mission_service: MissionExecutionService,
    delegation_engine: DelegationEngine,
    *,
    mission_id: str,
    parent_context: AgentTaskContext,
    request: DelegationRequest,
    objective: str | None = None,
    child_task_id: str | None = None,
    dependencies: Iterable[str] = (),
    authorized_resources: Iterable[Any] | None = None,
    parameters: Mapping[str, object] | None = None,
    catalog: Any = None,
    parent_agent_id: str | None = None,
    event_sink: Any = None,
) -> tuple[DelegatedTask | None, dict[str, Any]]:
    """Validate+record a delegation, then insert the child task.

    Returns ``(delegated_task_or_None, mission_snapshot)`` — ``None``
    when the call reconciled an already-persisted delegation (retry
    path). Raises the engine's ``DelegationDenied``/``DelegationError``
    before any mission mutation, or mission-service errors.

    Production parent registration (Plan 14 closeout WP-B): when
    ``catalog`` and ``parent_agent_id`` are supplied, the executing
    parent's ``DelegationNode`` is established automatically via
    :func:`ensure_parent_registered` — derived from the trusted
    ``AgentTaskContext`` and the catalog-resolved ``AgentProfile``,
    never from request/payload claims. Callers that already registered
    the parent get idempotent confirmation for free.

    Recovery semantics (Plan 14 continuation WP-C + closeout):
    - ``delegate()`` raising ``DuplicateTaskError`` means the child
      delegation already exists. The stored node's persisted request
      fingerprint must match the incoming request's canonical
      fingerprint exactly — same id with a changed objective,
      parameters, grant, parent, agent, depth or mission is a
      conflicting request and is rejected without mutation. Legacy
      records without a fingerprint fail closed. On a verified match
      we rebuild the ``TaskNode`` from the PERSISTED grant and let
      ``add_task`` dedupe/insert — covering the
      delegation-persisted-but-mission-insert-failed window and the
      lost-response window.
    """
    _mission_meta: dict[str, str] = {}

    def _emit(kind: str, *, child_task_id: str | None = None,
              extra: Mapping[str, Any] | None = None) -> None:
        """Best-effort delegation lifecycle event via the existing
        TaskEvent sink — telemetry never breaks delegation."""
        if not callable(event_sink):
            return
        try:
            from .events import TaskEvent
            if not _mission_meta:
                try:
                    snap = mission_service.status(mission_id)
                    _mission_meta["run_id"] = str(
                        snap.get("run_id") or mission_id)
                    _mission_meta["scope"] = str(
                        snap.get("scope") or f"mission:{mission_id}")
                except Exception:  # noqa: BLE001
                    _mission_meta["run_id"] = mission_id
                    _mission_meta["scope"] = f"mission:{mission_id}"
            event_sink(TaskEvent(
                kind="delegation",
                mission_id=str(mission_id),
                task_id=str(child_task_id or parent_context.task_id),
                run_id=_mission_meta["run_id"],
                scope=_mission_meta["scope"],
                actor="v5.delegation_bridge",
                trace_id=getattr(parent_context, "trace_id", "") or "",
                attempt=0, failure_class="",
                payload={
                    "delegation_event": kind,
                    "parent_task_id": parent_context.task_id,
                    "child_agent_id": request.child_agent_id,
                    "child_agent_type": request.child_agent_type,
                    **dict(extra or {}),
                }))
        except Exception:  # noqa: BLE001 - telemetry must not fail
            pass

    if catalog is not None and parent_agent_id:
        # Trusted registration: agent_id is the executing agent's
        # catalog identity supplied by the server-side caller; the
        # profile is resolved from the catalog — never from the
        # DelegationRequest or any task payload.
        registration = catalog.get_registration(parent_agent_id)
        profile = catalog.get_profile(registration.profile_key)
        ensure_parent_registered(
            delegation_engine, parent_context,
            agent_id=parent_agent_id, profile=profile)
    try:
        delegated = delegation_engine.delegate(
            parent_context,
            request,
            objective=objective,
            child_task_id=child_task_id,
            authorized_resources=authorized_resources,
            parameters=parameters,
            mission_id=mission_id,
        )
        node = TaskNode(
            id=delegated.spec.child_task_id,
            kind="agent.task",
            payload=_payload_for(delegated, objective),
            dependencies=tuple(dependencies),
            idempotent=True,
        )
    except DuplicateTaskError:
        # Reconciliation path — delegation already persisted. Identity
        # is proven by the persisted canonical request fingerprint,
        # never by trusting the retry's claimed fields.
        cid = child_task_id or delegation_engine._id_factory(
            parent_context, request)
        stored = delegation_engine.node(str(cid))
        if stored is None:
            raise
        try:
            _verify_retry(
                delegation_engine, stored, parent_context, request,
                objective=objective, child_task_id=str(cid),
                authorized_resources=authorized_resources,
                parameters=parameters, mission_id=mission_id)
        except DelegationError:
            _emit("v5.delegation.retry_conflict",
                  child_task_id=str(cid))
            raise
        node = _node_from_stored(stored)
        delegated = None
        _emit("v5.delegation.retry_reconciled",
              child_task_id=str(cid))
    except DelegationError:
        _emit("v5.delegation.retry_conflict",
              child_task_id=str(child_task_id or ""))
        raise
    except Exception:
        _emit("v5.delegation.denied",
              child_task_id=str(child_task_id or ""))
        raise
    snapshot = mission_service.add_task(mission_id, node)
    if delegated is not None:
        _emit("v5.delegation.created",
              child_task_id=delegated.spec.child_task_id)
    return delegated, snapshot
