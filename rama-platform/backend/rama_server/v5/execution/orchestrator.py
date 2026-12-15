"""Mission orchestrator — binds a validated ``DispatchPlan`` to agent runs.

:class:`MissionOrchestrator` is the mission→agent adapter (V5 MT4 WP-07/08):
it takes the output of ``ExecutionCoordinator.plan`` — a :class:`GraphPlan`
plus a :class:`DispatchPlan` — and actually executes every
:class:`DispatchEntry` through the agent-runtime contract layer:

    DispatchRun (dependency gating, max_parallel fan-out, cancel)
      -> AgentJobRuntime.submit        (JobRuntimePort implementation)
           -> routing.select_agent over CatalogService.candidates(loads)
           -> agents.context.build_task_context  (least-privilege envelope)
      -> AgentJobRuntime.execute_pending
           -> AgentWorkerAdapter.run   (profile-bound, scoped tools)
           -> handoff_validation.validate_handoff  (parent-side gate)
           -> HandoffStatus -> dispatch state (succeeded / failed)

Execution model
---------------
``AgentJobRuntime.submit`` performs routing + context construction
*synchronously* (failures there — no route, bad payload, privilege
violations — settle the job ``failed`` immediately, never silently) but only
*queues* the agent run. :meth:`MissionOrchestrator.step` drives
``DispatchRun.step`` (reconcile → block → submit up to ``max_parallel``)
and then ``execute_pending`` runs every queued job through the worker
adapter in submission order. Because everything is in-process and
synchronous there is no true parallelism — ``max_parallel`` still bounds
how many tasks are outstanding per dispatch wave, and dependency gating /
failure blocking behave exactly as in :mod:`.dispatch`.

Outcome mapping (handoff → dispatch state)
------------------------------------------
- ``HandoffStatus.SUCCEEDED`` → ``succeeded``
- every other terminal status (``failed`` / ``blocked`` /
  ``partially_succeeded`` / ``approval_required``) → ``failed`` with
  ``failure_class`` = the handoff status — DispatchRun has no partial or
  approval-waiting state, and reporting partial success as success would
  be dishonest.
- ``AgentCancelled`` / cancel before or during the run → ``cancelled``
- ANY other exception (worker, validation, resolver backend error) →
  ``failed`` with the exception class recorded — worker failures are
  never silently lost; dependents are then blocked by DispatchRun.

Cancel
------
:meth:`MissionOrchestrator.cancel` flips the dispatch run (pending tasks
cancelled pre-dispatch, in-flight jobs signalled through
``port.cancel``) AND sets a runtime-wide cancel flag so queued jobs that
have not run yet settle ``cancelled`` without executing. Each job carries
its own ``CancelToken`` handed to ``worker.run`` — a re-entrant cancel
(e.g. an implementation that calls ``orchestrator.cancel()`` mid-run)
cancels the running job cooperatively and skips its queued siblings.

Parent visibility
-----------------
:meth:`MissionOrchestrator.report` returns an :class:`OrchestrationReport`:
the full :class:`DispatchReport` (per-task succeeded/failed/cancelled/
blocked/pending in plan order — the parent mission's view of every child
state) plus one :class:`TaskOutcome` per plan entry carrying the routed
``agent_id``, bound ``profile_key``, the *validated* ``AgentHandoff``
(when one was produced) and the failure detail.

Node payload conventions (``TaskNode.payload``)
-----------------------------------------------
- ``objective`` / ``goal`` — task objective (default: ``node.id``)
- ``agent_requirement`` or ``requirement`` — mapping of
  ``AgentRequirement`` fields (``required_capabilities``,
  ``required_tool_ids``, ``domains``, ``max_delegation_depth``,
  ``requires_checkpointing``, ``requires_cancellation``,
  ``allow_requires_human_review``); absent → match-any requirement
- ``agent_id`` — optional pin: restricts the candidate pool to that
  registered agent before ``select_agent`` still makes the decision
- ``permitted_tool_ids`` / ``tool_ids`` — explicit tool grant; intersected
  with the routed profile's ``tool_ids`` (the context contract requires
  callers to pre-intersect; the worker re-checks and denies loudly on
  excess). Absent → ``requirement.required_tool_ids``.
- ``authorized_resources`` — ``ResourceRef`` instances or mappings
- ``budget`` — ``TaskBudget`` instance or mapping
- ``parameters`` — extra ``AgentTaskContext.parameters`` entries
  (secret/history keys are still rejected by the context contract)

Known gaps (honest, not faked)
------------------------------
- **Durable resume is opt-in** — pass a checkpoint store and
  ``resume_from_checkpoints=True`` to restore checksum- and
  fingerprint-validated successful tasks. Failed/incomplete tasks are
  deliberately eligible for re-execution; workers should still honor
  ``TaskNode.idempotent`` semantics.
- **Concurrent fan-out is opt-in** — ``concurrent_workers`` bounds worker
  threads for independent ready tasks. The default remains one worker for
  deterministic legacy behavior; integrations must ensure their worker
  adapters and tool gateways are thread-safe.
- **No coordinator-level retry** — same policy as ``DispatchRun``: a
  terminal ``failed`` blocks dependents; there is no re-dispatch of a
  failed task within one orchestrator run.
"""
from __future__ import annotations

