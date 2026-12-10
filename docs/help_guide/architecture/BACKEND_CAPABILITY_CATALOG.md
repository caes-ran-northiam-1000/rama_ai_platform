# Rama V5 Backend Capability Catalog

**Snapshot:** v5/presentation-build @ 5d7583e0bf71572d5b43205b3ff1a9f4fc12aef2, 2026-11-27.  
**Use:** identify the current owner before designing a new frontend feature or backend extension.  
**Caution:** route presence does not prove feature availability, user authorization, deployment configuration or end-to-end readiness.

## 1. Runtime and platform

| Capability | Source anchors | Responsibility |
|---|---|---|
| FastAPI composition | rama_server/app.py | Router mounting, app state, middleware and shared services. |
| Auth/security | routers/auth.py, security.py | Session identity, verified principal, CSRF and role/ownership dependencies. |
| Provider gateway | llm/, provider-related routers | Provider selection and model invocation behind a shared boundary. |
| Sydney jobs | sydney/jobs_runtime.py, sydney/ | Durable queue/worker runtime, job persistence and execution. |
| V5 content | v5/content/protocol.py | Versioned blocks/events, validation, legacy adaptation and safe degradation. |
| V5 boundary | v5/boundary.py, v5/gateway/ | API result/error normalization and gateway contracts. |
| Asset storage | v5/assets.py, v5/storage.py, routers/v5_assets.py | Content-addressed immutable assets with document-based authorization. |
| Feature flags | v5/flags.py, routers/v5_flags.py | Availability gates; flags are not permissions. |
| Observability | observability.py, routers/v5_observability.py | Health, task/mission graph and operational inspection. |

## 2. Domain capability catalog

### Conversations and chat
- Router: routers/chat.py and legacy-compatible conversation routes.
- Frontend: chat/ChatView.tsx, lib/api/ramaAdapter.ts, lib/rich/protocol.ts.
- Core: conversation persistence, streaming, cancellation, provider gateway and rich response adaptation.
- Reuse: existing SSE contract and RichReducer. Do not invent a second streaming event bus.

### Sources and intake
- Router: routers/v5_intake.py.
- Domain: v5/intake/service.py, store.py, jobs.py.
- Existing operations: list, register, detail, snapshots, browse, inspect, capture, import, index.
- Durable lifecycle: source registration → transient browse/inspect → immutable snapshot capture → collection import/document link → indexing job.
- Prompt 08 increment 1 connected the existing knowledge multipart upload into Library. Increment 2 added a separate V5 intake multipart upload that creates a local_doc source and reuses the existing capture/import/index lifecycle. These remain distinct routes and domain records.

### Knowledge
- Router: routers/knowledge.py.
- Core: rag/parsers.py, rag/ingest.py, rag/index.py, rag/pipeline.py, v5/index_service.py and Sydney parse jobs.
- Operations: format discovery, collection CRUD, document list/upload/detail/preview/delete, scoped search, admin stats/reindex.
- Important: collection authorization is checked in the backend; search must not rely on frontend-only filtering.
- Reuse parser, chunker, embedding, index and content-addressed storage. Do not clone them.

### Research missions
- Router: routers/v5_research.py.
- Domain: v5/research/service.py, store.py, runner.py, synthesis.py, ledger.py, jobs.py.
- Lifecycle: create → run/enqueue → durable steps (plan/retrieve/extract/synthesize/verify) → result/status.
- Mission/job linkage is already designed around Sydney jobs and deterministic idempotency. Use the service API, not direct job-table queries.
- Consequential publish/export actions retain approval requirements.

### Claims, evidence and citations
- Rou ters: routers/v5_evidence.py, routers/v5_citations.py.
- Domain: v5/evidence/claims.py, lineage.py, audit.py and research ledger.
- Claim lifecycle, evidence links, events, summaries and citation resolution exist.
- Distinguish evidence record, source citation, claim/evidence link, verification state and audit event. Never collapse these into a single "verified" badge.

### Context and Shelf
- Routers: routers/v5_context.py and routers/v5_shelf_notes.py.
- Domain: v5/context/, v5/shelf_notes.py.
- Context supports revision, supersede, confirm, reject, dispute and delete flows. Memory/context requires consent and ownership discipline.
- Shelf Notes exposes notes and revisions. Confirm current write capabilities before designing an editor.

### Projects and activity
- Projects use the existing Sydney workspace project service and membership boundary.
- Activity has a dedicated V5 feed; privileged logs are separate.
- Do not treat local AppStore task/decision/risk/milestone arrays as backend persistence unless a live API call proves it.

### Missions, agents and tasks
- routers/v5_missions.py provides a separate durable mission graph lifecycle: start/status/advance/cancel.
- routers/v5_tasks.py exposes admin-only task/job operations.
- routers/v5_agents.py currently requires agent-admin access for catalog listing.
- routers/v5_observability.py provides health, mission graph and agent task projections.
- User-facing mission work must use an owner-scoped domain API. Do not weaken admin gates to populate a member screen.

### Compute
- Router: routers/v5_compute.py.
- Domain: v5/compute/contracts.py, executor.py, io.py, ops.py, jobs.py.
- Operations are discovered, executed and retrieved under feature gates and allowed filesystem roots.
- Keep execution sandbox boundaries, resource budgets, artifact provenance and cancellation/timeout semantics explicit.

### Engineering workspace
- Router: routers/v5_eng.py.
- Domain: v5/eng/patches.py, repo_intel.py, worktrees.py.
- Includes repository registration/intelligence, patch lifecycle, submit/review/withdraw, request-apply/apply, request-promote/promote and approval decisions.
- Treat patch application and promotion as consequential. Keep isolated worktrees, approvals and audit.

### Trust, capability and activity
- routers/v5_trust.py exposes trust summary.
- routers/v5_capabilities.py exposes capability catalog.
- routers/v5_activity.py exposes activity.
- Their UI audience and returned fields must be inspected before exposure.

## 3. How to add a capability safely

A new UI feature should usually need:
1. a typed client method on the existing adapter;
2. a domain wrapper returning ApiResult where the V5 boundary is used;
3. a backend endpoint only if an existing domain API cannot express the operation;
4. service/store changes only when the domain truly needs a new durable fact or transition;
5. an existing or narrowly extended job type if long-running work is required;
6. a page or component that represents backend state and failure honestly;
7. a focused end-to-end journey demonstrating the feature under the intended identity and scope.

A route or React component alone is not a capability. A backend module alone is not a user journey.
