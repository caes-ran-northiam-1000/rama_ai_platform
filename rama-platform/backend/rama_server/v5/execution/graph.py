"""Task dependency graph for V5 mission execution — pure, no I/O.

A :class:`GraphPlan` is an ordered, validated set of :class:`TaskNode`s. The
validator enforces the structural contract every downstream executor relies
on: unique task ids, existing non-self dependencies, and acyclicity.
:func:`GraphPlan.levels` assigns each node a deterministic topological level
(``0`` for dependency-free roots, ``1 + max(dep levels)`` otherwise) so
dispatchers can schedule breadth-first without re-deriving ordering.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable

SCHEMA_VERSION = "v5.graph/1"


class GraphValidationError(ValueError):
    """Raised when a task graph violates the structural contract."""


@dataclass(frozen=True)
class TaskNode:
    """One executable unit inside a mission graph.

    ``id`` is the caller-assigned stable task id (unique within the plan).
    ``dependencies`` lists ids of tasks that must complete first.
    ``idempotent`` marks whether re-dispatch after an ambiguous failure is
    safe — the retry policy refuses non-idempotent tasks on transient errors.
    ``kind``/``payload`` are opaque to the planner; executors interpret them.
    """
    id: str
    dependencies: tuple[str, ...] = ()
    kind: str = "task"
    payload: dict[str, Any] = field(default_factory=dict)
    idempotent: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphPlan:
    """Validated, level-ordered view over a set of :class:`TaskNode`s.

    Construct via :func:`build_plan` (or :func:`validate_graph`) — the raw
    constructor does not validate. ``nodes`` preserves caller insertion order;
    ``levels`` maps task id -> integer level, computed deterministically.
    """
    nodes: tuple[TaskNode, ...]
    levels: dict[str, int]
    schema_version: str = SCHEMA_VERSION

    def node(self, task_id: str) -> TaskNode:
        for node in self.nodes:
            if node.id == task_id:
                return node
        raise KeyError(task_id)

    def ready_tasks(self, completed: Iterable[str] = ()) -> tuple[str, ...]:
        """Ids of tasks whose dependencies are all in ``completed``.

        Returned in plan order (insertion order filtered by level) so callers
        get a deterministic dispatch sequence. Tasks already completed are
        excluded.
        """
        done = set(completed)
        out: list[str] = []
        for node in sorted(self.nodes, key=lambda n: (self.levels[n.id], self.nodes.index(n))):
            if node.id in done:
                continue
            if all(dep in done for dep in node.dependencies):
                out.append(node.id)
        return tuple(out)

    def ordered_tasks(self) -> tuple[str, ...]:
        """All task ids in deterministic dispatch order (level, then insertion)."""
        return tuple(
            n.id for n in sorted(self.nodes, key=lambda n: (self.levels[n.id], self.nodes.index(n)))
        )


def _check_structure(nodes: tuple[TaskNode, ...]) -> dict[str, TaskNode]:
    by_id: dict[str, TaskNode] = {}
    for node in nodes:
        if not node.id:
            raise GraphValidationError("task node id must be a non-empty string")
        if node.id in by_id:
            raise GraphValidationError(f"duplicate task id '{node.id}'")
        by_id[node.id] = node

    for node in nodes:
        for dep in node.dependencies:
            if dep == node.id:
                raise GraphValidationError(f"task '{node.id}' depends on itself")
            if dep not in by_id:
                raise GraphValidationError(
                    f"task '{node.id}' depends on unknown task '{dep}'")
        if len(set(node.dependencies)) != len(node.dependencies):
            raise GraphValidationError(
                f"task '{node.id}' lists a dependency more than once")
    return by_id


def _assign_levels(by_id: dict[str, TaskNode]) -> dict[str, int]:
    """Kahn-style level assignment; raises on cycles.

    Level = longest dependency chain depth. Deterministic because iteration
    follows insertion order of ``by_id``.
    """
    levels: dict[str, int] = {}
    remaining = dict(by_id)
    # Repeatedly promote nodes whose deps are all leveled. Nodes left over
    # after a full pass with no progress are inside (or downstream of) a cycle.
    while remaining:
        progressed = False
        for task_id in list(remaining):
            node = remaining[task_id]
            if all(dep in levels for dep in node.dependencies):
                levels[task_id] = (
                    0 if not node.dependencies
                    else 1 + max(levels[dep] for dep in node.dependencies)
                )
                del remaining[task_id]
                progressed = True
        if not progressed:
            stuck = sorted(remaining)
            raise GraphValidationError(
                f"task graph contains a dependency cycle involving: {stuck}")
    return levels


def validate_graph(nodes: Iterable[TaskNode]) -> GraphPlan:
    """Validate ``nodes`` and return an immutable :class:`GraphPlan`.

    Raises :class:`GraphValidationError` on: empty/blank ids, duplicate ids,
    self-dependencies, dependencies on unknown tasks, duplicate dependency
    entries, or any cycle (direct or transitive).
    """
    node_tuple = tuple(nodes)
    if not node_tuple:
        raise GraphValidationError("task graph must contain at least one node")
    by_id = _check_structure(node_tuple)
    levels = _assign_levels(by_id)
    return GraphPlan(nodes=node_tuple, levels=levels)


def build_plan(nodes: Iterable[TaskNode]) -> GraphPlan:
    """Alias for :func:`validate_graph` — builds a validated plan."""
    return validate_graph(nodes)
