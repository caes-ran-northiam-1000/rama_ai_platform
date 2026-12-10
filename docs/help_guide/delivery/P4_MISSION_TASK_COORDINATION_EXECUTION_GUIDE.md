# Plan 13 — Mission–Task Execution Coordination Guide

**Status:** implemented slice, reported — pending MA review.
**Branch:** `cathy_700` · baseline `1327e875`.

## Architecture (verified against source)

```
POST /api/v5/missions → MissionExecutionService.start(nodes, ctx)
  → v5_missions + v5_mission_tasks (sqlite, mission_service.py)
advance() [API or MissionProgressDriver sweep]:
  1. sync job states: runtime.status(job_id) → _JOB_TO_TASK → task.state
     (+ last_error projected from job error — Plan 13 addition)
  2. P0.9 orchestration eval (bounded, objective+criteria)
  3. dispatch: deps all 'succeeded' → runtime.submit(TaskSubmission)
     → SydneyJobAdapter → JobStore 'v5.task' → task_handler worker
     → AgentRuntime; failure → task state 'failed' honestly
  4. blocked marking: unsubmitted task w/ failed/cancelled dep → 'blocked'
  5. _mission_state() aggregate → v5_missions.state
cancel(): cooperative — runtime.cancel per live job, direct cancel for
  undispatched, cancel_requested=1 blocks all future dispatch.
```

## Modules
- `v5/execution/mission_service.py` — MissionExecutionService,
  MissionProgressDriver, sqlite store, snapshot, cancel, aggregate.
- `graph.py` GraphPlan (unique ids, acyclic, levels) · `dispatch.py`
  DispatchRun (dep gating, max_parallel) · `coordinator.py`
  plan-only + JobRuntimePort · `orchestrator.py` agent binding ·
  `orchestration.py` P0.9 evaluator · `job_adapter.py` SydneyJobAdapter
  over JobStore · `task_handler.py` 'v5.task' worker ·
  `idempotency.py` fingerprints · `checkpoints.py`, `events.py`,
  `policy.py`.
- `v5/task_runtime.py` — read/cancel adapter (admin-gated).
- `routers/v5_missions.py` — capabilities, list/create/get,
  /advance, /cancel; owner+project authz.
- Frontend `components/missions/MissionsPage.tsx` +
  `lib/missions/missions.ts` (normTask/normMissionDetail).

## Plan 13 change (this slice)
- `v5_mission_tasks.last_error` (additive PRAGMA migration) — populated
  from job error during advance() sync; surfaced in snapshot `tasks[]`
  and rendered in the task row. Failure is now visible, not just a
  state badge. Closes the "mission says failed but not why" gap.

## Lifecycle vocabulary (actual)
Mission: draft/planned/running/evidence_ready… no — execution missions
use: pending/queued/running/succeeded/failed/blocked/cancelled/
partially_succeeded (see _mission_state). Task: pending/queued/running/
succeeded/failed/cancelled/blocked. Job (JobStore): queued/running/
succeeded/failed/cancelled.

## Tests
- `tests/test_v5_missions_p10.py` 9 pass (incl. new
  test_failed_task_surfaces_job_error, test_last_error_survives_legacy_db)
- `test_v5_missions_p10_http.py` + `test_v5_missions_router.py` +
  `test_v5_e2e_mission_agent.py` + `test_v5_context_orchestration.py` +
  `test_v5_p3_mission_bridge.py` — 46 pass.
- Frontend typecheck + production build clean.

## Limitations
- Task `last_error` is projected at advance() sync time — a job that
  fails between sweeps shows error on next advance.
- No per-task retry endpoint; retry = new advance after fix (existing
  semantics, documented not changed).
- J9–J16 partially covered by existing mission e2e (Prompt 10 journeys
  A/B) + new backend failure-visibility tests; no new browser journey
  added this slice — execution e2e already exists in missions.spec.ts.
