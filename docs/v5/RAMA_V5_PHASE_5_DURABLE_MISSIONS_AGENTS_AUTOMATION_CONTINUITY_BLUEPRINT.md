# RAMA V5 — Phase 5 Blueprint
## Durable Missions, Agents, Automation & Continuity

**Document ID:** RAMA-V5-PHASE-5-BLUEPRINT  
**Version:** 0.1 — preparation draft  
**Status:** Planning-only; not an implementation authorization  
**Prepared:** 2026-11-26  
**Parent:** `rama_v5.md` (authoritative product and roadmap plan)  
**Companion:** `RAMA_V5_FUTURE_PHASE_PREPARATION_PACK.md` and `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md`

---

## 0. Executive decision

Phase 5 makes Rama capable of carrying meaningful work forward reliably across time, interruptions, restarts, and multiple user sessions.

It must not create a second job system. The preferred architectural direction is to extend the existing **SydneyJobRuntime** and its durable job-kind registry, after repository evidence confirms the current contracts and operational boundaries. Phase 5 should unify mission execution, agent delegation, automation, schedules, approvals, checkpoints, and recovery through a coherent orchestration model while retaining the existing V4 capabilities that already work.

The key distinction is:

> A conversation is an interaction. A mission is durable work with an objective, bounded authority, observable progress, recoverable state, and an explicit outcome.

Rama should be able to continue an authorized mission without requiring the user to keep a conversation open. It must never interpret continuity as permission to expand its authority.

### 0.1 Outcomes

By Phase 5 completion, a user can:

1. Turn a request into a durable mission with a clear objective, scope, success conditions, and constraints.
2. Inspect what Rama intends to do before consequential work begins.
3. Pause, resume, cancel, or revise a mission without losing its history.
4. Delegate bounded subtasks to agents while retaining one accountable parent mission.
5. Schedule recurring or one-time automations with explicit trigger, scope, and action boundaries.
6. Require approval before consequential, external, destructive, or otherwise gated actions.
7. Recover safely from process restarts, transient failures, expired leases, and interrupted work.
8. See honest status, progress, evidence, costs/usage where available, and reasons for waiting or failure.
9. Reuse prior mission outputs only through explicit, provenance-preserving references.
10. Keep durable work separate from the conversation transcript and from personal knowledge promotion.

### 0.2 Non-goals

Phase 5 does not:

- Replace SydneyJobRuntime with a new queue, scheduler, workflow engine, or agent framework.
- Grant agents unrestricted shell, filesystem, network, browser, or account access.
- Turn every conversation into a background mission.
- Treat model-generated plans as user approval.
- Allow agents to approve their own gated actions.
- Silently promote mission outputs into Shelf Notes or the knowledge index.
- Promise exactly-once execution for arbitrary external side effects.
- Introduce a general-purpose distributed orchestration platform before actual scale and deployment needs justify it.
- Hide failures by automatically restarting indefinitely.
- Make schedules or recurring automations an implicit expansion of the original task's authority.
- Implement speculative multi-user collaboration until identity, tenancy, and authorization contracts are verified.

---

## 1. Governing principles

### P5-P01 — Durable state is authoritative

The database-backed mission/job state and append-only event history are authoritative. In-memory task state, process-local callbacks, UI state, and conversation messages are not sufficient records of execution.

### P5-P02 — One runtime, explicit orchestration

Reuse SydneyJobRuntime and its existing durable job kinds where possible. Add a mission orchestration layer and domain contracts rather than an independent queue. Any proposed runtime replacement requires a separate evidence-backed ADR.

### P5-P03 — Authority is bounded and non-transitive

A mission receives only the capabilities explicitly granted to it. Delegated agents receive a narrower subset, never a broader one. A child cannot inherit authority merely because its parent has it; each capability must be explicitly delegated and validated.

### P5-P04 — Approval is an external decision

A model, agent, scheduler, or worker cannot manufacture user approval. Approval is bound to a specific action intent, parameters, target, scope, risk classification, and expiry. Material changes invalidate prior approval.

### P5-P05 — Cancellation is a state transition, not a promise of instant reversal

Cancellation prevents new work and requests cooperative stop for running work. It cannot guarantee reversal of an external action already committed. The UI and audit record must distinguish cancellation requested, stopping, cancelled, and completed-before-stop.

### P5-P06 — At-least-once delivery, idempotent effects

Internal job dispatch and recovery should assume duplicate delivery is possible. Internal state transitions must be idempotent. External effects require idempotency keys where supported, or explicit reconciliation/compensation where not.

### P5-P07 — Every wait has a reason

A mission may be queued, running, waiting for approval, waiting for input, sleeping until a schedule, retrying, paused, or blocked. “Running” must not be used as a catch-all for work that is not progressing.

### P5-P08 — Provenance survives delegation

Every child mission/task, tool call, result, and final artifact retains parent links, actor identity, policy context, timestamps, and source/evidence references.

### P5-P09 — No silent knowledge promotion

A mission result is an output, not automatically a user-authored note, trusted fact, memory, or indexed source. Promotion is a separate explicit action governed by Phase 4 rules.

### P5-P10 — Fail closed at trust boundaries

Unknown actor, capability, action type, state, approval status, schedule owner, or resource scope must not receive permissive defaults.

