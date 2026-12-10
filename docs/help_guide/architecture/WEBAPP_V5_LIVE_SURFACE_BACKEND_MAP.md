# Webapp V5 — Live Surface and Backend Capability Map

**Purpose:** source-grounded map of what the canonical V5 frontend currently exposes, what the backend already owns, and where future full-stack work should connect.  
**Snapshot inspected:** branch v5/presentation-build, checkpoint 5d7583e0bf71572d5b43205b3ff1a9f4fc12aef2 (2026-11-27).  
**Authority:** rama_v5.md → docs/grace_plan.md → active Master Build Prompt → this map.  
**Status:** repository-adapted reference; not a release or runtime verification report.

## 1. The product boundary

The only active V5 web application is rama-platform/frontend. Its backend is rama-platform/backend/rama_server. The root _old_web_app_v4 is frozen reference material.

The frontend is a user-facing projection and interaction layer. The backend owns identity, authorization, durable domain state, lifecycle transitions, job execution, indexing, research results, evidence and audit. A React state object is not a substitute for a persisted domain record.

The frontend already has useful shared foundations:
- one typed route/surface registry in src/lib/navigation/routes.ts and src/lib/navigation/surfaces.tsx;
- one AppShell, Sidebar, TopBar and shared app store;
- one authenticated same-origin API adapter with session-cookie and CSRF behavior;
- an ApiResult boundary for newer V5 intake/library/research operations;
- one versioned rich-content protocol mirrored from the backend;
- shared chat/rich-block renderers and asset delivery routes.

Preserve these owners. Do not create another router, shell, API client, content protocol, renderer, job runtime, durable frontend store or authorization system.

## 2. Surface-to-backend map

| V5 surface | Current frontend entry | Existing backend owners | Product truth / next connection |
|---|---|---|---|
| Home | components/home/HomePage.tsx | activity, projects, chat/conversation APIs | Replace derived/local counts with authoritative summaries; make every card navigate to its real destination. |
| Chats | components/chat/ChatView.tsx | chat router, conversation store, provider gateway, SSE, cancellation | Preserve stream lifecycle, conversation ownership, rich blocks, source references and URL-first thread recovery. |
| Projects | components/projects/ProjectsPage.tsx | Sydney workspace projects; V5 context; mission/task foundations | Separate persisted project facts from transient UI drafts; decisions, risks, milestones and deliverables need authoritative contracts before being presented as durable. |
| Sources | components/sources/SourcesPage.tsx | routers/v5_intake.py; v5/intake; routers/knowledge.py | Prompt 07 delivered URL-first source registration and lifecycle. Prompt 08 increments 2–3 added dedicated V5 intake multipart upload and an upload E2E assertion; source status now uses bounded visibility-aware refresh. Library upload remains available through the existing knowledge upload contract. |
| Research | components/research/ResearchPage.tsx | routers/v5_research.py; v5/research service/store/runner/jobs; Sydney | Mission create/list/detail/run/job-link are connected. Feature flag controls availability. Result rendering and scope UX need careful follow-through; raw JSON is not a finished report experience. |
| Studio | components/studio/StudioPage.tsx | V5 evidence, citations, context, shelf notes, assets, reports/mission services where wired | Current graph edges are explicitly random/illustrative; memory, reports, missions, tags and highlights include local AppStore behavior. Do not treat the current Studio as a source of durable graph or mission truth. |
| Operations | components/ops/OpsPage.tsx | V5 agents, missions, observability, tasks, capabilities, compute | Backend has capability/health/mission graph/task/compute surfaces; distinguish admin-only operational data from user-owned work. |
| Admin | components/admin/AdminPage.tsx | auth/admin, flags, providers, audit and system routes | Admin-only controls must stay separate from member-facing workspaces. |
| Search | components/find/FindPage.tsx | knowledge search and any supported global search services | Define search domains and permissions explicitly; do not imply cross-system search if only knowledge retrieval is connected. |
| Activity | components/logs/LogsPage.tsx | v5_activity, logs, audit/observability | Separate user-visible activity from privileged logs and security audit. |
| Settings | components/settings/SettingsPage.tsx | auth/account/config/preferences | Persist only settings with a real backend contract; local visual preferences may remain client-side if explicitly scoped. |

