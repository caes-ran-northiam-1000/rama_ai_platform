"""V5 execution core — planning/policy modules + live dispatch (MA Part-3).

The graph/policy/idempotency/checkpoint/event modules are pure (no DB, no
queue). :mod:`coordinator` defines the plan-only facade + runtime ports;
:mod:`dispatch` is the Wave-3 live dispatcher that drives a
:class:`JobRuntimePort` (e.g. :mod:`job_adapter`'s ``SydneyJobAdapter``)
through ready-task submission, dependency gating, failure blocking and
cooperative cancel. No router lives here.
"""
from __future__ import annotations

from .checkpoints import (
    CheckpointEnvelope,
    CheckpointIntegrityError,
    CheckpointStoreError,
    InMemoryCheckpointStore,
    SQLiteCheckpointStore,
    V5CheckpointError,
)
from .coordinator import (
    DispatchEntry,
    DispatchPlan,
    ExecutionCoordinator,
    JobRuntimePort,
    MissionContext,
    ResearchMissionPort,
    TaskSubmission,
)
from .dispatch import DispatchReport, DispatchRun, dispatch_plan
from .events import EVENT_KINDS, TaskEvent
from .graph import (
    GraphPlan,
    GraphValidationError,
    TaskNode,
    build_plan,
    validate_graph,
)
from .idempotency import canonical_json, request_fingerprint
from .orchestrator import (
    AgentJobRuntime,
    MissionOrchestrator,
    OrchestrationReport,
    TaskOutcome,
)
from .policy import (
    RETRYABLE_CLASSES,
    ExecutionLimits,
    FailureClass,
    RetryPolicy,
)

__all__ = [
    "AgentJobRuntime",
    "CheckpointEnvelope",
    "CheckpointIntegrityError",
    "CheckpointStoreError",
    "InMemoryCheckpointStore",
    "DispatchEntry",
    "DispatchPlan",
    "DispatchReport",
    "DispatchRun",
    "EVENT_KINDS",
    "ExecutionCoordinator",
    "ExecutionLimits",
    "FailureClass",
    "GraphPlan",
    "GraphValidationError",
    "JobRuntimePort",
    "MissionContext",
    "MissionOrchestrator",
    "OrchestrationReport",
    "RETRYABLE_CLASSES",
    "ResearchMissionPort",
    "RetryPolicy",
    "TaskEvent",
    "TaskNode",
    "SQLiteCheckpointStore",
    "TaskOutcome",
    "TaskSubmission",
    "V5CheckpointError",
    "build_plan",
    "canonical_json",
    "dispatch_plan",
    "request_fingerprint",
    "validate_graph",
]
