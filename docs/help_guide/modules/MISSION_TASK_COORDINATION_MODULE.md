# Mission–Task Coordination Module (Plan 13)

Owns: execution-mission lifecycle, task graph, dependency-gated
dispatch, job-state reconciliation, cancellation, orchestration eval.
Does NOT own: agent execution (AgentRuntime), durable jobs (JobStore),
research missions (v5/research — separate), artifacts (content/assets).

Public API: `/api/v5/missions*` (v5_missions router) +
`/api/v5/tasks*` read/cancel (task_runtime, admin). Flags:
`v5.task_runtime_v2`, `v5.agent_runtime`, mission flags per FlagSpec.

Key contract: `advance()` is the single reconciliation step — call it
to sync+dispatch+aggregate. `MissionProgressDriver` sweeps active
missions automatically. Mission state is derived, never client-set.
