# 16 — Agent Delegation Recipes (verified source, Plan 14)

1. Durable store: `SqliteDelegationStore(path)` — get/put/all,
   `v5_delegation_nodes(task_id PK, record_json, updated_at)`;
   `DelegationEngine(catalog, store=store)`.
2. Compose: `build_agent_runtime` injects engine automatically;
   `runtime.delegation_engine`, closed via `runtime.close()`.
3. Bridge: `delegate_child_task(svc, engine, mission_id=..., 
   parent_context=..., request=DelegationRequest(...), 
   child_task_id=...)` → `(DelegatedTask, snapshot)`.
4. Child node payload keys: objective, agent_id, agent_type,
   agent_profile_key, delegation{delegation_id,parent_task_id,depth}.
5. Insert: `svc.add_task(mission_id, TaskNode(...))` — dedupe by
   task_id, `validate_graph` whole-graph, fingerprint via ctx,
   terminal missions raise ValueError.
6. Dispatch: `advance()` picks up pending child when deps succeeded;
   `_FakeRuntime.submit(sub)` receives `sub.node.id`.
7. Snapshot: `tasks[]` → agent_id, delegation{...}, handoff{...}.
8. Tests: `tests/test_v5_delegation_bridge.py` — fixtures mirror
   `tests/agents/test_delegation_engine.py` (ORCH/RESEARCHER profiles).


## Continuation recipes (verified)

9. Payload grant: `_payload_for(delegated, objective)` serializes
   permitted_tool_ids/authorized_resources/budget/delegation_depth/
   parameters/parent_task_id/trace_id — the exact keys
   `task_handler.parse_job_payload` rehydrates.
10. Parent registration: `ensure_parent_registered(engine, ctx,
    agent_id=..., profile=...)` — authority = profile ∩ context;
    idempotent for equal/narrower, DelegationDenied on widening.
11. Recovery: `delegate_child_task` catches DuplicateTaskError →
    `_same_request` identity check → `_node_from_stored` rebuilds the
    TaskNode from the PERSISTED grant (DelegationNode now stores
    objective/parameters/authorized_resources) → add_task dedupes.
12. Real-handler proof: `make_v5_task_handler` + `build_v5_agent_runtime`
    with RecordingImpl captures AgentTaskContext — narrowed grant
    verified at execution boundary (test_real_handler_receives_
    narrowed_grant).
