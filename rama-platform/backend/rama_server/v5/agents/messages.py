"""Inter-agent message contracts — typed, scoped, mission-bound messaging.

Agents never talk over an unrestricted channel. Every message is an
``AgentMessage`` (``v5.agent_message/1``) carrying:

- **kind** — the closed ``MessageKind`` enum (task assignment, acceptance,
  progress, clarification, result handoff, failure, cancel, escalation,
  approval request, capability discovery);
- **authenticated endpoints** — ``from_agent_id`` / ``to_agent_id`` are
  verified by the bus against its agent registry at send time;
- **correlation spine** — ``mission_id`` (required — the bus is
  per-mission), ``task_id``, optional ``parent_task_id``, ``trace_id``;
- **payload + schema-ref** — a bounded JSON ``payload`` plus an optional
  ``payload_schema`` string naming the payload contract version;
- **authorization context** — the ``AuthorizationContext`` snapshot
  (``ResourceScope`` + capability names) under which the sender acted.
  The bus does NOT re-authorize; it records the claim for audit and
  enforces only mission membership + recipient registration.

``validate_message`` performs the *semantic* contract checks that
pydantic field validation cannot express: sender != recipient,
per-kind required fields, payload size cap, scope present.

``InMemoryMessageBus`` is the reference bus: per-mission queues,
delivery receipts and dedup by ``message_id``. A message is delivered
ONLY to a recipient registered under the SAME ``mission_id`` — there is
no cross-mission or unregistered-recipient path. Persistence is
process-local by design; a durable bus can implement the same
``MessageBus`` protocol later without touching contracts.
"""
from __future__ import annotations

import json
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, UTC
from enum import Enum
from typing import Any, Protocol
from collections.abc import Mapping

from pydantic import BaseModel, Field, field_validator

from ..contracts import ResourceScope

SCHEMA_VERSION = "v5.agent_message/1"

# Serialized-JSON ceiling for ``payload``. Messages are control-plane
# envelopes — large artifacts travel as ResourceRefs, not inline payloads.
MAX_PAYLOAD_BYTES = 64 * 1024


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_message_id() -> str:
    return f"msg-{uuid.uuid4().hex}"


class MessageKind(str, Enum):
    """Closed set of inter-agent message kinds."""

    TASK_ASSIGNMENT = "task_assignment"
    ACCEPTANCE = "acceptance"
    PROGRESS = "progress"
    CLARIFICATION = "clarification"
    RESULT_HANDOFF = "result_handoff"
    FAILURE = "failure"
    CANCEL = "cancel"
    ESCALATION = "escalation"
    APPROVAL_REQUEST = "approval_request"
    CAPABILITY_DISCOVERY = "capability_discovery"


class MessageValidationError(ValueError):
    """Raised when an AgentMessage violates the message contract."""


class MessageBusError(Exception):
    """Base class for bus failures."""


class UnregisteredAgentError(MessageBusError):
    """Raised when an agent_id is not registered with the bus."""


class CrossMissionDeliveryError(MessageBusError):
    """Raised when delivery would cross a mission boundary."""


class AuthorizationContext(BaseModel):
    """Authorization snapshot carried by the message.

    ``scope`` is REQUIRED — a message without an owning scope cannot be
    routed or audited. ``capabilities`` lists the capability names the
    sender held at send time (a snapshot, not a live grant).
    """

    scope: ResourceScope
    capabilities: list[str] = Field(default_factory=list)
    policy_version: str | None = None

    @field_validator("capabilities")
    @classmethod
    def _capability_names(cls, value: list[str]) -> list[str]:
        cleaned = [str(c).strip() for c in value if str(c).strip()]
        return cleaned


class AgentMessage(BaseModel):
    """One inter-agent message (schema ``v5.agent_message/1``)."""

    message_id: str = Field(default_factory=_new_message_id)
    kind: MessageKind
    from_agent_id: str
    to_agent_id: str
    mission_id: str
    task_id: str | None = None
    parent_task_id: str | None = None
    trace_id: str | None = None
    timestamp: datetime = Field(default_factory=_utcnow)
    payload: dict[str, Any] = Field(default_factory=dict)
    payload_schema: str | None = None
    authorization: AuthorizationContext
    schema_version: str = SCHEMA_VERSION

    @field_validator("message_id", "from_agent_id", "to_agent_id", "mission_id")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a non-empty string")
        return value.strip()

    @field_validator("task_id", "parent_task_id", "trace_id", "payload_schema")
    @classmethod
    def _optional_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


