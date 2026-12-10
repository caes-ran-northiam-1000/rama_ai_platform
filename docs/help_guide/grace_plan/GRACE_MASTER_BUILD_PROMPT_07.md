# GRACE MASTER BUILD PROMPT 07 — FE-03.1 SOURCES & LIBRARY: FIRST REAL USER-FACING INTAKE SLICE

**Owner:** Kevin  
**Master Architect:** Rama MA  
**Parent plan:** [`rama_v5.md`](../rama_v5.md)  
**Daughter plan:** [`docs/grace_plan.md`](../docs/grace_plan.md)  
**Current state:** [`CURRENT_STATE.md`](CURRENT_STATE.md)  
**Execution ledger:** [`progress.md`](../progress.md)  
**Branch:** `v5/presentation-build`  
**Canonical frontend:** `rama-platform/frontend`  
**Priority:** BUILD FIRST — visible product progress over speculative verification

---

## 0. Assignment intent

The Prompt 06.1/06.2 correction chain is closed for its bounded scope. Do not reopen it. Move Rama forward by building a real, visible user capability.

Deliver the first usable **Sources & Library** workspace, based on the existing V5 source-intake backend and the already-established frontend API/result boundaries.

This is a vertical slice, not a broad frontend restructure, backend redesign, or test campaign. Kevin should create something the user can open, operate and judge. Build the product first; run proportionate checks after the working experience exists; refine from what the product reveals.

## 1. Product outcome

A signed-in user can open **Sources** from the primary navigation and:

1. See their registered V5 intake sources from the real backend.
2. Register a public URL as a private source.
3. Inspect source details and honest lifecycle state.
4. Browse/probe a URL and inspect its extracted content without persisting those transient results.
5. Capture a versioned snapshot.
6. Import the captured snapshot into a collection the user is authorized to write to.
7. Start indexing the imported document.
8. See whether indexing is queued, completed, unsupported, blocked or failed without pretending that a queued job is already searchable.
9. Refresh the list and continue from the persisted backend state.

This first slice is URL-first. It should make the real source lifecycle understandable and usable without pretending that browser-local file paths are server files.

## 2. Existing backend contracts to reuse

The canonical backend already exposes the V5 intake surface in:

- `rama-platform/backend/rama_server/routers/v5_intake.py`
- `rama-platform/backend/rama_server/v5/intake/service.py`

Known routes (confirm exact response shapes as you wire them; do not redesign them):

- `GET /api/v5/intake/sources` — list sources.
- `POST /api/v5/intake/sources` — register a source. Body supports `kind=url`, `uri`, optional `name`, and visibility.
- `GET /api/v5/intake/sources/{source_id}` — source record.
- `GET /api/v5/intake/sources/{source_id}/snapshots` — captured versions.
- `POST /api/v5/intake/sources/{source_id}/browse` — transient reachability probe.
- `POST /api/v5/intake/sources/{source_id}/inspect` — transient extraction; returns an honest extraction status.
- `POST /api/v5/intake/sources/{source_id}/capture` — versioned snapshot; separately feature-gated.
- `POST /api/v5/intake/sources/{source_id}/import` — create a knowledge document in an explicitly selected collection; separately feature-gated.
- `POST /api/v5/intake/sources/{source_id}/index` — index the imported document; may return a queued Sydney job rather than a completed result.

Reuse the existing knowledge collections API for collection choices and the canonical auth/CSRF/request/error infrastructure in `ramaAdapter.ts`, `client.ts` and `ApiResult`. The current `knowledgeSources` module at `src/lib/sources/sources.ts` is a separate existing boundary for citation-backed knowledge documents; do not silently change its meaning or conflate it with V5 intake registry records. Add a clearly named intake API seam alongside it.

## 3. Build scope

### A. Add the Sources surface

- Add a typed `sources` view and canonical `/sources` route to the existing route/surface registry.
- Add Sources to the primary sidebar navigation in the correct product order.
- Bind the new surface to a dedicated Sources page component.
- Preserve existing route behavior, aliases, deep links and current surface components.
- Do not add a second router, navigation table, shell or application root.

### B. Build the real Sources page

Provide a clean, responsive workspace with:

- Page title and concise explanation of the source lifecycle.
- Source list with name, kind, URI, visibility, current lifecycle status, version/snapshot information and useful timestamps where returned.
- Search/filter only if it is inexpensive and local to the loaded list.
- Clear loading, empty, refresh, error, unavailable/feature-off and permission-denied states.
- A detail/inspector view for the selected source, including its lifecycle and provenance metadata.
- A URL registration form with validation and a private-by-default visibility choice.
- Real actions with clear pending/success/failure feedback.
- A refresh action that reloads backend truth.

Do not fill the page with placeholder records, seeded mock sources, fake progress, or controls that do nothing.

### C. Implement the lifecycle in the correct order

Expose the backend's distinct actions as distinct user actions:

1. Register URL.
2. Browse (transient; do not label as saved).
3. Inspect (transient; show extraction status and preview only for the current interaction).
4. Capture (creates a versioned immutable snapshot).
5. Import (requires an explicit user-selected collection).
6. Index (requires successful import).

Reflect backend state after each mutation by reloading the source and/or snapshot records. Do not synthesize durable status locally.

For indexing:
- If the backend returns `queued=true` / `status=queued`, show **Queued** and the returned job identity/status if present.
- Do not show **Indexed**, **Ready** or **Searchable** until backend truth supports that state.
- If there is an existing canonical job-status read API suitable for this job, reuse it. Do not create a new polling service or duplicate Sydney runtime. If no supported status endpoint is available, show queued with a manual refresh and record the exact limitation.
- Preserve the backend's idempotency and import-before-index rules.

### D. Feature flags and authorization

The intake surface and capture/import/index actions are independently feature-gated. The UI must be honest when the backend returns 404 because a flag is off; distinguish that from network/server errors where possible.

- Do not hardcode all capabilities as enabled.
- Do not bypass backend authorization or infer access from visibility labels.
- Use only collections the authenticated principal is actually allowed to select/write.
- Respect owner-scoped source behavior and backend 404 concealment.
- Do not introduce a new frontend permission system.
- If the master intake surface is disabled, present a useful unavailable state rather than a broken page or fake empty success.

### E. Explicitly out of scope

- Do not enable the disabled right research panel.
- Do not add source-scoped ask UI or SourcePreview interactions in this assignment.
- Do not implement browser file upload by passing a browser-local filesystem path to `local_doc`. That backend kind expects a path the server can resolve. A real multipart/asset upload contract would be a separate slice.
- Do not expose `api` source content operations that the backend marks unsupported.
- Do not add sharing/ACL semantics, global collections, collaborative editing or new backend persistence.
- Do not add a second source registry, queue, worker, scheduler, job runtime, API client, renderer or store.
- Do not modify `_old_web_app_v4`, backend code, or unrelated frontend domains unless a concrete integration blocker requires a narrowly justified change and is reported before scope expansion.

## 4. Build-first execution method

Work in this order:

1. Start from the latest `v5/presentation-build` head and inspect only the route registry, source-intake routes/service, existing collection API and relevant UI components needed for this slice.
2. Build the Sources route, page, real list and URL registration first so there is a visible working surface early.
3. Wire browse/inspect and then capture/import/index as separate actions.
4. Run the app and use the workflow. Correct the rough edges revealed by actually operating it.
5. Only then run a small, relevant verification pass.

Do not spend a separate phase re-auditing the whole repository, re-proving Prompt 06, building exhaustive test matrices, or writing long reports before the user can see the feature. If a mismatch appears, investigate that mismatch locally, fix it and continue.

## 5. Minimal verification after the build exists

Keep verification proportional to this slice:

- Typecheck and production build.
- One focused browser journey covering Sources navigation, URL registration, list/detail rendering and the available lifecycle actions against the real backend.
- Add or update only the few regression assertions that protect the new user journey and consequential lifecycle boundaries.
- Do not run repeated cold full-suite cycles unless the focused run exposes nondeterminism or a broad shared regression.
- Do not run unrelated backend, V4, lint or unit suites unless this slice changes those areas or an actual defect requires them.

Report exactly what was run and what was not. Do not describe engineer-reported results as independently verified by MA.

## 6. Definition of done

- [ ] Sources is reachable at `/sources` and from the primary sidebar.
- [ ] Source list is backed by `GET /api/v5/intake/sources`, not local mock state.
- [ ] User can register a public URL through the real backend.
- [ ] Browse and inspect are visibly transient and accurately labelled.
- [ ] Capture, import and index are separate actions in the correct order.
- [ ] Import uses a real authorized collection selected by the user.
- [ ] Queued indexing is never represented as completed indexing.
- [ ] Feature-off, forbidden, empty, loading and failure states are understandable.
- [ ] Existing Chat, Projects, Studio, Activity and Admin routes remain intact.
- [ ] No disabled panel, V4 archive, backend service or unrelated domain was changed.
- [ ] Focused verification and a concise evidence report are complete.

## 7. Delivery report to MA

Return:

1. Starting and final commit SHAs; confirm pushed branch and clean tree.
2. User-visible capabilities completed, with the route and a brief workflow walkthrough.
3. Files changed and why, especially the API seam, route registry and page.
4. Which lifecycle stages were exercised against the real backend.
5. Any feature flags or missing job-status contract that limited the workflow.
6. Exact commands/tests run and their results.
7. Any remaining rough edges discovered by using the feature.

**Do not stop after an architecture proposal or test plan. Deliver the working Sources experience first.**

---

## MA instruction

This prompt authorizes only the FE-03.1 URL-first Sources & Library vertical slice described above. It is a product-building assignment. The next refinement should be chosen after the working page is visible and exercised—not before.
