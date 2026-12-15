"""Delegation engine — runtime enforcement of least-privilege delegation.

``delegation.validate_delegation`` is the *pure contract* check; this
module is the *runtime* that actually carries out a delegation:

1. **Parent resolution** — the parent ``AgentTaskContext`` must name a
   task the engine knows (registered via :meth:`DelegationEngine.register_task`
   or created by an earlier :meth:`DelegationEngine.delegate`). Its
   ``DelegationAuthority`` is the remaining envelope; per-child fan-out
   and per-dimension budget *consumed by already-created children* are
   subtracted before validation, so quotas/budgets are enforced against
   *remaining* authority, not the original grant.
2. **Profile resolution** — ``request.child_agent_type`` is resolved
   through the injected ``CatalogService`` and the request envelope must
   additionally fit inside the child profile's declared capabilities /
   tool ids / domains / delegation caps (empty profile ``domains`` means
   domain-agnostic per ``profiles.AgentProfile``).
3. **Circular-delegation denial** — the child ``agent_id`` may not appear
   anywhere in the parent task's ancestor chain (an agent can never be
   re-entered below itself, at any depth).
4. **Engine caps** — absolute ``max_depth`` (tree height) and optional
   ``max_fanout`` (children per parent task) ceilings independent of the
   per-task authority quotas.
5. **Child task creation** — on success the engine mints a
   ``ChildTaskSpec`` plus a narrowed ``AgentTaskContext`` (depth +1,
   ``parent_task_id`` bound, tool ids intersected with the child
   profile, trace/correlation ids propagated, parameters guarded by
   ``context.build_task_context``), records the parent→child edge in the
   delegation tree and emits ``v5.agent_delegation.granted`` /
   ``v5.agent_delegation.denied`` events through ``v5.events.emit_event``.

Persistence is via an injected ``DelegationStore`` protocol
(``get``/``put``/``all`` over JSON-safe dicts); ``InMemoryDelegationStore``
is the default and a sqlite-backed store can be dropped in later without
changing this module — same posture as ``supervisor.AgentStateStore``.
"""
from __future__ import annotations

import hashlib
import threading
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from collections.abc import Callable, Iterable, Mapping

from ..contracts import ResourceRef, TaskBudget
from ..events import emit_event, service_actor
from .catalog import CatalogService
from .context import AgentTaskContext, build_task_context
from .delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
    validate_delegation,
)
from .profiles import AgentProfile

SCHEMA_VERSION = "v5.agents.delegation_engine/1"

_BUDGET_FIELDS = ("max_steps", "max_duration_seconds", "max_cost")

# Emitted event types (v5.* namespace consumed by /api/v5/activity).
EVENT_GRANTED = "v5.agent_delegation.granted"
EVENT_DENIED = "v5.agent_delegation.denied"
OBJECT_TYPE = "agent_delegation"

#: Canonical identity schema for persisted delegation-request
#: fingerprints (Plan 14 closeout WP-C). Hashed with the repository's
#: ``v5.execution.idempotency.canonical_json`` + sha256 convention.
REQUEST_FINGERPRINT_SCHEMA = "v5.delegation_request/1"
FINGERPRINT_PREFIX = "sha256:"


class DelegationError(Exception):
    """Base class for delegation-engine failures."""


class UnknownParentTaskError(DelegationError):
    """The parent ``AgentTaskContext.task_id`` is not registered."""


class DuplicateTaskError(DelegationError):
    """A task_id is already registered in the delegation tree."""


# ------------------------------------------------------------------ store


class DelegationStore(Protocol):
    """Persistence seam — JSON-safe node records keyed by ``task_id``.

    Same contract shape as ``supervisor.AgentStateStore``: ``put`` /
    ``delete``-free mutation model (nodes are immutable once written;
    parent fan-out lists are rewritten via ``put``).
    """

    def get(self, task_id: str) -> Mapping[str, Any] | None: ...
    def put(self, record: Mapping[str, Any]) -> None: ...
    def all(self) -> Iterable[Mapping[str, Any]]: ...