### P5-P11 — Simple surface, inspectable depth

The default UI presents a clear objective, current state, next step, and any required user action. Detailed plans, event timelines, delegated work, policy decisions, and diagnostics are available when requested.

### P5-P12 — Preserve V4 behavior

Existing mission, agent, automation, and durable-job behavior must be inventoried and regression-protected before refactoring. Migration is additive and reversible.

---

## 2. Conceptual model and boundaries

Phase 5 should distinguish the following objects. Repository names may differ; these are semantic boundaries, not a mandate to duplicate existing tables.

| Concept | Responsibility | Must not be confused with |
|---|---|---|
| Conversation | User-assistant interaction and transcript | Durable execution record |
| Mission | User-visible objective and lifecycle | A single worker job |
| Task | Bounded unit of work within a mission | An unrestricted agent |
| Agent run | Execution identity/configuration for a bounded task | A new independent authority domain |
| Job | Runtime-dispatched durable execution unit | Mission product object |
| Schedule | Trigger definition for future mission/job creation | Permission to perform any future action |
| Approval | User authorization for a specific action intent | General mission consent |
| Checkpoint | Recoverable progress boundary | Proof that an external effect did not occur |
| Event | Immutable record of a state/action occurrence | Mutable current state |
| Artifact | Produced file, report, code, or structured result | Automatically trusted knowledge |
| Capability grant | Explicitly bounded authority | Prompt text or model intention |

### 2.1 Ownership and identity

Every durable object must have a canonical owner and authorization scope. The exact identity source must be reconciled with the accepted Phase 1 contracts and current V4 identity/session model.

Requirements:

- Persist canonical `owner_id` and tenant/workspace scope only where supported by actual identity architecture.
- Derive actor identity from authenticated server-side context, never from model-generated arguments.
- Enforce ownership on every read, mutation, event stream, schedule trigger, child creation, and artifact download.
- Do not reveal whether another user's mission exists; preserve 404/no-leak behavior where the security model requires it.
- System-owned jobs must have explicit system principal and narrowly scoped service authorization.
- Child tasks inherit parent ownership but still undergo independent scope/capability checks.

### 2.2 Mission hierarchy

A mission may contain tasks and child missions. The hierarchy must be acyclic, bounded in depth, and constrained by quotas. Parent cancellation, pause, or expiry propagates according to explicit policy. Child completion does not imply parent completion; the parent orchestrator evaluates the mission's success conditions.

### 2.3 Execution is not authority

An agent profile, model selection, tool list, or prompt is not itself a permission. Authorization is evaluated by a policy layer at the point of each action, using the authenticated actor, mission grant, task grant, resource scope, action parameters, and current approval state.

---

## 3. Mission lifecycle

### 3.1 Proposed state vocabulary

The final state set must be reconciled with existing V4 states before implementation. Avoid parallel enums that represent the same concept.

| State | Meaning |
|---|---|
| `DRAFT` | Mission is being shaped; no execution authorized |
| `READY` | Objective and constraints are valid; eligible for dispatch |
| `QUEUED` | Accepted by durable runtime, not yet claimed |
| `RUNNING` | A worker holds a valid lease and is executing |
| `WAITING_APPROVAL` | A specific action requires user approval |
| `WAITING_INPUT` | Mission cannot proceed without user-provided information |
| `SCHEDULED` | Execution is intentionally deferred until a trigger/time |
| `PAUSED` | User or policy has suspended new execution |
| `RETRY_WAIT` | Retry is permitted but not yet eligible |
| `CANCELLING` | Stop requested; active work is being reconciled |
| `SUCCEEDED` | Success conditions are met and outputs are committed |
| `FAILED` | Terminal failure after policy-compliant handling |
| `CANCELLED` | No further execution will occur; effects already committed are disclosed |
| `EXPIRED` | Mission exceeded its permitted lifetime |
| `BLOCKED` | A policy, dependency, or integrity condition prevents progress |

State transitions must be centralized and validated. No API, worker, or UI may set arbitrary states directly.

### 3.2 Transition requirements

- `DRAFT → READY` requires objective, owner, constraints, and success criteria.
- `READY → QUEUED` requires valid capability envelope and quota admission.
- `QUEUED → RUNNING` requires a valid worker claim and lease.
- `RUNNING → WAITING_APPROVAL` requires a persisted action intent and approval request.
- `WAITING_APPROVAL → QUEUED/RUNNING` only after valid approval; rejection or expiry follows explicit terminal/alternative handling.
- `RUNNING → RETRY_WAIT` requires retryable failure classification and remaining retry budget.
- `PAUSED → QUEUED` requires explicit resume and revalidation of expired grants/approvals.
- `CANCELLING → CANCELLED` only after active execution is stopped or reconciled.
- Any transition from a terminal state is prohibited except a separately modeled new run/revision.
- Mission revision is not a state mutation that erases history; it creates a versioned change record and may require re-approval.

### 3.3 Mission definition

A mission specification should include, at minimum:

- Stable mission ID and revision.
- Owner and authorization scope.
- User-authored objective.
- User-visible description.
- Success criteria and expected deliverables.
- Constraints and prohibited actions.
- Requested deadline/expiry where applicable.
- Allowed capability set and resource scope.
- Approval policy.
- Execution budget/limits.
- Optional schedule/trigger reference.
- Parent mission/task reference where delegated.
- Creation source (conversation, explicit UI, API, schedule, or system event).
- Provenance reference to the originating user instruction.

