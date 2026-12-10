"""V5 agent-runtime contract modules — pure, side-effect free.

These modules implement the MA Part-4 / Phase-5-WP04 *contract* layer for
bounded agent orchestration: profiles, deterministic routing, least-
privilege delegation, task-context packaging, handoffs and normalized agent
events.

They contain NO database access, NO runtime/job calls and NO service
imports — the only cross-module dependency is ``v5.contracts`` boundary
types (``ResourceRef``, ``ResourceScope``, ``TaskBudget``). Enforcement
(policy evaluation at action time, profile version binding at dispatch,
actual sandboxing) is a later WP; these contracts make the *rules* that
layer must enforce explicit and testable.
"""
from __future__ import annotations

from .catalog import (
    AgentRegistration,
    CatalogError,
    CatalogService,
    DuplicateAgentError,
    ForbiddenCapabilityError,
    UnknownAgentError,
    UnknownProfileError,
)
from .context import AgentTaskContext, build_task_context
from .default_profiles import (
    DEFAULT_PROFILES,
    ENGINEER,
    RESEARCHER,
    VALIDATOR,
)
from .delegation import (
    DelegationAuthority,
    DelegationDenied,
    DelegationRequest,
    validate_delegation,
)
from .delegation_engine import (
    ChildTaskSpec,
    DelegatedTask,
    DelegationEngine,
    DelegationError,
    DelegationNode,
    DelegationStore,
    DuplicateTaskError,
    InMemoryDelegationStore,
    UnknownParentTaskError,
)
from .events import AgentEventProjection, normalize_agent_event
from .handoff import (
    AgentHandoff,
    ArtifactRef,
    EvidenceRef,
    HandoffStatus,
    HandoffValidationError,
)
from .handoff_validation import (
    ApprovalVerifier,
    HandoffRefResolver,
    validate_handoff,
)
from .messages import (
    AgentMessage,
    AuthorizationContext,
    CrossMissionDeliveryError,
    DeliveryReceipt,
    InMemoryMessageBus,
    MAX_PAYLOAD_BYTES,
    MessageBus,
    MessageBusError,
    MessageKind,
    MessageValidationError,
    UnregisteredAgentError,
    validate_message,
)
from .profiles import AgentProfile
from .registry import (
    AgentRegistry,
    AgentView,
    ProfilePinConflictError,
    RegistryError,
    RegistryState,
)
from .routing import (
    AgentCandidate,
    AgentRequirement,
    RouteDecision,
    select_agent,
)
from .scheduler import (
    CRITICALITY_RANKS,
    DEFAULT_AGENT_CAP,
    AdmissionResult,
    AgentScheduler,
    MissionBudget,
    MissionUsageSnapshot,
    ReleaseReceipt,
    ScheduleRequest,
    SchedulerError,
    TokenBucket,
    UnknownTaskError,
)
from .supervisor import (
    AgentHealth,
    AgentRecord,
    AgentStateStore,
    AgentSupervisor,
    InMemoryAgentStore,
    SQLiteAgentStore,
    InvalidTransitionError,
    SupervisorError,
    TaskAssignment,
    TaskRunState,
)
from .worker import (
    AgentCancelled,
    AgentImplementation,
    AgentWorkerAdapter,
    CancelToken,
    PrivilegeDenied,
    ScopedToolGateway,
    ToolDenied,
    ToolGateway,
    UnknownImplementationError,
    WorkerError,
)

__all__ = [
    "AgentCandidate",
    "AdmissionResult",
    "AgentCancelled",
    "AgentEventProjection",
    "AgentHandoff",
    "AgentHealth",
    "AgentImplementation",
    "AgentMessage",
    "AgentProfile",
    "AgentRecord",
    "AgentRegistration",
    "AgentRegistry",
    "AgentRequirement",
    "AgentView",
"AgentScheduler",
    "AgentStateStore",
    "AgentSupervisor",
    "AgentTaskContext",
    "AgentWorkerAdapter",
    "ApprovalVerifier",
    "ArtifactRef",
    "AuthorizationContext",
    "CatalogError",
    "CatalogService",
    "CancelToken",
    "CrossMissionDeliveryError",
"CRITICALITY_RANKS",
    "CatalogError",
    "CatalogService",
    "CancelToken",
    "DEFAULT_AGENT_CAP",
    "ChildTaskSpec",
    "DEFAULT_PROFILES",
    "DelegatedTask",
    "DelegationAuthority",
    "DelegationDenied",
    "DelegationEngine",
    "DelegationError",
    "DelegationNode",
    "DelegationRequest",
    "DeliveryReceipt",
    "DelegationStore",
    "DuplicateTaskError",
    "DuplicateAgentError",
    "ENGINEER",
    "EvidenceRef",
    "ForbiddenCapabilityError",
    "HandoffRefResolver",
    "HandoffStatus",
    "HandoffValidationError",
    "InMemoryAgentStore",
    "InMemoryMessageBus",
    "MAX_PAYLOAD_BYTES",
    "MessageBus",
    "MessageBusError",
    "MessageKind",
    "MessageValidationError",
"ProfilePinConflictError",
    "InMemoryDelegationStore",
    "SQLiteAgentStore",
    "InvalidTransitionError",
    "MissionBudget",
    "MissionUsageSnapshot",
    "PrivilegeDenied",
    "RESEARCHER",
    "RegistryError",
    "RegistryState",
"ReleaseReceipt",
    "RouteDecision",
    "ScheduleRequest",
    "SchedulerError",
    "ScopedToolGateway",
    "SupervisorError",
    "TokenBucket",
    "TaskAssignment",
    "TaskRunState",
    "ToolDenied",
    "ToolGateway",
    "UnregisteredAgentError",
    "UnknownAgentError",
    "UnknownImplementationError",
    "UnknownParentTaskError",
    "UnknownProfileError",
    "UnknownTaskError",
    "VALIDATOR",
    "WorkerError",
    "build_task_context",
    "normalize_agent_event",
    "select_agent",
    "validate_delegation",
    "validate_handoff",
    "validate_message",
]