import time
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any
from collections.abc import Callable, Iterable, Mapping

from ..agents.catalog import CatalogService
from ..agents.context import AgentTaskContext, build_task_context
from ..agents.handoff import AgentHandoff, HandoffStatus, HandoffValidationError
from ..agents.handoff_validation import (
    ApprovalVerifier,
    HandoffRefResolver,
    validate_handoff,
)
from ..agents.profiles import AgentProfile
from ..agents.routing import (
    AgentRequirement,
    RouteDecision,
    select_agent,
)
from ..agents.worker import AgentCancelled, AgentWorkerAdapter
from ..contracts import ResourceRef, TaskBudget
from .coordinator import (
    DispatchPlan,
    ExecutionCoordinator,
    MissionContext,
    TaskSubmission,
)
from .dispatch import DispatchReport, DispatchRun, TERMINAL_STATES
from .graph import GraphPlan, TaskNode

SCHEMA_VERSION = "v5.orchestrator/1"

# HandoffStatus -> dispatch failure_class recorded on the job.
_TERMINAL_FAILURE_CLASS = {
    HandoffStatus.PARTIALLY_SUCCEEDED: "partially_succeeded",
    HandoffStatus.FAILED: "failed",
    HandoffStatus.BLOCKED: "blocked",
    HandoffStatus.APPROVAL_REQUIRED: "approval_required",
}

# AgentRequirement fields that accept iterables of strings.
_REQ_SET_FIELDS = (
    "required_capabilities",
    "required_tool_ids",
    "domains",
)
_REQ_INT_FIELDS = ("max_delegation_depth",)
_REQ_BOOL_FIELDS = (
    "requires_checkpointing",
    "requires_cancellation",
    "allow_requires_human_review",
)


# --------------------------------------------------------------------- flags

class _CancelFlag:
    """Minimal ``worker.CancelToken`` implementation."""

    __slots__ = ("_cancelled",)

    def __init__(self) -> None:
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def cancelled(self) -> bool:
        return self._cancelled


# ------------------------------------------------------------------ outcomes

@dataclass(frozen=True)
class TaskOutcome:
    """Per-task result visible to the parent mission.

    ``state`` mirrors the dispatch lifecycle
    (``succeeded``/``failed``/``cancelled``/``blocked``/``pending``).
    ``agent_id``/``profile_key`` are the routing decision (``None`` when
    the task never reached an agent — blocked, cancelled pre-dispatch, or
    no-route). ``handoff`` is the *validated* ``AgentHandoff`` when the
    worker produced one that passed the parent-side gate — or the raw
    handoff when validation itself failed (``failure_class`` =
    ``handoff_validation``); check ``state``/``error`` before trusting it.
    """

    task_id: str
    state: str
    agent_id: str | None = None
    profile_key: str | None = None
    handoff: AgentHandoff | None = None
    error: str | None = None
    failure_class: str | None = None
    decision: RouteDecision | None = None
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        handoff = None
        if self.handoff is not None:
            handoff = {
                "handoff_id": self.handoff.handoff_id,
                "status": self.handoff.status.value,
                "summary": self.handoff.summary,
                "from_agent_id": self.handoff.from_agent_id,
                "to_agent_id": self.handoff.to_agent_id,
            }
        return {
            "schema_version": self.schema_version,
            "task_id": self.task_id,
            "state": self.state,
            "agent_id": self.agent_id,
            "profile_key": self.profile_key,
            "handoff": handoff,
            "error": self.error,
            "failure_class": self.failure_class,
        }