Do not store secrets or raw credentials in mission specifications.

### 3.4 Plan review

Before execution, Rama should present a compact plan for missions whose scope or risk warrants it. The plan should state:

1. What will be done.
2. Which sources/resources may be accessed.
3. Which tools/capabilities may be used.
4. What will not be done.
5. Which actions require approval.
6. Expected outputs and stopping conditions.

Plan acceptance is not a blanket approval for every future action. Any material scope change requires revalidation and, where applicable, fresh approval.

---

## 4. Task and agent orchestration

### 4.1 Task contract

A task is a bounded execution unit with:

- `task_id`, `mission_id`, optional `parent_task_id`.
- Objective and expected output schema.
- Input references, not uncontrolled copied context.
- Assigned agent/run profile.
- Capability grant and resource allowlist.
- Time, token, tool-call, and retry budgets.
- Dependency list.
- Idempotency key.
- State and attempt counter.
- Lease owner/expiry where relevant.
- Checkpoint and output references.
- Created/updated timestamps and event sequence.

Task input should be the minimum context needed. Do not pass an entire conversation or all user knowledge by default.

### 4.2 Delegation policy

Delegation must be explicit and bounded:

- Parent task declares why delegation is useful and what output is expected.
- Child task gets a narrower capability envelope.
- Child task cannot create arbitrary descendants unless specifically allowed and depth/quota limits permit it.
- Child task cannot modify parent mission objective, approval policy, or capability grant.
- Child task outputs are untrusted until validated by the parent orchestrator.
- Child failure is reported to parent; retries and fallback are controlled centrally.
- The parent retains responsibility for synthesis, evidence checks, and final completion.

### 4.3 Agent profiles

An agent profile is configuration, not an identity credential. It may define model preference, instruction set, permitted tools, and execution characteristics, but policy enforcement remains external.

Profiles should be versioned. A running task records the exact profile/config revision used. Updating a profile must not silently change the behavior of an already-running task.

### 4.4 Concurrency and fairness

The system needs explicit per-owner, per-mission, per-agent, and global concurrency limits. Fairness should prevent one large mission from starving interactive work or other users. Limits must be configurable and observable; defaults should be conservative until load testing establishes safe values.

---

## 5. Durable runtime, dispatch and recovery

### 5.1 Runtime direction

Use the existing SydneyJobRuntime and durable job-kind registry as the execution substrate, subject to current-repository verification. Phase 5 may add orchestration tables/contracts and adapters, but must not introduce a competing queue or scheduler.

The runtime owns job dispatch and lease mechanics. Mission orchestration owns mission semantics, policy decisions, task dependencies, approvals, and user-facing lifecycle.

### 5.2 Claim and lease

A worker claim should be atomic and bounded:

- Claim only eligible queued jobs.
- Persist worker identity and lease expiry.
- Use monotonically increasing attempt/lease generation or equivalent fencing token.
- Heartbeat at an interval derived from lease duration.
- Reject stale workers after lease expiry/reassignment.
- Never let a stale worker commit task state or artifacts after a newer lease has been issued.
- Keep lease duration and heartbeat configurable and measurable.

### 5.3 Retry policy

Retry only classified transient failures. Examples include temporary provider/network unavailability or recoverable process interruption. Do not retry authorization denial, invalid input, policy block, malformed contract, or non-idempotent side effects without reconciliation.

Required fields:

- Maximum attempts.
- Backoff strategy with jitter.
- Retry-after eligibility.
- Error class and safe diagnostic code.
- Whether side-effect reconciliation is required.
- Terminal failure reason.

No unbounded retry loops.

### 5.4 Idempotency and external side effects

Exactly-once execution cannot be assumed across process crashes and external APIs.

- Internal state changes use transactionally enforced idempotency keys.
- External calls use provider idempotency keys when available.
- Before retrying an uncertain external action, query/reconcile its outcome where possible.
- If the outcome cannot be determined, stop and request human review rather than duplicate the action.
- Store an action-intent record before invoking the external effect.
- Store completion evidence after the effect.
- Never interpret a missing completion record as proof that the effect did not occur.

### 5.5 Checkpoints

Checkpoint data must be structured, versioned, and safe to resume. It should capture completed work units, relevant input/output references, cursor/continuation state, and the exact task/agent configuration. Do not serialize arbitrary live Python objects, open handles, secrets, or untrusted executable state.

A checkpoint is valid only if its schema version, task revision, lease generation, and source references pass validation. Incompatible checkpoints should cause safe restart or blocked/manual recovery, not best-effort guessing.

### 5.6 Restart recovery

On startup/recovery:

1. Discover expired leases and orphaned in-progress jobs.
2. Reconcile uncertain side effects before requeueing.
3. Validate mission/task state and event sequence consistency.
4. Requeue only retry-safe work with budget remaining.
5. Mark irrecoverable/integrity-invalid work `BLOCKED` or `FAILED` with reason.
6. Emit recovery events.
7. Preserve the original attempt and checkpoint history.

Recovery must be idempotent and safe to run repeatedly.

---

## 6. Approval and consequential-action controls

