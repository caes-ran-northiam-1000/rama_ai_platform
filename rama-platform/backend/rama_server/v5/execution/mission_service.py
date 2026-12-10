"""Executable mission lifecycle over the existing durable runtime.

P0.8: joins ``ExecutionCoordinator.plan`` + ``SydneyJobAdapter`` +
``JobStore`` into a real mission execution service. One sqlite file
(``v5_mission_runs.sqlite3``) persists the mission context, the validated
nodes and every task→job association, so advancement is idempotent and a
reconstructed service resumes from truthful job state — never an
in-memory dictionary.

Semantics:
- ``advance`` is non-blocking: it reads real job statuses, submits only
  newly-ready tasks (all dependencies succeeded), and never duplicates —
  the adapter's fingerprint idempotency plus the stored ``job_id`` both
  guard re-submission.
- Mission states: ``running`` / ``queued`` / ``succeeded`` / ``failed`` /
  ``partially_succeeded`` / ``cancelled`` / ``blocked``. A failed
  dependency blocks its dependents; it is never treated as success.
- ``cancel`` is idempotent: queued jobs cancel immediately, running jobs
  get cooperative cancel, no new dispatch afterwards, completed work and
  handoffs are preserved.
"""
from __future__ import annotations

from ...data_paths import store_path
import json
import logging
import sqlite3
import threading
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from .coordinator import (
    DispatchPlan,
    ExecutionCoordinator,
    JobRuntimePort,
    MissionContext,
    TaskSubmission,
)
from .graph import GraphPlan, TaskNode, validate_graph
from ..agents.scheduler import ScheduleRequest, UnknownTaskError
from datetime import UTC

log = logging.getLogger(__name__)

SCHEMA_VERSION = "v5.mission_service/1"

#: coarse mission lifecycle states (snapshot-level; per-task states are
#: the normalized job states below).
MISSION_STATES = (
    "queued", "running", "succeeded", "failed",
    "partially_succeeded", "cancelled", "blocked",
)

_JOB_TO_TASK = {
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "queued": "queued",
    "running": "running",
    "claimed": "running",
}


def _node_to_dict(node: TaskNode) -> dict[str, Any]:
    return {
        "id": node.id,
        "kind": node.kind,
        "payload": dict(node.payload),
        "metadata": dict(node.metadata),
        "dependencies": list(node.dependencies),
        "idempotent": node.idempotent,
    }


def _node_from_dict(d: Mapping[str, Any]) -> TaskNode:
    return TaskNode(
        id=str(d["id"]),
        kind=str(d.get("kind") or "task"),
        payload=dict(d.get("payload") or {}),
        metadata=dict(d.get("metadata") or {}),
        dependencies=tuple(str(x) for x in (d.get("dependencies") or ())),
        idempotent=bool(d.get("idempotent", True)),
    )


def _context_to_dict(ctx: MissionContext) -> dict[str, Any]:
    return {
        "mission_id": ctx.mission_id,
        "run_id": ctx.run_id,
        "scope": ctx.scope,
        "actor": ctx.actor,
        "trace_id": ctx.trace_id,
        "retry_policy": asdict(ctx.retry_policy),
        "limits": asdict(ctx.limits),
    }


def _context_from_dict(d: Mapping[str, Any]) -> MissionContext:
    from .policy import ExecutionLimits, RetryPolicy
    rp = d.get("retry_policy") or {}
    lm = d.get("limits") or {}
    return MissionContext(
        mission_id=str(d["mission_id"]),
        run_id=str(d["run_id"]),
        scope=str(d["scope"]),
        actor=d.get("actor", "system"),
        trace_id=d.get("trace_id") or "",
        retry_policy=RetryPolicy(**{k: v for k, v in rp.items()
                                    if k in RetryPolicy.__dataclass_fields__}),
        limits=ExecutionLimits(**{k: v for k, v in lm.items()
                                  if k in ExecutionLimits.__dataclass_fields__}),
    )