class InMemoryDelegationStore:
    """Default store — process-local dict. Swap for sqlite later."""

    def __init__(self) -> None:
        self._rows: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()

    def get(self, task_id: str) -> Mapping[str, Any] | None:
        with self._lock:
            row = self._rows.get(task_id)
            return dict(row) if row is not None else None

    def put(self, record: Mapping[str, Any]) -> None:
        self.put_many((record,))

    def put_many(self, records: Iterable[Mapping[str, Any]]) -> None:
        prepared = [(str(record["task_id"]), dict(record)) for record in records]
        with self._lock:
            self._rows.update(prepared)

    def all(self) -> Iterable[Mapping[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._rows.values()]


# ------------------------------------------------------------------ nodes


def _authority_to_record(authority: DelegationAuthority) -> dict[str, Any]:
    return {
        "agent_id": authority.agent_id,
        "agent_type": authority.agent_type,
        "capabilities": sorted(authority.capabilities),
        "tool_ids": sorted(authority.tool_ids),
        "domains": sorted(authority.domains),
        "max_delegation_depth": authority.max_delegation_depth,
        "max_child_agents": authority.max_child_agents,
        "budget": (
            authority.budget.model_dump() if authority.budget is not None else None
        ),
        "schema_version": authority.schema_version,
    }


def _resource_from_record(record: Any) -> Any:
    """Rebuild a ResourceRef from its persisted mapping; passthrough on
    already-typed values. Invalid entries raise — fail closed."""
    if record is None:
        return None
    try:
        from ..contracts import ResourceRef
        if isinstance(record, ResourceRef):
            return record
        return ResourceRef.model_validate(dict(record))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid authorized_resources record: {exc}") from exc


def _authority_from_record(record: Mapping[str, Any]) -> DelegationAuthority:
    budget = record.get("budget")
    return DelegationAuthority(
        agent_id=record["agent_id"],
        agent_type=record["agent_type"],
        capabilities=frozenset(record.get("capabilities") or ()),
        tool_ids=frozenset(record.get("tool_ids") or ()),
        domains=frozenset(record.get("domains") or ()),
        max_delegation_depth=int(record.get("max_delegation_depth") or 0),
        max_child_agents=int(record.get("max_child_agents") or 0),
        budget=TaskBudget(**dict(budget)) if budget is not None else None,
    )


@dataclass(frozen=True)
class DelegationNode:
    """One task's place in the delegation tree.

    ``children`` holds the ``task_id``s this task has directly delegated
    to; ``authority`` is the *remaining* envelope recorded at creation
    (already narrowed by the parent's grant and the child profile).
    """

    task_id: str
    agent_id: str
    agent_type: str
    delegation_depth: int
    authority: DelegationAuthority
    parent_task_id: str | None = None
    children: tuple[str, ...] = ()
    # Plan 14 continuation: persisted child-spec fields so a delegation
    # whose mission insertion failed can be faithfully reconstructed
    # after restart (objective/parameters/resources are not recoverable
    # from DelegationAuthority alone).
    objective: str = ""
    parameters: Mapping[str, object] = field(default_factory=dict)
    authorized_resources: tuple[Any, ...] = ()
    # Plan 14 closeout: canonical fingerprint of the delegation request
    # that created this node. ``None`` on records written before
    # fingerprinting — retry reconciliation must fail closed for those.
    request_fingerprint: str | None = None
    schema_version: str = SCHEMA_VERSION

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "parent_task_id": self.parent_task_id,
            "agent_id": self.agent_id,
            "agent_type": self.agent_type,
            "delegation_depth": self.delegation_depth,
            "children": list(self.children),
            "authority": _authority_to_record(self.authority),
            "objective": self.objective,
            "parameters": dict(self.parameters or {}),
            "authorized_resources": [
                (r.model_dump() if hasattr(r, "model_dump") else dict(r))
                for r in self.authorized_resources],
            "request_fingerprint": self.request_fingerprint,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> DelegationNode:
        return cls(
            task_id=str(record["task_id"]),
            parent_task_id=(
                str(record["parent_task_id"])
                if record.get("parent_task_id") is not None
                else None
            ),
            agent_id=str(record["agent_id"]),
            agent_type=str(record.get("agent_type") or ""),
            delegation_depth=int(record.get("delegation_depth") or 0),
            children=tuple(str(c) for c in (record.get("children") or ())),
            authority=_authority_from_record(record.get("authority") or {}),
            objective=str(record.get("objective") or ""),
            parameters=dict(record.get("parameters") or {}),
            authorized_resources=tuple(
                _resource_from_record(r)
                for r in (record.get("authorized_resources") or ())),
            request_fingerprint=(
                str(record["request_fingerprint"])
                if record.get("request_fingerprint") is not None
                else None),
        )


# ------------------------------------------------------------- grant shape


@dataclass(frozen=True)
class ChildTaskSpec:
    """The created child task's delegation spec (identity + grant)."""

    child_task_id: str
    parent_task_id: str
    agent_id: str
    agent_type: str
    agent_profile_key: str
    delegation_depth: int
    objective: str
    authority: DelegationAuthority
    reason: str = ""
    schema_version: str = SCHEMA_VERSION


@dataclass(frozen=True)
class DelegatedTask:
    """Result of a successful delegation: spec + narrowed run context."""

    spec: ChildTaskSpec
    context: AgentTaskContext


# ------------------------------------------------------------------ engine


def _default_task_id(parent: AgentTaskContext, request: DelegationRequest) -> str:
    return f"{parent.task_id}--{request.child_agent_id}--{uuid.uuid4().hex[:12]}"


def _resource_fingerprint_form(record: Any) -> Any:
    """JSON-canonical mapping form of one authorized resource."""
    if hasattr(record, "model_dump"):
        return record.model_dump(mode="json")
    if isinstance(record, Mapping):
        return dict(record)
    raise TypeError(
        f"authorized_resources entry cannot be fingerprinted: "
        f"{type(record).__name__}")


def delegation_request_fingerprint(
    *,
    parent_task_id: str,
    parent_agent_id: str,
    child_task_id: str,
    child_agent_id: str,
    child_agent_type: str,
    agent_profile_key: str,
    objective: str,
    parameters: Mapping[str, Any],
    authorized_resources: Iterable[Any],
    capabilities: Iterable[str],
    tool_ids: Iterable[str],
    domains: Iterable[str],
    max_delegation_depth: int,
    max_child_agents: int,
    budget: Any,
    delegation_depth: int,
    reason: str,
    mission_id: str | None,
) -> str:
    """Canonical ``sha256:`` fingerprint of one delegation request.

    Covers every material field that defines the delegated work or its
    authority: both task identities, parent/child agent identity, the
    resolved profile binding, objective, parameters, authorized
    resources, the requested envelope (capabilities/tools/domains/
    delegation quotas/budget), the resulting delegation depth, the
    request reason (it feeds the objective fallback) and the mission
    the child is placed into. Transient values (timestamps, retry
    counters, runtime handles, secrets) are never inputs.

    Canonicalization reuses ``v5.execution.idempotency.canonical_json``
    (sorted mapping keys, sorted sets, recursive normalization) — the
    repository's established serialization — plus an explicit sort of
    the resource list, whose order is not semantically meaningful.
    ``None`` vs ``""`` vs ``{}`` stay distinct in the digest.
    """
    # Lazy import: v5.execution.__init__ pulls in the orchestrator which
    # imports v5.agents — a top-level import here would be circular.
    from ..execution.idempotency import canonical_json

    resources = sorted(
        (_resource_fingerprint_form(r) for r in authorized_resources),
        key=canonical_json,
    )
    doc = {
        "schema": REQUEST_FINGERPRINT_SCHEMA,
        "parent_task_id": str(parent_task_id),
        "parent_agent_id": str(parent_agent_id),
        "child_task_id": str(child_task_id),
        "child_agent_id": str(child_agent_id),
        "child_agent_type": str(child_agent_type),
        "agent_profile_key": str(agent_profile_key),
        "objective": str(objective),
        "parameters": dict(parameters or {}),
        "authorized_resources": resources,
        "capabilities": sorted(str(c) for c in capabilities),
        "tool_ids": sorted(str(t) for t in tool_ids),
        "domains": sorted(str(d) for d in domains),
        "max_delegation_depth": int(max_delegation_depth),
        "max_child_agents": int(max_child_agents),
        "budget": (
            budget.model_dump(mode="json")
            if hasattr(budget, "model_dump")
            else (dict(budget) if isinstance(budget, Mapping) else None)
        ),
        "delegation_depth": int(delegation_depth),
        "reason": str(reason or ""),
        "mission_id": mission_id,
    }
    digest = hashlib.sha256(
        canonical_json(doc).encode("utf-8")).hexdigest()
    return f"{FINGERPRINT_PREFIX}{digest}"


class DelegationEngine:
    """Runtime delegation: validate → narrow → record → emit.

    Parameters
    ----------
    catalog:
        ``CatalogService`` used to resolve ``child_agent_type`` to an
        ``AgentProfile``; the request envelope must fit inside both the
        parent's *remaining* authority and the child's declared profile.
    store:
        Optional ``DelegationStore``; defaults to
        ``InMemoryDelegationStore``.
    event_target:
        Target passed to ``v5.events.emit_event`` (sqlite path,
        ``sqlite3.Connection`` or ``PlatformDB``). ``None`` disables
        emission — the engine still works, events are simply skipped.
    actor:
        Actor mapping for emitted events; defaults to a ``v5`` service
        actor. Pass ``v5.events.user_actor(...)`` for user-initiated
        delegations.
    max_depth:
        Absolute ceiling on ``AgentTaskContext.delegation_depth`` for any
        created child (engine-wide, independent of per-authority depth
        quotas). ``None`` disables the engine-level cap.
    max_fanout:
        Optional ceiling on direct children per parent task,
        *independent* of the authority's ``max_child_agents`` quota.
    id_factory:
        ``Callable[[AgentTaskContext, DelegationRequest], str]`` minting
        the child ``task_id`` when the caller does not supply one.
    """

    def __init__(
        self,
        catalog: CatalogService,
        *,
        store: DelegationStore | None = None,
        event_target: Any = None,
        actor: Mapping[str, Any] | None = None,
        max_depth: int | None = 8,
        max_fanout: int | None = None,
        id_factory: Callable[[AgentTaskContext, DelegationRequest], str]
        | None = None,
    ) -> None:
        if not isinstance(catalog, CatalogService):
            raise TypeError("catalog must be a CatalogService")
        if max_depth is not None and (
            not isinstance(max_depth, int)
            or isinstance(max_depth, bool)
            or max_depth < 0
        ):
            raise ValueError("max_depth must be a non-negative int or None")
        if max_fanout is not None and (
            not isinstance(max_fanout, int)
            or isinstance(max_fanout, bool)
            or max_fanout < 0
        ):
            raise ValueError("max_fanout must be a non-negative int or None")
        self._catalog = catalog
        self._store = store if store is not None else InMemoryDelegationStore()
        self._event_target = event_target
        self._actor = dict(actor) if actor is not None else service_actor(
            "v5.agents.delegation"
        )
        self._max_depth = max_depth
        self._max_fanout = max_fanout
        self._id_factory = id_factory or _default_task_id

    # ------------------------------------------------------------ tree reads

    def node(self, task_id: str) -> DelegationNode | None:
        """Return the tree node for ``task_id`` (``None`` if unknown)."""
        record = self._store.get(str(task_id))
        return DelegationNode.from_record(record) if record is not None else None

    def children(self, task_id: str) -> tuple[DelegationNode, ...]:
        """Direct child nodes of ``task_id`` (empty if unknown/leaf)."""
        parent = self.node(task_id)
        if parent is None:
            return ()
        return tuple(
            node
            for cid in parent.children
            if (node := self.node(cid)) is not None
        )

    def ancestors(self, task_id: str) -> tuple[DelegationNode, ...]:
        """Ancestor chain of ``task_id``, nearest parent first.

        Walks ``parent_task_id`` links through the store; stops at the
        first missing link (an ancestor registered outside this engine's
        store is simply not visible).
        """
        chain: list[DelegationNode] = []
        seen: set[str] = set()
        node = self.node(task_id)
        while node is not None and node.parent_task_id is not None:
            if node.parent_task_id in seen:
                break  # defensive: never loop on corrupt parent links
            seen.add(node.parent_task_id)
            node = self.node(node.parent_task_id)
            if node is not None:
                chain.append(node)
        return tuple(chain)

    # ------------------------------------------------------------- mutate

    def register_task(
        self,
        task_id: str,
        *,
        agent_id: str,
        authority: DelegationAuthority,
        parent_task_id: str | None = None,
        delegation_depth: int = 0,
    ) -> DelegationNode:
        """Register a task node (typically a root task) in the tree.

        ``authority.agent_id`` must equal ``agent_id`` — the node's agent
        identity and its remaining-authority envelope are one binding.
        Re-registering an existing ``task_id`` raises
        ``DuplicateTaskError``.
        """
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        task_id = task_id.strip()
        if self.node(task_id) is not None:
            raise DuplicateTaskError(f"task already registered: {task_id!r}")
        if not isinstance(authority, DelegationAuthority):
            raise TypeError("authority must be a DelegationAuthority")
        if authority.agent_id != agent_id:
            raise ValueError(
                f"authority.agent_id {authority.agent_id!r} != agent_id "
                f"{agent_id!r}"
            )
        node = DelegationNode(
            task_id=task_id,
            parent_task_id=parent_task_id,
            agent_id=agent_id,
            agent_type=authority.agent_type,
            delegation_depth=delegation_depth,
            authority=authority,
        )
        self._store.put(node.to_record())
        return node

    # ------------------------------------------------------------ delegate

    def delegate(
        self,
        parent_context: AgentTaskContext,
        request: DelegationRequest,
        *,
        objective: str | None = None,
        child_task_id: str | None = None,
        authority: DelegationAuthority | None = None,
        authorized_resources: Iterable[ResourceRef] | None = None,
        parameters: Mapping[str, object] | None = None,
        mission_id: str | None = None,
    ) -> DelegatedTask:
        """Delegate ``parent_context``'s task to a child agent.

        Returns a :class:`DelegatedTask` (``ChildTaskSpec`` + narrowed
        ``AgentTaskContext``) on success. Raises ``DelegationDenied``
        (contract violations — privilege escalation, circular
        delegation, exhausted depth/fan-out/budget) or
        ``DelegationError`` (unknown parent, duplicate task id,
        unresolvable profile, resource-scope violation).

        ``authority`` may supply the parent's ``DelegationAuthority``
        when the parent task is not yet registered; the node is then
        auto-registered with ``parent_context.parent_task_id`` /
        ``delegation_depth`` as its place in the tree.

        ``mission_id`` is bound into the persisted request fingerprint
        (Plan 14 closeout): the same child id requested under a
        different mission is a conflicting request, not a retry.
        """
        if not isinstance(parent_context, AgentTaskContext):
            raise TypeError("parent_context must be an AgentTaskContext")
        if not isinstance(request, DelegationRequest):
            raise TypeError("request must be a DelegationRequest")

        parent_node = self.node(parent_context.task_id)
        if parent_node is None:
            if authority is None:
                raise UnknownParentTaskError(
                    f"parent task {parent_context.task_id!r} is not "
                    "registered; call register_task() or pass authority="
                )
            if not isinstance(authority, DelegationAuthority):
                raise TypeError("authority must be a DelegationAuthority")
            parent_node = self.register_task(
                parent_context.task_id,
                agent_id=authority.agent_id,
                authority=authority,
                parent_task_id=parent_context.parent_task_id,
                delegation_depth=parent_context.delegation_depth,
            )

        # Early duplicate gate (Plan 14 closeout): an explicit child id
        # that already exists is ALWAYS a duplicate — checked before
        # contract validation so an exact retry reconciles through the
        # bridge's fingerprint path even when the parent's remaining
        # budget/fan-out has since been consumed by the first child.
        if isinstance(child_task_id, str) and child_task_id.strip():
            cid = child_task_id.strip()
            if self.node(cid) is not None:
                raise DuplicateTaskError(
                    f"delegated task id already registered: {cid!r}"
                )

        try:
            return self._delegate(
                parent_context,
                parent_node,
                request,
                objective=objective,
                child_task_id=child_task_id,
                authorized_resources=authorized_resources,
                parameters=parameters,
                mission_id=mission_id,
            )
        except DelegationDenied as exc:
            self._emit(
                EVENT_DENIED,
                parent_context.task_id,
                request.child_agent_id,
                {
                    "parent_task_id": parent_context.task_id,
                    "child_agent_id": request.child_agent_id,
                    "child_agent_type": request.child_agent_type,
                    "delegation_depth": parent_context.delegation_depth + 1,
                    "reasons": list(exc.reasons),
                    "reason": request.reason or None,
                },
                correlation_id=parent_context.correlation_id,
            )
            raise

    def _delegate(
        self,
        parent_context: AgentTaskContext,
        parent_node: DelegationNode,
        request: DelegationRequest,
        *,
        objective: str | None,
        child_task_id: str | None,
        authorized_resources: Iterable[ResourceRef] | None,
        parameters: Mapping[str, object] | None,
        mission_id: str | None = None,
    ) -> DelegatedTask:
        reasons: list[str] = []

        # --- remaining parent authority: fan-out + budget consumption ---
        children = self.children(parent_node.task_id)
        remaining_children = (
            parent_node.authority.max_child_agents - len(children)
        )
        effective_authority = replace(
            parent_node.authority,
            max_child_agents=max(0, remaining_children),
            budget=self._remaining_budget(
                parent_node.authority.budget, children
            ),
        )

        # --- child profile resolution (catalog) ---
        profile = self._catalog.resolve(request.child_agent_type)
        reasons.extend(self._profile_violations(profile, request))

        # --- circular delegation: child agent must not be an ancestor ---
        ancestor_agent_ids = {parent_node.agent_id}
        ancestor_agent_ids.update(
            a.agent_id for a in self.ancestors(parent_node.task_id)
        )
        if request.child_agent_id in ancestor_agent_ids:
            reasons.append(
                f"circular delegation denied: agent "
                f"{request.child_agent_id!r} already appears in the "
                f"ancestor chain of task {parent_node.task_id!r}"
            )

        # --- engine-level caps ---
        child_depth = parent_context.delegation_depth + 1
        if self._max_depth is not None and child_depth > self._max_depth:
            reasons.append(
                f"delegation depth {child_depth} exceeds engine "
                f"max_depth {self._max_depth}"
            )
        if (
            self._max_fanout is not None
            and len(children) >= self._max_fanout
        ):
            reasons.append(
                f"parent task {parent_node.task_id!r} already has "
                f"{len(children)} children (engine max_fanout "
                f"{self._max_fanout})"
            )

        # --- contract validation against *remaining* parent authority ---
        child_authority: DelegationAuthority | None = None
        try:
            child_authority = validate_delegation(
                effective_authority, request
            )
        except DelegationDenied as exc:
            reasons.extend(exc.reasons)

        if reasons or child_authority is None:
            raise DelegationDenied(reasons)

        # --- resource scope: child may only receive parent's refs -----
        parent_resources = tuple(parent_context.authorized_resources)
        if authorized_resources is None:
            child_resources: tuple[ResourceRef, ...] = parent_resources
        else:
            requested = tuple(authorized_resources)
            for ref in requested:
                if not isinstance(ref, ResourceRef):
                    raise DelegationError(
                        "authorized_resources must contain ResourceRef items"
                    )
                if ref not in parent_resources:
                    raise DelegationDenied(
                        [
                            "child resource "
                            f"{ref.urn() if hasattr(ref, 'urn') else ref} "
                            "is outside the parent's authorized_resources"
                        ]
                    )
            child_resources = requested

        # --- mint ids / build narrowed context -------------------------
        new_task_id = (
            child_task_id.strip()
            if isinstance(child_task_id, str) and child_task_id.strip()
            else self._id_factory(parent_context, request)
        )
        if self.node(new_task_id) is not None:
            raise DuplicateTaskError(
                f"delegated task id already registered: {new_task_id!r}"
            )

        child_objective = (
            objective.strip()
            if isinstance(objective, str) and objective.strip()
            else (
                request.reason.strip()
                if request.reason.strip()
                else f"delegated task for {request.child_agent_id}"
            )
        )

        child_context = build_task_context(
            task_id=new_task_id,
            objective=child_objective,
            agent_profile_key=profile.profile_key,
            parent_task_id=parent_context.task_id,
            delegation_depth=child_depth,
            authorized_resources=child_resources,
            # Already ⊆ parent authority (validate_delegation) and ⊆ the
            # child profile (_profile_violations); the intersection is
            # belt-and-braces least privilege.
            permitted_tool_ids=(
                request.tool_ids & profile.tool_ids
            ),
            budget=request.budget,
            trace_id=parent_context.trace_id,
            correlation_id=parent_context.correlation_id,
            parameters=dict(parameters or {}),
        )

        # --- record the edge -------------------------------------------
        request_fp = self.request_fingerprint(
            parent_context,
            request,
            objective=objective,
            child_task_id=new_task_id,
            authorized_resources=authorized_resources,
            parameters=parameters,
            mission_id=mission_id,
        )
        child_node = DelegationNode(
            task_id=new_task_id,
            parent_task_id=parent_context.task_id,
            agent_id=request.child_agent_id,
            agent_type=request.child_agent_type,
            delegation_depth=child_depth,
            authority=child_authority,
            objective=child_objective,
            parameters=dict(parameters or {}),
            authorized_resources=tuple(child_resources),
            request_fingerprint=request_fp,
        )
        updated_parent = replace(
            parent_node, children=parent_node.children + (new_task_id,)
        )
        records = (child_node.to_record(), updated_parent.to_record())
        batch_put = getattr(self._store, "put_many", None)
        if callable(batch_put):
            # Built-in stores atomically persist both ends of the delegation edge.
            batch_put(records)
        else:
            # Retain compatibility with external stores implementing get/put/all.
            for record in records:
                self._store.put(record)

        self._emit(
            EVENT_GRANTED,
            new_task_id,
            request.child_agent_id,
            {
                "parent_task_id": parent_context.task_id,
                "child_task_id": new_task_id,
                "child_agent_id": request.child_agent_id,
                "child_agent_type": request.child_agent_type,
                "child_profile_key": profile.profile_key,
                "delegation_depth": child_depth,
                "reason": request.reason or None,
            },
            correlation_id=parent_context.correlation_id,
        )

        spec = ChildTaskSpec(
            child_task_id=new_task_id,
            parent_task_id=parent_context.task_id,
            agent_id=request.child_agent_id,
            agent_type=request.child_agent_type,
            agent_profile_key=profile.profile_key,
            delegation_depth=child_depth,
            objective=child_objective,
            authority=child_authority,
            reason=request.reason,
        )
        return DelegatedTask(spec=spec, context=child_context)

    # ------------------------------------------------------------ helpers

    def request_fingerprint(
        self,
        parent_context: AgentTaskContext,
        request: DelegationRequest,
        *,
        objective: str | None = None,
        child_task_id: str | None = None,
        authorized_resources: Iterable[ResourceRef] | None = None,
        parameters: Mapping[str, object] | None = None,
        mission_id: str | None = None,
    ) -> str:
        """Canonical fingerprint for a delegation request (Plan 14 WP-C).

        Resolves the same identity inputs ``_delegate`` uses — parent
        node agent identity, catalog profile binding, minted child id,
        objective fallback, resource inheritance rule — WITHOUT
        mutating the tree, so the bridge can compare a retry request
        against the fingerprint persisted on the stored node.

        ``child_task_id=None`` mints through ``id_factory`` (random for
        the default factory): the fingerprint then binds that minted
        id. Reconciliation is only meaningful for stable explicit ids.
        """
        parent_node = self.node(parent_context.task_id)
        if parent_node is None:
            raise UnknownParentTaskError(
                f"parent task {parent_context.task_id!r} is not "
                "registered; cannot establish request identity"
            )
        profile = self._catalog.resolve(request.child_agent_type)
        cid = (
            child_task_id.strip()
            if isinstance(child_task_id, str) and child_task_id.strip()
            else self._id_factory(parent_context, request)
        )
        child_objective = (
            objective.strip()
            if isinstance(objective, str) and objective.strip()
            else (
                request.reason.strip()
                if request.reason.strip()
                else f"delegated task for {request.child_agent_id}"
            )
        )
        child_resources = (
            tuple(parent_context.authorized_resources)
            if authorized_resources is None
            else tuple(authorized_resources)
        )
        child_depth = parent_context.delegation_depth + 1
        return delegation_request_fingerprint(
            parent_task_id=parent_context.task_id,
            parent_agent_id=parent_node.agent_id,
            child_task_id=cid,
            child_agent_id=request.child_agent_id,
            child_agent_type=request.child_agent_type,
            agent_profile_key=profile.profile_key,
            objective=child_objective,
            parameters=dict(parameters or {}),
            authorized_resources=child_resources,
            capabilities=request.capabilities,
            tool_ids=request.tool_ids,
            domains=request.domains,
            max_delegation_depth=request.max_delegation_depth,
            max_child_agents=request.max_child_agents,
            budget=request.budget,
            delegation_depth=child_depth,
            reason=request.reason,
            mission_id=mission_id,
        )

    @staticmethod
    def _profile_violations(
        profile: AgentProfile, request: DelegationRequest
    ) -> list[str]:
        """Request-vs-profile envelope check (delegation must fit the
        child agent *type*'s declared capabilities, not just the parent's)."""
        reasons: list[str] = []
        extra_caps = request.capabilities - profile.capabilities
        if extra_caps:
            reasons.append(
                f"child capabilities exceed profile {profile.profile_key}: "
                + ", ".join(sorted(extra_caps))
            )
        extra_tools = request.tool_ids - profile.tool_ids
        if extra_tools:
            reasons.append(
                f"child tools exceed profile {profile.profile_key}: "
                + ", ".join(sorted(extra_tools))
            )
        # Empty profile domains = domain-agnostic (profiles.py contract).
        if profile.domains:
            extra_domains = request.domains - profile.domains
            if extra_domains:
                reasons.append(
                    f"child domains exceed profile {profile.profile_key}: "
                    + ", ".join(sorted(extra_domains))
                )
        if request.max_delegation_depth > profile.max_delegation_depth:
            reasons.append(
                f"child delegation depth {request.max_delegation_depth} "
                f"exceeds profile {profile.profile_key} "
                f"{profile.max_delegation_depth}"
            )
        if request.max_child_agents > profile.max_child_agents:
            reasons.append(
                f"child max_child_agents {request.max_child_agents} "
                f"exceeds profile {profile.profile_key} "
                f"{profile.max_child_agents}"
            )
        return reasons

    @staticmethod
    def _remaining_budget(
        parent_budget: TaskBudget | None,
        children: Iterable[DelegationNode],
    ) -> TaskBudget | None:
        """Parent budget minus what already-created children consumed.

        Only meaningful when the parent budget is bounded; an unbounded
        parent budget stays unbounded. Under a bounded parent every
        stored child necessarily has all bounded dimensions set
        (``validate_delegation`` denied ``None`` dimensions at creation),
        so per-field subtraction is exact.
        """
        if parent_budget is None:
            return None
        spent = {name: 0.0 for name in _BUDGET_FIELDS}
        children = tuple(children)
        for child in children:
            child_budget = child.authority.budget
            for name in _BUDGET_FIELDS:
                parent_val = getattr(parent_budget, name)
                if parent_val is None:
                    continue
                child_val = (
                    getattr(child_budget, name)
                    if child_budget is not None
                    else None
                )
                if child_val is not None:
                    spent[name] += float(child_val)
        remaining = {
            name: (
                None
                if getattr(parent_budget, name) is None
                else getattr(parent_budget, name) - spent[name]
            )
            for name in _BUDGET_FIELDS
        }
        return TaskBudget(**remaining)

    def _emit(
        self,
        event_type: str,
        object_id: str,
        agent_id: str,
        payload: Mapping[str, Any],
        *,
        correlation_id: str | None,
    ) -> str | None:
        if self._event_target is None:
            return None
        return emit_event(
            self._event_target,
            event_type=event_type,
            object_type=OBJECT_TYPE,
            object_id=object_id,
            actor=self._actor,
            payload=dict(payload),
            correlation_id=correlation_id,
        )


__all__ = [
    "FINGERPRINT_PREFIX",
    "REQUEST_FINGERPRINT_SCHEMA",
    "SCHEMA_VERSION",
    "ChildTaskSpec",
    "DelegatedTask",
    "DelegationEngine",
    "DelegationError",
    "DelegationNode",
    "DelegationStore",
    "DuplicateTaskError",
    "EVENT_DENIED",
    "EVENT_GRANTED",
    "InMemoryDelegationStore",
    "OBJECT_TYPE",
    "UnknownParentTaskError",
    "delegation_request_fingerprint",
]