### 6.1 Approval binding

An approval request must bind to a canonical, immutable action-intent payload:

- Action type.
- Target/resource identifier and scope.
- Normalized parameters or their canonical digest plus inspectable summary.
- Initiating mission/task/agent.
- Risk classification and reason.
- Requested capability.
- Expiry.
- Policy version.
- Idempotency key or action reference.

Any change to target, material parameters, scope, actor, or action type invalidates the approval.

### 6.2 Approval states

Suggested states: `PENDING`, `APPROVED`, `REJECTED`, `EXPIRED`, `CANCELLED`, `SUPERSEDED`.

Enforce a state transition matrix and terminal immutability. Record approver identity, decision time, reason/comment where provided, and the exact intent digest. Do not rely on UI-only enforcement.

### 6.3 Approval categories

The final policy must be aligned with the accepted Phase 1 PolicyEnvelope and ApprovalRequest contracts. Candidate gated categories include:

- Sending or publishing content externally.
- Creating, modifying, or deleting external records.
- Spending money or initiating paid services.
- Sharing private or sensitive data.
- Running code with access beyond an approved sandbox.
- Changing security, identity, or account settings.
- Destructive local file/database operations.
- Installing software or changing system configuration.
- Expanding a mission's capabilities or scope.

Approval is not required for every harmless internal read; avoid approval fatigue. Classification must be explicit, testable, and fail closed for unknown consequential action types.

### 6.4 No self-approval

The agent/worker that proposes an action cannot approve it. A model-generated statement such as “the user has approved” is not evidence. Approval must arrive through an authenticated user action or an explicitly authorized external approval channel.

---

## 7. Automation and schedules

### 7.1 Separate trigger from permission

A schedule defines when a mission or task may be considered for execution. It does not grant unlimited authority. At each trigger, Rama revalidates owner, capability grant, approval freshness, resource scope, policy version, quota, and current account/session state.

### 7.2 Schedule model

A schedule should include:

- Stable ID and owner/scope.
- Human-readable purpose.
- Trigger type: one-time, interval, calendar/cron-like, or supported event.
- Time zone and daylight-saving interpretation where applicable.
- Start/end/expiry.
- Enabled/paused state.
- Target mission template/version.
- Capability envelope.
- Per-run budget and concurrency policy.
- Misfire policy.
- Last/next trigger metadata.
- Creation/update history.

Do not silently assume UTC or local time. Persist the chosen time zone and show it to the user.

### 7.3 Misfire and overlap policy

Explicitly define what happens if Rama is offline at trigger time:

- Skip missed occurrence.
- Run once on recovery.
- Coalesce multiple missed occurrences into one.
- Catch up each occurrence (only where safe and bounded).

Default should be conservative: coalesce or skip, not unbounded catch-up. Overlapping runs should be disallowed unless the mission is explicitly concurrency-safe.

### 7.4 Recurring approval freshness

An approval for one run must not authorize all future runs unless a narrowly scoped recurring authorization is explicitly designed, shown to the user, bounded by expiry/limits, and supported by the policy layer. Sensitive or high-impact actions should require per-run approval.

### 7.5 Automation lifecycle

Provide pause, resume, edit, disable, delete/archive, run-now, and view-history operations. Deletion semantics must distinguish disabling future triggers from deleting historical execution records. Audit history should remain subject to retention/privacy rules.

---

## 8. Event history, audit and observability

### 8.1 Append-only mission event stream

Record meaningful lifecycle and authority events, including:

- Mission created/revised/accepted/paused/resumed/cancelled.
- Task created/delegated/claimed/heartbeat/attempted/completed/failed.
- Plan and capability grant changes.
- Approval requested/approved/rejected/expired/superseded.
- Schedule created/edited/triggered/missed/paused.
- Checkpoint created/validated/rejected.
- Recovery and lease-expiry actions.
- External action intent, dispatch, outcome, and reconciliation.
- Artifact created/updated/deleted/retained.
- Policy blocks and quota limits.

Each event needs stable ID, owner/scope, mission/task/job references, event type/version, actor, timestamp, correlation/causation IDs, safe payload, and sequence/order semantics.

### 8.2 Audit integrity

The event stream should be append-only at the application boundary. Corrections are new events, not silent edits. Whether cryptographic chaining is warranted should be decided based on threat model and operational cost; do not add cryptography for appearance without a defined verification use case.

Secrets, access tokens, raw private content, and unnecessary prompt dumps must not be copied into audit payloads.

### 8.3 User-visible observability

For each mission, expose:

- Current state and plain-language meaning.
- Objective and success conditions.
- Progress based on completed work, not invented percentages.
- Current/next action when known.
- Waiting reason and required user action.
- Task/agent activity summary.
- Approval history.
- Relevant outputs/artifacts.
- Safe failure explanation and retry status.
- Created, updated, started, and completed times.
- Usage/cost only when measured reliably.

Avoid fake precision and “thinking” indicators that imply work is progressing when it is not.

---

## 9. Data model and persistence strategy

The following is a logical model, not a schema mandate. Inspect current Sydney/V4 tables and reuse/extend them where appropriate.

Candidate logical records:

