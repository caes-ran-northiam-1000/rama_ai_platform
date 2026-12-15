"""Live dispatch coordinator — Wave-3 runtime over ``JobRuntimePort``.

:class:`ExecutionCoordinator.plan` (see :mod:`.coordinator`) produces a
validated, ordered :class:`~.coordinator.DispatchPlan` but performs ZERO
runtime calls. This module is the other half: :class:`DispatchRun` takes
that plan plus a :class:`~.coordinator.JobRuntimePort` (e.g. the real
:class:`~.job_adapter.SydneyJobAdapter` over ``JobStore``) and actually
drives execution:

- **Ready-task dispatch under ``max_parallel``** — each :meth:`DispatchRun.step`
  reconciles in-flight jobs via ``port.status``, then submits as many
  dependency-satisfied tasks as free slots allow, in deterministic plan order.
- **Dependency gating** — a task is submitted only when EVERY dependency has
  reached ``succeeded``. A dependency that ends ``failed`` or ``cancelled``
  permanently blocks its dependents (transitively); blocked tasks are never
  submitted.
- **Failure blocking** — the job runtime owns retries (``JobStore.fail``
  requeues until ``max_attempts``); the dispatcher only sees terminal states.
  A terminal ``failed``/``cancelled`` job blocks downstream tasks — there is
  no coordinator-level retry and no partial-success propagation.
- **Cooperative cancel** — :meth:`DispatchRun.cancel` flips the run to
  cancel-requested, cancels every in-flight job through ``port.cancel``
  (queued -> ``cancelled`` immediately, running -> ``cancel_requested`` flag
  polled by the worker), and marks all not-yet-submitted tasks ``cancelled``
  so nothing new is dispatched. In-flight jobs are still reconciled to their
  true terminal state (a job that finishes ``succeeded`` despite the cancel
  request is reported as succeeded).
- **Idempotent resubmit** — submissions carry the scope-bound fingerprint;
  re-dispatching the same plan/context through an idempotent port dedups to
  the same job ids (see :mod:`.job_adapter`). A fresh :class:`DispatchRun`
  over an already-completed plan re-submits, dedups, observes terminal
  states, and completes without duplicating work.

Library-level only: no router, no DB, no threads. Callers drive :meth:`step`
manually (deterministic tests, external schedulers) or :meth:`run` (blocking
poll loop with injectable ``sleep``/``clock`` for tests).

Known gaps (honest, not faked)
------------------------------
- **No checkpoint/resume of DispatchRun state** — the run object is
  in-memory. Crash recovery = construct a new ``DispatchRun`` over the same
  plan/context/port; idempotent submissions dedup and terminal jobs are
  observed, but *which* tasks were blocked/failed must be re-derived (it is
  deterministic from job states, so this is safe but re-polls).
- **No coordinator-level retry** — retry policy is enforced inside the job
  runtime via ``max_attempts``; ``RetryPolicy.should_retry`` is NOT consulted
  here because the port contract exposes no failure classification beyond
  the terminal ``failed`` state.
- **``port.status`` errors other than ``KeyError`` propagate** — a broken
  adapter fails loudly on the next :meth:`step` rather than spinning until
  timeout.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from collections.abc import Callable, Iterable, Mapping

from .coordinator import (
    DispatchPlan,
    JobRuntimePort,
    MissionContext,
)
from .events import TaskEvent
from .graph import GraphPlan

SCHEMA_VERSION = "v5.dispatch/1"

# Normalized terminal states a JobRuntimePort may report (identical strings
# to contracts.TaskState / sydney_jobs lifecycle for the representable set).
TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})


@dataclass(frozen=True)
class DispatchReport:
    """Final (or snapshot) outcome of one :class:`DispatchRun`.

    ``blocked`` lists tasks that can never run because a dependency failed
    or was cancelled; ``pending`` lists tasks never submitted (run ended —
    timeout or cancel — while they were still waiting for a free slot or
    for in-flight siblings). ``ok`` is True only when every task succeeded.
    """
    mission_id: str
    run_id: str
    scope: str
    succeeded: tuple[str, ...]
    failed: tuple[tuple[str, str], ...]      # (task_id, error) in plan order
    cancelled: tuple[str, ...]
    blocked: tuple[str, ...]
    pending: tuple[str, ...]
    timed_out: bool = False
    cancel_requested: bool = False
    schema_version: str = SCHEMA_VERSION

    def ok(self) -> bool:
        """True iff every planned task reached ``succeeded``."""
        return not (self.failed or self.cancelled or self.blocked
                    or self.pending or self.timed_out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "mission_id": self.mission_id,
            "run_id": self.run_id,
            "scope": self.scope,
            "ok": self.ok(),
            "timed_out": self.timed_out,
            "cancel_requested": self.cancel_requested,
            "succeeded": list(self.succeeded),
            "failed": dict(self.failed),
            "cancelled": list(self.cancelled),
            "blocked": list(self.blocked),
            "pending": list(self.pending),
        }


class DispatchRun:
    """Stateful dispatcher: one plan + one runtime port + one mission run.

    Parameters
    ----------
    graph, plan:
        Output of ``ExecutionCoordinator.plan(...)`` — ``graph`` supplies
        the :class:`TaskNode`s for submission materialization, ``plan`` the
        deterministic entry order / dependency metadata.
    context:
        :class:`MissionContext` binding mission/run/scope/actor/trace.
    runtime:
        :class:`JobRuntimePort` implementation (e.g. ``SydneyJobAdapter``).
    max_parallel:
        Max simultaneously in-flight (submitted, non-terminal) jobs.
        ``None`` -> ``context.limits.max_concurrency`` when > 0, else
        unlimited (all ready tasks submitted in one pass).
    poll_interval, sleep, clock:
        Poll-loop tuning for :meth:`run`. ``sleep``/``clock`` are injectable
        so tests never wait on real time.
    on_event:
        Optional callback invoked with every emitted :class:`TaskEvent`
        (submitted / succeeded / failed / cancelled). Events are ALWAYS
        recorded on ``run.events`` regardless of the callback.
    """

    def __init__(self, *, graph: GraphPlan, plan: DispatchPlan,
                 context: MissionContext, runtime: JobRuntimePort,
                 max_parallel: int | None = None,
                 poll_interval: float = 0.05,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 on_event: Callable[[TaskEvent], None] | None = None) -> None:
        if plan.mission_id != context.mission_id \
                or plan.run_id != context.run_id \
                or plan.scope != context.scope:
            raise ValueError(
                "DispatchRun plan/context mismatch: plan "
                f"({plan.mission_id}/{plan.run_id}/{plan.scope}) vs context "
                f"({context.mission_id}/{context.run_id}/{context.scope})")
        if max_parallel is not None and max_parallel < 1:
            raise ValueError("max_parallel must be >= 1")
        self._graph = graph
        self._plan = plan
        self._context = context
        self._runtime = runtime
        if max_parallel is not None:
            self._max_parallel = max_parallel
        elif context.limits.max_concurrency > 0:
            self._max_parallel = context.limits.max_concurrency
        else:
            self._max_parallel = len(plan.entries) or 1
        self._poll_interval = float(poll_interval)
        self._sleep = sleep
        self._clock = clock
        self._on_event = on_event

        self._succeeded: set[str] = set()
        self._failed: dict[str, str] = {}
        self._cancelled: set[str] = set()
        self._blocked: set[str] = set()
        self._pending_cancelled: set[str] = set()  # cancelled pre-submit
        self._jobs: dict[str, str] = {}            # task_id -> job_id
        self._cancel_requested = False
        self._timed_out = False
        self.events: list[TaskEvent] = []

    # ------------------------------------------------------------- public

    @property
    def max_parallel(self) -> int:
        return self._max_parallel

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_requested

    @property
    def timed_out(self) -> bool:
        return self._timed_out

    @property
    def in_flight(self) -> dict[str, str]:
        """Snapshot of ``task_id -> job_id`` for submitted non-terminal jobs."""
        return dict(self._jobs)

    def active(self) -> bool:
        """True while any task is still pending-submission or in-flight."""
        terminal = (self._succeeded | set(self._failed)
                    | self._cancelled | self._pending_cancelled
                    | self._blocked)
        return any(e.task_id not in terminal for e in self._plan.entries)

    def restore_completed(self, task_ids: Iterable[str]) -> None:
        """Restore validated successful task IDs before a resumed run starts."""
        if self.events or self._jobs or self._succeeded or self._failed or self._cancelled:
            raise RuntimeError("dispatch state can only be restored before execution")
        known = {entry.task_id: entry for entry in self._plan.entries}
        requested = {str(task_id) for task_id in task_ids}
        unknown = requested - set(known)
        if unknown:
            raise ValueError("cannot restore unknown task IDs: " + ", ".join(sorted(unknown)))
        restored: set[str] = set()
        for entry in self._plan.entries:
            if entry.task_id not in requested:
                continue
            if not set(entry.dependencies).issubset(restored):
                raise ValueError(
                    f"cannot restore {entry.task_id}: dependencies are not restored")
            restored.add(entry.task_id)
        self._succeeded.update(restored)

    def step(self) -> bool:
        """One dispatch iteration: reconcile -> block -> submit.

        Returns ``True`` while the run is still active. Deterministic —
        safe to call from tests or an external scheduler; performs at most
        one ``port.status`` poll per in-flight job and submits up to the
        free-slot count of ready tasks.
        """
        self._reconcile()
        self._mark_blocked()
        self._submit_ready()
        return self.active()

    def run(self, *, timeout: float | None = None) -> DispatchReport:
        """Drive :meth:`step` until the run finishes or ``timeout`` hits.

        ``timeout=None`` waits indefinitely (the runtime's own
        ``max_attempts``/lease bounds are the backstop). On timeout the run
        stops stepping and reports ``timed_out=True`` — in-flight jobs are
        left running; call :meth:`cancel` first if you want them stopped.
        """
        deadline = None if timeout is None else self._clock() + timeout
        while self.step():
            if deadline is not None and self._clock() >= deadline:
                self._timed_out = True
                break
            self._sleep(self._poll_interval)
        return self.report()

    def cancel(self) -> int:
        """Request cooperative cancellation of the whole run.

        - Every in-flight job gets ``runtime.cancel(job_id)`` (queued jobs
          cancel immediately; running jobs get the cooperative flag).
        - Every not-yet-submitted task is marked cancelled — nothing new is
          ever dispatched after this call.
        - In-flight jobs keep reconciling to their true terminal state; a
          job that completes ``succeeded`` anyway is reported as such.

        Returns the number of ``port.cancel`` calls that returned ``True``.
        Idempotent: repeated calls re-issue cancel only for jobs still
        in flight (ports treat repeat cancels as accepted/no-op).
        """
        self._cancel_requested = True
        accepted = 0
        # Never-dispatched tasks are cancelled outright — they have no job
        # to signal and must not be submitted later.
        terminal = (self._succeeded | set(self._failed) | self._cancelled
                    | self._pending_cancelled | self._blocked)
        for entry in self._plan.entries:
            tid = entry.task_id
            if tid in terminal or tid in self._jobs:
                continue
            self._pending_cancelled.add(tid)
            self._emit("cancelled", tid, attempt=0,
                       payload={"reason": "cancelled_before_dispatch"})
        for job_id in self._jobs.values():
            try:
                if self._runtime.cancel(job_id):
                    accepted += 1
            except Exception:  # noqa: BLE001 - cancel is best-effort
                # Port-level cancel failures (unknown job, terminal race)
                # are non-fatal: reconciliation observes the true state.
                continue
        return accepted

    def report(self) -> DispatchReport:
        """Current outcome snapshot (also the return of :meth:`run`)."""
        def ordered(ids: Iterable[str]) -> tuple[str, ...]:
            rank = {e.task_id: i for i, e in enumerate(self._plan.entries)}
            return tuple(sorted(ids, key=lambda t: rank[t]))

        failed_items = tuple(
            (tid, self._failed[tid])
            for tid in ordered(self._failed))
        cancelled = (self._cancelled | self._pending_cancelled)
        pending = tuple(
            e.task_id for e in self._plan.entries
            if e.task_id not in (self._succeeded | set(self._failed)
                                 | cancelled | self._blocked)
            and e.task_id not in self._jobs)
        return DispatchReport(
            mission_id=self._plan.mission_id,
            run_id=self._plan.run_id,
            scope=self._plan.scope,
            succeeded=ordered(self._succeeded),
            failed=failed_items,
            cancelled=ordered(cancelled),
            blocked=ordered(self._blocked),
            pending=pending,
            timed_out=self._timed_out,
            cancel_requested=self._cancel_requested,
        )

    # ------------------------------------------------------------ internals

    def _emit(self, kind: str, task_id: str, *, attempt: int = 0,
              failure_class: str = "", payload: Mapping[str, Any] | None = None
              ) -> None:
        event = TaskEvent(
            kind=kind,
            mission_id=self._plan.mission_id,
            task_id=task_id,
            run_id=self._plan.run_id,
            scope=self._plan.scope,
            actor=self._context.actor,
            trace_id=self._context.trace_id,
            attempt=attempt,
            failure_class=failure_class,
            payload=dict(payload or {}),
        )
        self.events.append(event)
        if self._on_event is not None:
            self._on_event(event)

    @staticmethod
    def _status_state(status: Mapping[str, Any]) -> str:
        """Normalize a port status dict to a lowercase state string."""
        return str(status.get("state") or status.get("status") or "").lower()

    def _reconcile(self) -> None:
        """Poll every in-flight job once; fold terminal states into sets."""
        for task_id, job_id in list(self._jobs.items()):
            try:
                status = self._runtime.status(job_id)
            except KeyError:
                # The runtime lost the job — treat as terminal failure
                # rather than spinning until timeout.
                self._jobs.pop(task_id)
                self._failed[task_id] = "job lost: status() raised KeyError"
                self._emit("failed", task_id, failure_class="unknown",
                           payload={"job_id": job_id, "error": "job_lost"})
                continue
            state = self._status_state(status)
            if state == "succeeded":
                self._jobs.pop(task_id)
                self._succeeded.add(task_id)
                self._emit("succeeded", task_id,
                           attempt=int(status.get("attempts") or 0),
                           payload={"job_id": job_id,
                                    "result": status.get("result")})
            elif state == "failed":
                self._jobs.pop(task_id)
                error = str(status.get("error") or "job failed")
                self._failed[task_id] = error
                self._emit("failed", task_id,
                           attempt=int(status.get("attempts") or 0),
                           failure_class=str(
                               status.get("failure_class") or "unknown"),
                           payload={"job_id": job_id, "error": error})
            elif state == "cancelled":
                self._jobs.pop(task_id)
                self._cancelled.add(task_id)
                self._emit("cancelled", task_id,
                           attempt=int(status.get("attempts") or 0),
                           payload={"job_id": job_id})
            # Any other state (queued/running/paused/...) stays in flight.

    def _mark_blocked(self) -> None:
        """Transitively block tasks whose dependencies cannot succeed.

        A task is blocked when ANY dependency ended ``failed`` or
        ``cancelled`` (including pre-dispatch cancels). Plan entries are
        level-ordered so a single forward pass propagates blocking through
        arbitrarily deep chains.
        """
        dead = set(self._failed) | self._cancelled | self._pending_cancelled
        for entry in self._plan.entries:
            tid = entry.task_id
            if tid in self._succeeded or tid in dead or tid in self._blocked:
                continue
            if tid in self._jobs:
                continue  # already dispatched; its own outcome decides
            if any(dep in dead or dep in self._blocked
                   for dep in entry.dependencies):
                self._blocked.add(tid)

    def _submit_ready(self) -> None:
        """Submit dependency-satisfied tasks up to the free-slot count."""
        if self._cancel_requested:
            return  # cancel() already cancelled all pending tasks
        free = self._max_parallel - len(self._jobs)
        if free <= 0:
            return
        dead = (self._succeeded | set(self._failed) | self._cancelled
                | self._pending_cancelled | self._blocked)
        for entry in self._plan.entries:
            if free <= 0:
                break
            tid = entry.task_id
            if tid in dead or tid in self._jobs:
                continue
            if not all(dep in self._succeeded for dep in entry.dependencies):
                continue
            submission = self._plan.submission_for(
                self._context, self._graph, tid)
            job_id = self._runtime.submit(submission)
            self._jobs[tid] = str(job_id)
            free -= 1
            self._emit("submitted", tid,
                       payload={"job_id": str(job_id),
                                "fingerprint": submission.fingerprint,
                                "idempotent": submission.idempotent})


def dispatch_plan(graph: GraphPlan, plan: DispatchPlan,
                  context: MissionContext, runtime: JobRuntimePort,
                  **kwargs: Any) -> DispatchRun:
    """Convenience constructor for :class:`DispatchRun`."""
    return DispatchRun(graph=graph, plan=plan, context=context,
                       runtime=runtime, **kwargs)


__all__ = [
    "SCHEMA_VERSION",
    "TERMINAL_STATES",
    "DispatchReport",
    "DispatchRun",
    "dispatch_plan",
]
