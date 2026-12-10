# FE-00 through FE-09 — Integrated Workspace Build Guide

**Status:** roadmap preparation only. Each work package requires its own MA-issued Master Build Prompt after the preceding mission is reviewed. The table below is a dependency map, not authorization.

## Delivery principles

- Build vertical user journeys, not disconnected dashboard mockups.
- Reuse the canonical `rama-platform/frontend` shell and existing backend services.
- A workspace must consume real authenticated APIs and show truthful loading/empty/partial/forbidden/unavailable/error/success states.
- Keep durable state in backend stores. Do not convert local mock state into a second source of truth.
- Reuse the existing Sydney job runtime, agent runtime, research pipeline, asset store and approval mechanisms.
- Do not enable the right contextual panel until its contracts are ready.

## Work-package map

### FE-00 — Experience foundation
**Outcome:** coherent shell, navigation, deep links, shared API patterns, design primitives and capability states.  
**Existing source:** `frontend/src/App.tsx`, `components/layout/AppShell.tsx`, `Sidebar.tsx`, `TopBar.tsx`, `styles/global.css`, `lib/api/client.ts`, `lib/api/ramaAdapter.ts`.  
**Build focus:** stabilize route/view contract, shared page states, error boundaries, responsive navigation, design-system primitives, accessible focus and keyboard behavior. The inspected shell currently switches on `View`; verify whether routing/deep-link support exists before proposing a router migration.

### FE-01 — Missions
**Outcome:** create, monitor, cancel and inspect real missions, tasks, results and artifacts.  
**Backend:** `routers/v5_missions.py`, `v5/execution/mission_service.py`, existing Sydney JobStore/worker path. Routes include POST/GET mission, advance and cancel. Mission service has durable mission/task-job associations and a progression driver.  
**Build focus:** real mission lifecycle snapshots, task dependency graph, cancellation truth, recovery and terminal states. Never create a second scheduler/queue or treat UI progress percentages as authoritative.

### FE-02 — Agents
**Outcome:** discover agents/capabilities, health, delegation and handoff history.  
**Backend:** `routers/v5_agents.py`, agent composition/runtime, scoped tool gateway, durable handoff store, `routers/v5_observability.py`.  
**Build focus:** distinguish registered agent, available runtime, health, permission, queued/running task and validated handoff. A handoff being produced/persisted is not the same as delivered/reviewed. Preserve least-privilege scoped tools.

### FE-03 — Sources and Library
**Outcome:** capture, import, index, inspect and manage real sources with provenance.  
**Backend:** `routers/v5_intake.py`, source intake services, existing knowledge collection/document APIs, `routers/v5_assets.py`.  
**Verified intake actions:** browse, inspect, capture, import and index are distinct. Capture/import/index are feature-flagged; durable jobs may use the existing job runtime.  
**Build focus:** show each stage honestly, immutable captured snapshot/version, processing status, collection scope, extracted content, asset associations and provenance. Do not refetch a mutable source during downstream evidence reads.

### FE-04 — Research and evidence
**Outcome:** trace research through runs, sources, claims and verification.  
**Backend:** `routers/v5_research.py` reuses the existing research pipeline/store/job kind; `routers/v5_evidence.py` exposes claims/evidence links; `routers/v5_citations.py` resolves citations.  
**Build focus:** source lineage, claim status, evidence links, citation resolution, approvals and research job status. Do not create another research engine or imply citations support a claim without checking.

### FE-05 — Knowledge and context
**Outcome:** manage scoped knowledge, context and Shelf Notes.  
**Backend:** knowledge collection/document APIs; `routers/v5_context.py`; `routers/v5_shelf_notes.py`.  
**Verified distinction:** context routes include scoped list/create/retrieve/get/revisions/update/supersede/confirm/reject/dispute/delete. Shelf Notes HTTP surface inspected is read-only list/get/revisions even though the service contains write methods.  
**Build focus:** scope visibility, owner/project/conversation binding, revision history and epistemic status. Never expose cross-user or unscoped context.

### FE-06 — Compute and engineering
**Outcome:** authorized computation and guarded repository/patch workflows.  
**Backend:** `routers/v5_compute.py`; `routers/v5_eng.py`; compute service/executor and engineering PatchStore/approval path.  
**Build focus:** allowlisted operations, sandbox limits, result artifacts, patch diffs, review, request-apply/approval, apply/promote receipts. Engineering API proposes and records; application is approval-gated. Do not run arbitrary code or silently apply patches.

### FE-07 — Studio and outputs
**Outcome:** generate, preview, retrieve, edit and export real reports/artifacts.  
**Existing frontend:** `components/studio/StudioPage.tsx`; current tabs include Research studio, Knowledge graph, Memory, Reports and Missions.  
**Build focus:** inspect each tab's actual API/persistence before extending. Tie artifacts to source message/mission/run, provenance and version. Editing/change tracking requires a real backend version contract; do not present local component state as durable artifact editing.

### FE-08 — Home and cross-platform UX
**Outcome:** command center, authorized search, responsive mobile/PWA/settings/admin.  
**Existing frontend:** `HomePage.tsx`, `FindPage.tsx`, `SettingsPage.tsx`, `AdminPage.tsx`, shell/navigation. Home currently calls the API client for activity; inspect exact endpoint. Find currently contains client-side aggregation/search behavior; do not claim unified server search until a real authorized search contract is wired.  
**Build focus:** real mission/activity summary, search across authorized resources, mobile behavior, PWA only if its cache/auth contract is safe, accessibility and user controls.

### FE-09 — Integrated acceptance
**Outcome:** complete end-to-end user journeys, security, compatibility and release readiness.  
**Build focus:** real FastAPI-served production dist, authenticated flows, actual domain stores, source/citation provenance, authorization isolation, reload/persistence, failure states, accessibility, performance and deployment configuration.

## Cross-workspace dependencies

- FE-00 supplies the shell, route, shared API and design patterns.
- FE-01/02 depend on mission/agent runtime snapshots and task/handoff contracts.
- FE-03 supplies captured sources and assets used by FE-04/05.
- FE-04 depends on FE-03 provenance and claims/citations/evidence APIs.
- FE-05 depends on scope and owner contracts.
- FE-06 depends on compute sandbox and engineering approval contracts.
- FE-07 depends on artifact persistence/version/export contracts.
- FE-08 depends on real activity/search/capability contracts and responsive shell.
- FE-09 integrates all journeys and RG-R/RG-Q release gates.

## Frontend caution

The current `AppStore.tsx` contains both real API-backed state and local A9 state/actions. The existence of types such as `Mission`, `AgentRun`, `Workflow`, `ReportDef` or `Plugin` does not prove a matching V5 backend integration. For each FE assignment, trace the actual API call, response schema, persistence, owner and authorization before building UI.