- `missions`
- `mission_revisions`
- `mission_tasks`
- `mission_events`
- `mission_artifacts`
- `mission_checkpoints`
- `mission_approvals` or reuse accepted ApprovalRequest persistence
- `mission_schedules`
- `mission_action_intents`
- `agent_profile_versions` (only if no equivalent exists)
- Existing durable job records in SydneyJobRuntime

Avoid storing duplicate job state in mission tables. Mission/task records reference runtime job IDs; runtime records remain the authority for dispatch/lease status. Orchestration reconciles the two through explicit transactional boundaries or a reliable outbox/inbox pattern where required.

### 9.1 Transaction boundaries

Define which updates must be atomic:

- Mission/task creation plus job enqueue.
- Approval decision plus eligible action resumption.
- Task completion plus artifact references and parent notification.
- Schedule trigger plus run creation.
- Cancellation request plus prevention of new child dispatch.
- Event append plus corresponding state transition.

If cross-database transactions are unavailable, use an outbox/reconciliation pattern with idempotent consumers. Do not assume atomicity across independent SQLite databases.

### 9.2 SQLite and concurrency

Phase 1 storage inventory and WP-02b findings are prerequisites for decisions about concurrent mission writes. Do not apply global WAL/busy-timeout changes blindly. For every database touched, document connection ownership, journal mode, busy timeout, transaction patterns, readers/writers, backup behavior, and contention tests. Prioritize the actual Sydney job database risk identified in Phase 1 assessment.

### 9.3 Retention and deletion

Mission history, artifacts, logs, and event records need separate retention classes. User deletion requests must define what is deleted, anonymized, retained for legal/security reasons, or detached from personal content. Deleting a mission must not leave accessible orphaned artifacts or schedules. Retention must not silently preserve private content beyond the declared policy.

---

## 10. Security and threat model

### 10.1 Threats to address

- Prompt injection in mission inputs, documents, web pages, tool outputs, and child-agent results.
- Agent privilege escalation through delegation or tool selection.
- Cross-owner mission/task/artifact/event access.
- Forged or replayed approval.
- Stale worker committing after lease expiry.
- Duplicate external side effects after crash/retry.
- Schedule trigger executing under stale identity or expired grants.
- Malicious/oversized checkpoint payload.
- Event/log leakage of secrets or private content.
- Resource exhaustion through recursive delegation, retries, schedules, or concurrent runs.
- Unsafe code execution or filesystem/network access.
- Race conditions between cancellation, approval, and action dispatch.
- Confused-deputy behavior where a broad service credential is used for a narrow user task.

### 10.2 Required controls

- Server-side authorization at every boundary.
- Explicit capability allowlists and deny-by-default unknown actions.
- Child capability subset validation.
- Isolated execution for untrusted code; no reliance on in-process Python checks as a security boundary.
- Resource, time, concurrency, and output-size quotas.
- Lease fencing and idempotency.
- Approval intent binding and authenticated decision records.
- Schedule-time policy revalidation.
- Secret redaction and least-privilege secret access.
- Strict checkpoint schema and size validation.
- Event payload allowlists.
- Audit of policy denials and recovery decisions.
- No model-controlled authorization fields.

### 10.3 Agent sandbox dependency

The Phase 0 inventory reported an in-process agent sandbox as a residual risk. Phase 5 must not increase exposure or represent in-process restrictions as OS isolation. Before any agent can execute untrusted code or access sensitive host resources, require an independently reviewed isolation design with explicit filesystem, network, process, resource, and secret boundaries. If unavailable, keep that capability disabled or restricted to the existing safe envelope.

---

## 11. API and interface responsibilities

Exact route names and payloads must follow repository conventions. These are capability groups, not a demand for a new route family if existing routes can be safely extended.

### 11.1 Mission operations

- Create/validate mission draft.
- Preview plan and policy envelope.
- Accept/queue mission.
- Read mission summary and detail.
- List/filter missions by owner and state.
- Pause/resume/cancel.
- Revise objective/constraints with version history.
- Retrieve event timeline.
- Retrieve outputs/artifacts.
- Retry or recover only where policy allows.

### 11.2 Task/agent operations

- Inspect task tree.
- Inspect agent run and safe diagnostics.
- View delegated child outcomes.
- Cancel/retry eligible task.
- No client route may directly set task state or worker lease.

### 11.3 Approval operations

- List pending approvals for authenticated owner.
- Inspect exact action intent and risk explanation.
- Approve/reject/cancel where authorized.
- Revalidate at action execution time.

### 11.4 Schedule operations

- Create/edit/enable/pause/disable schedule.
- Preview next trigger times.
- Run now.
- Inspect run history and misfires.
- Delete/archive with clear retention semantics.

### 11.5 UI principles

The main chat remains the place to ask Rama to do work. A mission can be created from a conversation, but it should be clearly identified as durable work. A dedicated Missions/Automation workspace should support inspection and control without cluttering the default chat.

Mission card should show:
- Objective.
- State.
- Last meaningful update.
- Current wait/action.
- Primary control appropriate to state.
- Output link when complete.

Detail view should show plan, task tree, timeline, approvals, artifacts, and diagnostics. Do not expose raw chain-of-thought. Show concise action summaries and evidence, not private reasoning traces.

---

## 12. Integration with other V5 phases

### Phase 1 — Trust and runtime contracts

