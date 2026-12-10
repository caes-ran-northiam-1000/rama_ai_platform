"""V4 core domain contracts.

Ported from ``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/
contracts.py`` and adapted to repo conventions: pydantic v2 models
(matching ``rama_server.routers``) instead of dataclasses, canonical OWIS
enums from :mod:`.enums`, and the full domain-event envelope required by
``docs/v4/packages/master_v4/04_TARGET_ARCHITECTURE/EVENTS_AND_VERSIONING.md``
(event_id, event_type, event_version, occurred_at, actor, tenant/workspace
scope, object_type/object_id, correlation_id, causation_id,
idempotency_key, policy context reference, payload).

All models are frozen (immutable) — treat them as value objects. Mutations
produce new instances.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .enums import FetchStatus


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid4())


class ActorType(str, Enum):
    """Kind of principal that performed an action (V4 shared kernel)."""

    USER = "user"
    SERVICE = "service"
    AGENT = "agent"


class Actor(BaseModel):
    """Identity + tenancy/workspace scope of whoever caused a change.

    ``actor_id``/``actor_type`` accept the scaffold aliases ``id``/``type``
    for convenience (``populate_by_name`` allows both spellings).
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    actor_id: str = Field(min_length=1, alias="id")
    actor_type: ActorType = Field(alias="type")
    tenant_id: str = Field(min_length=1)
    workspace_id: str | None = None


class EventScope(BaseModel):
    """Tenant/workspace scope carried by a domain event envelope."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    workspace_id: str | None = None


class DomainObject(BaseModel):
    """Reference to the object a domain event is about."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    object_type: str = Field(min_length=1, alias="type")
    object_id: str = Field(min_length=1, alias="id")