# Per-kind required fields beyond the always-required identity fields.
# ``task_id`` is required for every kind except CAPABILITY_DISCOVERY,
# which is a mission-scoped probe that may precede task creation.
_TASK_SCOPED_KINDS = frozenset(
    {
        MessageKind.TASK_ASSIGNMENT,
        MessageKind.ACCEPTANCE,
        MessageKind.PROGRESS,
        MessageKind.CLARIFICATION,
        MessageKind.RESULT_HANDOFF,
        MessageKind.FAILURE,
        MessageKind.CANCEL,
        MessageKind.ESCALATION,
        MessageKind.APPROVAL_REQUEST,
    }
)

# Kinds that MUST carry a non-empty payload.
_PAYLOAD_REQUIRED_KINDS = frozenset(
    {MessageKind.RESULT_HANDOFF, MessageKind.APPROVAL_REQUEST}
)


def _payload_size(payload: Mapping[str, Any]) -> int:
    try:
        return len(json.dumps(payload, default=str).encode("utf-8"))
    except (TypeError, ValueError):
        # Unserializable payloads are rejected by size check too — treat
        # as oversized rather than letting them reach the bus.
        return MAX_PAYLOAD_BYTES + 1


def validate_message(message: AgentMessage | Mapping[str, Any]) -> AgentMessage:
    """Validate an AgentMessage against the full message contract.

    Accepts an ``AgentMessage`` or a raw mapping (coerced via pydantic).
    Returns the validated ``AgentMessage``. Raises
    ``MessageValidationError`` on any contract violation.
    """
    if isinstance(message, AgentMessage):
        msg = message
    elif isinstance(message, Mapping):
        try:
            msg = AgentMessage(**dict(message))
        except Exception as exc:  # pydantic ValidationError et al.
            raise MessageValidationError(f"malformed agent message: {exc}") from exc
    else:
        raise MessageValidationError(
            f"message must be an AgentMessage or mapping, got {type(message)}"
        )

    if msg.from_agent_id == msg.to_agent_id:
        raise MessageValidationError(
            "from_agent_id and to_agent_id must differ (no self-messages)"
        )

    if msg.kind in _TASK_SCOPED_KINDS and not (msg.task_id or "").strip():
        raise MessageValidationError(
            f"kind {msg.kind.value!r} requires task_id"
        )

    if msg.kind in _PAYLOAD_REQUIRED_KINDS and not msg.payload:
        raise MessageValidationError(
            f"kind {msg.kind.value!r} requires a non-empty payload"
        )

    if msg.kind == MessageKind.RESULT_HANDOFF and not msg.payload_schema:
        raise MessageValidationError(
            "kind 'result_handoff' requires payload_schema naming the "
            "handoff payload contract"
        )

    if _payload_size(msg.payload) > MAX_PAYLOAD_BYTES:
        raise MessageValidationError(
            f"payload exceeds {MAX_PAYLOAD_BYTES}-byte cap "
            f"({msg.kind.value})"
        )

    # Scope must be present — AuthorizationContext.scope is non-optional,
    # but guard against a scope that carries no identity at all.
    scope = msg.authorization.scope
    if scope is None or (
        scope.owner_id is None
        and scope.workspace_id is None
        and scope.project_id is None
    ):
        raise MessageValidationError(
            "authorization.scope must identify an owner, workspace or project"
        )

    return msg


# ------------------------------------------------------------ delivery receipt


@dataclass(frozen=True)
class DeliveryReceipt:
    """Proof a message was accepted into a recipient's mission queue."""

    message_id: str
    mission_id: str
    from_agent_id: str
    to_agent_id: str
    delivered_at: datetime
    duplicate: bool = False


class MessageBus(Protocol):
    """Bus contract — per-mission queues, authenticated endpoints."""

    def register_agent(self, agent_id: str, mission_id: str) -> None: ...
    def unregister_agent(self, agent_id: str, mission_id: str) -> None: ...
    def send(self, message: AgentMessage | Mapping[str, Any]) -> DeliveryReceipt: ...
    def poll(self, agent_id: str, mission_id: str) -> list[AgentMessage]: ...
    def receipts(self, mission_id: str | None = None) -> list[DeliveryReceipt]: ...