Consume accepted PolicyEnvelope, ApprovalRequest, resource URN/resolver, storage/migration, feature-flag, and runtime contracts. Do not implement against unaccepted branches. The Phase 1 reconciliation branch and integrated regression gate are prerequisites.

### Phase 2 — Source intake and browser

Missions may request source inspection/import/indexing, but each operation remains distinct and explicit. Browser and parser outputs are untrusted inputs. Mission orchestration must preserve source provenance and avoid silently indexing content.

### Phase 3 — Research integrity

Research missions should produce claim/evidence structures, verification status, source independence and uncertainty metadata. Mission success must not be defined as “model returned an answer”; it must include the relevant research acceptance criteria.

### Phase 4 — Shelf Notes

Mission outputs can be offered for capture or promotion, but never automatically promoted. Preserve generated-vs-user-authored distinction, source lineage, version, and explicit promotion action.

### Phase 6 — Data and scientific studios

Long-running computations may use mission/task lifecycle and durable checkpoints, but numerical reproducibility, environment/version capture, and artifact integrity remain the responsibility of the computation domain.

### Phase 7 — Software engineering

Development missions may create branches, run tests, or prepare patches only within explicit repository/worktree scopes. Merge, publish, deploy, destructive reset, and credential-sensitive actions remain separately gated.

### Phase 8 — Learning and personalization

Missions may use approved personalization context under scope controls. Mission history is not automatically memory. Learning signals must be explicit, explainable, and governed by user controls.

### Phase 9 — Graduation

Mission/agent/automation reliability, security, migration, retention, recovery, observability, and V4 compatibility are included in integrated V5 acceptance.

---

## 13. Candidate implementation work packages

These are candidate boundaries. Devin must validate repository structure, existing services, ownership, and contracts before committing to the plan. Split or combine only with a documented rationale and clear file ownership.

### P5-WP01 — Existing capability inventory and contract map

**Goal:** Map V4 mission, agent, automation, job, scheduler, approval, and event functionality to the conceptual model.

**Deliverables:**
- Current code/data/route inventory.
- State and transition map.
- Existing runtime/job-kind integration map.
- Data ownership and database matrix.
- Gap/risk report.
- V4 regression baseline.

**Acceptance:**
- No duplicate queue proposed.
- Every existing capability classified as reuse, extend, adapt, deprecate, or unresolved.
- No implementation starts on assumptions that contradict live code.

### P5-WP02 — Mission domain and lifecycle

**Goal:** Introduce or normalize mission/task domain contracts and validated state transitions.

**Deliverables:**
- Typed contracts and transition service.
- Versioned mission specification.
- Owner/scope enforcement.
- Event append boundary.
- Unit and API tests.

**Acceptance:**
- Illegal transitions rejected.
- Terminal states immutable.
- Cross-owner access denied without leakage.
- Revisions preserve history.
- V4 mission behavior remains compatible.

### P5-WP03 — Sydney runtime integration and durable dispatch

**Goal:** Connect mission/task lifecycle to existing SydneyJobRuntime.

**Deliverables:**
- Job-kind adapters.
- Atomic or reconciled enqueue semantics.
- Claim/lease/fencing integration.
- Idempotent dispatch.
- Recovery and concurrency tests.

**Acceptance:**
- No second queue.
- Duplicate dispatch does not duplicate internal effects.
- Stale lease cannot commit.
- Restart recovery is idempotent.
- Cross-process tests run against actual storage configuration.

### P5-WP04 — Delegation and bounded agents

**Goal:** Formalize parent/child task orchestration and least-privilege capability delegation.

**Deliverables:**
- Task graph validation.
- Capability subset validator.
- Depth/fan-out/concurrency quotas.
- Agent profile version binding.
- Parent result validation and synthesis contract.

**Acceptance:**
- Cycles and unauthorized fan-out rejected.
- Child cannot escalate parent capability.
- Child output is untrusted until validated.
- Parent cancellation prevents new child dispatch.
- Agent sandbox limitations are explicit and enforced.

### P5-WP05 — Approval/action-intent execution boundary

**Goal:** Bind approval to the exact consequential action and make dispatch race-safe.

**Deliverables:**
- Canonical action-intent model.
- Approval lifecycle integration.
- Revalidation at execution.
- Side-effect reconciliation and idempotency strategy.
- Concurrency/race tests.

**Acceptance:**
- No self-approval.
- Material intent change invalidates approval.
- Rejected/expired/cancelled approval cannot dispatch.
- Duplicate requests cannot duplicate supported side effects.
- Unknown consequential actions fail closed.

### P5-WP06 — Checkpoint, retry and recovery

**Goal:** Make long-running tasks safely resumable and recoverable.

**Deliverables:**
- Versioned checkpoint schema.
- Retry classification and bounded backoff.
- Expired lease reconciliation.
- Crash/restart test harness.
- Recovery diagnostics.

**Acceptance:**
- No unbounded retries.
- Checkpoint compatibility validated.
- Uncertain external effects are reconciled or blocked.
- Repeated recovery does not corrupt state.
- Recovery events are auditable.

### P5-WP07 — Automation schedules

**Goal:** Unify schedule lifecycle with mission templates and runtime triggers.

**Deliverables:**
- Schedule contract and service.
- Time zone and misfire semantics.
- Trigger idempotency.
- Per-run capability/approval revalidation.
- Schedule UI/API and tests.

