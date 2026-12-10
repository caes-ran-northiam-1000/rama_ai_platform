# GRACE MASTER BUILD PROMPT 08 — KNOWLEDGE & RESEARCH WORKBENCH
## FE-03.2 + FE-04.1 + RG-I vertical integration — Full-stack build

**Owner:** Kevin  
**Master Architect:** MA / Orchestrator  
**Repository:** `ranukeshrajsah/rama_main_2026_002`  
**Branch:** `v5/presentation-build`  
**Starting checkpoint:** `28bdac1dfe72e33ba346c7747bc12b7d838c69c0`  
**Parent plan:** `rama_v5.md`  
**Execution plan:** `docs/grace_plan.md`  
**Current-state and evidence:** `help_guide/CURRENT_STATE.md`, `progress.md`  
**Canonical frontend:** `rama-platform/frontend`  
**Backend:** `rama-platform/backend/rama_server`  
**V4 archive:** root `_old_web_app_v4` — frozen; never modify.

---

## 0. The assignment in one sentence

Build Rama V5's first substantial, connected **Knowledge & Research Workbench**: users can bring URLs and real files into a governed library, see capture and indexing progress as it actually happens, search and inspect their authorized knowledge, launch durable research missions against explicitly selected scope, follow their execution, inspect sources/citations/claims and receive a useful persisted research report—all through real V5 UI and backend behavior.

This is deliberately a large full-stack assignment. It is not a mockup, a frontend-only polish pass, a speculative architecture exercise or a collection of disconnected tabs. Kevin is authorized to make coordinated frontend and backend changes across the bounded capabilities below. Build the product, operate the journeys, correct what does not fit, and then perform proportionate verification.

## 1. Why this is the next build

Prompt 07 delivered the first actual `/sources` workspace over the existing V5 intake backend. The remote branch is at the checkpoint above. Its real URL registration/list/detail journey is reported passing, but the lifecycle actions were not driven end-to-end in the focused browser test; queued indexing is currently manual-refresh only; local-file intake is deliberately absent; and the existing V5 research-mission backend has no corresponding first-class V5 user workspace.

Prompt 08 turns that first slice into a meaningful product workflow:

1. **Bring knowledge in** — URL and local file, with clear ownership and provenance.
2. **Make it usable** — capture, parse, import, index, observe durable processing and recover from failure.
3. **Find it** — browse collections/documents and search only selected, authorized knowledge.
4. **Put it to work** — create and run a real research mission with explicit source/collection scope.
5. **Inspect the result** — see execution state, citations, evidence/claim support where genuinely available, and a persisted report artifact.

The output should feel like a significant expansion of the actual V5 application, not a small incremental page.

## 2. Product outcome and primary journeys

Deliver the following connected journeys as the acceptance target.

### Journey A — Bring a file or URL into the library

- Open the existing `/sources` surface.
- Register a public HTTP(S) URL, or upload a supported file from the user's device.
- Choose a destination collection where the backend contract requires it; default visibility is private.
- See the source record, provenance, version/snapshot, processing state and any actionable failure.
- Capture/inspect/browse URL sources with the existing separation between transient probes and durable actions.
- Import and index using the canonical backend pipeline.
- Refresh or revisit the page and recover the same persisted source/document/job state.

### Journey B — Find and inspect knowledge

- Open the Library area (it may be a tab/section within Sources if that is the cleanest route).
- Browse the user's authorized collections and their documents.
- Create a personal collection where supported.
- Search within one or more explicitly selected authorized collections.
- Inspect a document's metadata, preview/content where the existing API permits, ingestion state, source lineage and available assets.
- Distinguish no results, not indexed, queued, failed, unsupported, forbidden and unavailable. Never imply that a queued document is searchable.

### Journey C — Run research against selected knowledge

