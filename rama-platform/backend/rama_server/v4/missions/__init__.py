"""v4 missions vertical slice (backend service layer).

Packages the mission lifecycle service, plan generation and the approval
inbox described by docs/v4/packages/master_v4 (openapi-starter.yaml,
MISSION_TEMPLATE.md, MISSIONS_AND_RESEARCH_STUDIO.md,
APPROVAL_AND_EVALUATION.md).

HTTP routers are intentionally NOT part of this slice; services are the
contract the /api/v4 routers will call.
"""
from ._common import (
    ApprovalError,
    ApprovalNotFoundError,
    ApprovalStateError,
    ForbiddenError,
    InvalidTransitionError,
    MissionError,
    NotFoundError,
    Principal,
    VersionConflictError,
    connect,
    emit_event,
    ensure_schema,
)
from .service import (
    MissionService,
    PATCHABLE_FIELDS,
    TERMINAL_STATES,
    TRANSITIONS,
)
from .plan import (
    MissionPlanner,
    PLANNABLE_STATUSES,
    canonical_hash,
    heuristic_plan,
    llm_plan,
)
from .approvals import ApprovalService, payload_hash

__all__ = [
    "MissionService",
    "MissionPlanner",
    "ApprovalService",
    "Principal",
    "TRANSITIONS",
    "TERMINAL_STATES",
    "PATCHABLE_FIELDS",
    "PLANNABLE_STATUSES",
    "canonical_hash",
    "payload_hash",
    "heuristic_plan",
    "llm_plan",
    "emit_event",
    "ensure_schema",
    "connect",
    "MissionError",
    "NotFoundError",
    "ForbiddenError",
    "VersionConflictError",
    "InvalidTransitionError",
    "ApprovalError",
    "ApprovalNotFoundError",
    "ApprovalStateError",
]
