# Full-Stack Vertical Slice Playbook — Build First

**Default method for all future Rama Master Build Prompts.**  
**Strategic authority:** rama_v5.md.  
**Execution sequencing:** Grace Plan.  
**This guide:** implementation method; it does not authorize a feature.

## 1. Definition of a real vertical slice

A vertical slice is a user-visible outcome that travels through the actual product:
UI action → authenticated API → domain service → durable state or existing job → result/status projection → UI reconciliation.

A page with mocked rows is not a slice. An endpoint without a usable page is not a product outcome. A successful enqueue without status/result recovery is incomplete for long-running work.

## 2. Build-first sequence

1. Identify the user outcome and open the existing route/page early.
2. Inspect only the relevant API, service, store, schema, feature flag and authorization code.
3. Reuse the domain owner and shared infrastructure.
4. Define the smallest contract needed to connect the journey.
5. Implement the first visible action and operate it against the real backend.
6. Extend lifecycle, failure and recovery behavior.
7. Connect adjacent screens and artifacts.
8. Correct mismatches discovered by operation.
9. Run focused verification of the changed journey and adjacent shared boundaries.
10. Report exact evidence and stop for MA review.

Do not begin with a repository-wide audit unless the task itself is a repository-wide migration, release boundary or critical security change. Do not defer all visible work until every theoretical concern is settled.

## 3. Full-stack contract checklist

For each durable object record:
- canonical ID and relationship IDs;
- authenticated owner/tenant/workspace;
- visibility and operation-specific authorization;
- state machine and allowed transitions;
- schema/version and migration;
- idempotency/duplicate behavior;
- event/audit behavior;
- job linkage and retry/cancel semantics;
- deletion/retention/restore behavior;
- API request/response/error contract;
- UI loading/empty/error/permission/feature-off states;
- telemetry and support/debug projection;
- focused acceptance journey.

A field is not part of a contract until confirmed in the current code or explicitly added.

## 4. Parallel work design

Parallelize by domain boundaries, not arbitrary file lists:
- Backend owner: service/store/schema/route and contract notes.
- Frontend owner: route/page/API adapter using agreed contract.
- Integration owner: real journey, state reconciliation and cross-links.
- Specialist owner: focused security/evidence/accessibility only where relevant.

Assign one owner for shared router, adapter, schema and registry files. Keep each lane small enough to integrate continuously. Avoid two agents independently inventing the same request/response types.

## 5. Operate before broad testing

Use the running app and actual backend:
- create a real record;
- refresh and reopen it;
- run a real job;
- inspect status/result;
- trigger one relevant failure;
- confirm permission boundaries for sensitive data.

Then run focused tests. Broader suites are warranted when shared auth/runtime/index/storage changes, when a real defect indicates wider impact, or at integration/release boundaries. Do not run repeated full suites by default. Never weaken tests or conceal a failure.

## 6. Long-running work

Every job-backed feature needs:
- domain-owned job linkage;
- truthful queued/running/terminal states;
- authorized status projection;
- refresh/reopen recovery;
- bounded polling or event subscription while visible;
- stop behavior on terminal state/unmount/hidden page;
- safe retry and idempotency;
- cancellation only if the domain contract supports it.

Do not expose generic admin job APIs to ordinary users. Do not create a second queue, worker or scheduler.

## 7. Definition of done

A full-stack slice is done only when:
- a user can reach the action through canonical navigation/deep link;
- the backend validates principal, scope and state;
- the operation persists or enqueues through the correct owner;
- the user can refresh/reopen and recover the truth;
- failure and feature-off states are clear;
- adjacent links and artifacts resolve;
- focused verification supports the claims;
- known limitations are recorded;
- MA review is requested.

## 8. Required report

Report branch/head, starting SHA, commits, UI routes/actions, backend routes/services/schema/jobs, real journeys, auth/scope tests, typecheck/build/focused test commands and results, unrun checks, limitations and architecture decisions. Never claim deployment/release readiness from local tests.