- Open a first-class `/research` V5 workspace (or a clearly justified existing canonical surface if route architecture requires it).
- Create a research mission from a question and optional title.
- Require explicit, visible collection/source scope when the user intends private library research. Do not silently widen a failed or empty scope to global/unscoped retrieval.
- Run the mission through the existing V5 research-mission service and canonical Sydney job runtime.
- Show mission status, steps, timestamps, job linkage and errors from persisted backend state.
- Refresh/reopen and continue monitoring without losing the mission.
- Inspect the returned answer/report, source citations and any claim/evidence/verification records the real backend actually provides.

### Journey D — Produce and reuse a research report

- Show a completed mission's report/result as a first-class artifact in the research workspace.
- Preserve source markers and citation references. Each citation opens the correct source/document detail where possible.
- Provide copy and export/download only where a real artifact or safe existing export contract exists.
- If the backend does not persist a report artifact today, extend the existing mission result/persistence boundary narrowly; do not store durable report content only in React state.
- Incomplete, failed or partially verified research must be labelled accurately. Do not manufacture claim verification or evidence support.

## 3. Source-grounded architecture: inspect, then build

Do not spend days auditing the whole repository. Inspect only the actual contracts and ownership points needed for these journeys, then begin implementation.

### Existing V5 intake

- Router: `rama-platform/backend/rama_server/routers/v5_intake.py`
- Service/store/jobs: `rama-platform/backend/rama_server/v5/intake/service.py`, `store.py`, `jobs.py`
- Frontend API seam: `rama-platform/frontend/src/lib/intake/intake.ts`
- Adapter: `frontend/src/lib/api/ramaAdapter.ts`, `client.ts`
- UI: `frontend/src/components/sources/SourcesPage.tsx`

Existing actions have distinct semantics: browse and inspect are transient; capture, import and index are durable. Preserve that distinction and source identity. Do not collapse the lifecycle into one opaque "ingest" button.

### Existing knowledge/library infrastructure

- Router: `rama-platform/backend/rama_server/routers/knowledge.py`
- Existing endpoints include collection list/create/delete, document upload/list/detail/preview, supported-format discovery and knowledge search.
- Reuse the existing index, parser, ingestion, embedding and content-addressed asset machinery. The existing knowledge upload already validates file size/type and can enqueue parsing on Sydney jobs.
- Do not create a second parser, chunker, embedding service, retrieval index, collection store or document registry.
- The existing knowledge API's collection visibility and document authorization are authoritative. Preserve their non-disclosure behavior for resources the caller cannot access.

### Existing durable jobs

- `/api/v5/tasks*` currently has an admin-only access contract; do not expose it to ordinary members by simply removing the admin check.
- Intake index jobs use the existing Sydney job runtime when available.
- Research missions expose their own user/workspace-scoped mission and job-link APIs.
- If a source-specific job-status read is needed, add a narrow owner-authorized projection in the intake domain that returns only the status/result fields required for that source. It must verify source ownership/visibility before resolving the job. Do not leak arbitrary job payloads, paths, user IDs or unrelated job rows.
- No new queue, polling service, scheduler, worker pool or runtime.

### Existing V5 research missions

- Router: `rama-platform/backend/rama_server/routers/v5_research.py`
- Service/store/runner: `rama-platform/backend/rama_server/v5/research/`
- The mission runner delegates to the existing research pipeline; the mission service shares the existing research run store, Sydney job runtime and claim ledger when configured.
- Reuse the existing `/api/v5/research/missions*` contract. Extend it only for a demonstrated product blocker such as explicit collection scope, result serialization, or a safe user-visible status projection.
- Do not create a second research engine, run store, mission scheduler or job system.

### Shared frontend conventions

- Keep `rama-platform/frontend` as the only active frontend.
- Use the existing route/surface registry, shell, typed API adapter, `ApiResult` boundary, auth/CSRF behavior and accepted rich-content protocol/renderer.
- Backend owns durable state and authorization. React state is transient presentation, filter, selection and form draft state.
- Keep the contextual/right research panel disabled. This assignment creates a deliberate full-page research workspace; it does not authorize enabling the disabled panel.
- Preserve existing working chat, projects, studio, activity and sources routes.