## 3. Confirmed backend capability families

### Intake and knowledge
- V5 intake routes: list/register/get sources, list snapshots, browse, inspect, capture, import and index.
- Knowledge routes: formats, collections, create/delete collection, list documents, multipart upload, document detail/preview/delete, search, admin stats and embedding reindex.
- Asset routes: list assets for a document, read asset bytes and metadata under document/collection visibility rules.
- Citation route: resolve a citation against the index and associated claim links.
- The source registry and knowledge document API are distinct domain concepts. A source record, snapshot, imported document and indexed document are related but not interchangeable.

### Research and trust
- V5 research mission routes: create, list, detail, job link and run.
- Mission service persists mission/step state, bridges to Sydney jobs, and uses the shared research pipeline.
- Claim/evidence routes: create/list/get claims, transition status, events, summaries, link/unlink evidence and list links.
- V5 trust summary and activity feed exist.
- Citation resolution, evidence linkage and claim verification are separate states. A citation is not a verified claim.

### Execution and capability
- V5 mission orchestration: start, status, advance and cancel with ownership checks.
- V5 task endpoints are admin-only; do not use them as ordinary user job APIs.
- Agent catalog is currently admin-gated; observability routes expose health, mission graph and agent tasks subject to flags and authorization.
- Compute exposes operation discovery, run creation and result retrieval, with feature gates and allowed-root constraints.
- Engineering workspace exposes repository registration/intelligence, patch lifecycle, review, approval, apply and promote operations. It is consequential and approval-gated.
- Context exposes create/list/retrieve/get/revisions/update/supersede/confirm/reject/dispute/delete; project membership and user ownership matter.
- Shelf Notes exposes notes and revisions; the current listed router is read-oriented.
- Activity and assets have dedicated permission-aware routes.

## 4. API ownership rules

1. Find the existing route, service and store before adding an endpoint.
2. Reuse the existing service boundary rather than writing SQL or business rules in a new router.
3. The backend must resolve the authenticated principal; never accept owner_id/user_id from the browser as authority.
4. Resource IDs are locators, not permissions. Resolve visibility before returning metadata, job links, content, citations or assets.
5. Feature flags determine availability, not authorization.
6. A job ID is not a general-purpose permission to inspect job payloads. Return a domain-scoped status projection after checking access to the owning resource.
7. Search scope must be enforced server-side. Empty scope must have an explicit documented meaning and a visible UI representation.
8. Durable changes belong in domain services/stores. Frontend state holds selection, drafts, filters and transient view state only.

## 5. Gaps worth prioritizing

- Home should become a truthful work overview driven by backend summaries and useful links, not counts of disconnected local arrays.
- Studio needs a product decision: either connect each tab to its real owner or clearly demote/remove prototype-only panels. Random graph edges must never be presented as discovered relationships.
- Projects should show which parts are persisted. Decisions, risks, milestones and deliverables need real domain contracts before durable language is used.
- Research needs a polished report renderer, citation resolution, source links, explicit scope confirmation, status refresh and useful failure/partial states.
- Operations should be split by audience: member-visible mission/task progress versus admin-only fleet/worker/provider diagnostics.
- Search needs a clear cross-domain contract and per-domain authorization, not one ambiguous "search everything" promise.
- Settings, activity and trust should expose real backend-owned preferences/events rather than duplicate client state.

## 6. How to use this map

Before a future prompt, refresh only the affected route, service, store, schema, flag and test anchors. Update this map when a capability materially changes. It is a navigation aid, not permission to implement every backend route. The active prompt remains the implementation authority.
