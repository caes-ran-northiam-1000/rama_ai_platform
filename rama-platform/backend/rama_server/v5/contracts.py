"""V5 shared contract schemas — pydantic models adapted from the build-kit
scaffold contracts (resource/task/event/evidence/approval/artifact/provider).

These are boundary contracts, not storage models: internal sqlite PKs stay
unchanged (ADR-04/05). Serialization is version-tolerant (`schema_version`).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SCHEMA_VERSION = "v5.contracts/1"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- URN / resource

class ResourceType(str, Enum):
    CONVERSATION = "conversation"
    PROJECT = "project"
    SOURCE = "source"
    SOURCE_SNAPSHOT = "source_snapshot"
    DOCUMENT = "document"
    PASSAGE = "passage"
    EVIDENCE = "evidence"
    CLAIM = "claim"
    SHELF_NOTE = "shelf_note"
    DATASET = "dataset"
    ANALYSIS_RUN = "analysis_run"
    MISSION = "mission"
    TASK = "task"
    REPORT = "report"
    ARTIFACT = "artifact"


class Visibility(str, Enum):
    PRIVATE = "private"
    WORKSPACE = "workspace"
    SHARED = "shared"


class ResourceScope(BaseModel):
    """Scope. ``owner_id=None`` is the SYSTEM/GLOBAL convention — the
    resource has no owning user (e.g. global knowledge collections).
    Never encode "no owner" as an empty string."""
    owner_id: str | None = None
    workspace_id: str | None = None
    project_id: str | None = None
    visibility: Visibility = Visibility.PRIVATE


class ResourceRef(BaseModel):
    """Typed public identity. Carries NO authority — authz is separate.

    URN contract (WP-01R2 clarification):
    - The `rama://` URN encodes ONLY `<type>/<id>` — it is an *identifier*,
      never an authorization capability or bearer token.
    - `version` and `scope` are NOT encoded in the URN string; they are
      resolved separately by the WP-03 resolver against the owning service.
      A URN therefore always names the resource's *current* identity; a
      versioned lookup requires the resolver to accept an explicit version
      parameter — the URN itself must not pretend to carry one.
    """
    type: ResourceType
    id: str
    version: int | None = None
    scope: ResourceScope

    @field_validator("id")
    @classmethod
    def _valid_id_segment(cls, value: str) -> str:
        # Keep ResourceRef.urn() inside the exact single-segment grammar
        # accepted by parse_urn(); never emit an identifier that cannot round-trip.
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValueError("resource id must be one non-empty rama:// URN path segment")
        return value

    def urn(self) -> str:
        return f"rama://{self.type.value}/{self.id}"


# URN id segment: single path segment, no '/' — keeps rama://<type>/<id>
# unambiguous (no nested-path parsing). Percent-encoding is NOT used; ids
# containing '/' or whitespace are rejected, not escaped.
_URN_RE = re.compile(r"^rama://([a-z_]+)/([A-Za-z0-9_\-.]+)$")


def parse_urn(urn: str) -> tuple[ResourceType, str]:
    """Parse `rama://<type>/<id>` → (type, id). Raises ValueError on invalid."""
    m = _URN_RE.match(urn.strip())
    if not m:
        raise ValueError(f"invalid URN: {urn!r}")
    try:
        rtype = ResourceType(m.group(1))
    except ValueError as exc:
        raise ValueError(f"unknown resource type in URN: {m.group(1)!r}") from exc
    return rtype, m.group(2)


class ResourceState(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"
    PURGED = "purged"


class ProvenanceRef(BaseModel):
    resource_urn: str
    resource_version: int | None = None
    relation: Literal["derived_from", "quoted_from", "computed_from", "reviewed_against"]
    locator: str | None = None

    @field_validator("resource_urn")
    @classmethod
    def _valid_resource_urn(cls, value: str) -> str:
        # Provenance is a cross-service reference: reject malformed and
        # unknown resource types at the boundary, before persisting the edge.
        parse_urn(value)
        return value


class ResourceEnvelope(BaseModel):
    resource: ResourceRef
    state: ResourceState = ResourceState.ACTIVE
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    provenance: list[ProvenanceRef] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION


# ---------------------------------------------------------------------- task

class TaskState(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskProgress(BaseModel):
    stage: str
    completed: int | None = None
    total: int | None = None
    message: str | None = None


class TaskBudget(BaseModel):
    max_steps: int | None = None
    max_duration_seconds: int | None = None
    max_cost: float | None = None


class TaskCheckpoint(BaseModel):
    key: str
    version: int


class TaskRun(BaseModel):
    """Contract for durable task execution (maps onto jobs runtime kinds)."""
    id: str
    task_type: str
    actor_id: str
    scope: ResourceScope
    input_resources: list[ResourceRef] = Field(default_factory=list)
    state: TaskState = TaskState.QUEUED
    progress: TaskProgress | None = None
    budget: TaskBudget | None = None
    checkpoint: TaskCheckpoint | None = None
    approval_ids: list[str] = Field(default_factory=list)
    output_resources: list[ResourceRef] = Field(default_factory=list)
    trace_id: str
    idem_key: str | None = None
    lease_expires_at: datetime | None = None
    attempts: int = 0
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    schema_version: str = SCHEMA_VERSION

    @field_validator("idem_key")
    @classmethod
    def _idem(cls, v: str | None) -> str | None:
        return v.strip() or None if v else None


# --------------------------------------------------------------------- event

class EventKind(str, Enum):
    TASK_QUEUED = "task.queued"
    TASK_STARTED = "task.started"
    TASK_PROGRESS = "task.progress"
    TASK_WAITING_APPROVAL = "task.waiting_approval"
    TASK_SUCCEEDED = "task.succeeded"
    TASK_FAILED = "task.failed"
    TASK_CANCELLED = "task.cancelled"
    RESOURCE_CREATED = "resource.created"
    RESOURCE_UPDATED = "resource.updated"
    RESOURCE_DELETED = "resource.deleted"
    EVIDENCE_ATTACHED = "evidence.attached"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RESOLVED = "approval.resolved"


class DomainEvent(BaseModel):
    """Unified activity/event contract — one log shape across services."""
    id: str
    kind: EventKind
    at: datetime = Field(default_factory=_utcnow)
    actor_id: str | None = None
    subject: ResourceRef | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    trace_id: str | None = None
    schema_version: str = SCHEMA_VERSION


# ------------------------------------------------------------------ evidence

class EvidenceStatus(str, Enum):
    SUPPLIED = "supplied"          # source ID was given to the model
    CITED = "cited"                # model referenced it
    VALIDATED = "validated"        # passed citation validation
    CONFLICT = "conflict"          # advisory conflict flag
    REJECTED = "rejected"          # forged/invalid citation


class EvidenceRecord(BaseModel):
    """Evidence ledger entry — provenance for a claim/answer."""
    id: str
    claim_urn: str | None = None
    source_urn: str
    source_version: int | None = None
    locator: str | None = None       # page/section/offset
    excerpt: str | None = None
    status: EvidenceStatus = EvidenceStatus.SUPPLIED
    retrieved_at: datetime = Field(default_factory=_utcnow)
    schema_version: str = SCHEMA_VERSION

    @field_validator("claim_urn")
    @classmethod
    def _valid_claim_urn(cls, value: str | None) -> str | None:
        if value is not None:
            parse_urn(value)
        return value

    @field_validator("source_urn")
    @classmethod
    def _valid_source_ref(cls, value: str | None) -> str | None:
        # source_urn carries the strongest HONEST reference: a rama:// URN for
        # internal resources, or the canonical external URL/pseudo-URL
        # (https://, corpus://) for sources that have no URN identity. Never a
        # fabricated rama:// identity.
        if value is not None and not (
            value.startswith(("https://", "http://", "corpus://"))
        ):
            parse_urn(value)
        return value


# ------------------------------------------------------------------ approval

class ApprovalState(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ApprovalRequest(BaseModel):
    """Approval contract — caller can REQUEST, never self-approve.

    Invariants (model-level, enforced on construction/update via
    ``model_validate``/``model_copy(update=...)`` is NOT re-validated —
    callers must use ``ApprovalRequest.model_validate`` or the
    ``resolve()``/``expire()`` helpers below for state changes):
    - APPROVED/REJECTED require ``decided_by`` + ``decided_at``.
    - PENDING must NOT carry decision metadata.
    - EXPIRED/CANCELLED may carry ``decided_by`` but no decision timestamp
      requirement (system-driven).
    - ``decided_by`` must differ from ``requested_by`` (separation of duties).
    """
    id: str
    kind: str                        # e.g. "tool.exec", "publish", "share"
    requested_by: str
    scope: ResourceScope
    subject_urn: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    state: ApprovalState = ApprovalState.PENDING
    decided_by: str | None = None
    decided_at: datetime | None = None
    reason: str | None = None
    expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=_utcnow)
    schema_version: str = SCHEMA_VERSION

    @model_validator(mode="after")
    def _check_invariants(self) -> "ApprovalRequest":
        decided_states = {ApprovalState.APPROVED, ApprovalState.REJECTED}
        has_decision = self.decided_by is not None or self.decided_at is not None
        if self.state in decided_states:
            if not self.decided_by or self.decided_at is None:
                raise ValueError(
                    f"{self.state.value} approval requires decided_by + decided_at")
            if self.decided_by == self.requested_by:
                raise ValueError("requester cannot decide their own approval")
        elif self.state is ApprovalState.PENDING and has_decision:
            raise ValueError("pending approval must not carry decision metadata")
        # Separation of duties applies to ANY recorded decision-maker,
        # including system-driven CANCELLED/EXPIRED — a requester can never
        # appear as the decider of their own request in any state.
        if self.decided_by is not None and self.decided_by == self.requested_by:
            raise ValueError("requester cannot be the decider of their own request")
        return self

    def resolve(self, approver_id: str, approve: bool, reason: str | None = None
                ) -> "ApprovalRequest":
        """Transition to APPROVED/REJECTED with separation-of-duties check."""
        if self.state is not ApprovalState.PENDING:
            raise ValueError(f"cannot resolve approval in state {self.state.value}")
        if approver_id == self.requested_by:
            raise ValueError("requester cannot approve their own request")
        return self.model_copy(update={
            "state": ApprovalState.APPROVED if approve else ApprovalState.REJECTED,
            "decided_by": approver_id,
            "decided_at": _utcnow(),
            "reason": reason,
        })

    def cancel(self) -> "ApprovalRequest":
        if self.state is not ApprovalState.PENDING:
            raise ValueError(f"cannot cancel approval in state {self.state.value}")
        return self.model_copy(update={"state": ApprovalState.CANCELLED})


# ------------------------------------------------------------------ artifact

class ArtifactKind(str, Enum):
    DOCUMENT = "document"
    REPORT = "report"
    TABLE = "table"
    CHART = "chart"
    CODE = "code"
    DATASET = "dataset"
    IMAGE = "image"
    OTHER = "other"


class ArtifactVersion(BaseModel):
    version: int
    content_ref: str                 # storage ref (path/key), not inline blob
    created_at: datetime = Field(default_factory=_utcnow)
    created_by: str | None = None


class ArtifactRecord(BaseModel):
    id: str
    kind: ArtifactKind
    title: str
    scope: ResourceScope
    current_version: int = 1
    versions: list[ArtifactVersion] = Field(default_factory=list)
    provenance: list[ProvenanceRef] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    schema_version: str = SCHEMA_VERSION


# ------------------------------------------------------------------ provider

class ProviderCapability(str, Enum):
    CHAT = "chat"
    EMBED = "embed"
    RERANK = "rerank"
    FETCH = "fetch"
    TRANSCRIBE = "transcribe"


class DataClass(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"        # local-only enforcement


# Canonical provider locality classification (contract-level).
# WP-04 gateway owns runtime routing; this is the shared vocabulary both
# sides must use. A provider is LOCAL iff its registered class is "local".
# Names are matched exactly against LOCAL_PROVIDERS; anything else is remote
# unless explicitly registered. This replaces substring matching — adding a
# local provider requires registering it here (or in WP-04's provider
# registry which must mirror this set).
LOCAL_PROVIDERS: frozenset[str] = frozenset({
    "local-llama", "llama-cpp", "local-daemon", "rama-daemon",
    "local", "cpu-local",
})


def provider_class(name: str) -> Literal["local", "remote", "unknown"]:
    """Classify a provider name. Exact match required — no substring logic."""
    n = (name or "").strip().lower()
    if n in LOCAL_PROVIDERS:
        return "local"
    if not n:
        return "unknown"
    # heuristic fallback ONLY for clearly-remote well-known names; everything
    # else is 'unknown' → treated as remote for policy purposes (fail-safe)
    if any(t in n for t in ("openai", "anthropic", "gemini", "azure",
                            "bedrock", "remote", "http", "api.")):
        return "remote"
    return "unknown"


class PolicyEnvelope(BaseModel):
    """Provider call policy — data boundary + fallback (ADR-03 contract).

    CONTRACT-LEVEL validation only: this model guarantees the *shape* of a
    policy (e.g. RESTRICTED data can't request unrestricted remote routing),
    but it does NOT itself route or block provider calls — runtime
    enforcement lives in the WP-04 gateway, which must re-check these fields
    at dispatch time. Do not treat a valid PolicyEnvelope as proof of
    enforcement.
    """
    capability: ProviderCapability
    data_class: DataClass = DataClass.INTERNAL
    allowed_providers: list[str] = Field(default_factory=list)  # empty = all
    fallback_chain: list[str] = Field(default_factory=list)
    max_cost: float | None = None
    require_local: bool = False      # RESTRICTED forces local provider

    @model_validator(mode="after")
    def _check_policy(self) -> "PolicyEnvelope":
        # RESTRICTED data is local-only regardless of require_local — an
        # explicit allowlist can NEVER admit a remote/unknown provider.
        # Normalize: RESTRICTED implies require_local so downstream consumers
        # can't misread the envelope as permitting remote routing.
        if self.data_class is DataClass.RESTRICTED:
            self.require_local = True
            self._assert_local_only("RESTRICTED data_class")
        # Fallback chain entries must be within the allowlist when one is set.
        if self.allowed_providers:
            allowed = set(self.allowed_providers)
            outside = [p for p in self.fallback_chain if p not in allowed]
            if outside:
                raise ValueError(
                    f"fallback_chain providers not in allowed_providers: {outside}")
        if self.require_local:
            self._assert_local_only("require_local=True")
        return self

    def _assert_local_only(self, reason: str) -> None:
        names = list(self.allowed_providers) + list(self.fallback_chain)
        bad = [(n, provider_class(n)) for n in names
               if provider_class(n) != "local"]
        if bad:
            raise ValueError(
                f"{reason} forbids non-local providers: {bad}")

    @property
    def local_only(self) -> bool:
        """Derived: RESTRICTED data or require_local → local routing only."""
        return self.require_local or self.data_class is DataClass.RESTRICTED
