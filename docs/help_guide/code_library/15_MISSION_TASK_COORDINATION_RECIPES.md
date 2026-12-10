# 15 — Mission/Task Coordination Recipes (verified source)

1. Create mission: `MissionExecutionService.start(nodes, ctx,
   owner_user_id=…)` — nodes are `TaskNode(id,kind,payload,deps)`;
   API: `POST /api/v5/missions` (v5_missions.py).
2. Advance/reconcile: `svc.advance(mission_id)` — syncs jobs, evals
   orchestration, dispatches eligible, marks blocked, aggregates.
3. Dispatch internals: deps must all be `succeeded`; submit via
   `self._runtime.submit(TaskSubmission)` → job_id persisted on task.
4. Failure visibility (Plan 13): job error → `v5_mission_tasks.
   last_error` → snapshot `tasks[].last_error` → UI red text.
5. Cancel: `svc.cancel(mission_id)` — cooperative; blocks dispatch via
   `cancel_requested`; never-dispatched tasks → cancelled immediately.
6. Authz: `list_missions(owner_user_id, project_ids)` + router-level
   `_get_visible` — cross-user → KeyError → 404.
7. Tests: `_FakeRuntime` pattern in test_v5_missions_p10.py; fail-runtime
   subclass proves error propagation; legacy-DB test proves migration.