**Acceptance:**
- Trigger replay does not create duplicate runs.
- Time zone and DST behavior tested.
- Missed-run policy explicit.
- Expired grants do not execute.
- Overlap behavior bounded and documented.

### P5-WP08 — Mission event history and observability

**Goal:** Provide reliable, safe user-visible execution history.

**Deliverables:**
- Event schema and append API.
- Timeline/query service.
- Safe diagnostic codes.
- Metrics for queue age, lease expiry, retries, blocked work, approval latency, and recovery.
- Redaction tests.

**Acceptance:**
- Events correlate mission/task/job/action.
- No secrets/private prompt dumps in logs.
- Progress reflects real completed work.
- Timeline is owner-scoped and stable under retries.

### P5-WP09 — User experience and mission workspace

**Goal:** Make durable work understandable and controllable.

**Deliverables:**
- Mission creation/preview flow.
- Mission cards and detail view.
- Pause/resume/cancel controls.
- Approval inbox.
- Schedule management.
- Accessible loading/error/empty states.

**Acceptance:**
- Users can distinguish chat from durable work.
- Waiting and blocked states explain next action.
- Controls reflect actual server state.
- No false success or fake progress.
- Responsive and keyboard-accessible.

### P5-WP10 — Retention, portability and V4 compatibility

**Goal:** Ensure durable work remains user-controlled and portable.

**Deliverables:**
- Retention/deletion matrix.
- Export format and import validation.
- Artifact ownership and cleanup.
- Migration/rollback plan.
- V4 compatibility suite and docs.

**Acceptance:**
- Export preserves provenance and relationships.
- Deletion handles schedules, artifacts, and child tasks.
- Rollback does not destroy V4 data.
- No silent schema/data migration on startup.

### P5-WP11 — Integrated reliability and security gate

**Goal:** Validate the complete mission lifecycle under realistic failure and abuse.

**Deliverables:**
- End-to-end test suite.
- Fault-injection scenarios.
- Security review.
- Load/concurrency report.
- Operator runbook and final acceptance report.

**Acceptance:**
- All universal integration gates pass.
- Recovery, idempotency, authorization and V4 compatibility demonstrated.
- Known limitations and disabled capabilities disclosed.
- No unresolved critical/high issue in scope.

---

## 14. Required test matrix

Tests must exercise real service wiring and configured storage, not only isolated mocks. Mocks remain useful for deterministic fault injection but cannot replace integration evidence.

| Area | Required scenarios |
|---|---|
| Lifecycle | Every legal/illegal transition; terminal immutability; concurrent transitions |
| Ownership | Cross-owner reads/writes; guessed IDs; child/artifact/event leakage |
| Runtime | Duplicate enqueue; duplicate delivery; worker crash; lease expiry; stale worker commit |
| Recovery | Repeated recovery; corrupted state; invalid checkpoint; partial transaction |
| Idempotency | Same internal command twice; external timeout after commit; retry after uncertain outcome |
| Approval | Exact-intent binding; changed parameters; replay; expiry; rejection; self-approval attempt |
| Cancellation | Before dispatch; during task; during child work; race with approval and external effect |
| Delegation | Capability escalation; cycle; excessive depth/fan-out; child failure; parent cancellation |
| Scheduling | Duplicate trigger; downtime/misfire; DST; time-zone change; overlap; expired grant |
| Security | Prompt injection; malicious tool output; secret leakage; sandbox boundary; confused deputy |
| Quotas | Large fan-out; retry storm; output-size limit; per-owner fairness; starvation |
| Observability | Correct event ordering; safe redaction; no fake progress; accurate wait reason |
| Data lifecycle | Export/import; retention; deletion; orphan artifact cleanup; migration rollback |
| V4 | Existing missions, agents, automations, jobs, API routes, and UI smoke tests |

### 14.1 Fault injection

At minimum, simulate process termination:
- Immediately after job enqueue.
- After worker claim.
- After external action intent persistence but before dispatch.
- After external action dispatch but before outcome persistence.
- After task completion but before parent notification.
- During cancellation.
- During approval/resume.
- During schedule trigger.

For every case, document expected recovery and prove no unauthorized duplicate effect.

---

## 15. Acceptance gates and exit criteria

Phase 5 is not complete because a demo mission runs once. It is complete only when the full lifecycle is safe, durable, observable, and compatible.

### Gate A — Architecture and repository evidence
- Current mission/agent/automation/job architecture mapped.
- SydneyJobRuntime reuse demonstrated.
- No competing queue or scheduler.
- All contracts aligned with accepted Phase 1 interfaces.

### Gate B — Authorization and approval
- Owner/scope checks cover every operation.
- Capability delegation is monotonic (child subset).
- Approval is exact-intent-bound, authenticated, expiring, and replay-resistant.
- Unknown action types fail closed.

### Gate C — Durability and recovery
- Atomic/reconciled enqueue.
- Lease fencing.
- Idempotent state transitions.
- Bounded retry.
- Checkpoint validation.
- Crash/restart recovery demonstrated.

### Gate D — Delegation and fairness
- Parent-child graph safe.
- Quotas and concurrency limits work.
- Cancellation propagation tested.
- Interactive work is not starved by background workloads.

