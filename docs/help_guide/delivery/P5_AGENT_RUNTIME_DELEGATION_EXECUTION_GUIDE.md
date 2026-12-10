# Plan 14 — Agent Runtime, Delegation & Multi-Agent Coordination Guide

**Status:** implemented slice, reported — pending MA review.
**Branch:** `cathy_700` · baseline `731caa37` → commits `eb9f0bf3`, `05b1a9f2`.

## What was built (verified against source)

Baseline findings: `DelegationEngine` was contract-only — absent from
`composition.py`, in-memory store, `delegate()` returned `DelegatedTask`
with no execution. This slice wires the real path:

```
delegate_child_task(mission_service, delegation_engine, ...)
  → DelegationEngine.delegate()  (validate + narrow + record, durable)
  → TaskNode(payload.delegation={delegation_id,parent_task_id,depth},
             agent_id, agent_profile_key)
  → MissionExecutionService.add_task()  (whole-graph revalidation,
     task_id dedupe, fingerprint, terminal-mission refusal)
  → advance() → dependency-gated dispatch → SydneyJobAdapter →
     JobStore 'v5.task' → task_handler → canonical AgentRuntime
  → snapshot tasks[]: agent_id, delegation, handoff{status,summary}
```

## New/changed modules
- `v5/agents/delegation_store_sqlite.py` — `SqliteDelegationStore`
  (`v5_delegation_nodes` table, JSON records, RLock, additive).
- `v5/execution/delegation_bridge.py` — `delegate_child_task()`.
- `v5/execution/mission_service.py` — `add_task()` public insertion;
  `handoff_store` param + `_HandoffStoreProxy` (lazy, read-only);
  snapshot `agent_id`/`delegation`/`handoff` per task.
- `v5/agents/composition.py` — `AgentRuntime.delegation_engine` +
  `delegation_store` fields; `DelegationEngine(catalog, store=sqlite)`
  built in `build_agent_runtime`; closed on shutdown; degrade-safe.
- Frontend `missions.ts`/`MissionsPage.tsx` — agent/delegation/handoff
  rendering in task rows.

## Contracts preserved
- DelegationStore protocol: get/put/all keyed by task_id (unchanged).
- Mission graph remains execution authority; engine never dispatches.
- Fingerprint dedupe (`ctx.fingerprint_for`) + task_id PK = idempotent
  child insertion; `add_task` no-ops on existing id.
- Authority narrowing stays in `delegation.validate_delegation` —
  denial happens BEFORE any mission mutation (tested).
- Handoff authority stays in `v5_agent_handoffs` + `review_parent_handoffs`
  (validate_handoff gate + supervisor REVIEWED) — snapshot is read-only.

## Tests
- `tests/test_v5_delegation_bridge.py` — 6 tests: durable store
  persistence/restart, engine-over-sqlite rehydration, bridge insert +
  real dispatch via _FakeRuntime, escalation denial mutates nothing,
  idempotent duplicate, terminal-mission refusal.
- Regression: delegation engine/delegation/composition + mission p10/
  http/router + e2e_mission_agent — 65+41 focused pass.
- Frontend typecheck + production build clean.

## Limitations (honest)
- No dedicated API route exposes `delegate_child_task` yet — the bridge
  is service-level; a router endpoint is the next slice.
- Handoff surfacing shows latest handoff status per child task; parent
  acceptance flow (`review_parent_handoffs`) is wired for orchestration
  eval, not yet a user-facing accept/reject action per delegation.
- No browser e2e for delegation yet — requires live agent implementation
  provider; service-level dispatch is test-verified via _FakeRuntime.
- `agent_id`/`delegation` fields added to snapshot are additive;
  older frontend ignores them safely.