## 4. Authorized build tracks

All tracks below are in scope. Implement them as one connected product build. The ordering is a dependency guide, not a reason to defer all visible work until every backend detail is perfect.

### Track 1 — Complete Sources into a real intake workspace

**Frontend**
- Retain and improve the current `/sources` page rather than replacing it.
- Make URL lifecycle actions genuinely operable and refresh source detail after each action.
- Add a file-upload experience for supported file formats, with format/size guidance from the backend rather than a duplicated frontend allowlist.
- Show source kind, name, URI or filename, owner/visibility, collection/document linkage, version, snapshot count, timestamps, parser/index state, job state and last actionable error where returned by the API.
- Provide useful progress states: registered, capturing, captured, imported, queued, running, indexed/searchable, failed, unsupported, cancelled if the backend supports it.
- Make queued/running state update through the narrow source/job status contract or an existing authorized domain API. Use bounded refresh while the page is active and a visible manual refresh. Stop refresh on unmount, terminal state and loss of page visibility. Do not create a new background runtime.
- Do not equate imported with indexed, or queued with completed.
- Improve list filtering and detail selection without losing the selected source on refresh.

**Backend**
- Add a first-class authenticated multipart upload path to V5 intake. The exact route/body may be chosen after inspecting existing upload conventions, but it must create or attach a durable V5 intake source record and preserve source identity through the document lifecycle.
- Reuse the existing parser/format discovery, upload size limit, safe filename handling, temporary-file cleanup, content hash/document creation and Sydney `sydney.parse_document` ingestion path where appropriate.
- Ensure source record, document record and job linkage cannot drift apart on partial failure. Define and implement cleanup/compensation for failures between file persistence, source registration, document creation and enqueue.
- Keep private-by-default semantics. Do not allow the caller to claim another user's ownership, filesystem path, arbitrary collection membership or global visibility.
- Enforce extension/content validation, upload size limits, empty-file rejection, path traversal protection, authorization and safe temporary-file cleanup. Never expose server filesystem paths.
- Add source-scoped processing status to the source detail or a dedicated status route. Resolve job details only after source authorization and return a minimal projection, not raw job payloads.
- Make duplicate/retry behavior explicit and idempotent where possible. Do not silently create duplicate source/document rows on a retry.
- Do not change or weaken the existing `/api/knowledge` upload security contract.

### Track 2 — Library and collection experience

**Frontend**
- Provide a collection selector and collection list, including personal collections and any visible read-only global collections the backend returns.
- Allow creation of a personal collection with name and optional description.
- Show document count/list and useful metadata. Use existing document detail/preview APIs.
- Add a scoped search panel: query, selected collection(s), result list, snippets/metadata and citation/source links as supported by the real response.
- Make collection scope explicit in the UI. Empty selection must have an intentional meaning; never reinterpret it as "all collections" unless the API contract explicitly defines that and the UI clearly says so.
- Link each result to document/source inspection. Render authorized assets using the existing V5 asset route and renderer.
- Support empty/loading/error/forbidden/feature-off/no-match/indexing states.
- Avoid a fake knowledge graph or random illustrative edges. Do not present local mock objects as library content.

**Backend**
- Reuse `/api/knowledge/collections`, `/collections/{id}/documents`, document detail/preview, format discovery and search.
- Add a narrow V5 adapter endpoint only if an existing endpoint cannot safely express the required scoped operation. If an endpoint is extended, preserve backward compatibility and existing authorization.
- Confirm search filters are enforced server-side against collections visible to the principal; frontend filtering alone is not a security boundary.
- Return honest index/readiness metadata if it is already available from the document/job store. If a reliable state is not available, expose the limitation rather than inventing it.
- Do not add global collection creation, sharing/ACL, workspace collaboration or destructive bulk deletion in this assignment.

### Track 3 — First-class Research workspace and mission lifecycle

