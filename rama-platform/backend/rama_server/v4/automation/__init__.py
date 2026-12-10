"""v4 automation — versioned trigger-condition-action workflows.

Implements ``docs/v4/packages/master_v4/10_AUTOMATION_AND_EXTENSIBILITY/
WORKFLOWS_SCHEDULES.md`` and ``14_TEMPLATES/WORKFLOW_TEMPLATE.yaml``:

- ``model``    — ``WorkflowDefinition`` (trigger / conditions / typed
  actions with ``permission_scope`` + ``approval`` / limits / retry /
  ``failure_policy`` / ``enabled`` default False) plus cron-lite and
  schedule math.
- ``service``  — ``WorkflowService`` CRUD + run history over a dedicated
  sqlite store (``data/v4_automation.sqlite3``).
- ``engine``   — ``WorkflowEngine`` trigger evaluation (schedule tick,
  event subscriptions via ``v4.events``, webhook/manual ingress),
  ToolRegistry/policy-gated action execution, ``v4.missions.approvals``
  gates, budgets, cooperative cancel and ``workflow.*`` audit events.
  ``make_handlers`` builds the ``v4.workflow_tick`` /
  ``v4.workflow_run`` job handlers for ``sydney.jobs_runtime``.
"""
from .model import (
    ActionSpec,
    Condition,
    CronSpec,
    RetryPolicy,
    Trigger,
    WorkflowDefinition,
    WorkflowDefinitionError,
    WorkflowLimits,
    cron_matches,
    next_cron_after,
    next_schedule_after,
    parse_cron,
)
from .service import (
    WorkflowConflictError,
    WorkflowError,
    WorkflowNotFoundError,
    WorkflowService,
)
from .engine import (
    JOB_KIND_RUN,
    JOB_KIND_TICK,
    JOB_KINDS,
    WorkflowCancelled,
    WorkflowEngine,
    WorkflowRunError,
    make_handlers,
)

__all__ = [
    "ActionSpec",
    "Condition",
    "CronSpec",
    "JOB_KIND_RUN",
    "JOB_KIND_TICK",
    "JOB_KINDS",
    "RetryPolicy",
    "Trigger",
    "WorkflowCancelled",
    "WorkflowConflictError",
    "WorkflowDefinition",
    "WorkflowDefinitionError",
    "WorkflowEngine",
    "WorkflowError",
    "WorkflowLimits",
    "WorkflowNotFoundError",
    "WorkflowRunError",
    "WorkflowService",
    "cron_matches",
    "make_handlers",
    "next_cron_after",
    "next_schedule_after",
    "parse_cron",
]