class DomainEvent(BaseModel):
    """V4 domain event envelope (ADR-V4-08; EVENTS_AND_VERSIONING.md).

    Consumers must be idempotent — use ``idempotency_key`` where a producer
    needs dedup. ``causation_id`` links to the event/command that caused
    this one; ``correlation_id`` ties a whole request/workflow together.
    ``scope`` defaults to the actor's tenant/workspace when not supplied.
    """

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=_new_id)
    event_type: str = Field(min_length=1)
    event_version: int = Field(default=1, ge=1)
    occurred_at: datetime = Field(default_factory=_utcnow)
    actor: Actor
    scope: EventScope
    object: DomainObject
    correlation_id: str = Field(min_length=1)
    causation_id: str | None = None
    idempotency_key: str | None = None
    policy_context_ref: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _default_scope(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("scope") is None:
            actor = data.get("actor")
            if isinstance(actor, Actor):
                data["scope"] = EventScope(
                    tenant_id=actor.tenant_id, workspace_id=actor.workspace_id
                )
        return data

    # -- convenience accessors mirroring the flat scaffold/SQL shape ------

    @property
    def object_type(self) -> str:
        return self.object.object_type

    @property
    def object_id(self) -> str:
        return self.object.object_id

    @property
    def tenant_id(self) -> str:
        return self.scope.tenant_id

    @property
    def workspace_id(self) -> str | None:
        return self.scope.workspace_id

    @classmethod
    def create(
        cls,
        *,
        event_type: str,
        actor: Actor,
        correlation_id: str,
        object: DomainObject | dict[str, Any] | None = None,
        object_type: str | None = None,
        object_id: str | None = None,
        scope: EventScope | dict[str, Any] | None = None,
        causation_id: str | None = None,
        idempotency_key: str | None = None,
        policy_context_ref: str | None = None,
        payload: dict[str, Any] | None = None,
        event_version: int = 1,
    ) -> "DomainEvent":
        """Build an envelope: fresh ``event_id``/``occurred_at``, scope from actor."""
        if object is None:
            if object_type is None or object_id is None:
                raise ValueError("object (or object_type + object_id) is required")
            domain_object = DomainObject(object_type=object_type, object_id=object_id)
        elif isinstance(object, DomainObject):
            domain_object = object
        else:
            domain_object = DomainObject(**object)

        if scope is None:
            event_scope = EventScope(
                tenant_id=actor.tenant_id, workspace_id=actor.workspace_id
            )
        elif isinstance(scope, EventScope):
            event_scope = scope
        else:
            event_scope = EventScope(**scope)

        return cls(
            event_type=event_type,
            event_version=event_version,
            actor=actor,
            scope=event_scope,
            object=domain_object,
            correlation_id=correlation_id,
            causation_id=causation_id,
            idempotency_key=idempotency_key,
            policy_context_ref=policy_context_ref,
            payload=payload or {},
        )


class EvidenceRelation(str, Enum):
    """How an evidence link bears on its claim (V4 evidence ledger)."""

    SUPPORTS = "supports"
    REFUTES = "refutes"
    QUALIFIES = "qualifies"
    MENTIONS = "mentions"


class EvidenceReviewStatus(str, Enum):
    """Human/machine review state of an evidence link."""

    UNREVIEWED = "unreviewed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"


class EvidenceLink(BaseModel):
    """Link from a claim to a specific source version (evidence ledger).

    ``locator`` pinpoints where in the source the evidence lives (e.g.
    ``{"page": 3, "char_start": 120, "char_end": 480}`` or a JSON path) —
    kept as a free-form dict until the locator schema stabilises.
    """

    model_config = ConfigDict(frozen=True)

    claim_id: str = Field(min_length=1)
    source_version_id: str = Field(min_length=1)
    locator: dict[str, Any] = Field(default_factory=dict)
    relation: EvidenceRelation
    quote: str | None = None
    extraction_method: str = Field(min_length=1)
    reviewed_by: str | None = None
    review_status: EvidenceReviewStatus = EvidenceReviewStatus.UNREVIEWED


# SemVer 2.0.0 (simplified core + optional pre-release/build).
_SEMVER_PATTERN = (
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_SEMVER_RE = re.compile(_SEMVER_PATTERN)


class AgentManifest(BaseModel):
    """Declared contract + safety budgets for a V4 agent.

    ``validate_limits()`` enforces the scaffold invariants; call it before
    registering or scheduling an agent. Budgets are hard caps — exceeding
    them must fail the run, not degrade silently.
    """

    model_config = ConfigDict(frozen=True)

    agent_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    purpose: str = Field(min_length=1)
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    allowed_tools: tuple[str, ...] = ()
    allowed_scopes: tuple[str, ...] = ()
    max_runtime_seconds: int
    max_tool_calls: int
    max_tokens: int = 8192
    autonomy_level: int = 1
    requires_approval_for: tuple[str, ...] = ()
    eval_suite: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()

    def validate_limits(self) -> None:
        """Raise ``ValueError`` if identity or safety budgets are out of bounds."""
        if not self.agent_id or not self.version or not self.purpose:
            raise ValueError("agent identity, version and purpose are required")
        if not _SEMVER_RE.match(self.version):
            raise ValueError("version must be semver (x.y.z)")
        if not 1 <= self.max_runtime_seconds <= 3600:
            raise ValueError("runtime must be between 1 and 3600 seconds")
        if not 0 <= self.max_tool_calls <= 100:
            raise ValueError("tool-call budget must be between 0 and 100")
        if not 1 <= self.max_tokens <= 10_000_000:
            raise ValueError("token budget must be between 1 and 10,000,000")
        if self.autonomy_level not in range(5):
            raise ValueError("autonomy level must be L0-L4")


class ClaimStatus(str, Enum):
    """Lifecycle of a claim in the evidence ledger."""

    DRAFT = "draft"
    ACTIVE = "active"
    WITHDRAWN = "withdrawn"


class Claim(BaseModel):
    """A factual claim tracked by the evidence ledger (minimal model)."""

    model_config = ConfigDict(frozen=True)

    claim_id: str = Field(default_factory=_new_id)
    statement: str = Field(min_length=1)
    status: ClaimStatus = ClaimStatus.DRAFT
    created_at: datetime = Field(default_factory=_utcnow)
    created_by: str | None = None


class SourceVersion(BaseModel):
    """Immutable snapshot of a source at a point in time (minimal model).

    ``fetch_status`` uses the canonical OWIS :class:`FetchStatus`;
    ``content_hash`` should be a content digest so identical snapshots
    dedupe cleanly.
    """

    model_config = ConfigDict(frozen=True)

    source_version_id: str = Field(default_factory=_new_id)
    source_id: str = Field(min_length=1)
    version: int = Field(default=1, ge=1)
    uri: str | None = None
    content_hash: str | None = None
    byte_size: int | None = Field(default=None, ge=0)
    mime_type: str | None = None
    fetch_status: FetchStatus = FetchStatus.METADATA_ONLY
    retrieved_at: datetime | None = None
