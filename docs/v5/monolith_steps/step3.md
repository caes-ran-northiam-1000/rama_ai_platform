# Rama V5 Completion Monolith — Step 3

## Make projects, missions, and agents durable and user-directed

**Depends on:** Steps 1 and 2 accepted.  
**Product authority:** [`../../RAMA_V5_COMPLETED_PROPOSAL.md`](../../RAMA_V5_COMPLETED_PROPOSAL.md), §§2.2, 2.4, 2.9–2.11, 3.1–3.8, 4.2–4.3, 4.10–4.12, 4.16–4.18, 5 and 8.  
**Prior steps:** [`step_1.md`](step_1.md), [`step2.md`](step2.md).

## Mission

Let a person turn intent into visible, authorized work that can run, pause, fail, recover, and resume without losing ownership or truth. Projects provide durable context; missions coordinate tasks; agents perform bounded work; Home and Activity report authoritative state. No agent or scheduler may widen the user's grant.

## Work packages

### 1. Projects as durable workspaces

- Complete project create/edit/archive/restore, owner/member authorization, goals, status, milestones, tasks/dependencies, decisions/history, risks/blockers/open questions, instructions, conversations, sources, research, datasets, code work, and artifacts.
- Add membership and project-context controls, with server-side scope on every read/write and query. Project membership must not grant unrelated personal conversations or knowledge.
- Make project summaries distinguish confirmed decisions, suggestions, unresolved questions, stale facts, and current authoritative state.
- Connect Step 2 sources, Library documents, Research reports, Shelf knowledge, and artifacts to project identity without copying them into project-local shadow stores.

### 2. Missions, task lifecycle, and Home

- Complete create-from-request/plan, inspect/edit scope, accept/start, queue, run, block, await approval, complete, partially complete, fail, cancel, expire, and needs-review states as applicable.
- Support task decomposition, dependencies, priority, deadlines/budgets, assignment, progress, user instructions, cancellation, retry, resume, and inspectable output/evidence.
- Make Home a trustworthy work cockpit backed by authoritative backend projections: recent/resumable work, active missions, approvals/handoffs, completed outputs, failures, blockers, source/research/artifact changes, and useful next actions.
- Keep empty, loading, stale, partial, and error states distinct. Counts and timestamps must not be inferred from stale browser state.

### 3. Bounded agents and durable continuity

- Complete agent catalog/capability descriptions, task routing, explicit delegation/handoff, parent-child identity, narrowed grants, project scope, budgets, deadlines, concurrency, and audit.
- Reconcile one durable job substrate with checkpoints, idempotency, leases/fencing, cancellation, retry, quarantine, fairness, and safe shutdown. Persist checkpoints before acknowledging them; validate identity/scope/checksum before resume; mark uncertain side effects `needs_review` for reconciliation.
- Integrate AgentScheduler only as a bounded admission/concurrency governor in the mission lifecycle. Do not call it a recurring schedule engine.
- Make restart recovery explain which tasks resumed, failed, or need reconciliation. Never claim work ran while the service was stopped.
- Ensure agent-to-agent messages are attributable, structured, persisted when required by the contract, and unable to exceed the parent task's grants.

### 4. Tool gateway, approvals, activity, and observability

- Route tools/external actions through typed allowlists with capability checks, path/network/resource constraints, timeouts, budgets, cancellation, secrets isolation, and immutable audit evidence.
- Implement human approval gates for consequential actions and show exactly what will happen, the target resource, effects, authority, and rollback/reconciliation options.
- Complete handoffs, approvals, reject/withdraw/revoke, and pending-decision visibility. Never infer approval from a conversation, role label, feature flag, or agent response.
- Provide a user-readable cross-domain activity timeline from durable events/state. Provide authorized detailed diagnostics without secrets or private payload leakage.
- Ensure owners see their permitted job/task status; admin-only observability stays separated from member projections.

### 5. Product-state consistency

- Reconcile Chat, Home, Projects, Missions, Activity, notifications, and Logs against the same canonical task/project/job identities and lifecycle vocabulary.
- Support deep links to mission/task/project/approval, refresh and return navigation, and continuation from a notification without losing scope.
- Verify UI state changes only after backend confirmation and is reconciled after request races, disconnects, cancellation, and reload.

## Step 3 completion gate

- A user can create a project, add authorized sources and research, create a scoped mission, inspect/edit its plan, delegate bounded tasks, approve a gated action, see live/persisted progress, inspect evidence, and resume after refresh/restart.
- A second principal cannot enumerate or operate the first user's projects, missions, handoffs, checkpoints, job results, notifications, or activity.
- Cancellation, retry, partial completion, worker crash, stale lease, invalid checkpoint, denied grant, duplicate dispatch, and uncertain external side effect are covered with truthful terminal or recovery states.
- Scheduler semantics, recurring schedules, and external action guarantees are accurately named. ADR-10 remains a real decision gate until its recurrence semantics are approved and implemented; it cannot be marked complete by scheduler wiring.
- Exact-SHA integration and browser journeys prove UI-to-persistence lifecycle, authorization, restart/recovery, audit, and approval behavior. Update Home, Project, Mission, Agent, Activity, and Ops evidence rows.

## Required handoff

Deliver the project/membership authorization matrix, mission lifecycle state machine, grant and approval model, restart/recovery evidence, activity mapping, journey recordings, updated capability matrix, and exact SHA. Step 4 may consume these shared project/job/approval services; it must not create studio-specific queues, authorization systems, or activity feeds.

## Coverage contract (added 2026-11-29)

This step owns: Proposal §§2.2 (Home cockpit), 2.4 (Projects durable context), 2.9–2.11 (Missions/Agents/Activity), 3.3–3.5, 4.3, 4.11 (durable job/agent runtime), 4.12 (tool gateway), 4.16 (activity/audit).

§12 domains owned here: Home (authoritative cockpit), Projects (durable workspaces), Missions, Agents, Activity.

ADRs owned here: ADR-06 (task durability — leases/reaper/checkpoints), ADR-08 (agent execution boundary), ADR-10 (recurring schedules — contract gate, NOT implemented).