@dataclass(frozen=True)
class OrchestrationReport:
    """Final (or snapshot) outcome of one :class:`MissionOrchestrator` run.

    ``dispatch`` is the authoritative per-task state view (identical
    semantics to :class:`DispatchReport`); ``outcomes`` adds the agent
    binding, validated handoff and error detail per task in plan order.
    """

    mission_id: str
    run_id: str
    scope: str
    dispatch: DispatchReport
    outcomes: tuple[TaskOutcome, ...] = ()
    timed_out: bool = False
    schema_version: str = SCHEMA_VERSION

    def ok(self) -> bool:
        """True iff every planned task succeeded and the run did not time out."""
        return self.dispatch.ok() and not self.timed_out

    def outcome_for(self, task_id: str) -> TaskOutcome | None:
        for outcome in self.outcomes:
            if outcome.task_id == task_id:
                return outcome
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mission_id": self.mission_id,
            "run_id": self.run_id,
            "scope": self.scope,
            "ok": self.ok(),
            "timed_out": self.timed_out,
            "cancel_requested": self.dispatch.cancel_requested,
            "dispatch": self.dispatch.to_dict(),
            "outcomes": [o.to_dict() for o in self.outcomes],
        }


# ------------------------------------------------------------- job runtime

@dataclass
class _AgentJob:
    """Internal record for one dispatched task awaiting/undergoing a run."""

    job_id: str
    task_id: str
    submission: TaskSubmission
    state: str = "queued"
    attempts: int = 0
    error: str | None = None
    failure_class: str | None = None
    agent_id: str | None = None
    profile_key: str | None = None
    decision: RouteDecision | None = None
    context: AgentTaskContext | None = None
    handoff: AgentHandoff | None = None
    token: _CancelFlag = field(default_factory=_CancelFlag)
    outcome: TaskOutcome | None = None


class _NoRoute(Exception):
    """Internal signal: ``select_agent`` found no eligible candidate."""