**Frontend**
- Add a typed `research` surface and canonical `/research` route through the existing registry. Add a primary nav entry in a sensible position after Sources and before Studio, unless the current nav composition gives a better coherent order.
- Create a full-page Research workspace with:
  - research question composer and optional title;
  - explicit collection/source scope selector populated from authorized library data;
  - mission list with status/search/filter;
  - mission detail view with question, scope, lifecycle, step status, job link, timestamps and errors;
  - create/run controls with clear draft/planned/running/completed/failed/cancelled semantics according to the actual API;
  - refresh/reopen behavior that restores the backend state;
  - result/report view using the canonical rich-content protocol and citation renderer.
- A user must understand which sources/collections are included before starting a run.
- Distinguish mission creation from mission execution. Show confirmation before starting a consequential or expensive run if the backend contract/policy requires it.
- Provide helpful empty and failure states; no local fake missions or mock reports.

**Backend**
- Integrate existing `POST/GET /api/v5/research/missions`, mission detail, run and job-link endpoints.
- Inspect the exact request/response and flag configuration. Do not assume a field exists because a plan mentions it.
- Ensure explicit collection scope reaches the research runner and is enforced by the retrieval layer. If the existing runner cannot preserve that scope end-to-end, make the smallest service/contract extension required and prove that an out-of-scope document cannot influence the run.
- If the mission API currently accepts arbitrary scope JSON, validate/normalize supported scope server-side; caller-supplied collection IDs must be resolved against the authenticated principal. Fail closed when scope cannot be resolved.
- Add or complete owner/workspace authorization on all mission reads and mutations. A mission ID must not reveal another user's question, report, job, sources or artifacts.
- Keep approval gates and status transitions intact. Never bypass approval to make the button work.
- If cancellation is not supported for research missions, show no cancel control. Do not route through the admin-only task API.
- Preserve the shared research pipeline and durable mission store. No parallel orchestration.

### Track 4 — Evidence, citations and report inspection

- Render actual citations returned by the mission result. Preserve source IDs/markers and link to the corresponding source/document where resolvable.
- Show claim-level support only where persisted claim/evidence records are actually returned by the configured evidence service/ledger.
- Clearly distinguish: citation exists; source is retrievable; claim has linked evidence; claim was verified. These are different facts.
- Surface contradictions, uncertainty, missing support, incomplete steps and verification status only when represented in real backend data.
- If the current mission result contains citation markers but no persisted claim rows, label them as citation references/claim candidates; do not call them verified claims.
- If the claim ledger is disabled, show "claim verification unavailable" or omit that section. Do not synthesize fake verification.
- Persist report/result through the existing mission/research persistence path. If an extension is required, version the result schema and preserve old records.
- Reuse the canonical rich-content protocol and renderer. Do not build a separate Markdown renderer or custom artifact store.
- Provide copy/export only when it can be backed by the returned persisted result or existing export service. Never imply that an unsaved browser-only draft is a durable report.

### Track 5 — Cross-workspace integration and product finish

- Sources, Library and Research must link naturally: source detail → collection/document; search result → source/document; mission scope → selected collections; citation → source/document; report → mission.
- Add useful empty-state calls to action between these areas.
- Make the Sources page and Research page responsive at desktop/tablet/mobile widths.
- Preserve keyboard navigation, focus management, semantic labels, visible focus, accessible status announcements and contrast.
- Ensure loading, error, permission, unsupported and feature-off states use the shared design language.
- Remove or clearly label prototype-only claims in any touched section of Studio that would otherwise contradict the now-real workspace. Do not undertake an unrelated Studio rewrite.
- Keep every visible control functional. If a capability is genuinely unavailable because a backend flag/provider/credential is off, show the honest availability state and keep the rest of the workspace usable.

## 5. Explicitly out of scope

