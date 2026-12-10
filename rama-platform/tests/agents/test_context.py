"""Agent task context tests — least-privilege packaging guarantees."""
from __future__ import annotations

import pytest

from rama_server.v5.agents.context import AgentTaskContext, build_task_context
from rama_server.v5.contracts import ResourceRef, ResourceScope, TaskBudget


def doc_ref(doc_id: str = "doc-1") -> ResourceRef:
    return ResourceRef(
        type="document", id=doc_id, scope=ResourceScope(owner_id="u1")
    )


def test_minimal_context():
    ctx = build_task_context(task_id="t1", objective="summarize doc")
    assert ctx.task_id == "t1"
    assert ctx.authorized_resources == ()
    assert ctx.permitted_tool_ids == frozenset()
    assert ctx.delegation_depth == 0
    assert ctx.parent_task_id is None


def test_full_context_package():
    ctx = build_task_context(
        task_id="t2",
        objective="extract claims",
        agent_profile_key="researcher@1.0.0",
        parent_task_id="t1",
        delegation_depth=1,
        authorized_resources=[doc_ref()],
        permitted_tool_ids=["search", "read_doc"],
        budget=TaskBudget(max_steps=10),
        trace_id="trace-9",
        correlation_id="corr-9",
        parameters={"locale": "en", "max_pages": 3},
    )
    assert ctx.authorized_resources[0].id == "doc-1"
    assert ctx.permitted_tool_ids == frozenset({"search", "read_doc"})
    assert ctx.parameters["locale"] == "en"


def test_parameters_reject_secrets():
    for key in ("api_key", "auth_token", "password", "secret_sauce",
                "client_secret", "private_key"):
        with pytest.raises(ValueError, match="forbidden"):
            build_task_context(
                task_id="t", objective="o", parameters={key: "x"}
            )


def test_parameters_reject_conversation_history():
    for key in ("messages", "history", "conversation", "chat_history",
                "transcript", "message_history"):
        with pytest.raises(ValueError, match="forbidden"):
            build_task_context(
                task_id="t", objective="o", parameters={key: []}
            )


def test_parameters_allow_neutral_keys():
    ctx = build_task_context(
        task_id="t", objective="o",
        parameters={"style": "concise", "include_tables": True},
    )
    assert ctx.parameters["style"] == "concise"


def test_objective_and_task_id_required():
    with pytest.raises(ValueError):
        build_task_context(task_id=" ", objective="o")
    with pytest.raises(ValueError):
        build_task_context(task_id="t", objective="")


def test_resources_must_be_resource_refs():
    with pytest.raises(ValueError):
        AgentTaskContext(
            task_id="t", objective="o",
            authorized_resources=("doc-1",),  # type: ignore[arg-type]
        )


def test_delegation_depth_non_negative():
    with pytest.raises(ValueError):
        build_task_context(task_id="t", objective="o", delegation_depth=-1)


def test_budget_type_checked():
    with pytest.raises(ValueError):
        AgentTaskContext(task_id="t", objective="o", budget={"max_steps": 1})  # type: ignore[arg-type]


def test_context_is_frozen():
    ctx = build_task_context(task_id="t", objective="o")
    with pytest.raises(Exception):
        ctx.objective = "changed"  # type: ignore[misc]
