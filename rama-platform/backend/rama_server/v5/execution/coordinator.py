"""Execution coordinator — plan-only facade over task graphs.

This module defines the *contract* layer for V5 mission execution:

- :class:`MissionContext` — who/what/where a mission run executes under.
- :class:`TaskSubmission` — one validated, fingerprinted dispatch unit.
- :class:`JobRuntimePort` / :class:`ResearchMissionPort` — :class:`Protocol`
  ports the real runtimes will implement later. NOTHING here calls them;
  this package is pure (no DB, no queue, no service imports).
- :class:`ExecutionCoordinator.plan` — validates a :class:`GraphPlan` and
  produces an ordered :class:`DispatchPlan` of :class:`DispatchEntry` items
  grouped by deterministic level. It performs zero runtime calls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from collections.abc import Iterable

from .graph import GraphPlan, TaskNode, validate_graph
from .idempotency import request_fingerprint
from .policy import ExecutionLimits, RetryPolicy

SCHEMA_VERSION = "v5.coordinator/1"


@dataclass(frozen=True)
class MissionContext:
    """Execution context binding a graph plan to mission/run/scope/actor."""
    mission_id: str
    run_id: str
    scope: str
    actor: str = "system"
    trace_id: str = ""
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    limits: ExecutionLimits = field(default_factory=ExecutionLimits)

    def __post_init__(self) -> None:
        for name in ("mission_id", "run_id", "scope"):
            if not getattr(self, name):
                raise ValueError(f"MissionContext.{name} must be non-empty")

    def fingerprint_for(self, node: TaskNode) -> str:
        """Scope-bound idempotency fingerprint for ``node``'s dispatch."""
        return request_fingerprint(self.scope, {
            "mission_id": self.mission_id,
            "task_id": node.id,
            "kind": node.kind,
            "payload": node.payload,
        })


@dataclass(frozen=True)
class TaskSubmission:
    """One dispatch-ready task: node + context + fingerprint + policy."""
    node: TaskNode
    mission_id: str
    run_id: str
    scope: str
    fingerprint: str
    idempotent: bool
    max_attempts: int
    actor: Any = None
    trace_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "run_id": self.run_id,
            "scope": self.scope,
            "task_id": self.node.id,
            "kind": self.node.kind,
            "fingerprint": self.fingerprint,
            "idempotent": self.idempotent,
            "max_attempts": self.max_attempts,
            "trace_id": self.trace_id,
        }


@dataclass(frozen=True)
class DispatchEntry:
    """One scheduled dispatch inside a :class:`DispatchPlan`."""
    level: int
    task_id: str
    fingerprint: str
    idempotent: bool
    max_attempts: int
    dependencies: tuple[str, ...]


@dataclass(frozen=True)
class DispatchPlan:
    """Ordered, validated dispatch schedule for one mission run.

    ``entries`` are sorted by ``(level, plan order)`` — deterministic for a
    given graph + context. ``ready`` gives per-level task-id tuples for
    callers that dispatch level-by-level.
    """
    mission_id: str
    run_id: str
    scope: str
    entries: tuple[DispatchEntry, ...]
    schema_version: str = SCHEMA_VERSION

    def ready(self, completed: Iterable[str] = ()) -> tuple[str, ...]:
        """Task ids currently dispatchable given ``completed`` ids."""
        done = set(completed)
        ready: list[str] = []
        for entry in self.entries:
            if entry.task_id in done:
                continue
            if all(dep in done for dep in entry.dependencies):
                ready.append(entry.task_id)
        return tuple(ready)

    def submission_for(self, context: MissionContext,
                       graph: GraphPlan, task_id: str) -> TaskSubmission:
        """Materialize a :class:`TaskSubmission` for a planned task."""
        node = graph.node(task_id)
        return TaskSubmission(
            node=node,
            mission_id=context.mission_id,
            run_id=context.run_id,
            scope=context.scope,
            fingerprint=context.fingerprint_for(node),
            idempotent=node.idempotent,
            max_attempts=context.limits.effective_max_attempts(
                context.retry_policy),
            actor=context.actor,
            trace_id=context.trace_id,
        )


# ------------------------------------------------------------------ ports

@runtime_checkable
class JobRuntimePort(Protocol):
    """Port to the durable job runtime (implemented elsewhere, NOT here).

    Contract expected of adapters: submit is idempotent on
    ``submission.fingerprint``; ``cancel`` is cooperative.
    """
    def submit(self, submission: TaskSubmission) -> str:
        """Enqueue ``submission``; return the runtime job/run id."""
        ...

    def status(self, job_id: str) -> dict[str, Any]:
        """Return normalized job status dict."""
        ...

    def cancel(self, job_id: str) -> bool:
        """Request cooperative cancellation; True if accepted."""
        ...


@runtime_checkable
class ResearchMissionPort(Protocol):
    """Port to the research-mission service (implemented elsewhere)."""
    def create_mission(self, context: MissionContext,
                       plan: DispatchPlan) -> str:
        """Persist the mission shell; return mission id."""
        ...

    def attach_plan(self, mission_id: str, plan: DispatchPlan) -> None:
        """Attach the validated dispatch plan to a mission."""
        ...


# ------------------------------------------------------------- coordinator

class ExecutionCoordinator:
    """Plan-only facade: graph validation -> ordered dispatch plan.

    Performs NO runtime calls — it never touches JobRuntimePort or
    ResearchMissionPort. Real dispatch happens in a later wave behind these
    ports.
    """

    def __init__(self, *, runtime: JobRuntimePort | None = None,
                 missions: ResearchMissionPort | None = None) -> None:
        # Ports are accepted for wiring symmetry but unused by plan().
        self._runtime = runtime
        self._missions = missions

    def plan(self, nodes: Iterable[TaskNode],
             context: MissionContext) -> tuple[GraphPlan, DispatchPlan]:
        """Validate ``nodes`` and build the deterministic dispatch plan.

        Raises :class:`graph.GraphValidationError` on structural problems and
        ``ValueError`` if the mission exceeds ``context.limits.max_tasks``.
        """
        graph = validate_graph(nodes)
        context.limits.validate_task_count(len(graph.nodes))

        max_attempts = context.limits.effective_max_attempts(
            context.retry_policy)
        entries = tuple(
            DispatchEntry(
                level=graph.levels[node.id],
                task_id=node.id,
                fingerprint=context.fingerprint_for(node),
                idempotent=node.idempotent,
                max_attempts=max_attempts,
                dependencies=node.dependencies,
            )
            for node in graph.nodes
        )
        # Deterministic order: level asc, then graph insertion order.
        order = {n.id: i for i, n in enumerate(graph.nodes)}
        entries = tuple(sorted(entries, key=lambda e: (e.level, order[e.task_id])))
        plan = DispatchPlan(
            mission_id=context.mission_id,
            run_id=context.run_id,
            scope=context.scope,
            entries=entries,
        )
        return graph, plan