### Gate E — Automation
- Trigger idempotency.
- Time zone/DST/misfire semantics.
- Revalidation of current authority at each run.
- Explicit overlap and recurring approval behavior.

### Gate F — Audit and observability
- Complete lifecycle events.
- Safe redaction.
- Accurate status and wait reasons.
- Useful operator metrics and runbook.

### Gate G — User control and data lifecycle
- Pause/resume/cancel/revise.
- Artifact provenance.
- Retention, deletion, export/import.
- No silent promotion into personal knowledge.

### Gate H — V4 protection and integrated regression
- Existing V4 functionality preserved.
- Backend/frontend tests and relevant E2E pass.
- Migration and rollback tested.
- Security and concurrency tests pass.

### Exit decision

Phase 5 may be accepted only when:
1. Every in-scope WP has an implementation report and independently reviewed evidence.
2. Universal Integration & Acceptance Framework gates pass.
3. Critical/high findings are closed or explicitly accepted with a time-bounded mitigation and owner.
4. Runtime, database, identity, and policy contracts match the integrated code.
5. Operational runbook and known limitations are complete.
6. No merge/release is implied by preparation or individual WP completion.

---

## 16. Required engineering report

For each work package, Devin should report:

1. Branch and exact base commit.
2. Exact implementation commit(s).
3. Changed files and responsibility.
4. Repository evidence used to select the design.
5. Contracts added/changed and compatibility impact.
6. Tests run, exact commands, counts and outcomes.
7. Integration tests versus unit/mocked tests.
8. Security, migration, rollback, and data-retention implications.
9. Known limitations, deferred work, and disabled capabilities.
10. Deviations from the blueprint and why.
11. Dependencies and merge order.
12. Explicit self-assessment against acceptance gates.

The orchestrator must independently inspect the diff, critical service paths, tests, and integration behavior. A green report is evidence to inspect, not automatic acceptance.

---

## 17. Preparation sequence and dependencies

Recommended preparation order after Phase 1 reconciliation:

1. **P5-WP01 inventory** — establish actual repository facts and preserve V4 behavior.
2. **P5-WP02 domain/lifecycle** — align mission semantics with current services.
3. **P5-WP03 runtime integration** — prove durable dispatch using SydneyJobRuntime.
4. **P5-WP05 approval boundary** — ensure consequential action safety before expanding agent autonomy.
5. **P5-WP04 delegation** — bounded agents after capability contracts are proven.
6. **P5-WP06 recovery/checkpoint** — deepen resilience against real runtime behavior.
7. **P5-WP07 schedules** — enable recurring work only after revalidation and idempotency are sound.
8. **P5-WP08 observability** — can begin early as a shared dependency, but final acceptance follows integration.
9. **P5-WP09 UI** — can proceed in parallel after API/state contracts stabilize.
10. **P5-WP10 portability/retention** — plan early, implement with actual data model.
11. **P5-WP11 integrated gate** — final.

Parallelism is permitted only with explicit file ownership and frozen shared contracts. Do not parallelize multiple WPs that mutate the same runtime state machine or schema without a designated integration owner.

### 17.1 What can be prepared before Phase 5 is authorized

- Repository inventory template.
- Lifecycle/state transition review.
- Threat model and fault-injection test design.
- UI wireframe and interaction contract.
- Candidate metrics and runbook outline.
- V4 regression inventory.
- Contract mapping against accepted Phase 1 artifacts.

### 17.2 What must wait

- Schema migrations.
- Runtime dispatch changes.
- Agent capability expansion.
- New schedules or recurring execution.
- Changes to approval semantics.
- SQLite pragma or journal-mode changes.
- Production recovery experiments.
- Enabling untrusted code execution.
- Any merge or release.

---

## 18. Open questions to resolve from repository evidence

These are not invitations to invent new architecture. Devin should answer them by inspecting the current code and report evidence:

1. What are the actual V4 mission, agent, automation, schedule, and job entities and their state machines?
2. Which durable job kinds already represent mission/agent execution?
3. What persistence database owns each object, and are any relationships cross-database?
4. What transaction guarantees exist for job enqueue and mission/task state changes?
5. What lease, heartbeat, retry, cancellation, and recovery behavior already exists?
6. Which APIs and frontend views currently expose missions and automations?
7. What approval model is already implemented and how does it bind to actions?
8. What isolation does the current agent execution environment actually provide?
9. What identity/owner fields are canonical, and which legacy ownership semantics need adaptation?
10. What event/audit/observability infrastructure can be reused?
11. What data export/deletion behavior already exists?
12. What are realistic concurrency and storage limits for the current deployment?

Any answer that cannot be demonstrated from code, tests, or runtime evidence must be marked unknown.

---

## 19. Final architectural position

Rama's long-running intelligence should feel continuous to the user without becoming an uncontrolled autonomous process.

The system should remember the work it has been authorized to do, where it stopped, what it has actually completed, what evidence supports its outputs, and what it still needs from the user. It should not confuse a plan with an action, a retry with proof of safety, a child agent with a new authority, or a generated result with trusted knowledge.

**Phase 5 is the continuity layer of Rama V5: durable work, bounded agency, explicit authority, and honest recovery.**

Preparation only. The live repository, accepted Phase 1 contracts, and Integration & Acceptance Framework govern implementation.
