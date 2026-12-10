# GRACE MASTER FULL-STACK BUILD PROMPT — TEMPLATE

> Copy and tailor this template for future assignments. The active prompt remains the sole implementation authority. Do not leave speculative endpoints or acceptance criteria unverified.

## Assignment

**Title:** [Product outcome, not module name]  
**Owner:** [Kevin/Devin/agent]  
**MA:** Orchestrator  
**Repository:** ranukeshrajsah/rama_main_2026_002  
**Branch:** v5/presentation-build (unless MA explicitly assigns another branch)  
**Starting SHA:** [exact verified SHA]  
**Canonical frontend:** rama-platform/frontend  
**Backend:** rama-platform/backend/rama_server  
**Parent plan:** rama_v5.md  
**Execution plan:** docs/grace_plan.md  
**Relevant Help Guide resources:** [links]

## 1. User outcome

Describe the end-to-end user journey in plain language. State what becomes visibly possible in the app and what durable result remains after refresh/reopen.

## 2. Existing owners to reuse

List verified current route, service, store, schema, job handler, feature flag, frontend page, adapter, renderer and tests. Distinguish confirmed code from hypotheses. Do not design a parallel owner.

## 3. Full-stack scope

### Frontend
- canonical route/surface;
- page/component interactions;
- typed domain API seam;
- loading/empty/error/permission/feature-off states;
- status and refresh behavior;
- deep links and cross-surface navigation;
- canonical rich-content and asset rendering.

### Backend
- route contract;
- domain service/store and durable state;
- identity/authorization/scope;
- job/event/approval integration;
- validation/idempotency/retry/cancel;
- result/status projection;
- migrations and compatibility if needed.

### Product integration
- related entities and cross-links;
- persisted artifacts;
- activity and notifications;
- user/admin audience distinction.

## 4. Explicit exclusions

Name what must not change: V4 archive, duplicate frontend, duplicate runtime/queue/renderer/index/store, unapproved external effects, unrelated refactors and any capability not included in this assignment.

## 5. Execution sequence — build first

1. Inspect only the relevant source/contracts.
2. Create the first visible working path early.
3. Implement backend ownership and real persistence.
4. Connect the UI and operate the real journey.
5. Add lifecycle, status, failure and recovery.
6. Integrate adjacent surfaces and artifacts.
7. Correct real mismatches.
8. Run proportionate focused verification.
9. Report exact evidence and stop for MA review.

## 6. Acceptance

Define observable user journeys, backend invariants, authorization/scope checks, persistence after refresh, failure/recovery and focused tests. Avoid vague "complete" or "works" criteria.

## 7. Parallel execution

Split by bounded domain ownership. Assign one owner for shared files/contracts. Require early contract agreement and continuous integration. No parallel implementations of shared infrastructure.

## 8. Verification

Run the app and operate real data first. Then use focused tests for changed journeys. Expand to neighboring regression suites only when shared auth/runtime/storage/indexing or release boundaries justify it. Never weaken tests or claim unrun checks.

## 9. Delivery report

- branch/head SHA, push and clean tree;
- starting SHA and implementation commits;
- routes/screens/actions;
- backend contracts, stores, migrations, jobs and flags;
- real journeys and data/principal scope;
- verification commands/results/durations;
- authorization and negative tests;
- unrun checks, limitations and known rough edges;
- architecture decisions requiring MA direction.

**Stop for MA review. Do not self-accept or start the next prompt.**