class AgentJobRuntime:
    """``JobRuntimePort`` that executes agent tasks via ``AgentWorkerAdapter``.

    Satisfies the :class:`JobRuntimePort` protocol (``submit`` /
    ``status`` / ``cancel``) so it plugs directly into
    :class:`DispatchRun`. ``submit`` resolves the agent and builds the
    least-privilege ``AgentTaskContext`` immediately — routing/context
    failures settle the job ``failed`` — but defers the actual
    ``worker.run`` to :meth:`execute_pending`, which
    :class:`MissionOrchestrator` calls once per dispatch step.

    Parameters mirror :class:`MissionOrchestrator`; see its docstring for
    the payload conventions and outcome mapping.
    """

    def __init__(
        self,
        *,
        mission: MissionContext,
        worker: AgentWorkerAdapter,
        catalog: CatalogService,
        parent_task_id: str,
        to_agent_id: str | None = None,
        requirement_for: Callable[[TaskNode], AgentRequirement] | None = None,
        resolver: HandoffRefResolver | None = None,
        approval_verifier: ApprovalVerifier | None = None,
        on_outcome: Callable[[TaskOutcome], None] | None = None,
    ) -> None:
        self._mission = mission
        self._worker = worker
        self._catalog = catalog
        self._parent_task_id = parent_task_id
        self._to_agent_id = to_agent_id
        self._requirement_for = requirement_for or _requirement_from_payload
        self._resolver = resolver
        self._approval_verifier = approval_verifier
        self._on_outcome = on_outcome
        self._parent_ctx = build_task_context(
            task_id=parent_task_id,
            objective=f"mission {mission.mission_id} run {mission.run_id}",
        )
        self._jobs: dict[str, _AgentJob] = {}
        self._order: list[str] = []
        self._by_task: dict[str, _AgentJob] = {}
        self._outcomes: dict[str, TaskOutcome] = {}
        self._cancel_all = False
        self._n = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------- port surface

    def submit(self, submission: TaskSubmission) -> str:
        """Route + context-build the task; queue the agent run.

        Never raises: any failure settles the returned job ``failed`` so
        ``DispatchRun`` observes a terminal state and blocks dependents —
        a dispatch failure is never silently lost.
        """
        self._n += 1
        job = _AgentJob(
            job_id=f"agentjob-{self._mission.run_id}-{self._n}",
            task_id=submission.node.id,
            submission=submission,
        )
        self._jobs[job.job_id] = job
        self._order.append(job.job_id)
        self._by_task[job.task_id] = job
        try:
            self._prepare(job)
        except _NoRoute as exc:
            self._settle(
                job, "failed",
                error=f"no eligible agent for task {job.task_id!r}: {exc}",
                failure_class="no_route",
            )
        except Exception as exc:  # noqa: BLE001 - never lose a task silently
            self._settle(
                job, "failed",
                error=f"{type(exc).__name__}: {exc}",
                failure_class=type(exc).__name__,
            )
        return job.job_id

    def status(self, job_id: str) -> dict[str, Any]:
        """Normalized job status for ``DispatchRun._reconcile``."""
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        result = None
        if job.handoff is not None:
            result = {
                "handoff_id": job.handoff.handoff_id,
                "status": job.handoff.status.value,
                "summary": job.handoff.summary,
            }
        return {
            "state": job.state,
            "error": job.error,
            "failure_class": job.failure_class or "",
            "attempts": job.attempts,
            "result": result,
        }

    def cancel(self, job_id: str) -> bool:
        """Cooperatively cancel one job.

        ``queued`` jobs settle ``cancelled`` without running; ``running``
        jobs get their token cancelled (the worker/gateway raises
        ``AgentCancelled`` at the next checkpoint). Terminal jobs return
        ``False`` — reconciliation reports their true state.
        """
        job = self._jobs.get(job_id)
        if job is None or job.state in TERMINAL_STATES:
            return False
        if job.state == "queued":
            self._settle(
                job, "cancelled",
                error="cancelled before execution",
                failure_class="cancelled",
            )
            return True
        # running (or any non-terminal, non-queued state): signal the token.
        job.token.cancel()
        return True

    # ---------------------------------------------------- orchestrator API

    def execute_pending(self, *, max_workers: int = 1) -> int:
        """Run queued jobs, optionally fanning out across worker threads.

        ``max_workers=1`` preserves deterministic legacy execution. Values
        above one execute independent ready jobs concurrently; dependency
        gating still occurs before each execution wave.
        """
        if isinstance(max_workers, bool) or not isinstance(max_workers, int) or max_workers < 1:
            raise ValueError("max_workers must be a positive integer")
        ready: list[_AgentJob] = []
        for job_id in list(self._order):
            job = self._jobs[job_id]
            if job.state != "queued":
                continue
            if self._cancel_all or job.token.cancelled():
                self._settle(job, "cancelled", error="cancelled before execution", failure_class="cancelled")
                continue
            job.state = "running"
            job.attempts += 1
            ready.append(job)
        if not ready:
            return 0
        if max_workers == 1 or len(ready) == 1:
            for job in ready:
                self._execute(job)
            return len(ready)
        with ThreadPoolExecutor(max_workers=min(max_workers, len(ready)),
                                thread_name_prefix="rama-agent") as pool:
            list(pool.map(self._execute, ready))
        return len(ready)

    def request_cancel_all(self) -> None:
        """Mark the runtime cancelled: queued jobs never execute."""
        self._cancel_all = True

    @property
    def cancel_all(self) -> bool:
        return self._cancel_all

    def has_queued(self) -> bool:
        return any(j.state == "queued" for j in self._jobs.values())

    def outcome_for(self, task_id: str) -> TaskOutcome | None:
        return self._outcomes.get(task_id)

    # ------------------------------------------------------------- internals

    def _loads(self) -> dict[str, int]:
        """Current parallel load per agent for least-loaded routing."""
        counts = Counter(
            j.agent_id for j in self._jobs.values()
            if j.agent_id is not None
            and j.state in ("queued", "running")
        )
        return dict(counts)

    def _prepare(self, job: _AgentJob) -> None:
        """Route the task to an agent and build its task context."""
        node = job.submission.node
        requirement = self._requirement_for(node)
        if not isinstance(requirement, AgentRequirement):
            raise TypeError(
                "requirement_for must return an AgentRequirement, got "
                f"{type(requirement).__name__}"
            )

        candidates = self._catalog.candidates(loads=self._loads())
        pin = (node.payload or {}).get("agent_id")
        if pin is not None:
            pin = str(pin).strip()
            candidates = [c for c in candidates if c.agent_id == pin]

        decision = select_agent(requirement, candidates)
        job.decision = decision
        if not decision.routed or decision.selected is None:
            reasons = "; ".join(
                f"{aid}: {', '.join(rs)}"
                for aid, rs in sorted(decision.rejected_reasons.items())
            )
            detail = decision.no_route_reason or "no route"
            if reasons:
                detail = f"{detail} [{reasons}]"
            raise _NoRoute(detail)

        candidate = decision.selected
        profile = candidate.profile
        job.agent_id = candidate.agent_id
        job.profile_key = profile.profile_key
        job.context = self._build_context(node, requirement, profile)

    def _build_context(
        self,
        node: TaskNode,
        requirement: AgentRequirement,
        profile: AgentProfile,
    ) -> AgentTaskContext:
        """Least-privilege ``AgentTaskContext`` for one mission task."""
        payload = node.payload or {}

        permitted_raw = payload.get(
            "permitted_tool_ids", payload.get("tool_ids")
        )
        if permitted_raw is None:
            permitted = set(requirement.required_tool_ids)
        else:
            permitted = {
                str(t).strip() for t in permitted_raw if str(t).strip()
            }
        # The context contract requires callers to pre-intersect with the
        # profile's declared tools; the worker re-checks and denies loudly.
        permitted &= set(profile.tool_ids)

        params: dict[str, Any] = {
            "mission_id": self._mission.mission_id,
            "run_id": self._mission.run_id,
            "scope": self._mission.scope,
            "actor": self._mission.actor,
            "task_kind": node.kind,
        }
        extra = payload.get("parameters")
        if extra is not None:
            if not isinstance(extra, Mapping):
                raise ValueError("payload['parameters'] must be a mapping")
            params.update(dict(extra))

        objective = (
            payload.get("objective")
            or payload.get("goal")
            or node.id
        )
        if not isinstance(objective, str) or not objective.strip():
            raise ValueError("task objective must be a non-empty string")

        resources = tuple(
            self._as_resource_ref(item)
            for item in (payload.get("authorized_resources") or ())
        )
        budget = self._as_budget(payload.get("budget"))

        return build_task_context(
            task_id=node.id,
            objective=objective.strip(),
            agent_profile_key=profile.profile_key,
            parent_task_id=self._parent_task_id,
            delegation_depth=1,
            authorized_resources=resources,
            permitted_tool_ids=permitted,
            budget=budget,
            trace_id=self._mission.trace_id or None,
            correlation_id=self._mission.run_id,
            parameters=params,
        )

    @staticmethod
    def _as_resource_ref(item: Any) -> ResourceRef:
        if isinstance(item, ResourceRef):
            return item
        if isinstance(item, Mapping):
            return ResourceRef.model_validate(dict(item))
        raise ValueError(
            f"authorized_resources entries must be ResourceRef or mapping, "
            f"got {type(item).__name__}"
        )

    @staticmethod
    def _as_budget(item: Any) -> TaskBudget | None:
        if item is None or isinstance(item, TaskBudget):
            return item
        if isinstance(item, Mapping):
            return TaskBudget.model_validate(dict(item))
        raise ValueError(
            f"budget must be a TaskBudget or mapping, got {type(item).__name__}"
        )

    def _execute(self, job: _AgentJob) -> None:
        """Run one prepared job: worker -> parent-side validation -> settle."""
        assert job.context is not None and job.agent_id is not None
        try:
            handoff = self._worker.run(
                job.agent_id,
                job.context,
                to_agent_id=self._to_agent_id,
                cancel=job.token,
            )
        except AgentCancelled as exc:
            self._settle(
                job, "cancelled", error=str(exc), failure_class="cancelled"
            )
            return
        except Exception as exc:  # noqa: BLE001 - no silent loss
            self._settle(
                job, "failed",
                error=f"{type(exc).__name__}: {exc}",
                failure_class=type(exc).__name__,
            )
            return

        job.handoff = handoff if isinstance(handoff, AgentHandoff) else None
        if self._cancel_all or job.token.cancelled():
            # Output produced after cancellation is untrusted.
            self._settle(
                job, "cancelled",
                error="cancelled during execution",
                failure_class="cancelled",
            )
            return
        if job.handoff is None:
            self._settle(
                job, "failed",
                error=(
                    f"worker returned {type(handoff).__name__}, "
                    "expected AgentHandoff"
                ),
                failure_class="invalid_handoff",
            )
            return

        try:
            validate_handoff(
                self._parent_ctx,
                job.handoff,
                resolver=self._resolver,
                approval_verifier=self._approval_verifier,
            )
        except HandoffValidationError as exc:
            self._settle(
                job, "failed",
                error="handoff validation failed: " + "; ".join(exc.reasons),
                failure_class="handoff_validation",
            )
            return
        except Exception as exc:  # noqa: BLE001 - resolver backend errors
            self._settle(
                job, "failed",
                error=f"{type(exc).__name__}: {exc}",
                failure_class=type(exc).__name__,
            )
            return

        status = job.handoff.status
        if status is HandoffStatus.SUCCEEDED:
            self._settle(job, "succeeded")
        else:
            self._settle(
                job, "failed",
                error=(
                    f"handoff status {status.value!r}: "
                    f"{job.handoff.summary or job.handoff.handoff_id}"
                ),
                failure_class=_TERMINAL_FAILURE_CLASS.get(status, status.value),
            )

    def _settle(
        self,
        job: _AgentJob,
        state: str,
        *,
        error: str | None = None,
        failure_class: str | None = None,
    ) -> None:
        job.state = state
        job.error = error
        job.failure_class = failure_class
        self._record_outcome(job)

    def _record_outcome(self, job: _AgentJob) -> None:
        if job.outcome is not None:
            return
        outcome = TaskOutcome(
            task_id=job.task_id,
            state=job.state,
            agent_id=job.agent_id,
            profile_key=job.profile_key,
            handoff=job.handoff,
            error=job.error,
            failure_class=job.failure_class,
            decision=job.decision,
        )
        with self._lock:
            if job.outcome is not None:
                return
            self._outcomes[job.task_id] = outcome
            job.outcome = outcome
        if self._on_outcome is not None:
            self._on_outcome(outcome)


