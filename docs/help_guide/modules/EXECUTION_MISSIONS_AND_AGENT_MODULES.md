# Execution Modules — Missions, Tasks, Agents and Tools

## 1. Mission
**Outcome:** define objective, observe real execution, understand dependencies and receive truthful results.

Existing anchor: v5/execution/mission_service.py over JobRuntimePort/SydneyJobAdapter/JobStore, with persisted mission context and task-to-job associations.

Frontend: objective/constraints, task graph, real lifecycle states, progress, cancellation request/confirmation, evidence/handoff inspection, final result/artifact.

Backend: owner/actor binding, graph validation, idempotent dispatch, dependency progression, durable recovery, cooperative cancellation and bounded orchestration.

Do not add another queue, worker pool, scheduler, duplicate mission store or local-only durable status.

Acceptance: owner access; non-owner denial before mutation; dependency order; duplicate advance; failed dependency; cancellation race; restart recovery; partial success; final result.

## 2. Task
Task records may be projections over existing Sydney jobs rather than a new durable domain. Inspect exact route/service and permissions. Keep task state consistent with owning job.

## 3. Agent catalog/runtime
Outcome: discover registered agents and invoke them within explicit scope.

Anchors: canonical agent runtime, profiles, implementation provider, worker and scoped tool gateway.

Expose registered implementations only; distinguish catalog from runtime health; bind actor/task scope server-side; bound steps/calls/time/output; show honest unknown/unavailable states.

Acceptance: unknown implementation, disallowed tool, principal scope, timeout, cancellation and output validation.

## 4. Tool
A tool is a registered capability with typed input/output, owner, permission scope, side-effect class, timeout and audit behavior. Never expose raw DB/filesystem/service containers. Model-generated calls are not authorization.

## 5. Handoff
Existing semantics: produced ≠ persisted ≠ delivered ≠ reviewed. Preserve parent/child correlation, criteria, evidence refs and validation. Only accepted/reviewed content enters parent synthesis.

Acceptance: valid, malformed/correlation mismatch, duplicate, already reviewed, rejected content excluded, parent scope, restart.

## 6. Future orchestration
Candidate: richer multi-round planning, dynamic delegation, agent selection, independent parallel subtasks and human approval gates. Confirm existing mission progression can own it. Do not create another orchestrator. Bound graph depth, tasks, rounds, calls and runtime.
