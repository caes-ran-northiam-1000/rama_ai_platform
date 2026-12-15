"""Agent run scheduler — resource & concurrency governance for agent tasks.

This module is the *admission + ordering* layer above the agent contract
modules (``catalog``/``profiles``/``routing``) and below any runtime. It
answers one question per queued work item: "may this agent task occupy a
slot *right now*, and if not, where does it wait?" It performs NO I/O, NO
threads and NO runtime calls — callers drive it synchronously:

- ``submit(request)`` validates budgets/backpressure, enqueues, then runs
  a promotion pass and returns an :class:`AdmissionResult` telling the
  caller whether the task was ``dispatched`` (slot granted — the caller
  must later ``release`` it), ``queued`` (waiting for capacity), or
  ``rejected`` (policy/budget/backpressure denial with a reason).
- ``release(task_id, actual_cost=...)`` frees the slot, reconciles the
  mission cost ledger, and promotes the next best candidate.
- ``tick()`` re-runs promotion (e.g. after a rate-limit bucket refills or
  the clock advances) and returns newly dispatched task ids.
- ``cancel(task_id)`` withdraws a *queued* task; running tasks are not
  recalled (use ``release``).

Governance enforced here (all pure, all injectable):

- **Global semaphore** — at most ``max_concurrent_runs`` dispatched
  (queued-but-not-released) tasks across ALL agents/missions.
- **Per-agent cap** — a task may not dispatch while its agent instance
  already holds ``profile.max_parallel_tasks`` slots. Profiles resolve
  through an injected ``CatalogService`` (registration → pinned
  ``profile_key`` → profile) or a ``profile_for`` callable; unknown agents
  fall back to ``default_agent_cap`` (conservative default 1).
- **Per-mission budget** — ``MissionBudget.max_tasks`` caps the number of
  admitted (queued + running) tasks per mission; ``max_cost`` caps
  cumulative spend where ``spent + committed_estimates`` must fit. Both
  are enforced at submit (reject) and re-checked at promotion.
- **Priority ordering** — mission ``criticality`` (named rank or int,
  higher wins) beats ``deadline`` (absolute clock value, earlier wins,
  ``None`` = no deadline) beats FIFO enqueue order.
- **Fairness** — within one (criticality, deadline) class, missions are
  served round-robin by least-recently-dispatched order so a single busy
  mission cannot monopolize equal-priority capacity.
- **Starvation guard** — queued items gain ``aging_boost`` criticality
  ranks per ``aging_interval_seconds`` waited (capped at
  ``aging_max_boost``), so low-priority work eventually preempts.
- **Backpressure** — ``max_queue_size`` bounds the pending queue; submit
  beyond it is rejected ``queue_full`` rather than growing memory without
  limit. Mission budgets reject with ``mission_task_budget`` /
  ``mission_cost_budget``.
- **Provider rate limits** — an optional ``{provider: TokenBucket}``
  mapping; a candidate whose provider bucket cannot spare a token is
  skipped for that promotion pass (other providers may still dispatch).
  Buckets are caller-owned so refill policy stays outside this module.

Integration with ``execution.dispatch.DispatchRun``: build the run with
``max_parallel=scheduler.max_parallel_for(agent_id)`` so the in-run cap
never exceeds what the scheduler will actually grant, and feed
``scheduler.loads()`` into ``catalog.candidates(loads=...)`` so routing
sees scheduler-authoritative load.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable, Mapping

from .catalog import CatalogService, UnknownAgentError, UnknownProfileError
from .profiles import AgentProfile

SCHEMA_VERSION = "v5.agents.scheduler/1"

#: Named criticality ranks. Higher value = more urgent. Callers may pass
#: raw ints instead, or supply their own ``criticality_ranks`` mapping.
CRITICALITY_RANKS: dict[str, int] = {
    "low": 0,
    "normal": 1,
    "high": 2,
    "critical": 3,
}

#: Default per-agent concurrency when the agent's profile cannot be
#: resolved — conservative: unknown agents get one slot, not unlimited.
DEFAULT_AGENT_CAP = 1


class SchedulerError(Exception):
    """Base class for scheduler failures."""


class UnknownTaskError(SchedulerError):
    """Raised when releasing/cancelling a task the scheduler does not track."""


@dataclass(frozen=True)
class ScheduleRequest:
    """One unit of schedulable agent work.

    ``task_id`` must be unique across queued + running tasks (duplicates
    are rejected). ``deadline`` is an absolute value on the scheduler's
    injected clock (``time.monotonic`` by default); ``None`` means no
    deadline. Deadlines influence ORDER only — an expired deadline does
    not fail the task. ``estimated_cost`` is the caller's cost forecast,
    charged against mission cost budgets until ``release`` reconciles the
    actual. ``provider`` selects a :class:`TokenBucket` from
    ``rate_limiters`` (``None`` = unlimited).
    """

    task_id: str
    agent_id: str
    mission_id: str = "default"
    criticality: int | str = "normal"
    deadline: float | None = None
    estimated_cost: float = 0.0
    provider: str | None = None
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("task_id", "agent_id", "mission_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        if self.deadline is not None and (
            isinstance(self.deadline, bool)
            or not isinstance(self.deadline, (int, float))
            or not math.isfinite(self.deadline)
        ):
            raise ValueError("deadline must be a finite number or None")
        if (
            not isinstance(self.estimated_cost, (int, float))
            or isinstance(self.estimated_cost, bool)
            or not math.isfinite(self.estimated_cost)
            or self.estimated_cost < 0
        ):
            raise ValueError("estimated_cost must be a finite non-negative number")
        if self.provider is not None and not str(self.provider).strip():
            raise ValueError("provider must be a non-empty string or None")
        object.__setattr__(self, "payload", dict(self.payload or {}))


@dataclass(frozen=True)
class MissionBudget:
    """Per-mission admission limits.

    ``max_tasks`` caps admitted tasks (queued + running) for the mission —
    submissions beyond it are rejected ``mission_task_budget``.
    ``max_cost`` caps cumulative spend: ``spent_cost`` (actual, from
    releases) plus committed estimates (queued + running) must fit or the
    submission is rejected ``mission_cost_budget``. ``None`` = unbounded.
    """

    max_tasks: int | None = None
    max_cost: float | None = None

    def __post_init__(self) -> None:
        if self.max_tasks is not None and (
            not isinstance(self.max_tasks, int)
            or isinstance(self.max_tasks, bool)
            or self.max_tasks < 1
        ):
            raise ValueError("max_tasks must be a positive int or None")
        if self.max_cost is not None and (
            not isinstance(self.max_cost, (int, float))
            or isinstance(self.max_cost, bool)
            or not math.isfinite(self.max_cost)
            or self.max_cost < 0
        ):
            raise ValueError("max_cost must be a finite non-negative number or None")


@dataclass(frozen=True)
class AdmissionResult:
    """Outcome of ``AgentScheduler.submit``.

    ``status`` is ``"dispatched"`` (a slot was granted — the caller owns
    the task until ``release``), ``"queued"`` (admitted, waiting for
    capacity) or ``"rejected"`` (not admitted; ``reason`` explains).
    """

    status: str  # "dispatched" | "queued" | "rejected"
    task_id: str
    reason: str = ""
    schema_version: str = SCHEMA_VERSION

    @property
    def admitted(self) -> bool:
        return self.status in ("dispatched", "queued")


@dataclass(frozen=True)
class ReleaseReceipt:
    """Outcome of ``AgentScheduler.release`` — cost reconciliation record."""

    task_id: str
    mission_id: str
    estimated_cost: float
    actual_cost: float
    mission_spent_cost: float
    schema_version: str = SCHEMA_VERSION


@dataclass(frozen=True)
class MissionUsageSnapshot:
    """Read-only per-mission accounting view."""

    mission_id: str
    admitted: int          # queued + running
    running: int
    queued: int
    committed_cost: float  # spent + running estimates + queued estimates
    spent_cost: float
    max_tasks: int | None
    max_cost: float | None


class TokenBucket:
    """Continuous-refill token bucket for provider rate limiting.

    ``rate_per_second`` tokens accrue up to ``burst`` capacity; every
    dispatched task consumes one token via ``try_take``. The clock is
    injectable so tests drive refill deterministically. ``rate_per_second
    <= 0`` yields a bucket that never refills (burst-only).
    """

    def __init__(
        self,
        rate_per_second: float,
        burst: float,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (isinstance(rate_per_second, bool)
                or not isinstance(rate_per_second, (int, float))
                or not math.isfinite(rate_per_second) or rate_per_second < 0):
            raise ValueError("rate_per_second must be finite and >= 0")
        if (isinstance(burst, bool) or not isinstance(burst, (int, float))
                or not math.isfinite(burst) or burst <= 0):
            raise ValueError("burst must be finite and > 0")
        self._rate = float(rate_per_second)
        self._burst = float(burst)
        self._tokens = float(burst)
        self._last = float(clock())
        self._clock = clock

    def _refill(self, now: float) -> None:
        elapsed = max(0.0, now - self._last)
        self._last = now
        if self._rate > 0 and elapsed > 0:
            self._tokens = min(self._burst, self._tokens + elapsed * self._rate)

    def try_take(self, tokens: float = 1.0) -> bool:
        """Consume ``tokens`` if available; returns False when short."""
        if tokens <= 0:
            return True
        now = self._clock()
        self._refill(now)
        if self._tokens >= tokens:
            self._tokens -= tokens
            return True
        return False

    def available(self) -> float:
        """Current token count after refill (does not consume)."""
        now = self._clock()
        self._refill(now)
        return self._tokens


@dataclass
class _QueuedItem:
    request: ScheduleRequest
    seq: int
    enqueued_at: float
    crit_rank: int  # resolved at submit


@dataclass
class _RunningItem:
    request: ScheduleRequest
    dispatched_at: float


@dataclass
class _MissionUsage:
    admitted: int = 0          # queued + running
    queued_cost: float = 0.0   # sum of queued estimated_cost
    running_cost: float = 0.0  # sum of running estimated_cost
    spent_cost: float = 0.0    # cumulative actual spend (never refunded)

    @property
    def committed_cost(self) -> float:
        return self.spent_cost + self.running_cost + self.queued_cost


ProfileFor = Callable[[str], "AgentProfile | None"]


class AgentScheduler:
    """Concurrency/budget/priority governor for agent task dispatch.

    Parameters
    ----------
    max_concurrent_runs:
        Global semaphore — max simultaneously dispatched (not yet
        released) tasks across all agents and missions.
    max_queue_size:
        Backpressure bound on queued (admitted, not dispatched) tasks.
        ``None`` = unbounded queue (still budget-limited per mission).
    catalog / profile_for:
        Profile resolution for the per-agent cap. ``catalog`` is a
        :class:`CatalogService` (agent_id → registration → pinned
        profile); ``profile_for`` is a direct ``agent_id -> AgentProfile``
        callable. ``profile_for`` wins when both are given. Unresolvable
        agents get ``default_agent_cap`` slots.
    default_agent_cap:
        Concurrency assumed for agents whose profile cannot be resolved.
    mission_budgets:
        ``{mission_id: MissionBudget}`` (plain dicts with ``max_tasks`` /
        ``max_cost`` keys are coerced). Missions without an entry are
        unbounded.
    criticality_ranks:
        Named-rank → int mapping merged over :data:`CRITICALITY_RANKS`.
        Integer criticalities pass through unchanged.
    aging_interval_seconds / aging_boost / aging_max_boost:
        Starvation guard: each full interval a task waits adds
        ``aging_boost`` to its effective criticality, capped at
        ``aging_max_boost`` total added ranks. ``aging_interval_seconds
        <= 0`` disables aging.
    rate_limiters:
        ``{provider_name: TokenBucket}`` consulted at promotion; a
        request whose provider bucket is empty is skipped that pass.
    clock:
        Monotonic clock for deadlines, aging and queue timestamps.
    """

    def __init__(
        self,
        *,
        max_concurrent_runs: int = 4,
        max_queue_size: int | None = None,
        catalog: CatalogService | None = None,
        profile_for: ProfileFor | None = None,
        default_agent_cap: int = DEFAULT_AGENT_CAP,
        mission_budgets: Mapping[str, MissionBudget | Mapping[str, Any]] | None = None,
        criticality_ranks: Mapping[str, int] | None = None,
        aging_interval_seconds: float = 30.0,
        aging_boost: int = 1,
        aging_max_boost: int = 3,
        rate_limiters: Mapping[str, TokenBucket] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            not isinstance(max_concurrent_runs, int)
            or isinstance(max_concurrent_runs, bool)
            or max_concurrent_runs < 1
        ):
            raise ValueError("max_concurrent_runs must be a positive int")
        if max_queue_size is not None and (
            not isinstance(max_queue_size, int)
            or isinstance(max_queue_size, bool)
            or max_queue_size < 0
        ):
            raise ValueError("max_queue_size must be a non-negative int or None")
        if aging_boost < 0 or aging_max_boost < 0:
            raise ValueError("aging_boost/aging_max_boost must be >= 0")
        self._max_concurrent = max_concurrent_runs
        self._max_queue = max_queue_size
        self._catalog = catalog
        self._profile_for = profile_for
        self._default_cap = int(default_agent_cap)
        self._budgets: dict[str, MissionBudget] = {
            str(k): self._coerce_budget(v) for k, v in (mission_budgets or {}).items()
        }
        self._ranks: dict[str, int] = dict(CRITICALITY_RANKS)
        self._ranks.update({str(k): int(v) for k, v in (criticality_ranks or {}).items()})
        self._aging_interval = float(aging_interval_seconds)
        self._aging_boost = int(aging_boost)
        self._aging_max_boost = int(aging_max_boost)
        self._rate_limiters = dict(rate_limiters or {})
        self._clock = clock

        self._queue: list[_QueuedItem] = []
        self._running: dict[str, _RunningItem] = {}
        self._per_agent: dict[str, int] = {}
        self._missions: dict[str, _MissionUsage] = {}
        self._served_seq: dict[str, int] = {}   # mission_id -> dispatch counter
        self._seq = 0

    # ------------------------------------------------------------ helpers

    @staticmethod
    def _coerce_budget(value: MissionBudget | Mapping[str, Any]) -> MissionBudget:
        if isinstance(value, MissionBudget):
            return value
        return MissionBudget(
            max_tasks=value.get("max_tasks"),
            max_cost=value.get("max_cost"),
        )

    def profile_for_agent(self, agent_id: str) -> AgentProfile | None:
        """Resolve ``agent_id`` to its pinned :class:`AgentProfile`.

        ``profile_for`` callable wins; otherwise the catalog resolves the
        registration's ``profile_key``. Returns ``None`` when unresolvable.
        """
        if self._profile_for is not None:
            try:
                profile = self._profile_for(agent_id)
            except Exception:  # noqa: BLE001 - resolver bugs degrade to default cap
                return None
            return profile if isinstance(profile, AgentProfile) else None
        if self._catalog is not None:
            try:
                reg = self._catalog.get_registration(agent_id)
                return self._catalog.get_profile(reg.profile_key)
            except (UnknownAgentError, UnknownProfileError, KeyError):
                return None
        return None

    def agent_cap(self, agent_id: str) -> int:
        """Effective per-agent concurrency ceiling for ``agent_id``."""
        profile = self.profile_for_agent(agent_id)
        if profile is not None:
            return profile.max_parallel_tasks
        return self._default_cap

    def _usage(self, mission_id: str) -> _MissionUsage:
        return self._missions.setdefault(mission_id, _MissionUsage())

    def _crit_rank(self, criticality: int | str) -> int:
        if isinstance(criticality, bool):
            raise ValueError("criticality must be an int or a named rank")
        if isinstance(criticality, int):
            return criticality
        try:
            return self._ranks[str(criticality)]
        except KeyError as exc:
            raise ValueError(
                f"unknown criticality rank: {criticality!r}"
            ) from exc

    def _effective_crit(self, item: _QueuedItem, now: float) -> int:
        if self._aging_interval <= 0 or self._aging_boost <= 0:
            return item.crit_rank
        waited = max(0.0, now - item.enqueued_at)
        boosts = int(waited // self._aging_interval)
        return item.crit_rank + min(boosts * self._aging_boost, self._aging_max_boost)

    # ------------------------------------------------------------- submit

    def submit(self, request: ScheduleRequest | Mapping[str, Any]) -> AdmissionResult:
        """Admit ``request``: validate → budget/backpressure check → enqueue → promote.

        Never raises for policy denials — returns ``AdmissionResult`` with
        ``status="rejected"`` and a machine-readable ``reason``:
        ``duplicate_task``, ``queue_full``, ``mission_task_budget``,
        ``mission_cost_budget``, ``global_saturated`` is NOT a rejection —
        saturation queues (up to ``max_queue_size``) rather than failing.
        """
        if not isinstance(request, ScheduleRequest):
            request = ScheduleRequest(**dict(request))
        task_id = request.task_id
        if task_id in self._running or any(i.request.task_id == task_id for i in self._queue):
            return AdmissionResult("rejected", task_id, "duplicate_task")

        mission_id = request.mission_id
        usage = self._usage(mission_id)
        budget = self._budgets.get(mission_id)

        # Per-mission budget — hard reject at admission time.
        if budget is not None:
            if budget.max_tasks is not None and usage.admitted >= budget.max_tasks:
                return AdmissionResult("rejected", task_id, "mission_task_budget")
            if (
                budget.max_cost is not None
                and usage.committed_cost + request.estimated_cost > budget.max_cost
            ):
                return AdmissionResult("rejected", task_id, "mission_cost_budget")

        # Backpressure — bounded queue.
        if self._max_queue is not None and len(self._queue) >= self._max_queue:
            return AdmissionResult("rejected", task_id, "queue_full")

        self._seq += 1
        item = _QueuedItem(
            request=request,
            seq=self._seq,
            enqueued_at=self._clock(),
            crit_rank=self._crit_rank(request.criticality),
        )
        self._queue.append(item)
        usage.admitted += 1
        usage.queued_cost += request.estimated_cost

        self._promote()
        if task_id in self._running:
            return AdmissionResult("dispatched", task_id)
        return AdmissionResult("queued", task_id)

    # --------------------------------------------------------- dispatching

    def tick(self, *, now: float | None = None) -> tuple[str, ...]:
        """Run one promotion pass; return task ids newly dispatched.

        Call after capacity frees (``release`` already promotes), after a
        rate-limit bucket refills, or when aging should be re-evaluated.
        """
        before = set(self._running)
        self._promote(now=now)
        return tuple(t for t in self._running if t not in before)

    def _promote(self, *, now: float | None = None) -> None:
        """Dispatch queued tasks while global/agent/mission/bucket caps allow."""
        now = self._clock() if now is None else now
        while len(self._running) < self._max_concurrent:
            chosen = self._select(now)
            if chosen is None:
                break
            self._dispatch(chosen, now)

    def _select(self, now: float) -> _QueuedItem | None:
        """Pick the best dispatchable queued item, or ``None``.

        Ordering: effective criticality (with aging) desc → deadline asc
        (``None`` last) → mission round-robin (least recently served) →
        FIFO. Candidates failing per-agent / mission / provider-bucket
        checks are skipped in favour of the next-best item.
        """
        if not self._queue:
            return None

        crit = {id(i): self._effective_crit(i, now) for i in self._queue}
        best_crit = max(crit.values())
        band = [i for i in self._queue if crit[id(i)] == best_crit]

        def deadline_key(item: _QueuedItem) -> float:
            d = item.request.deadline
            return float("inf") if d is None else float(d)

        # Fairness: rank the band's missions by least-recently-served so
        # equal-priority work rotates across missions (round-robin).
        missions = sorted(
            {i.request.mission_id for i in band},
            key=lambda m: (self._served_seq.get(m, -1), m),
        )
        rr = {m: rank for rank, m in enumerate(missions)}
        # Order: deadline asc → mission round-robin → FIFO. Items failing
        # cap checks are skipped by the caller loop, so a blocked
        # earliest-deadline item never starves later ones on free agents.
        band.sort(
            key=lambda i: (deadline_key(i), rr[i.request.mission_id],
                           i.enqueued_at, i.seq)
        )

        for item in band:
            if self._can_dispatch(item.request):
                return item
        return None

    def _can_dispatch(self, request: ScheduleRequest) -> bool:
        """All per-task gates for promotion (global cap checked by caller)."""
        # Per-agent cap.
        if self._per_agent.get(request.agent_id, 0) >= self.agent_cap(request.agent_id):
            return False
        # Per-mission task budget needs no re-check here: ``admitted``
        # counts queued + running and is unchanged by queued→running, so
        # the submit-time check remains authoritative.
        # Per-mission cost budget: if an earlier release reconciled actual
        # spend ABOVE the remaining estimate, committed_cost can exceed
        # max_cost — hold this item until budget frees (it never will for
        # a hard ceiling, so it stays queued; submit() rejects new work).
        budget = self._budgets.get(request.mission_id)
        if budget is not None and budget.max_cost is not None:
            if self._usage(request.mission_id).committed_cost > budget.max_cost + 1e-9:
                return False
        # Provider rate limit — consume a token only when everything else fits.
        bucket = self._rate_limiters.get(request.provider) if request.provider else None
        if bucket is not None and not bucket.try_take():
            return False
        return True

    def _dispatch(self, item: _QueuedItem, now: float) -> None:
        request = item.request
        self._queue.remove(item)
        self._running[request.task_id] = _RunningItem(request=request, dispatched_at=now)
        self._per_agent[request.agent_id] = self._per_agent.get(request.agent_id, 0) + 1
        usage = self._usage(request.mission_id)
        usage.queued_cost -= request.estimated_cost
        usage.running_cost += request.estimated_cost
        self._served_seq[request.mission_id] = self._seq
        self._seq += 1

    # ------------------------------------------------------------ release

    def release(
        self,
        task_id: str,
        *,
        actual_cost: float | None = None,
    ) -> ReleaseReceipt:
        """Free the slot held by ``task_id`` and reconcile mission cost.

        ``actual_cost`` defaults to the request's ``estimated_cost`` when
        omitted. Releasing an unknown or merely-queued task raises
        :class:`UnknownTaskError`. Promotion runs automatically.
        """
        running = self._running.get(task_id)
        if running is None:
            raise UnknownTaskError(f"task is not running: {task_id!r}")
        request = running.request
        actual = request.estimated_cost if actual_cost is None else float(actual_cost)
        if actual < 0:
            raise ValueError("actual_cost must be >= 0")

        del self._running[task_id]
        agent_count = self._per_agent.get(request.agent_id, 0) - 1
        if agent_count <= 0:
            self._per_agent.pop(request.agent_id, None)
        else:
            self._per_agent[request.agent_id] = agent_count

        usage = self._usage(request.mission_id)
        usage.admitted -= 1
        usage.running_cost = max(0.0, usage.running_cost - request.estimated_cost)
        usage.spent_cost += actual

        receipt = ReleaseReceipt(
            task_id=task_id,
            mission_id=request.mission_id,
            estimated_cost=request.estimated_cost,
            actual_cost=actual,
            mission_spent_cost=usage.spent_cost,
        )
        self._promote()
        return receipt

    def cancel(self, task_id: str) -> bool:
        """Withdraw a *queued* task. Returns True if removed.

        Running tasks cannot be recalled — they hold a slot until
        ``release``. Returns False for running tasks; raises
        :class:`UnknownTaskError` for unknown ids.
        """
        if task_id in self._running:
            return False
        for item in list(self._queue):
            if item.request.task_id == task_id:
                self._queue.remove(item)
                usage = self._usage(item.request.mission_id)
                usage.admitted -= 1
                usage.queued_cost = max(
                    0.0, usage.queued_cost - item.request.estimated_cost
                )
                return True
        raise UnknownTaskError(f"task is not tracked: {task_id!r}")

    # ------------------------------------------------------------ queries

    def max_parallel_for(self, agent_id: str) -> int:
        """Concurrency ceiling to hand ``DispatchRun(max_parallel=...)``.

        The smaller of the agent's profile cap and the global semaphore,
        further bounded by currently free global slots — an in-run
        dispatcher cannot request capacity the scheduler would refuse.
        Returns ``0`` when the scheduler is fully saturated (callers
        should defer starting a run rather than pass 0 to
        ``DispatchRun``, which requires ``max_parallel >= 1``).
        """
        cap = min(self.agent_cap(agent_id), self._max_concurrent)
        return max(0, min(cap, self._max_concurrent - len(self._running)))

    def loads(self) -> dict[str, int]:
        """``{agent_id: running_count}`` for ``catalog.candidates(loads=...)``."""
        return dict(self._per_agent)

    def queued_loads(self) -> dict[str, int]:
        """``{agent_id: queued_count}`` — pending demand per agent."""
        out: dict[str, int] = {}
        for item in self._queue:
            aid = item.request.agent_id
            out[aid] = out.get(aid, 0) + 1
        return out

    @property
    def running(self) -> tuple[str, ...]:
        """Task ids currently holding a dispatch slot."""
        return tuple(self._running)

    @property
    def queued(self) -> tuple[str, ...]:
        """Task ids admitted but waiting (FIFO enqueue order)."""
        return tuple(i.request.task_id for i in self._queue)

    def snapshot(self) -> dict[str, Any]:
        """Full observability view: capacities, queues, per-mission usage."""
        missions = {
            m: MissionUsageSnapshot(
                mission_id=m,
                admitted=u.admitted,
                running=sum(
                    1
                    for r in self._running.values()
                    if r.request.mission_id == m
                ),
                queued=sum(
                    1 for i in self._queue if i.request.mission_id == m
                ),
                committed_cost=u.committed_cost,
                spent_cost=u.spent_cost,
                max_tasks=(self._budgets.get(m).max_tasks if m in self._budgets else None),
                max_cost=(self._budgets.get(m).max_cost if m in self._budgets else None),
            )
            for m, u in sorted(self._missions.items())
        }
        return {
            "schema_version": SCHEMA_VERSION,
            "max_concurrent_runs": self._max_concurrent,
            "running": len(self._running),
            "queued": len(self._queue),
            "free_slots": self._max_concurrent - len(self._running),
            "per_agent_loads": self.loads(),
            "missions": {m: vars(u) for m, u in missions.items()},
            "running_task_ids": list(self.running),
            "queued_task_ids": list(self.queued),
        }


__all__ = [
    "SCHEMA_VERSION",
    "CRITICALITY_RANKS",
    "DEFAULT_AGENT_CAP",
    "AdmissionResult",
    "AgentScheduler",
    "MissionBudget",
    "MissionUsageSnapshot",
    "ProfileFor",
    "ReleaseReceipt",
    "ScheduleRequest",
    "SchedulerError",
    "TokenBucket",
    "UnknownTaskError",
]
