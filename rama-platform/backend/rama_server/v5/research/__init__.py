"""V5 research missions — evidence-grounded research over the V4 engine.

Phase-3/5 deliverable (WP-18): a durable research-mission service whose
five steps (``plan -> retrieve -> extract -> synthesize -> verify``) reuse
the existing V4 research pipeline (``v4.research`` 15-stage OWIS engine,
``v4_research_runs`` store, ``v4.research_run`` job contract), V4 missions
events (``v4_domain_events``) and the V4 approval inbox
(``v4_approvals`` / ``ApprovalService``) — never bypassed for consequential
actions (``research.publish`` / ``research.export``).

Modules:

- :mod:`.store` — ``ResearchMissionStore`` (``v5_research.sqlite3``).
- :mod:`.service` — ``ResearchMissionService`` (lifecycle + approval gate).
- :mod:`.runner` — ``ResearchMissionRunner`` + ``V4PipelineExecutor``.
- :mod:`.synthesis` — structured answer + claim/evidence links.
- :mod:`.ledger` — synthesis claims → ``ClaimLedgerService`` bridge.
- :mod:`.jobs` — ``v5.research_mission_run`` job kind: handler,
  lazy registration, enqueue + mission->job linkage helpers.
"""
from __future__ import annotations

from .store import (
    DEFAULT_DB_NAME,
    MISSION_STATUSES,
    STEP_NAMES,
    STEP_STATUSES,
    TERMINAL_STATUSES,
    TRANSITIONS,
    ResearchMissionStore,
    default_store_path,
)
from .service import (
    ACTION_TYPES,
    CONSEQUENTIAL_ACTIONS,
    MISSION_JOB_KIND,
    ApprovalRequiredError,
    InvalidTransition,
    MissionNotFoundError,
    ResearchMissionService,
    mission_job_key,
)
from .runner import (
    ExecutorResult,
    ResearchMissionRunner,
    STEP_STAGE_MAP,
    V4PipelineExecutor,
)
from . import jobs as jobs  # noqa: F401  (submodule surface)
from . import synthesis as synthesis  # noqa: F401  (submodule surface)
from .ledger import persist_synthesis_claims  # noqa: F401

__all__ = [
    "ACTION_TYPES",
    "ApprovalRequiredError",
    "CONSEQUENTIAL_ACTIONS",
    "DEFAULT_DB_NAME",
    "ExecutorResult",
    "InvalidTransition",
    "MISSION_JOB_KIND",
    "MISSION_STATUSES",
    "MissionNotFoundError",
    "ResearchMissionRunner",
    "ResearchMissionService",
    "ResearchMissionStore",
    "STEP_NAMES",
    "STEP_STAGE_MAP",
    "STEP_STATUSES",
    "TERMINAL_STATUSES",
    "TRANSITIONS",
    "V4PipelineExecutor",
    "default_store_path",
    "persist_synthesis_claims",
    "jobs",
    "mission_job_key",
    "synthesis",
]