- Any modification to `_old_web_app_v4`, restoration of duplicate frontends, or a second app shell/router.
- Enabling the disabled contextual/right research panel.
- New scheduler, queue, worker pool, job runtime, research engine, parser, chunker, embedding stack, retrieval index, asset store, renderer, API client or durable frontend store.
- Broad sharing/ACL, public share links, workspace collaboration, global collection administration, cross-tenant search or permission redesign.
- Browser filesystem paths, arbitrary server paths, unrestricted remote fetch, SSRF bypass or URL proxy bypass.
- Agent/plugin tool execution, code execution, compute workbench, general project-management rewrite, memory redesign, TTS/audio/video.
- Fabricated source status, indexing completion, searchability, citations, evidence, claim verification, mission progress, cost or report persistence.
- Broad refactors unrelated to the connected journeys.

If a dependency is genuinely missing, report the exact contract gap and implement the smallest safe backend extension within the authorized tracks. Do not use the gap as a reason to substitute mock data.

## 6. Build-first execution sequence — swim first

This is the required execution philosophy.

### Phase 1 — Put the product in front of us early
- Inspect only the relevant intake, knowledge, mission, job, collection and renderer contracts.
- Start the frontend by improving the real Sources workspace and adding the Library/Research route skeletons using existing APIs.
- Make URL registration/list/detail, collection list and mission list visible early.
- Run the app against the real FastAPI backend. Operate the routes and fix actual integration mismatches as they appear.
- Do not spend the first half of the assignment writing audits, architecture essays or test plans.

### Phase 2 — Make file intake real
- Implement the backend multipart source upload and source/document/job linkage.
- Wire the UI upload path and exercise a real supported file from browser to backend.
- Make the durable status visible after refresh and after navigating away/back.
- Fix actual lifecycle and failure mismatches.

### Phase 3 — Make the library useful
- Connect collections, documents, previews and scoped search.
- Test real data through the UI; correct scope, empty/error states and result navigation.
- Confirm server-side authorization is the enforcement boundary.

### Phase 4 — Make research real
- Connect mission create/run/list/detail/job-link.
- Wire explicit collection scope end-to-end and display real execution steps/results.
- Operate a real research mission against a controlled, known corpus. Confirm the answer's citations point to the intended documents.
- Fix scope propagation and persistence issues locally.

### Phase 5 — Finish evidence/report experience
- Connect actual citation/evidence records and persisted result/report.
- Ensure every displayed claim about support or verification matches backend data.
- Finish responsive/accessibility and navigation integration.

### Phase 6 — Focused verification and delivery
- After the product journeys work, run typecheck/build and focused backend/browser tests for the changed paths.
- Run broader checks only if changes touch shared runtime/auth/indexing infrastructure, if a concrete defect suggests broader impact, or at the integration/release boundary.
- Do not run repeated cold full suites as a substitute for operating the product.
- Do not weaken assertions, hide failures, fabricate green status or claim checks not run.

Kevin may parallelize implementation across backend intake, frontend Sources/Library, and Research workspace, but all work must converge on the same contracts and canonical branch. Avoid conflicting edits to shared adapter/router files; coordinate ownership and integrate continuously.

## 7. Acceptance criteria

Prompt 08 is complete when the following real user journeys are demonstrated.

### Intake
- [ ] Register a public URL and see it persist after refresh.
- [ ] Upload at least one real supported local file through the browser; no mocked upload.
- [ ] Verify unsupported/empty/oversized upload rejection and cleanup.
- [ ] Capture/import/index a URL source through available feature flags and show truthful lifecycle.
- [ ] Verify file source → document → job linkage survives refresh and failure/retry does not create orphaned or duplicate records.
- [ ] Queued/running/failed/completed state comes from backend truth; no queued-as-indexed.

### Library
- [ ] List authorized collections and documents.
- [ ] Create a personal collection.
- [ ] Preview/inspect a document.
- [ ] Search within explicitly selected collection scope and open a result.
- [ ] Demonstrate that a second principal cannot enumerate, preview or search another user's private collection/document.

