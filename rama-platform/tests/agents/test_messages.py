"""Inter-agent message contract + InMemoryMessageBus tests (WP-09)."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from rama_server.v5.agents.messages import (
    SCHEMA_VERSION,
    AgentMessage,
    AuthorizationContext,
    CrossMissionDeliveryError,
    InMemoryMessageBus,
    MAX_PAYLOAD_BYTES,
    MessageKind,
    MessageValidationError,
    UnregisteredAgentError,
    validate_message,
)
from rama_server.v5.contracts import ResourceScope, Visibility


def _scope(owner="u1"):
    return ResourceScope(owner_id=owner, visibility=Visibility.PRIVATE)


def _auth(**kw):
    return AuthorizationContext(scope=_scope(**kw))


def _msg(kind=MessageKind.PROGRESS, **over):
    base = dict(
        kind=kind,
        from_agent_id="agent-a",
        to_agent_id="agent-b",
        mission_id="mission-1",
        task_id="task-1",
        trace_id="trace-1",
        payload={"pct": 50},
        authorization=_auth(),
    )
    base.update(over)
    return AgentMessage(**base)


# ------------------------------------------------------------- validation


def test_schema_version_constant():
    assert SCHEMA_VERSION == "v5.agent_message/1"
    assert _msg().schema_version == SCHEMA_VERSION


@pytest.mark.parametrize(
    "kind",
    [k for k in MessageKind],
)
def test_all_kinds_validate(kind):
    kw = {}
    if kind == MessageKind.CAPABILITY_DISCOVERY:
        kw["task_id"] = None
        kw["payload"] = {}
    if kind == MessageKind.RESULT_HANDOFF:
        kw["payload_schema"] = "v5.handoff/1"
    if kind == MessageKind.APPROVAL_REQUEST:
        kw["payload"] = {"approval_kind": "tool_use"}
    msg = _msg(kind=kind, **kw)
    assert validate_message(msg) is msg


def test_validate_accepts_raw_mapping():
    raw = _msg().model_dump(mode="json")
    out = validate_message(raw)
    assert isinstance(out, AgentMessage)
    assert out.message_id == raw["message_id"]


def test_self_message_rejected():
    with pytest.raises(MessageValidationError, match="differ"):
        validate_message(_msg(to_agent_id="agent-a"))


def test_task_scoped_kinds_require_task_id():
    for kind in (
        MessageKind.TASK_ASSIGNMENT,
        MessageKind.ACCEPTANCE,
        MessageKind.PROGRESS,
        MessageKind.CLARIFICATION,
        MessageKind.RESULT_HANDOFF,
        MessageKind.FAILURE,
        MessageKind.CANCEL,
        MessageKind.ESCALATION,
        MessageKind.APPROVAL_REQUEST,
    ):
        with pytest.raises(MessageValidationError, match="task_id"):
            validate_message(_msg(kind=kind, task_id=None))


def test_capability_discovery_allows_missing_task_id():
    msg = _msg(kind=MessageKind.CAPABILITY_DISCOVERY, task_id=None, payload={})
    assert validate_message(msg).kind == MessageKind.CAPABILITY_DISCOVERY


def test_result_handoff_requires_payload_and_schema():
    with pytest.raises(MessageValidationError, match="non-empty payload"):
        validate_message(
            _msg(kind=MessageKind.RESULT_HANDOFF, payload={}, payload_schema="v5.handoff/1")
        )
    with pytest.raises(MessageValidationError, match="payload_schema"):
        validate_message(
            _msg(kind=MessageKind.RESULT_HANDOFF, payload={"ok": True})
        )


def test_approval_request_requires_payload():
    with pytest.raises(MessageValidationError, match="non-empty payload"):
        validate_message(_msg(kind=MessageKind.APPROVAL_REQUEST, payload={}))


def test_payload_size_cap():
    big = {"blob": "x" * (MAX_PAYLOAD_BYTES + 1)}
    with pytest.raises(MessageValidationError, match="cap"):
        validate_message(_msg(payload=big))


def test_scope_required():
    # ResourceScope with no identity at all is rejected.
    empty_scope = ResourceScope()
    auth = AuthorizationContext(scope=empty_scope)
    with pytest.raises(MessageValidationError, match="scope"):
        validate_message(_msg(authorization=auth))


def test_malformed_mapping_rejected():
    with pytest.raises(MessageValidationError):
        validate_message({"kind": "not_a_kind"})
    with pytest.raises(MessageValidationError):
        validate_message("not a message")
    with pytest.raises(ValidationError):
        # pydantic-level structural failure still surfaces as ValidationError
        # when constructing directly
        AgentMessage(kind="bogus", from_agent_id="a", to_agent_id="b",
                     mission_id="m", authorization=_auth())


def test_correlation_fields_carried():
    msg = _msg(parent_task_id="task-parent", mission_id="mission-9")
    assert msg.parent_task_id == "task-parent"
    assert msg.mission_id == "mission-9"
    assert msg.trace_id == "trace-1"


# ------------------------------------------------------------------- bus


def _bus():
    bus = InMemoryMessageBus()
    bus.register_agent("agent-a", "mission-1")
    bus.register_agent("agent-b", "mission-1")
    bus.register_agent("agent-c", "mission-2")
    return bus


def test_send_delivers_to_registered_recipient_same_mission():
    bus = _bus()
    msg = _msg()
    receipt = bus.send(msg)
    assert receipt.message_id == msg.message_id
    assert receipt.duplicate is False
    got = bus.poll("agent-b", "mission-1")
    assert [m.message_id for m in got] == [msg.message_id]
    assert bus.poll("agent-b", "mission-1") == []


def test_sender_must_be_registered_in_mission():
    bus = _bus()
    with pytest.raises(UnregisteredAgentError):
        bus.send(_msg(from_agent_id="agent-ghost"))


def test_unregistered_recipient_denied():
    bus = _bus()
    with pytest.raises(UnregisteredAgentError):
        bus.send(_msg(to_agent_id="agent-ghost"))


def test_cross_mission_delivery_denied():
    bus = _bus()
    # agent-c IS registered — but in mission-2, not mission-1.
    with pytest.raises(CrossMissionDeliveryError):
        bus.send(_msg(to_agent_id="agent-c", mission_id="mission-1"))
    assert bus.poll("agent-c", "mission-2") == []


def test_message_stays_in_own_mission_queue():
    bus = _bus()
    bus.register_agent("agent-d", "mission-2")
    bus.send(_msg(mission_id="mission-2", from_agent_id="agent-c",
                  to_agent_id="agent-d", message_id="msg-x2"))
    assert len(bus.poll("agent-d", "mission-2")) == 1
    # Nothing leaked into mission-1 queues.
    assert bus.poll("agent-b", "mission-1") == []


def test_dedup_by_message_id():
    bus = _bus()
    msg = _msg(message_id="msg-dup")
    r1 = bus.send(msg)
    r2 = bus.send(msg)
    assert r1.duplicate is False
    assert r2.duplicate is True
    assert r2.message_id == "msg-dup"
    # Only one copy in the queue.
    assert len(bus.poll("agent-b", "mission-1")) == 1


def test_receipts_scoped_by_mission():
    bus = _bus()
    bus.send(_msg(message_id="m1"))
    bus.register_agent("agent-d", "mission-2")
    bus.send(_msg(message_id="m2", mission_id="mission-2",
                  from_agent_id="agent-c", to_agent_id="agent-d"))
    bus.send(_msg(message_id="m3", mission_id="mission-2",
                  from_agent_id="agent-c", to_agent_id="agent-d"))
    assert {r.message_id for r in bus.receipts("mission-1")} == {"m1"}
    assert {r.message_id for r in bus.receipts()} == {"m1", "m2", "m3"}


def test_poll_unregistered_agent_denied():
    bus = _bus()
    with pytest.raises(UnregisteredAgentError):
        bus.poll("agent-ghost", "mission-1")


def test_fifo_ordering():
    bus = _bus()
    for i in range(3):
        bus.send(_msg(message_id=f"fifo-{i}", payload={"i": i}))
    got = bus.poll("agent-b", "mission-1")
    assert [m.message_id for m in got] == ["fifo-0", "fifo-1", "fifo-2"]