# ------------------------------------------------------------ requirement

def _requirement_from_payload(node: TaskNode) -> AgentRequirement:
    """Default ``requirement_for``: read ``node.payload`` conventions."""
    payload = node.payload or {}
    raw = payload.get("agent_requirement", payload.get("requirement"))
    if raw is None:
        return AgentRequirement()
    if isinstance(raw, AgentRequirement):
        return raw
    if not isinstance(raw, Mapping):
        raise ValueError(
            "agent_requirement must be an AgentRequirement or mapping, "
            f"got {type(raw).__name__}"
        )
    known = set(_REQ_SET_FIELDS) | set(_REQ_INT_FIELDS) | set(_REQ_BOOL_FIELDS)
    unknown = set(raw) - known
    if unknown:
        raise ValueError(
            "unknown agent_requirement fields: " + ", ".join(sorted(unknown))
        )
    kwargs: dict[str, Any] = {}
    for name in _REQ_SET_FIELDS:
        if name in raw:
            kwargs[name] = frozenset(
                str(v).strip() for v in raw[name] if str(v).strip()
            )
    for name in _REQ_INT_FIELDS:
        if name in raw:
            kwargs[name] = int(raw[name])
    for name in _REQ_BOOL_FIELDS:
        if name in raw:
            kwargs[name] = bool(raw[name])
    return AgentRequirement(**kwargs)