### Research
- [ ] Create a mission with a real question and explicit collection scope.
- [ ] Run through the existing research mission/Sydney runtime path.
- [ ] See real mission state and step progression, then refresh/reopen and recover it.
- [ ] Demonstrate that a document outside selected scope cannot appear as a source or influence retrieval.
- [ ] Show citations linked to real source/document records.
- [ ] Correctly distinguish citation presence from persisted claim support and verification.
- [ ] Show persisted report/result after refresh; failures and incomplete runs remain honestly labelled.

### Product
- [ ] `/sources`, Library and `/research` operate inside the one canonical V5 shell and surface registry.
- [ ] All visible actions work or explain why they are unavailable.
- [ ] Desktop and mobile layouts are usable; keyboard focus and semantic labels work for core actions.
- [ ] Existing chat, Projects, Studio, Activity and V5 routes remain intact; V4 archive untouched.

## 8. Verification: proportional, evidence-bearing

Required after a working slice exists:
- `npm run typecheck` and `npm run build` from `rama-platform/frontend`.
- Focused Playwright journey covering URL intake, real file upload, library search and a real research mission.
- Focused backend tests for upload validation/cleanup, source/job authorization, idempotency/compensation, collection-scope enforcement and mission ownership.
- At least one two-principal negative authorization journey for private collection/document/mission boundaries.
- Inspect logs/results for accidental path, credential, private content or cross-user leakage.

Do not run the entire repository suite by default. If a shared runtime, auth, index, migration or common API boundary changes materially, expand verification only to the directly affected neighboring journeys and explain why. Report unrun checks explicitly. Never claim production deployment or release readiness from local build/tests.

## 9. Data integrity, security and operational requirements

- Use authenticated principal identity on the server; never trust user_id/owner_id supplied by the browser.
- Validate every collection/source/document/mission relationship server-side.
- Fail closed on unresolved or unauthorized scope. Do not silently widen retrieval.
- Keep URL fetching behind existing SSRF/private-host protections. No bypass.
- Enforce upload limits and supported parser formats; use generated temporary names and safe cleanup.
- Ensure partial failure does not leave inaccessible temporary files, orphaned document rows or a source marked complete without an indexed document.
- Use idempotency or explicit conflict behavior for retries.
- Do not expose local paths, raw job payloads, internal stack traces, secrets or other users' metadata.
- Keep feature availability, authorization and runtime availability distinct.
- Preserve audit/event behavior already owned by domain services.
- Use schema/version migration discipline if a persisted record changes; maintain old record readability.
- Do not weaken existing tests or security controls to make the workflow pass.

## 10. Required delivery report to MA

Return one concise but complete report with:

1. Branch, final head SHA, pushed/remote verification and clean-tree status.
2. Starting SHA and implementation commit(s).
3. User-visible capabilities delivered, with actual routes/screens/actions.
4. Backend changes: routes, service/store changes, schema/migration, job integration, feature flags.
5. Frontend changes: routes, pages, API seams, shared renderer components.
6. Exact real journeys operated, including principal/scope and data fixture used.
7. Typecheck/build/focused browser/backend results with command, count and duration where available.
8. Security evidence: private file/collection/mission isolation, scope fail-closed behavior, upload rejection/cleanup.
9. Honest limitations: provider/flag/environment blockers, unrun checks, deferred items and rough edges.
10. Any architecture decision or contract gap requiring MA direction.

**Stop after delivery for MA review. Do not self-accept the prompt or start Prompt 09.**

## 11. Final instruction

Build a substantial product, not a demonstration of activity. The user should be able to move from a real source or file, to a searchable private library, to a scoped research mission, to an inspectable report without leaving the canonical V5 application. The backend must genuinely own the lifecycle, identity, permissions, jobs and persisted result. The frontend must make that capability visible, understandable and usable.

**Build first. Swim first. Operate the real product. Correct what does not fit. Then verify the changed journeys and report the truth.**