class InMemoryMessageBus:
    """Reference bus — process-local, per-mission, dedup by message_id.

    Registration binds ``agent_id`` to exactly one mission *per
    registration call*; an agent may hold registrations in multiple
    missions (e.g. a coordinator), but a message is only routable to a
    recipient registered under the message's own ``mission_id``.
    """

    def __init__(self) -> None:
        # mission_id -> agent_id -> queue
        self._queues: dict[str, dict[str, deque[AgentMessage]]] = {}
        self._registry: dict[tuple[str, str], None] = {}
        self._receipts: dict[str, DeliveryReceipt] = {}
        self._seen: set[str] = set()

    # -- registration -------------------------------------------------

    def register_agent(self, agent_id: str, mission_id: str) -> None:
        if not agent_id or not agent_id.strip():
            raise MessageBusError("agent_id must be non-empty")
        if not mission_id or not mission_id.strip():
            raise MessageBusError("mission_id must be non-empty")
        agent_id = agent_id.strip()
        mission_id = mission_id.strip()
        self._registry[(mission_id, agent_id)] = None
        self._queues.setdefault(mission_id, {}).setdefault(
            agent_id, deque()
        )

    def unregister_agent(self, agent_id: str, mission_id: str) -> None:
        self._registry.pop((mission_id.strip(), agent_id.strip()), None)
        mission = self._queues.get(mission_id.strip())
        if mission is not None:
            mission.pop(agent_id.strip(), None)

    def _registered_missions(self, agent_id: str) -> set[str]:
        return {m for (m, a) in self._registry if a == agent_id}

    # -- send ---------------------------------------------------------

    def send(self, message: AgentMessage | Mapping[str, Any]) -> DeliveryReceipt:
        msg = validate_message(message)

        # Authenticate endpoints: the sender MUST be registered in the
        # message's mission — an unregistered sender cannot emit.
        if (msg.mission_id, msg.from_agent_id) not in self._registry:
            raise UnregisteredAgentError(
                f"sender {msg.from_agent_id!r} is not registered in "
                f"mission {msg.mission_id!r}"
            )

        # Dedup by message_id — a retried send returns the original
        # receipt instead of double-delivering.
        if msg.message_id in self._seen:
            prior = self._receipts[msg.message_id]
            return DeliveryReceipt(
                message_id=prior.message_id,
                mission_id=prior.mission_id,
                from_agent_id=prior.from_agent_id,
                to_agent_id=prior.to_agent_id,
                delivered_at=prior.delivered_at,
                duplicate=True,
            )

        # Deliver ONLY within the same mission scope. The recipient must
        # be registered under this mission_id — no cross-mission route.
        if (msg.mission_id, msg.to_agent_id) not in self._registry:
            # Distinguish "registered elsewhere" from "never registered"
            # for a clearer error, but deny either way.
            if self._registered_missions(msg.to_agent_id):
                raise CrossMissionDeliveryError(
                    f"recipient {msg.to_agent_id!r} is registered in a "
                    f"different mission; cannot deliver "
                    f"{msg.message_id!r} across mission boundary"
                )
            raise UnregisteredAgentError(
                f"recipient {msg.to_agent_id!r} is not registered in "
                f"mission {msg.mission_id!r}"
            )

        self._queues[msg.mission_id][msg.to_agent_id].append(msg)
        receipt = DeliveryReceipt(
            message_id=msg.message_id,
            mission_id=msg.mission_id,
            from_agent_id=msg.from_agent_id,
            to_agent_id=msg.to_agent_id,
            delivered_at=_utcnow(),
        )
        self._seen.add(msg.message_id)
        self._receipts[msg.message_id] = receipt
        return receipt

    # -- receive ------------------------------------------------------

    def poll(self, agent_id: str, mission_id: str) -> list[AgentMessage]:
        """Drain the agent's queue for ``mission_id`` (FIFO)."""
        queue = self._queues.get(mission_id, {}).get(agent_id)
        if queue is None:
            if (mission_id, agent_id) not in self._registry:
                raise UnregisteredAgentError(
                    f"agent {agent_id!r} is not registered in "
                    f"mission {mission_id!r}"
                )
            return []
        out = list(queue)
        queue.clear()
        return out

    # -- receipts -----------------------------------------------------

    def receipts(self, mission_id: str | None = None) -> list[DeliveryReceipt]:
        rs = list(self._receipts.values())
        if mission_id is not None:
            rs = [r for r in rs if r.mission_id == mission_id]
        return rs
