# Agent Runtime & Delegation Module (Plan 14)

Owns: agent catalog/profiles, DelegationEngine (validate+narrow+record),
durable delegation graph (v5_delegation_nodes), handoff contracts +
durable handoff inbox (v5_agent_handoffs), principal-bound tool gateway.
Does NOT own: mission/task execution (MissionExecutionService/JobStore),
research missions, artifact storage.

Key integration (Plan 14): `delegation_bridge.delegate_child_task` is
the ONLY path from DelegatedTask to execution — engine validates,
mission service inserts+dispatches. `AgentRuntime.delegation_engine`
is composed in `build_agent_runtime` with `SqliteDelegationStore`.
`MissionExecutionService._HandoffStoreProxy` reads handoffs lazily for
snapshot status — never forces runtime construction.