# ------------------------------------------------------------- orchestrator

class MissionOrchestrator:
    """Drive a mission graph through catalog-routed agent execution.

    Construct directly with a validated ``graph``/``plan``/``context``
    triple (output of ``ExecutionCoordinator.plan``), or via
    :meth:`from_nodes` which plans first. ``worker`` is the
    :class:`AgentWorkerAdapter` (or any object with the same ``run``
    signature); ``catalog`` supplies routing candidates.

    Drive it with :meth:`step` (one dispatch+execute iteration,
    deterministic — for tests/schedulers) or :meth:`run` (blocking loop,
    injectable ``sleep``/``clock``). :meth:`report` snapshots the
    :class:`OrchestrationReport`; :meth:`cancel` cooperatively cancels
    the whole mission.
    """

    def __init__(
        self,
        *,
        graph: GraphPlan,
        plan: DispatchPlan,
        context: MissionContext,
        catalog: CatalogService,
        worker: AgentWorkerAdapter,
        max_parallel: int | None = None,
        poll_interval: float = 0.05,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        requirement_for: Callable[[TaskNode], AgentRequirement] | None = None,
        parent_task_id: str | None = None,
        parent_agent_id: str | None = None,
        resolver: HandoffRefResolver | None = None,
        approval_verifier: ApprovalVerifier | None = None,
        on_event: Callable | None = None,
        on_outcome: Callable[[TaskOutcome], None] | None = None,
        concurrent_workers: int = 1,
        checkpoint_store: Any | None = None,
        resume_from_checkpoints: bool = False,
    ) -> None:
        if not isinstance(catalog, CatalogService):
            raise TypeError("catalog must be a CatalogService")
        self._graph = graph
        self._plan = plan
        self._context = context
        self._parent_task_id = parent_task_id or context.mission_id
        self._poll_interval = float(poll_interval)
        self._sleep = sleep
        self._clock = clock
        self._timed_out = False

        if isinstance(concurrent_workers, bool) or not isinstance(concurrent_workers, int) or concurrent_workers < 1:
            raise ValueError("concurrent_workers must be a positive integer")
        self._concurrent_workers = concurrent_workers
        self._checkpoint_store = checkpoint_store

        def persist_outcome(outcome: TaskOutcome) -> None:
            if self._checkpoint_store is not None:
                node = graph.node(outcome.task_id)
                self._checkpoint_store.append(
                    scope=context.scope,
                    mission_id=context.mission_id,
                    task_id=outcome.task_id,
                    run_id=context.run_id,
                    input_fingerprint=context.fingerprint_for(node),
                    state={
                        "status": outcome.state,
                        "agent_id": outcome.agent_id,
                        "profile_key": outcome.profile_key,
                        "failure_class": outcome.failure_class,
                    },
                    metadata={"kind": "agent_task_outcome", "schema_version": SCHEMA_VERSION},
                    owner=context.actor if context.actor != "system" else None,
                )
            if on_outcome is not None:
                on_outcome(outcome)

        self.runtime = AgentJobRuntime(
            mission=context,
            worker=worker,
            catalog=catalog,
            parent_task_id=self._parent_task_id,
            to_agent_id=parent_agent_id,
            requirement_for=requirement_for,
            resolver=resolver,
            approval_verifier=approval_verifier,
            on_outcome=persist_outcome,
        )
        self._dispatch = DispatchRun(
            graph=graph,
            plan=plan,
            context=context,
            runtime=self.runtime,
            max_parallel=max_parallel,
            on_event=on_event,
        )
        if resume_from_checkpoints:
            if checkpoint_store is None:
                raise ValueError("resume_from_checkpoints requires checkpoint_store")
            completed: set[str] = set()
            for entry in plan.entries:
                envelope = checkpoint_store.latest(
                    scope=context.scope, mission_id=context.mission_id,
                    task_id=entry.task_id, run_id=context.run_id,
                    owner=context.actor if context.actor != "system" else None,
                )
                if envelope is None:
                    continue
                envelope.validate_context(
                    mission_id=context.mission_id, task_id=entry.task_id,
                    run_id=context.run_id,
                    input_fingerprint=entry.fingerprint,
                )
                if envelope.state.get("status") == "succeeded":
                    if not set(entry.dependencies).issubset(completed):
                        continue
                    completed.add(entry.task_id)
            if completed:
                self._dispatch.restore_completed(completed)

    # ------------------------------------------------------- constructors

    @classmethod
    def from_nodes(
        cls,
        nodes: Iterable[TaskNode],
        *,
        context: MissionContext,
        catalog: CatalogService,
        worker: AgentWorkerAdapter,
        **kwargs: Any,
    ) -> MissionOrchestrator:
        """Plan ``nodes`` via ``ExecutionCoordinator`` then orchestrate."""
        graph, plan = ExecutionCoordinator().plan(nodes, context)
        return cls(
            graph=graph, plan=plan, context=context,
            catalog=catalog, worker=worker, **kwargs,
        )

    # ------------------------------------------------------------- public

    @property
    def max_parallel(self) -> int:
        return self._dispatch.max_parallel

    @property
    def cancel_requested(self) -> bool:
        return self._dispatch.cancel_requested

    @property
    def events(self) -> list:
        """All ``TaskEvent``s emitted by the underlying dispatch run."""
        return self._dispatch.events

    @property
    def in_flight(self) -> dict[str, str]:
        """``task_id -> job_id`` for submitted non-terminal tasks."""
        return self._dispatch.in_flight

    def active(self) -> bool:
        return self._dispatch.active() or self.runtime.has_queued()

    def step(self) -> bool:
        """One iteration: dispatch reconcile/submit, then execute queued jobs.

        Returns ``True`` while work remains. Deterministic — safe to drive
        manually from tests.
        """
        active = self._dispatch.step()
        self.runtime.execute_pending(max_workers=self._concurrent_workers)
        return active or self.runtime.has_queued()

    def run(self, *, timeout: float | None = None) -> OrchestrationReport:
        """Drive :meth:`step` until done or ``timeout`` (seconds) hits.

        On timeout the run stops stepping; in-flight agent runs are
        synchronous so at most the *queued* remainder is left — call
        :meth:`cancel` first if you want them stopped.
        """
        deadline = None if timeout is None else self._clock() + timeout
        while self.step():
            if deadline is not None and self._clock() >= deadline:
                self._timed_out = True
                break
            self._sleep(self._poll_interval)
        return self.report()

    def cancel(self) -> int:
        """Cooperatively cancel the whole mission.

        Pending (never-submitted) tasks are cancelled pre-dispatch;
        submitted jobs get ``runtime.cancel`` (queued → cancelled
        immediately, running → token cancelled). Returns the number of
        ``port.cancel`` calls accepted, mirroring ``DispatchRun.cancel``.
        """
        self.runtime.request_cancel_all()
        return self._dispatch.cancel()

    def report(self) -> OrchestrationReport:
        """Current outcome snapshot (also the return of :meth:`run`)."""
        dispatch = self._dispatch.report()
        failed_map = dict(dispatch.failed)
        outcomes: list[TaskOutcome] = []
        for entry in self._plan.entries:
            tid = entry.task_id
            if tid in dispatch.succeeded:
                state = "succeeded"
            elif tid in failed_map:
                state = "failed"
            elif tid in dispatch.cancelled:
                state = "cancelled"
            elif tid in dispatch.blocked:
                state = "blocked"
            else:
                state = "pending"
            recorded = self.runtime.outcome_for(tid)
            if recorded is not None:
                # Dispatch state is authoritative; the recorded outcome
                # contributes agent binding / handoff / runtime error.
                error = recorded.error or failed_map.get(tid)
                outcomes.append(
                    replace(recorded, state=state, error=error)
                )
            else:
                outcomes.append(
                    TaskOutcome(
                        task_id=tid,
                        state=state,
                        error=failed_map.get(tid),
                    )
                )
        return OrchestrationReport(
            mission_id=self._plan.mission_id,
            run_id=self._plan.run_id,
            scope=self._plan.scope,
            dispatch=dispatch,
            outcomes=tuple(outcomes),
            timed_out=self._timed_out,
        )


__all__ = [
    "SCHEMA_VERSION",
    "AgentJobRuntime",
    "MissionOrchestrator",
    "OrchestrationReport",
    "TaskOutcome",
]