class MissionExecutionService:
    """Durable mission dispatch + lifecycle over ``JobRuntimePort``.

    Parameters
    ----------
    store_path:
        Dedicated sqlite file (``<data_root>/v5_mission_runs.sqlite3``).
        ``":memory:"`` supported for tests.
    runtime:
        ``JobRuntimePort`` — production passes ``SydneyJobAdapter`` over
        the live ``JobStore`` so submissions land in the same queue the
        ``v5.task`` worker pool drains.
    scheduler:
        Optional ``v5.agents.scheduler.AgentScheduler`` consulted at
        dispatch (Extra Prompt 06). When present, agent tasks are
        admitted through its global semaphore / per-agent
        ``max_parallel_tasks`` caps / priority+fairness ordering before
        ``runtime.submit``; queued verdicts defer to a later ``advance``.
        ``None`` (default) preserves the previous ungoverned dispatch.
    checkpoint_store:
        Optional durable checkpoint store (``SQLiteCheckpointStore`` /
        ``InMemoryCheckpointStore``). When set, ``advance`` validates
        persisted ``CheckpointEnvelope``s for in-flight tasks before
        resuming (invalid -> ``needs_review``) and persists a
        dispatch-boundary checkpoint after each submit.
    """

    def __init__(self, store_path: str | Path,
                 runtime: JobRuntimePort,
                 evaluator: Any = None,
                 agent_resolver: Any = None,
                 handoff_reviewer: Any = None,
                 handoff_store: Any = None,
                 scheduler: Any = None,
                 checkpoint_store: Any = None) -> None:
        self._path = Path(store_path)
        self._evaluator = evaluator
        self._scheduler = scheduler
        # P0.9.1: agent_type -> registered agent_id resolver, and a
        # mission-scoped handoff reviewer returning ACCEPTED contents.
        self._agent_resolver = agent_resolver
        self._handoff_reviewer = handoff_reviewer
        # Plan 14: read-only handle to the durable handoff inbox so the
        # snapshot can surface per-task handoff state truthfully.
        self._handoff_store = handoff_store
        # Part-3 WP: durable CheckpointEnvelope store — the SAME sqlite
        # file the ``v5.task`` handler writes through
        # ``runtime.checkpoints``. When configured, ``advance`` validates
        # persisted checkpoints for in-flight tasks before trusting the
        # resume path and writes a dispatch-boundary checkpoint after
        # each submit. ``None`` disables checkpoint gating (legacy rows
        # and pre-checkpoint deployments keep working unchanged).
        self._checkpoint_store = checkpoint_store
        if str(store_path) != ":memory:":
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._runtime = runtime
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(store_path), timeout=5.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=DELETE")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS v5_missions (
                mission_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                scope TEXT NOT NULL,
                actor TEXT NOT NULL,
                state TEXT NOT NULL,
                context_json TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                orchestration_json TEXT
            );
            CREATE TABLE IF NOT EXISTS v5_mission_tasks (
                mission_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                job_id TEXT,
                fingerprint TEXT NOT NULL,
                kind TEXT NOT NULL,
                node_json TEXT NOT NULL,
                state TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (mission_id, task_id)
            );
            """
        )
        # Additive migration: cancel_requested flag for DBs created
        # before P0.8.1 (PRAGMA-guarded, idempotent).
        cols = {r[1] for r in self._conn.execute(
            "PRAGMA table_info(v5_missions)")}
        if "cancel_requested" not in cols:
            self._conn.execute(
                "ALTER TABLE v5_missions ADD COLUMN cancel_requested "
                "INTEGER NOT NULL DEFAULT 0")
        if "last_error" not in {r[1] for r in self._conn.execute(
                "PRAGMA table_info(v5_mission_tasks)")}:
            self._conn.execute(
                "ALTER TABLE v5_mission_tasks ADD COLUMN last_error "
                "TEXT")
        if "orchestration_json" not in cols:
            self._conn.execute(
                "ALTER TABLE v5_missions ADD COLUMN orchestration_json TEXT")
        # Prompt 10 member-facing metadata (additive, idempotent): human
        # title/objective, explicit project association, scope kind and
        # distinct owner/creator/updater identities. Legacy rows keep
        # NULLs — readers fall back to context_json/scope.
        for col, ddl in (
            ("title", "TEXT"),
            ("objective", "TEXT"),
            ("project_id", "TEXT"),
            ("scope_type", "TEXT"),
            ("owner_user_id", "TEXT"),
            ("created_by", "TEXT"),
            ("updated_by", "TEXT"),
        ):
            if col not in cols:
                self._conn.execute(
                    f"ALTER TABLE v5_missions ADD COLUMN {col} {ddl}")
        self._conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_v5_missions_project
                ON v5_missions(project_id);
            CREATE INDEX IF NOT EXISTS idx_v5_missions_owner
                ON v5_missions(owner_user_id);
            """
        )
        self._conn.commit()

    # ------------------------------------------------- orchestration (P0.9)

    @staticmethod
    def _orch_config(raw: Mapping[str, Any]) -> dict[str, Any]:
        from .orchestration import (
            DEFAULT_MAX_ROUNDS, DEFAULT_MAX_TASKS_PER_ROUND,
            DEFAULT_MAX_TOTAL_TASKS)
        objective = str(raw.get("objective") or "").strip()
        if not objective:
            raise ValueError("orchestration.objective must be non-empty")
        criteria = [str(c) for c in (raw.get("completion_criteria") or ())
                    if str(c).strip()]
        def _bound(key: str, default: int) -> int:
            v = raw.get(key)
            return default if v is None else int(v)
        return {
            "objective": objective,
            "completion_criteria": criteria,
            "max_rounds": _bound("max_rounds", DEFAULT_MAX_ROUNDS),
            "max_tasks_per_round": _bound(
                "max_tasks_per_round", DEFAULT_MAX_TASKS_PER_ROUND),
            "max_total_tasks": _bound(
                "max_total_tasks", DEFAULT_MAX_TOTAL_TASKS),
            "round": 0,
            "last_evaluated": 0,
            "decisions": [],
            "status": "active",
            "final_result": None,
        }

    def _orchestration(self, row: sqlite3.Row) -> dict[str, Any] | None:
        raw = row["orchestration_json"] if "orchestration_json" in row.keys() \
            else None
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    def _save_orchestration(self, mission_id: str,
                            orch: dict[str, Any]) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE v5_missions SET orchestration_json=?, updated_at=?"
                " WHERE mission_id=?",
                (json.dumps(orch, ensure_ascii=False), _utcnow(),
                 mission_id))

    _TERMINAL_TASK = ("succeeded", "failed", "cancelled", "blocked")
    _ACTIVE_TASK = ("pending", "queued", "running")

    def _run_orchestration_eval(
        self, row: sqlite3.Row, ctx: MissionContext,
        graph: GraphPlan, states: dict[str, str],
        by_id: dict[str, sqlite3.Row],
    ) -> tuple[dict[str, str], bool]:
        """One bounded evaluation step. Returns (states, orch_terminal)
        where orch_terminal means the parent declared a final verdict —
        the mission state is then authoritative from orchestration, not
        from raw task states."""
        from .orchestration import (
            OrchestrationContext, decision_from_mapping)
        orch = self._orchestration(row)
        assert orch is not None and self._evaluator is not None
        mission_id = row["mission_id"]
        terminal = {tid: s for tid, s in states.items()
                    if s in self._TERMINAL_TASK}
        outcomes = tuple(
            {"task_id": tid, "state": s,
             "kind": by_id[tid]["kind"] if tid in by_id else "?"}
            for tid, s in sorted(terminal.items()))
        # P0.9.1/09.2: validated handoff content correlated to this
        # mission. FAIL-CLOSED: a configured reviewer that raises is an
        # honest orchestration failure — never mistaken for an empty
        # inbox (which legitimately evaluates with no handoffs).
        handoffs: tuple = ()
        if self._handoff_reviewer is not None:
            try:
                handoffs = tuple(self._handoff_reviewer(mission_id) or ())
            except Exception as exc:  # noqa: BLE001
                orch["status"] = "failed"
                orch["final_result"] = {
                    "answer": "", "objective": orch["objective"],
                    "reason": ("handoff review failed — cannot evaluate "
                               f"validated results: "
                               f"{type(exc).__name__}: {exc}"),
                    "rounds": orch["round"],
                    "task_outcomes": outcomes,
                }
                self._save_orchestration(mission_id, orch)
                return states, True
        eval_ctx = OrchestrationContext(
            mission_id=mission_id,
            round=int(orch.get("round") or 0),
            objective=orch["objective"],
            completion_criteria=tuple(orch.get("completion_criteria")
                                      or ()),
            task_outcomes=outcomes,
            prior_decisions=tuple(orch.get("decisions") or ()),
            handoff_results=handoffs)
        try:
            decision = self._evaluator.evaluate(eval_ctx)
        except Exception as exc:  # noqa: BLE001 - honest failure
            decision = decision_from_mapping({
                "verdict": "failed",
                "reason": f"evaluator error: {type(exc).__name__}: {exc}"})
        orch["decisions"].append({
            "round": orch["round"], "verdict": decision.verdict,
            "reason": decision.reason,
            "unresolved_criteria": list(decision.unresolved_criteria),
            "follow_up_ids": [f.id for f in decision.follow_ups],
        })
        orch["last_evaluated"] = len(terminal)

        verdict = decision.verdict
        if verdict == "complete":
            orch["status"] = "completed"
            orch["final_result"] = {
                "answer": decision.synthesis,
                "objective": orch["objective"],
                "completion_criteria": orch.get("completion_criteria"),
                "unresolved_criteria":
                    list(decision.unresolved_criteria),
                "rounds": orch["round"],
                "task_outcomes": outcomes,
            }
            self._save_orchestration(mission_id, orch)
            return states, True

        if verdict == "continue":
            # Bounds are enforced BEFORE any dispatch — an over-limit or
            # invalid plan stops honestly, never partially dispatches.
            new_round = int(orch["round"]) + 1
            total_tasks = len(states)
            if (new_round > int(orch["max_rounds"])
                    or len(decision.follow_ups)
                    > int(orch["max_tasks_per_round"])
                    or total_tasks + len(decision.follow_ups)
                    > int(orch["max_total_tasks"])):
                orch["status"] = "limit_exceeded"
                orch["final_result"] = {
                    "answer": "",
                    "objective": orch["objective"],
                    "reason": ("orchestration bounds reached "
                               f"(round {new_round}/"
                               f"{orch['max_rounds']}, tasks "
                               f"{total_tasks + len(decision.follow_ups)}/"
                               f"{orch['max_total_tasks']})"),
                    "rounds": orch["round"],
                }
                self._save_orchestration(mission_id, orch)
                return states, True
            existing_ids = set(states) | set(by_id)
            seen: set[str] = set()
            valid_deps = set(states) | {f.id for f in decision.follow_ups}
            ok = True
            for f in decision.follow_ups:
                if (f.id in existing_ids or f.id in seen
                        or not all(d in valid_deps for d in f.dependencies)):
                    ok = False
                    break
                seen.add(f.id)
            if not ok:
                orch["status"] = "failed"
                orch["final_result"] = {
                    "answer": "",
                    "objective": orch["objective"],
                    "reason": "invalid follow-up plan: duplicate id or "
                              "unknown dependency",
                    "rounds": orch["round"],
                }
                self._save_orchestration(mission_id, orch)
                return states, True
            # Resolve agent_type -> registered agent_id BEFORE any
            # dispatch; unresolvable types fail honestly, never silently
            # substitute an unrelated agent.
            resolved: list[tuple[Any, str]] = []
            if self._agent_resolver is None:
                orch["status"] = "failed"
                orch["final_result"] = {
                    "answer": "", "objective": orch["objective"],
                    "reason": "no agent resolver configured for "
                              "follow-up dispatch",
                    "rounds": orch["round"]}
                self._save_orchestration(mission_id, orch)
                return states, True
            try:
                for f in decision.follow_ups:
                    resolved.append(
                        (f, str(self._agent_resolver(f.agent_type))))
            except Exception as exc:  # noqa: BLE001
                orch["status"] = "failed"
                orch["final_result"] = {
                    "answer": "", "objective": orch["objective"],
                    "reason": f"follow-up agent resolution failed: {exc}",
                    "rounds": orch["round"]}
                self._save_orchestration(mission_id, orch)
                return states, True

            # Validate the WHOLE resulting graph (existing + follow-ups)
            # for cycles/invalid structure before persisting anything.
            all_nodes = [
                _node_from_dict(json.loads(r["node_json"]))
                for r in by_id.values()] + [
                TaskNode(id=f.id, kind="agent.task",
                         payload={"objective": f.objective},
                         dependencies=tuple(f.dependencies))
                for f, _aid in resolved]
            try:
                validate_graph(all_nodes)
            except Exception as exc:  # noqa: BLE001 - GraphValidationError
                orch["status"] = "failed"
                orch["final_result"] = {
                    "answer": "", "objective": orch["objective"],
                    "reason": f"invalid follow-up graph: {exc}",
                    "rounds": orch["round"]}
                self._save_orchestration(mission_id, orch)
                return states, True

            now = _utcnow()
            with self._conn:
                for f, agent_id in resolved:
                    node = TaskNode(
                        id=f.id, kind="agent.task",
                        payload={
                            "objective": f.objective,
                            "agent_id": agent_id,
                            "agent_type": f.agent_type,
                            "authorized_resources":
                                [dict(r) for r in f.authorized_resources],
                            "expected_result": f.expected_result,
                        },
                        dependencies=tuple(f.dependencies),
                        idempotent=True)
                    self._conn.execute(
                        "INSERT INTO v5_mission_tasks (mission_id, task_id,"
                        " job_id, fingerprint, kind, node_json, state,"
                        " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                        (mission_id, f.id, None,
                         ctx.fingerprint_for(node), node.kind,
                         json.dumps(_node_to_dict(node)), "pending", now))
            orch["round"] = new_round
            self._save_orchestration(mission_id, orch)
            # new pending tasks -> not all terminal -> next advance
            # dispatches them; states dict refreshed by caller.
            for f in decision.follow_ups:
                states[f.id] = "pending"
            return states, False

        # blocked / failed — honest terminal, no fabricated completion
        orch["status"] = ("blocked" if verdict == "blocked" else "failed")
        orch["final_result"] = {
            "answer": "",
            "objective": orch["objective"],
            "reason": decision.reason or f"orchestration {verdict}",
            "rounds": orch["round"],
        }
        self._save_orchestration(mission_id, orch)
        return states, True

    # ------------------------------------------------------------ queries

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("MissionExecutionService is closed")

    def task_node(self, mission_id: str, task_id: str) -> Any:
        """Return the persisted ``TaskNode`` for one mission task.

        Plan 14 delegation API: server-side callers reconstruct trusted
        execution context from the durable node payload — never from
        request-supplied authority. ``None`` when the task is unknown.
        """
        with self._lock:
            self._ensure_open()
            row = self._conn.execute(
                "SELECT node_json FROM v5_mission_tasks "
                "WHERE mission_id = ? AND task_id = ?",
                (mission_id, str(task_id))).fetchone()
        if row is None:
            return None
        return _node_from_dict(json.loads(row["node_json"]))

    def _mission_row(self, mission_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM v5_missions WHERE mission_id = ?",
            (mission_id,)).fetchone()

    def _task_rows(self, mission_id: str) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM v5_mission_tasks WHERE mission_id = ? "
            "ORDER BY task_id", (mission_id,)).fetchall()

    def _context(self, row: sqlite3.Row) -> MissionContext:
        return _context_from_dict(json.loads(row["context_json"]))

    def _graph_plan(self, row: sqlite3.Row) -> GraphPlan:
        nodes = tuple(_node_from_dict(n)
                      for n in json.loads(row["plan_json"]))
        return validate_graph(nodes)

    def _plan(self, row: sqlite3.Row) -> DispatchPlan:
        return DispatchPlan(
            mission_id=row["mission_id"], run_id=row["run_id"],
            scope=row["scope"],
            entries=(),  # entries unused by submission_for path
        )

    def _submission(self, ctx: MissionContext, graph: GraphPlan,
                    task_row: sqlite3.Row) -> TaskSubmission:
        # Node comes from the persisted node_json — orchestration
        # follow-up tasks are added after the original GraphPlan was
        # built, so graph.node() would KeyError on them. parent_task_id
        # binds the child's handoff to this mission's inbox (explicit
        # payload value wins).
        node = _node_from_dict(json.loads(task_row["node_json"]))
        # parent_task_id is mission-owned correlation — ALWAYS the
        # server-side mission id; node payload can never override it.
        payload = {**node.payload, "parent_task_id": ctx.mission_id}
        # Extra Prompt 06 trace propagation: stamp the mission trace_id
        # into node metadata (additive — an explicit node-level trace_id
        # wins) so the job payload's ``task_metadata.trace_id`` and the
        # adapter's top-level ``trace_id`` both carry it for
        # job -> agent -> tool correlation. The fingerprint covers only
        # ``payload``, so this never changes idempotency identity.
        metadata = dict(node.metadata)
        if ctx.trace_id and not metadata.get("trace_id"):
            metadata["trace_id"] = ctx.trace_id
        if payload != node.payload or metadata != node.metadata:
            node = replace(node, payload=payload, metadata=metadata)
        return TaskSubmission(
            node=node,
            mission_id=ctx.mission_id,
            run_id=ctx.run_id,
            scope=ctx.scope,
            fingerprint=ctx.fingerprint_for(node),
            idempotent=node.idempotent,
            max_attempts=ctx.limits.effective_max_attempts(
                ctx.retry_policy),
            actor=ctx.actor,
            trace_id=ctx.trace_id,
        )

    # ------------------------------------------------- checkpoints (P3)

    def _persist_dispatch_checkpoint(self, ctx: MissionContext,
                                     task_id: str,
                                     sub: TaskSubmission,
                                     job_id: str) -> None:
        """Dispatch-boundary checkpoint: binds ``(scope, mission, run,
        task)`` -> ``job_id`` under the submission's input fingerprint.

        No-op when no checkpoint store is configured. Store failures
        propagate — the caller's submit ``try`` marks the task failed
        honestly rather than recording an uncheckpointed dispatch.
        """
        store = self._checkpoint_store
        append = getattr(store, "append", None) if store is not None else None
        if not callable(append):
            return
        append(
            scope=ctx.scope,
            mission_id=ctx.mission_id,
            run_id=ctx.run_id,
            task_id=task_id,
            input_fingerprint=sub.fingerprint,
            state={"phase": "dispatched", "job_id": str(job_id)},
            metadata={"source": SCHEMA_VERSION},
            owner=self._actor_user_id(ctx.actor),
        )

    def _mark_task_needs_review(self, mission_id: str, task_id: str,
                                reason: str, by_id: dict[str, Any],
                                states: dict[str, str]) -> None:
        """Flag an in-flight task ``needs_review`` — sticky, terminal for
        mission purposes, never silently resumed (see advance() step 1)."""
        reason = reason[:500]
        with self._conn:
            self._conn.execute(
                "UPDATE v5_mission_tasks SET state='needs_review',"
                " last_error=?, updated_at=? WHERE mission_id=?"
                " AND task_id=?",
                (reason, _utcnow(), mission_id, task_id))
        states[task_id] = "needs_review"
        row = by_id.get(task_id)
        if row is not None:
            d = dict(row)
            d["state"] = "needs_review"
            d["last_error"] = reason
            by_id[task_id] = d
        log.warning("mission %s task %s needs_review: %s",
                    mission_id, task_id, reason)

    def _validate_task_checkpoints(self, ctx: MissionContext,
                                   graph: GraphPlan,
                                   by_id: dict[str, Any],
                                   states: dict[str, str]) -> None:
        """Resume-path checkpoint gate (Part-3 WP).

        For each task whose job is queued/running, load the LATEST
        persisted ``CheckpointEnvelope`` and validate it against the
        exact context this mission would resume under:

        - store decode enforces the envelope checksum + schema version
          (tampered/foreign rows raise ``CheckpointIntegrityError``);
        - ``validate_context`` binds mission_id / task_id / run_id /
          input_fingerprint — the fingerprint is the SUBMISSION
          fingerprint (payload identity incl. ``parent_task_id``), the
          same value the ``v5.task`` handler writes into its checkpoints.

        Any failure -> ``needs_review``. Absence of a checkpoint is NOT
        a failure (pre-checkpoint missions resume unchanged).
        """
        latest = getattr(self._checkpoint_store, "latest", None)
        if not callable(latest):
            return
        owner = self._actor_user_id(ctx.actor)
        for tid, r in list(by_id.items()):
            if r["state"] not in ("queued", "running"):
                continue
            if not r["job_id"]:
                continue
            try:
                env = latest(scope=ctx.scope, mission_id=ctx.mission_id,
                             run_id=ctx.run_id, task_id=tid, owner=owner)
            except Exception as exc:  # noqa: BLE001 - integrity/read
                self._mark_task_needs_review(
                    ctx.mission_id, tid,
                    f"checkpoint unreadable/invalid: "
                    f"{type(exc).__name__}: {exc}", by_id, states)
                continue
            if env is None:
                continue  # no checkpoint — legacy/pre-checkpoint task
            try:
                # Recompute the exact submission fingerprint the job
                # payload carried (and the handler checkpointed).
                expected_fp = self._submission(ctx, graph, r).fingerprint
                env.validate_context(
                    mission_id=ctx.mission_id, task_id=tid,
                    run_id=ctx.run_id, input_fingerprint=expected_fp)
            except Exception as exc:  # noqa: BLE001 - ValueError etc.
                self._mark_task_needs_review(
                    ctx.mission_id, tid,
                    f"checkpoint context mismatch: "
                    f"{type(exc).__name__}: {exc}", by_id, states)

    # ------------------------------------------------- scheduler (EP-06)

    @staticmethod
    def _sched_task_id(mission_id: str, task_id: str) -> str:
        """Scheduler-scoped task key — unique across missions."""
        return f"{mission_id}:{task_id}"

    @staticmethod
    def _sched_agent_id(node: TaskNode) -> str | None:
        """Agent identity for scheduler admission, or ``None``.

        ``agent_id`` (registered instance) wins over ``agent_type``
        (logical type); tasks carrying neither bypass the scheduler —
        per-agent caps do not apply to non-agent work.
        """
        payload = node.payload if isinstance(node.payload, dict) else {}
        agent_id = payload.get("agent_id") or payload.get("agent_type")
        if agent_id is None:
            return None
        agent_id = str(agent_id).strip()
        return agent_id or None

    @staticmethod
    def _sched_criticality(node: TaskNode) -> Any:
        """Node-metadata criticality hint, sanitized for ScheduleRequest."""
        meta = node.metadata if isinstance(node.metadata, dict) else {}
        crit = meta.get("criticality", "normal")
        if isinstance(crit, bool):
            return "normal"
        if isinstance(crit, int):
            return crit
        if isinstance(crit, str) and crit.strip():
            return crit.strip()
        return "normal"

    def _scheduler_permit(self, ctx: MissionContext, node: TaskNode,
                          task_id: str) -> bool:
        """Whether the scheduler currently grants ``task_id`` a slot.

        ``True`` means a slot is (or was just) granted and the caller may
        ``runtime.submit``; ``False`` means the task waits queued and
        must be retried on a later ``advance``. Tasks the scheduler has
        already promoted (``running``) but whose job was never submitted
        (e.g. promotion raced ahead inside another mission's
        ``release``/``submit`` pass) are permitted so the job materializes
        against the already-held slot.

        Degradation contract: non-agent tasks bypass entirely; scheduler
        internal failures degrade to *ungoverned dispatch* (logged) so
        governance can never silently stall the runtime; policy
        rejections (``queue_full``, mission budgets) defer honestly.
        """
        sched = self._scheduler
        if sched is None:
            return True
        agent_id = self._sched_agent_id(node)
        if agent_id is None:
            return True
        sid = self._sched_task_id(ctx.mission_id, task_id)
        try:
            if sid in sched.running:
                return True
            if sid in sched.queued:
                return False
        except Exception:  # noqa: BLE001 - unreadable state -> ungoverned
            log.warning("scheduler state unreadable for %s; dispatching "
                        "ungoverned", sid, exc_info=True)
            return True
        provider = None
        if isinstance(node.payload, dict) and node.payload.get("provider"):
            provider = str(node.payload["provider"])
        try:
            request = ScheduleRequest(
                task_id=sid,
                agent_id=agent_id,
                mission_id=ctx.mission_id,
                criticality=self._sched_criticality(node),
                provider=provider,
            )
            try:
                result = sched.submit(request)
            except ValueError:
                # Unknown named criticality rank — retry once at the
                # default rank instead of failing the dispatch path.
                request = replace(request, criticality="normal")
                result = sched.submit(request)
        except Exception as exc:  # noqa: BLE001
            log.warning("scheduler submit failed for %s (%s); "
                        "dispatching ungoverned", sid, exc, exc_info=True)
            return True
        if result.status == "dispatched":
            return True
        if result.status == "queued":
            return False
        if result.reason == "duplicate_task":
            # Raced with a promotion between the state check and submit.
            try:
                return sid in sched.running
            except Exception:  # noqa: BLE001
                return False
        log.info("scheduler rejected %s for mission %s: %s",
                 sid, ctx.mission_id, result.reason)
        return False

    def _scheduler_release(self, mission_id: str, task_id: str) -> None:
        """Best-effort slot release for a finished mission task.

        ``UnknownTaskError`` (never held a slot — non-agent task or a row
        that predates scheduler wiring) is silently ignored; other
        scheduler faults are logged, never propagated into ``advance``.
        """
        sched = self._scheduler
        if sched is None:
            return
        sid = self._sched_task_id(mission_id, task_id)
        try:
            sched.release(sid)
        except UnknownTaskError:
            pass
        except Exception:  # noqa: BLE001
            log.warning("scheduler release failed for %s", sid,
                        exc_info=True)

    def _scheduler_withdraw(self, mission_id: str, task_id: str) -> None:
        """Withdraw scheduler admission for work that will never dispatch
        (blocked or cancelled before submit): cancel queued entries,
        release slots already promoted but never materialized as jobs."""
        sched = self._scheduler
        if sched is None:
            return
        sid = self._sched_task_id(mission_id, task_id)
        try:
            if sid in sched.running:
                sched.release(sid)
            else:
                sched.cancel(sid)
        except UnknownTaskError:
            pass
        except Exception:  # noqa: BLE001
            log.warning("scheduler withdraw failed for %s", sid,
                        exc_info=True)

    # -------------------------------------------------------------- start

    @staticmethod
    def _actor_user_id(actor: Any) -> str | None:
        if isinstance(actor, Mapping):
            uid = actor.get("user_id")
            return str(uid) if uid else None
        if isinstance(actor, str) and actor:
            return actor
        return None

    def start(self, nodes: Iterable[TaskNode],
              context: MissionContext,
              owner_user_id: str | None = None,
              orchestration: Mapping[str, Any] | None = None,
              meta: Mapping[str, Any] | None = None
              ) -> dict[str, Any]:
        """Plan + persist + first advance. Idempotent on mission_id —
        re-calling ``start`` for an existing mission resumes it.

        ``owner_user_id`` (when given) enforces that an existing mission
        belongs to that user before resuming — a caller cannot advance
        another user's mission by reusing its id. ``None`` skips the
        check (admin path).
        """
        with self._lock:
            self._ensure_open()
            existing = self._mission_row(context.mission_id)
            if existing is not None:
                if owner_user_id is not None:
                    stored = self._actor_user_id(
                        self._context(existing).actor)
                    if stored != owner_user_id:
                        raise PermissionError(
                            f"mission {context.mission_id} belongs to "
                            "another user")
                return self.advance(context.mission_id)
            graph, plan = ExecutionCoordinator().plan(nodes, context)
            orch_json = None
            if orchestration is not None:
                orch_json = json.dumps(self._orch_config(orchestration),
                                       ensure_ascii=False)
            plan_json = json.dumps(
                [_node_to_dict(n) for n in graph.nodes],
                ensure_ascii=False)
            m = meta or {}

            def _meta_str(key: str) -> str | None:
                v = m.get(key)
                return str(v) if v else None

            now = _utcnow()
            with self._conn:
                self._conn.execute(
                    "INSERT INTO v5_missions (mission_id, run_id, scope,"
                    " actor, state, context_json, plan_json, created_at,"
                    " updated_at, orchestration_json, title, objective,"
                    " project_id, scope_type, owner_user_id, created_by,"
                    " updated_by)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (context.mission_id, context.run_id, context.scope,
                     str(context.actor), "running",
                     json.dumps(_context_to_dict(context)),
                     plan_json, now, now, orch_json,
                     _meta_str("title"), _meta_str("objective"),
                     _meta_str("project_id"), _meta_str("scope_type"),
                     _meta_str("owner_user_id") or owner_user_id,
                     _meta_str("created_by"), _meta_str("updated_by")))
                for node in graph.nodes:
                    self._conn.execute(
                        "INSERT INTO v5_mission_tasks (mission_id, task_id,"
                        " job_id, fingerprint, kind, node_json, state,"
                        " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                        (context.mission_id, node.id, None,
                         context.fingerprint_for(node), node.kind,
                         json.dumps(_node_to_dict(node)), "pending", now))
        return self.advance(context.mission_id)

    # ------------------------------------------------------------ advance

    def advance(self, mission_id: str) -> dict[str, Any]:
        """One non-blocking lifecycle step: sync job states, submit newly
        ready tasks, recompute mission state, return the snapshot."""
        with self._lock:
            self._ensure_open()
            row = self._mission_row(mission_id)
            if row is None:
                raise KeyError(f"mission not found: {mission_id}")
            cancelling = bool(row["cancel_requested"])
            ctx = self._context(row)
            graph = self._graph_plan(row)
            tasks = self._task_rows(mission_id)
            by_id = {t["task_id"]: t for t in tasks}

            # 1) sync real job states (forward-only). ``needs_review``
            # is STICKY: once a checkpoint failed validation the task
            # requires explicit review — a later job-state read must not
            # silently clear the integrity flag.
            for t in tasks:
                if t["state"] == "needs_review":
                    continue
                job_id = t["job_id"]
                if not job_id:
                    continue
                try:
                    st = self._runtime.status(job_id)
                except Exception:  # noqa: BLE001 - job may be gone
                    continue
                new = _JOB_TO_TASK.get(
                    str(st.get("state") or st.get("status") or "").lower(),
                    t["state"])
                if new != t["state"] and new != "pending":
                    # Persist the job's failure detail so the mission
                    # snapshot can surface WHY a task failed — the job
                    # row is the authority; we only project it.
                    jerr = (str(st.get("error"))[:500]
                            if new == "failed" and st.get("error")
                            else None)
                    with self._conn:
                        self._conn.execute(
                            "UPDATE v5_mission_tasks SET state=?,"
                            " last_error=COALESCE(?, last_error),"
                            " updated_at=? WHERE mission_id=? AND task_id=?",
                            (new, jerr, _utcnow(), mission_id,
                             t["task_id"]))
                    t = dict(t); t["state"] = new
                    by_id[t["task_id"]] = t

            # 2) refresh states for dependency evaluation
            states = {tid: r["state"] for tid, r in by_id.items()}

            # 2a) durable checkpoint gate: every in-flight task
            # (job queued/running — possibly mid-execution at crash)
            # that HAS a persisted checkpoint must pass checksum (store
            # decode) + context binding (mission/run/task/input
            # fingerprint) before the resume path trusts it. Invalid ->
            # ``needs_review``, never silent resume. A MISSING
            # checkpoint is not an error — pre-checkpoint missions and
            # non-checkpointed runtimes resume exactly as before.
            if self._checkpoint_store is not None:
                self._validate_task_checkpoints(ctx, graph, by_id, states)

            # 2b) scheduler reconciliation: free slots for tasks already
            # terminal — covers transitions synced above AND rows that
            # went terminal before this pass (restart-safe: release is
            # best-effort and UnknownTaskError-tolerant).
            if self._scheduler is not None:
                for tid, st in states.items():
                    if (st in ("succeeded", "failed", "cancelled")
                            and by_id[tid]["job_id"] is not None):
                        self._scheduler_release(mission_id, tid)

            # 2c) P0.9 orchestration: when NO work is active and new
            # terminal outcomes exist since the last evaluation, the
            # parent evaluates objective+criteria — complete/continue/
            # blocked/failed. Continue appends bounded follow-up tasks
            # (dispatched by step 3 in this same advance).
            orch_terminal = False
            orch = self._orchestration(row)
            if (orch is not None and orch.get("status") == "active"
                    and self._evaluator is not None and not cancelling):
                if not (set(states.values()) & set(self._ACTIVE_TASK)):
                    n_terminal = sum(
                        1 for s in states.values()
                        if s in self._TERMINAL_TASK)
                    if n_terminal > int(orch.get("last_evaluated") or 0):
                        states, orch_terminal = \
                            self._run_orchestration_eval(
                                row, ctx, graph, states, by_id)
                        # refresh by_id for newly added follow-up tasks
                        if not orch_terminal:
                            by_id = {t["task_id"]: t
                                     for t in self._task_rows(mission_id)}
                            states = {tid: r["state"]
                                      for tid, r in by_id.items()}

            # 3) submit newly-ready tasks (deps all succeeded) — never
            # after cancellation was requested.
            if not cancelling:
                for t in list(by_id.values()):
                    tid = t["task_id"]
                    if by_id[tid]["job_id"] is not None:
                        continue
                    node = _node_from_dict(
                        json.loads(by_id[tid]["node_json"]))
                    deps = tuple(node.dependencies)
                    if not all(states.get(d) == "succeeded" for d in deps):
                        continue
                    # Scheduler admission gate (Extra Prompt 06): a
                    # "queued"/"rejected" verdict defers submission to a
                    # later advance; the scheduler auto-promotes on
                    # release so the next pass dispatches it.
                    if not self._scheduler_permit(ctx, node, tid):
                        continue
                    try:
                        sub = self._submission(ctx, graph, by_id[tid])
                        job_id = self._runtime.submit(sub)
                        # Persist-before-ack: the dispatch-boundary
                        # checkpoint (task -> job binding under the exact
                        # input fingerprint) lands BEFORE the task row is
                        # marked queued. A failed write fails the task
                        # honestly; the adapter's fingerprint idempotency
                        # makes the next advance's resubmit safe.
                        self._persist_dispatch_checkpoint(
                            ctx, tid, sub, job_id)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("mission %s task %s submit failed: %s",
                                    mission_id, tid, exc)
                        # Free any scheduler slot granted for a submit
                        # that never materialized as a job.
                        self._scheduler_release(mission_id, tid)
                        with self._conn:
                            self._conn.execute(
                                "UPDATE v5_mission_tasks SET state=?,"
                                " updated_at=? WHERE mission_id=?"
                                " AND task_id=?",
                                ("failed", _utcnow(), mission_id, tid))
                        states[tid] = "failed"
                        continue
                    with self._conn:
                        self._conn.execute(
                            "UPDATE v5_mission_tasks SET job_id=?, state=?,"
                            " updated_at=? WHERE mission_id=? AND task_id=?",
                            (job_id, "queued", _utcnow(), mission_id, tid))
                    states[tid] = "queued"

            # 4) blocked marking: unsubmitted tasks with a failed dep
            for t in list(by_id.values()):
                tid = t["task_id"]
                if by_id[tid]["job_id"] is not None:
                    continue
                if states.get(tid) in ("succeeded", "failed",
                                       "cancelled", "blocked"):
                    continue
                deps = tuple(_node_from_dict(
                    json.loads(by_id[tid]["node_json"])).dependencies)
                if any(states.get(d) in ("failed", "cancelled")
                       for d in deps):
                    with self._conn:
                        self._conn.execute(
                            "UPDATE v5_mission_tasks SET state=?,"
                            " updated_at=? WHERE mission_id=? AND task_id=?",
                            ("blocked", _utcnow(), mission_id, tid))
                    states[tid] = "blocked"
                    # Withdraw any queued/promoted scheduler admission —
                    # blocked work must not hold capacity.
                    self._scheduler_withdraw(mission_id, tid)

            # 5) mission-level state — orchestration verdict is
            # authoritative once the parent declares a terminal outcome;
            # otherwise honest task-state computation (cancellation only
            # reported once nothing queued/running remains).
            if orch_terminal:
                # row predates the eval's orchestration_json write —
                # re-fetch for the authoritative status.
                fresh = self._mission_row(mission_id)
                orch = self._orchestration(fresh) if fresh else None
                new_state = {
                    "completed": "succeeded",
                    "blocked": "blocked",
                }.get((orch or {}).get("status"), "failed")
            else:
                new_state = self._mission_state(states, tasks,
                                                cancelling=cancelling)
            with self._conn:
                self._conn.execute(
                    "UPDATE v5_missions SET state=?, updated_at=? "
                    "WHERE mission_id=?",
                    (new_state, _utcnow(), mission_id))
            row = self._mission_row(mission_id)
            return self._snapshot(row)

    @staticmethod
    def _mission_state(states: Mapping[str, str],
                       tasks: list[sqlite3.Row],
                       *, cancelling: bool = False) -> str:
        vals = set(states.values())
        if vals <= {"succeeded"}:
            return "succeeded"
        if cancelling:
            # Honest cancellation: only "cancelled" once nothing is
            # still queued/running; partial success stays truthful.
            if vals & {"queued", "running"}:
                return "running"
            if "succeeded" in vals:
                return "partially_succeeded"
            return "cancelled"
        # ``needs_review`` is terminal-for-mission purposes: an
        # integrity-flagged task can never be counted as success, and
        # with no succeeded work the mission fails honestly.
        terminal = {"succeeded", "failed", "cancelled", "blocked",
                    "needs_review"}
        if vals <= terminal:
            if vals & {"failed", "blocked", "needs_review"}:
                return ("partially_succeeded" if "succeeded" in vals
                        else "failed")
            return "succeeded"
        if vals & {"failed", "blocked", "needs_review"}:
            # non-terminal work remains but something already failed —
            # still running until everything resolves or blocks out.
            return "running" if vals - terminal else "failed"
        return "running" if vals - {"succeeded"} else "succeeded"

    def add_task(self, mission_id: str, node: TaskNode) -> dict[str, Any]:
        """Insert one validated ``TaskNode`` into an existing mission.

        Plan 14 delegation bridge + orchestration follow-ups share this
        path: whole-graph revalidation (cycles/deps), task_id dedupe,
        fingerprint via the mission's own ``MissionContext``, then
        ``advance()`` dispatches it when eligible. Returns the snapshot.
        Refuses terminal missions; duplicate task ids are idempotent
        no-ops (existing row wins — never a second execution).
        """
        with self._lock:
            self._ensure_open()
            row = self._mission_row(mission_id)
            if row is None:
                raise KeyError(f"mission not found: {mission_id}")
            if str(row["state"]) in ("succeeded", "failed", "cancelled",
                                     "blocked", "partially_succeeded"):
                raise ValueError(
                    f"mission {mission_id!r} is {row['state']} (terminal)")
            existing = {t["task_id"]
                        for t in self._task_rows(mission_id)}
            if node.id in existing:
                return self._snapshot(row)
            ctx = self._context(row)
            all_nodes = [
                _node_from_dict(json.loads(r["node_json"]))
                for r in self._task_rows(mission_id)] + [node]
            try:
                validate_graph(all_nodes)
            except Exception as exc:  # noqa: BLE001 - GraphValidationError
                raise ValueError(
                    f"invalid task graph after adding {node.id!r}: {exc}"
                ) from exc
            now = _utcnow()
            with self._conn:
                self._conn.execute(
                    "INSERT INTO v5_mission_tasks (mission_id, task_id,"
                    " job_id, fingerprint, kind, node_json, state,"
                    " updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (mission_id, node.id, None,
                     ctx.fingerprint_for(node), node.kind,
                     json.dumps(_node_to_dict(node)), "pending", now))
        return self.advance(mission_id)

    # ------------------------------------------------------------ cancel

    def cancel(self, mission_id: str) -> dict[str, Any]:
        """Idempotent cooperative cancel: no new dispatch, queued jobs
        cancel now, running jobs get cooperative cancel."""
        with self._lock:
            self._ensure_open()
            row = self._mission_row(mission_id)
            if row is None:
                raise KeyError(f"mission not found: {mission_id}")
            accepted = 0
            for t in self._task_rows(mission_id):
                job_id = t["job_id"]
                # Only tasks WITH a job get a runtime cancel request; the
                # job store decides the real outcome (queued -> cancelled,
                # running -> cooperative flag). Task rows keep their true
                # state until advance() reconciles the job status.
                if job_id and t["state"] in ("queued", "running"):
                    try:
                        if self._runtime.cancel(job_id):
                            accepted += 1
                    except Exception:  # noqa: BLE001
                        pass
                # Never-dispatched tasks can be marked cancelled now —
                # they have no job whose outcome could disagree.
                if not job_id and t["state"] in ("pending", "blocked"):
                    with self._conn:
                        self._conn.execute(
                            "UPDATE v5_mission_tasks SET state=?,"
                            " updated_at=? WHERE mission_id=? AND task_id=?",
                            ("cancelled", _utcnow(), mission_id,
                             t["task_id"]))
                    # Never-dispatched work may still hold a queued (or
                    # promoted-but-unsubmitted) scheduler admission.
                    self._scheduler_withdraw(mission_id, t["task_id"])
            with self._conn:
                self._conn.execute(
                    "UPDATE v5_missions SET cancel_requested=1,"
                    " updated_at=? WHERE mission_id=?",
                    (_utcnow(), mission_id))
            return {"mission_id": mission_id, "cancelled_jobs": accepted,
                    "cancel_requested": True}

    # ------------------------------------------------------------ snapshot

    def _snapshot(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            context_data = json.loads(row["context_json"])
            if not isinstance(context_data, dict):
                context_data = {}
        except (TypeError, ValueError):
            context_data = {}
        limits = context_data.get("limits") or {}
        tasks = []
        counts: dict[str, int] = {}
        for t in self._task_rows(row["mission_id"]):
            counts[t["state"]] = counts.get(t["state"], 0) + 1
            node = _node_from_dict(json.loads(t["node_json"]))
            delegation = (node.payload.get("delegation")
                          if isinstance(node.payload, dict) else None)
            tasks.append({
                "task_id": t["task_id"],
                "objective": node.payload.get("objective")
                    if isinstance(node.payload, dict) else None,
                "capability_ref": node.payload.get("capability_ref")
                    if isinstance(node.payload, dict) else None,
                "last_error": (t["last_error"]
                               if "last_error" in t.keys() else None),
                "kind": t["kind"],
                "state": t["state"],
                "job_id": t["job_id"],
                "fingerprint": t["fingerprint"],
                "agent_id": node.payload.get("agent_id")
                    if isinstance(node.payload, dict) else None,
                "delegation": delegation,
                "dependencies": list(node.dependencies),
            })
            # Checkpoint projection (Part-3 WP): surface the latest
            # VALIDATED durable checkpoint for observability. Read
            # failures are swallowed here — advance() already converted
            # invalid checkpoints into ``needs_review`` + ``last_error``;
            # a snapshot must never break on store IO.
            if self._checkpoint_store is not None:
                try:
                    latest = getattr(self._checkpoint_store, "latest",
                                     None)
                    if callable(latest):
                        try:
                            _actor = json.loads(
                                row["context_json"]).get("actor")
                        except Exception:  # noqa: BLE001
                            _actor = row["actor"]
                        env = latest(
                            scope=row["scope"],
                            mission_id=row["mission_id"],
                            run_id=row["run_id"],
                            task_id=t["task_id"],
                            owner=self._actor_user_id(_actor))
                        if env is not None:
                            tasks[-1]["checkpoint"] = {
                                "checkpoint_seq": env.checkpoint_seq,
                                "phase": (env.state or {}).get("phase"),
                                "schema_version": env.schema_version,
                            }
                except Exception:  # noqa: BLE001 - read must not break
                    pass
            if delegation is not None and self._handoff_store is not None:
                try:
                    hs = self._handoff_store.list_for_task(t["task_id"])
                    if hs:
                        h = hs[-1]
                        handoff_proj = {
                            "handoff_id": getattr(h, "handoff_id", None),
                            "status": getattr(
                                getattr(h, "status", None), "value",
                                getattr(h, "status", None)),
                            "summary": getattr(h, "summary", None),
                            "count": len(hs),
                        }
                        # Plan 14 WP-H: durable parent review decision —
                        # pending review vs accepted vs rejected are
                        # distinct facts, never inferred from handoff
                        # production or child completion.
                        get_review = getattr(
                            self._handoff_store, "get_review", None)
                        if callable(get_review):
                            try:
                                review = get_review(h.handoff_id)
                            except Exception:  # noqa: BLE001
                                review = None
                            if review:
                                handoff_proj["review"] = {
                                    "decision": review.get("decision"),
                                    "reason": review.get("reason"),
                                    "decided_at": review.get(
                                        "decided_at"),
                                }
                        tasks[-1]["handoff"] = handoff_proj
                except Exception:  # noqa: BLE001 - read must not break snapshot
                    pass
        # actor comes from the persisted context_json (structured JSON),
        # NOT the actor TEXT column which holds str(context.actor) —
        # reading it raw would return a repr string like
        # "{'user_id': '...'}" and break ownership checks.
        actor = context_data.get("actor", row["actor"])
        keys = set(row.keys())

        def _col(name: str) -> Any:
            return row[name] if name in keys else None

        # owner_user_id column wins; legacy rows fall back to the actor
        # identity inside context_json (personal missions only).
        owner = _col("owner_user_id")
        if not owner:
            owner = self._actor_user_id(actor)
        snap = {
            "schema": SCHEMA_VERSION,
            "mission_id": row["mission_id"],
            "run_id": row["run_id"],
            "scope": row["scope"],
            "actor": actor,
            "state": row["state"],
            "counts": counts,
            "tasks": tasks,
            "title": _col("title"),
            "objective": _col("objective"),
            "project_id": _col("project_id"),
            "scope_type": _col("scope_type") or "personal",
            "limits": {
                "max_concurrency": int(limits.get("max_concurrency", 0)),
                "max_attempts_per_task":
                    int(limits.get("max_attempts_per_task", 0)),
            },
            "owner_user_id": owner,
            "created_by": _col("created_by"),
            "updated_by": _col("updated_by"),
            "created_at": _col("created_at"),
            "updated_at": _col("updated_at"),
        }
        orch = self._orchestration(row)
        if orch is not None:
            snap["orchestration"] = {
                "objective": orch.get("objective"),
                "round": orch.get("round"),
                "status": orch.get("status"),
                "completion_criteria": orch.get("completion_criteria"),
                "final_result": orch.get("final_result"),
            }
        return snap

    def status(self, mission_id: str) -> dict[str, Any]:
        with self._lock:
            self._ensure_open()
            row = self._mission_row(mission_id)
            if row is None:
                raise KeyError(f"mission not found: {mission_id}")
            return self._snapshot(row)

    def task_detail(self, mission_id: str, task_id: str) -> dict[str, Any] | None:
        """Scoped task/job projection for a mission-authorized caller.

        Never returns the durable job payload (which may contain private
        execution context); only the task result and lifecycle metadata are
        projected from the persisted job associated with this mission task.
        """
        with self._lock:
            self._ensure_open()
            task = self._conn.execute(
                "SELECT task_id, job_id, state, last_error, updated_at "
                "FROM v5_mission_tasks WHERE mission_id=? AND task_id=?",
                (mission_id, str(task_id))).fetchone()
            if task is None:
                return None
            result: dict[str, Any] = {
                "task_id": task["task_id"],
                "job_id": task["job_id"],
                "state": task["state"],
                "error": task["last_error"],
                "updated_at": task["updated_at"],
            }
            if task["job_id"]:
                getter = getattr(self._runtime, "get", None)
                try:
                    job = getter(task["job_id"]) if callable(getter) else \
                        self._runtime.status(task["job_id"])
                except (KeyError, LookupError):
                    job = None
                if job:
                    result.update({
                        "job_status": job.get("status") or job.get("state"),
                        "attempts": job.get("attempts"),
                        "max_attempts": job.get("max_attempts"),
                        "created_at": job.get("created_at"),
                        "job_updated_at": job.get("updated_at"),
                        "stage": job.get("stage"),
                        "progress": job.get("progress"),
                        "output": job.get("result"),
                        "error": job.get("error") or result["error"],
                    })
            return result

    def active_mission_ids(self) -> list[str]:
        """Mission ids in non-terminal states — the driver's work list."""
        with self._lock:
            self._ensure_open()
            rows = self._conn.execute(
                "SELECT mission_id FROM v5_missions WHERE state IN "
                "('queued','running') ORDER BY created_at").fetchall()
            return [r["mission_id"] for r in rows]

    # ------------------------------------------------- member-facing list

    @staticmethod
    def _mission_summary(row: sqlite3.Row,
                         counts: Mapping[str, int] | None = None
                         ) -> dict[str, Any]:
        keys = set(row.keys())

        def _col(name: str) -> Any:
            return row[name] if name in keys else None

        return {
            "mission_id": row["mission_id"],
            "run_id": row["run_id"],
            "title": _col("title"),
            "objective": _col("objective"),
            "scope": row["scope"],
            "scope_type": _col("scope_type") or "personal",
            "project_id": _col("project_id"),
            "state": row["state"],
            "owner_user_id": _col("owner_user_id"),
            "created_by": _col("created_by"),
            "updated_by": _col("updated_by"),
            "created_at": _col("created_at"),
            "updated_at": _col("updated_at"),
            "task_counts": dict(counts or {}),
        }

    #: Bound on rows fetched per database round-trip during authorized
    #: mission listing (Prompt 10.2). Instance attribute so tests can
    #: shrink it and observe multi-batch traversal.
    _list_batch_size = 200

    def _iter_mission_batches(self, sql: str, args: list[Any]):
        """Yield candidate rows in bounded ``fetchmany`` batches.

        Keeps per-fetch memory bounded regardless of candidate-set size;
        callers may stop iterating early once they have enough rows.
        """
        cur = self._conn.execute(sql, args)
        while True:
            rows = cur.fetchmany(self._list_batch_size)
            if not rows:
                return
            yield rows

    def _mission_row_visible(self, row: sqlite3.Row,
                             owner_user_id: str | None,
                             project_ids: Iterable[str] | None,
                             include_all: bool) -> bool:
        """Per-row authorization for ``list_missions`` candidates.

        Project-linked rows are visible only when their ``project_id`` is
        in the caller-supplied authorized set. Personal rows match the
        owner column, falling back to the ``context_json`` actor for
        legacy rows (pre-Prompt-10 schema).
        """
        if include_all:
            return True
        keys = set(row.keys())
        st = (row["scope_type"] if "scope_type" in keys else None) \
            or "personal"
        pid = row["project_id"] if "project_id" in keys else None
        if st == "project" or pid:
            return project_ids is not None and pid in set(
                str(x) for x in project_ids)
        own = row["owner_user_id"] if "owner_user_id" in keys else None
        if own is None:
            try:
                own = self._actor_user_id(
                    json.loads(row["context_json"]).get("actor"))
            except Exception:  # noqa: BLE001
                own = None
        return own == owner_user_id

    def list_missions(self, *, owner_user_id: str | None = None,
                      project_ids: Iterable[str] | None = None,
                      include_all: bool = False,
                      state: str | None = None,
                      project_id: str | None = None,
                      scope: str | None = None,
                      limit: int = 50,
                      offset: int = 0) -> dict[str, Any]:
        """Authorized member-facing mission discovery.

        ``include_all`` (admin path) skips owner/project filtering.
        Otherwise a mission is visible when it is personal and owned by
        ``owner_user_id`` (legacy rows resolve ownership from
        ``context_json`` actor) OR project-linked to one of
        ``project_ids`` — the caller (router) supplies the already
        authorized project id set; this method never invents access.

        ``scope``: ``personal`` | ``project`` | ``all`` (default).
        ``state``: exact mission-state filter. ``project_id``: restrict to
        one project. Ordering is deterministic (``created_at DESC``,
        ``mission_id`` tiebreak); ``limit`` is bounded, ``offset`` is the
        opaque-ish cursor (integer offset encoded by the router).
        """
        with self._lock:
            self._ensure_open()
            limit = max(1, min(int(limit or 50), 200))
            offset = max(0, int(offset or 0))
            scope = (scope or "all").strip().lower()
            if scope not in ("all", "personal", "project"):
                raise ValueError("scope must be all, personal, or project")
            where: list[str] = []
            args: list[Any] = []
            if not include_all:
                # personal: owner column, or legacy NULL-owner rows are
                # resolved in Python below (actor lives in context_json).
                conds = []
                if scope != "project":
                    conds.append(
                        "(COALESCE(scope_type,'personal') != 'project'"
                        " AND (owner_user_id = ?"
                        "      OR owner_user_id IS NULL))")
                    args.append(owner_user_id)
                if scope != "personal" and project_ids is not None:
                    ids = [str(x) for x in project_ids]
                    if ids:
                        marks = ",".join("?" for _ in ids)
                        conds.append(f"project_id IN ({marks})")
                        args.extend(ids)
                if not conds:
                    return {"items": [], "next_cursor": None,
                            "has_more": False}
                where.append("(" + " OR ".join(conds) + ")")
            if state:
                where.append("state = ?")
                args.append(str(state))
            if project_id:
                where.append("project_id = ?")
                args.append(str(project_id))
            sql = "SELECT * FROM v5_missions"
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY created_at DESC, mission_id DESC"
            # Prompt 10.2: legacy personal rows (owner_user_id IS NULL)
            # are ownership-filtered in Python via context_json actor, so
            # SQL-level LIMIT would silently drop authorized rows — but
            # fetching ALL candidates is unbounded. Scan in bounded
            # batches and stop as soon as the requested page plus one
            # lookahead row (has_more) is known.
            page: list[sqlite3.Row] = []
            skipped = offset
            has_more = False
            for batch in self._iter_mission_batches(sql, args):
                for r in batch:
                    if not self._mission_row_visible(
                            r, owner_user_id, project_ids, include_all):
                        continue
                    if skipped:
                        skipped -= 1
                        continue
                    if len(page) >= limit:
                        has_more = True
                        break
                    page.append(r)
                if has_more:
                    break
            ids = [r["mission_id"] for r in page]
            counts: dict[str, dict[str, int]] = {i: {} for i in ids}
            if ids:
                marks = ",".join("?" for _ in ids)
                for crow in self._conn.execute(
                        "SELECT mission_id, state, COUNT(*) AS n FROM"
                        " v5_mission_tasks WHERE mission_id IN"
                        f" ({marks}) GROUP BY mission_id, state", ids):
                    counts[crow["mission_id"]][crow["state"]] = crow["n"]
            items = [self._mission_summary(r, counts.get(r["mission_id"]))
                     for r in page]
            return {"items": items,
                    "next_cursor": str(offset + limit) if has_more else None,
                    "has_more": has_more}

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


class MissionProgressDriver:
    """P0.10 — automatic mission advancement.

    A daemon thread that periodically calls ``advance()`` on every
    non-terminal mission. Durable by construction: missions and task→job
    associations live in sqlite, so a restarted driver (or restarted app)
    resumes exactly where the store left off — no in-memory state, no
    duplicate dispatch (advance is idempotent), no new queue. Cancellation
    is honored because advance() never evaluates/dispatches after
    ``cancel_requested``.
    """

    def __init__(self, service: MissionExecutionService,
                 interval: float = 3.0) -> None:
        if interval is None or float(interval) <= 0:
            raise ValueError("interval must be a positive number of seconds")
        self._svc = service
        self._interval = float(interval)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Idempotent, restartable, thread-safe. Never creates a second
        worker while a previous thread is still alive."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()  # restart after a completed stop
            self._thread = threading.Thread(
                target=self._run, name="v5-mission-driver", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> bool:
        """Signal + join the worker. Returns True only when the thread
        actually exited; on join timeout the live reference is KEPT so a
        later start() cannot spawn a duplicate. Idempotent."""
        self._stop.set()
        with self._lock:
            thread = self._thread
            if thread is None:
                return True
            thread.join(timeout=timeout)
            if thread.is_alive():
                return False  # keep the reference — still running
            if self._thread is thread:
                self._thread = None
            return True

    @property
    def running(self) -> bool:
        t = self._thread
        return t is not None and t.is_alive()

    def sweep_once(self) -> int:
        """One advancement pass over active missions. Returns count
        attempted — exposed for tests and manual ticks. Honors the stop
        signal BETWEEN missions: a stop requested mid-sweep prevents the
        next mission from starting (an in-flight advance finishes —
        durable state is never interrupted halfway)."""
        n = 0
        for mid in self._svc.active_mission_ids():
            if self._stop.is_set():
                break
            n += 1
            try:
                self._svc.advance(mid)
            except Exception:  # noqa: BLE001 - one bad mission must not
                log.warning("mission driver advance %s failed",  # die
                            mid, exc_info=True)
        return n

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sweep_once()
            except Exception:  # noqa: BLE001 - service-level failure
                log.warning("mission driver sweep failed", exc_info=True)
            self._stop.wait(self._interval)


class _HandoffStoreProxy:
    """Lazy handoff-store reader: resolves ``rt.handoffs`` on first use so
    the mission service never forces agent-runtime construction itself."""

    def __init__(self, runtime_getter):
        self._get = runtime_getter

    def list_for_task(self, task_id: str):
        rt = self._get()
        store = getattr(rt, "handoffs", None) if rt is not None else None
        if store is None or not hasattr(store, "list_for_task"):
            return []
        return store.list_for_task(task_id)


def shared_mission_service(app_state: Any) -> MissionExecutionService:
    """Lazily build + cache the production mission service.

    Uses the LIVE ``app.state.sydney.jobs.store`` (SydneyJobRuntime's
    JobStore) via ``SydneyJobAdapter`` — the same durable queue the
    ``v5.task`` worker pool drains — and the canonical mission-run store
    under ``settings.data_root``. Cached on ``app_state``; close via
    ``close()`` at shutdown.
    """
    svc = getattr(app_state, "v5_mission_service", None)
    if svc is not None:
        return svc
    from .job_adapter import SydneyJobAdapter
    from .orchestration import PipelineOrchestrationEvaluator
    from ..agents import composition as _v5comp
    sydney = getattr(app_state, "sydney", None)
    jobs = getattr(sydney, "jobs", None) if sydney is not None else None
    store = getattr(jobs, "store", None) if jobs is not None else None
    if store is None:
        raise RuntimeError(
            "mission service requires the sydney job runtime "
            "(app.state.sydney.jobs.store)")
    data_root = getattr(getattr(app_state, "settings", None),
                        "data_root", None)
    path = (store_path(data_root, "v5", "v5_mission_runs.sqlite3")
            if data_root else ":memory:")
    def _agent_runtime() -> Any:
        return _v5comp.get_agent_runtime(app_state)

    def _resolve_agent(agent_type: str) -> str:
        """agent_type -> registered agent_id via the canonical catalog.
        Raises when no registered agent of that type exists — the
        follow-up then fails honestly instead of substituting."""
        rt = _agent_runtime()
        cat = getattr(rt, "catalog", None)
        if cat is None:
            raise RuntimeError("agent catalog unavailable")
        for cand in cat.candidates(loads={}):
            prof = getattr(cand, "profile", None)
            if getattr(prof, "agent_type", None) == agent_type:
                return str(cand.agent_id)
        raise KeyError(f"no registered agent for type {agent_type!r}")

    def _review_handoffs(mission_id: str) -> list[dict[str, Any]]:
        """Accepted/already_reviewed handoff outcomes for this mission's
        parent inbox — the SAME validate_handoff gate + supervisor
        REVIEWED transition as the parent-review contract."""
        from .task_handler import review_parent_handoffs
        rt = _agent_runtime()
        rows = review_parent_handoffs(
            getattr(rt, "handoffs", None),
            getattr(rt, "supervisor", None), mission_id,
            resolver=getattr(rt, "handoff_resolver", None),
            approval_verifier=getattr(rt, "approval_verifier", None))
        return [o for o in rows
                if str(o.get("verdict", "")).startswith("accepted")
                or o.get("verdict") == "already_reviewed"]

    def _profile_for(agent_id: str) -> Any:
        """agent_id -> pinned AgentProfile for scheduler per-agent caps.

        Resolves through the canonical agent catalog: registered
        ``agent_id`` -> ``profile_key`` -> profile; when the id is not a
        registration it is tried as an ``agent_type`` (latest profile).
        Any failure returns ``None`` — the scheduler then applies its
        conservative ``default_agent_cap``.
        """
        try:
            rt = _agent_runtime()
            cat = getattr(rt, "catalog", None)
            if cat is None:
                return None
            try:
                reg = cat.get_registration(agent_id)
                return cat.get_profile(reg.profile_key)
            except Exception:  # noqa: BLE001 - try agent_type binding
                return cat.resolve(agent_id)
        except Exception:  # noqa: BLE001 - degrade to default cap
            return None

    from ..agents.scheduler import AgentScheduler
    scheduler = AgentScheduler(profile_for=_profile_for)

    # Part-3 WP: same durable checkpoint file the v5.task handler writes
    # (``<data_root>/v5_checkpoints.sqlite3`` via build_v5_agent_runtime).
    # Separate sqlite connection — the store is multi-connection safe.
    checkpoint_store = None
    if data_root:
        try:
            from .checkpoints import SQLiteCheckpointStore
            checkpoint_store = SQLiteCheckpointStore(
                store_path(data_root, "v5", "v5_checkpoints.sqlite3"))
        except Exception:  # noqa: BLE001 - degrade, never crash
            log.warning("mission service: checkpoint store unavailable",
                        exc_info=True)
            checkpoint_store = None

    svc = MissionExecutionService(
        path, SydneyJobAdapter(store),
        evaluator=PipelineOrchestrationEvaluator(
            lambda: getattr(app_state, "pipeline", None)),
        agent_resolver=_resolve_agent,
        handoff_reviewer=_review_handoffs,
        # Read-only handoff inbox from the canonical agent runtime —
        # built lazily on first snapshot that needs it.
        handoff_store=_HandoffStoreProxy(lambda: _agent_runtime()),
        scheduler=scheduler,
        checkpoint_store=checkpoint_store)
    app_state.v5_mission_service = svc
    # P0.10: start the automatic advancement driver once per service.
    driver = getattr(app_state, "v5_mission_driver", None)
    if driver is None:
        interval = float(getattr(
            getattr(app_state, "settings", None),
            "v5_mission_advance_seconds", 3.0) or 3.0)
        driver = MissionProgressDriver(svc, interval=interval)
        driver.start()
        app_state.v5_mission_driver = driver
    return svc


def _utcnow() -> str:
    from datetime import datetime
    return datetime.now(UTC).isoformat()


__all__ = ["MissionExecutionService", "SCHEMA_VERSION", "MISSION_STATES"]
