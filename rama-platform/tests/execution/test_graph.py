"""Graph plan validation + level/ready-task semantics."""
from __future__ import annotations

import pytest

from rama_server.v5.execution import (
    GraphValidationError,
    TaskNode,
    validate_graph,
)


def _nodes():
    return [
        TaskNode(id="a"),
        TaskNode(id="b", dependencies=("a",)),
        TaskNode(id="c", dependencies=("a",)),
        TaskNode(id="d", dependencies=("b", "c")),
    ]


def test_valid_graph_levels_and_order():
    plan = validate_graph(_nodes())
    assert plan.levels == {"a": 0, "b": 1, "c": 1, "d": 2}
    # deterministic: level asc, insertion order within a level
    assert plan.ordered_tasks() == ("a", "b", "c", "d")


def test_levels_independent_of_input_order():
    nodes = list(reversed(_nodes()))
    plan = validate_graph(nodes)
    assert plan.levels == {"a": 0, "b": 1, "c": 1, "d": 2}


def test_duplicate_ids_rejected():
    with pytest.raises(GraphValidationError, match="duplicate task id"):
        validate_graph([TaskNode(id="x"), TaskNode(id="x")])


def test_self_dependency_rejected():
    with pytest.raises(GraphValidationError, match="depends on itself"):
        validate_graph([TaskNode(id="x", dependencies=("x",))])


def test_unknown_dependency_rejected():
    with pytest.raises(GraphValidationError, match="unknown task 'ghost'"):
        validate_graph([TaskNode(id="x", dependencies=("ghost",))])


def test_direct_cycle_rejected():
    with pytest.raises(GraphValidationError, match="cycle"):
        validate_graph([
            TaskNode(id="a", dependencies=("b",)),
            TaskNode(id="b", dependencies=("a",)),
        ])


def test_transitive_cycle_rejected():
    with pytest.raises(GraphValidationError, match="cycle"):
        validate_graph([
            TaskNode(id="a", dependencies=("e",)),
            TaskNode(id="b", dependencies=("a",)),
            TaskNode(id="c", dependencies=("b",)),
            TaskNode(id="d", dependencies=("c",)),
            TaskNode(id="e", dependencies=("d",)),
        ])


def test_empty_graph_rejected():
    with pytest.raises(GraphValidationError, match="at least one node"):
        validate_graph([])


def test_duplicate_dependency_entry_rejected():
    with pytest.raises(GraphValidationError, match="more than once"):
        validate_graph([
            TaskNode(id="a"),
            TaskNode(id="b", dependencies=("a", "a")),
        ])


def test_ready_tasks_progression():
    plan = validate_graph(_nodes())
    assert plan.ready_tasks(()) == ("a",)
    assert plan.ready_tasks(("a",)) == ("b", "c")
    assert plan.ready_tasks(("a", "b", "c")) == ("d",)
    assert plan.ready_tasks(("a", "b", "c", "d")) == ()


def test_ready_tasks_deterministic_and_excludes_completed():
    plan = validate_graph(_nodes())
    assert plan.ready_tasks(("a",)) == plan.ready_tasks(["a"])
    assert plan.ready_tasks(("a", "b")) == ("c",)
