# RG-I.0 — Canonical Application Composition & URL-Driven Surface Foundation

**Guide type:** mission-specific Master Help Guide  
**Status:** ACTIVE companion guide. Master Build Prompt ID `60482` has been issued. The prompt is the implementation authority; this guide supports execution and does not expand its scope.  
**Inspection branch:** `v5/presentation-build`  
**Inspection anchor:** `218f1d379601c9f8f3fce4006204b1ae12fb76ed`  
**Inspected date:** 2026-11-27

This guide is grounded in the current canonical V5 source. Refresh every source SHA before implementation. If the current branch differs, use the latest source and update this guide rather than forcing the code to match a stale snapshot.

## 1. Mission intent

RG-I is convergence of the existing promoted V5 application—not a new frontend, greenfield rewrite or visual reskin.

The first bounded slice should establish one coherent application composition and a typed, URL-driven surface/navigation contract. This provides the stable foundation for later domain modularization and backend-backed workspace integration.

The user-visible result:
- navigating to a workspace changes the URL;
- a workspace can be opened directly, refreshed and restored through browser back/forward;
- a conversation can be deep-linked without relying on stale localStorage;
- navigation labels, route matching and rendered surfaces derive from one typed registry;
- existing pages and working journeys remain available;
- there is still exactly one authenticated app shell.

## 2. Current source facts

| Source | Inspected blob SHA | Verified responsibility |
|---|---|---|
| `frontend/src/main.tsx` | `81c4c6a20ed8749e5706d9d78d021cb8e1e627aa` | React root + StrictMode |
| `frontend/src/App.tsx` | `72bec157be1a969a5453e9b90a23613d33bdbb2b` | AppProvider, auth gate, AuthPage or AppShell |
| `frontend/src/components/layout/AppShell.tsx` | `8809a30e37b29457c42191beb8327b95f5491876` | Current authenticated shell and conditional view rendering |
| `frontend/src/components/layout/Sidebar.tsx` | `5d9b4a05b32fc0abfaa080859458e8fe863d4def` | Navigation array, conversation list, mobile sidebar |
| `frontend/src/components/layout/TopBar.tsx` | `7bd1fe03bfe98ca4fd01b9017957c7d2dffa26c5` | Breadcrumb/title map and shell actions |
| `frontend/src/types/index.ts` | `969ed8c12cea584223a4f01eed4bf982325dd918` | `View` union and shared UI/domain types |
| `frontend/src/lib/store/AppStore.tsx` | `7063f11ff56ceb5d16b49c1fe270e902f8f3fcb0` | Broad state/context, auth bootstrap, chat, preferences, local A9 state |
| `frontend/src/lib/api/client.ts` | `359f0fd0a47c283a987a898be6093e64c49c38db` | Typed facade over auth, memory and ramaAdapter APIs |
| `frontend/package.json` | `2452101d9c7cb5132d7f0ad08cc286489c63a180` | React/Vite/TS/Playwright dependencies and scripts |
| `frontend/src/components/home/HomePage.tsx` | `00d0fa32c40833dcba0d80b7c0e413c8c97cda32` | Home surface; activity via API, workspace summary via AppStore |
| `frontend/src/components/projects/ProjectsPage.tsx` | `699c773cbf7492edf4a8c35667adbfeb8dbb5c82` | Project/task/decision/risk/timeline/deliverable UI |
| `frontend/src/components/studio/StudioPage.tsx` | `516f0eeefe5fcc0e86e77e143ab49caeeee7aa1b` | Studio tabs; includes explicit preview/prototype behaviors |
| `frontend/src/components/ops/OpsPage.tsx` | `29fcc53eac930b8847a313b5251713d270a7eb60` | Operations tabs; local workflow/monitor/agent/eval actions |

All paths in this table are relative to `rama-platform/`.

## 3. Current application flow

```text
main.tsx
  → App
    → AppProvider (AppStore)
      → Gate
        ├─ auth bootstrap pending → loading state
        ├─ unauthenticated → AuthPage
        └─ authenticated → AppShell
             ├─ Sidebar
             ├─ TopBar
             └─ conditional page surface selected by AppStore View
```

Verified details:
- `App.tsx` mounts exactly one `AppProvider` and selects `AuthPage` or `AppShell`.
- `AppShell.tsx` renders Home, Chat, Projects, Logs, Settings, Studio, Ops, Admin and Find through repeated `a.view === ...` conditions.
- `Sidebar.tsx` has its own navigation array mapping labels/icons to `View` values.
- `TopBar.tsx` has a separate `viewNames` map for breadcrumbs.
- `types/index.ts` declares `View = 'home' | 'chat' | 'projects' | 'logs' | 'settings' | 'studio' | 'ops' | 'admin' | 'search'`.
- `AppStore.tsx` loads `atlas.view` and `atlas.thread` from localStorage, and persists them again. `loadView()` validates against a separate `VALID_VIEWS` set.
- `AppStore.tsx` currently restores the last thread after authentication and loads its messages if `view === 'chat'`.
- `package.json` has no declared React Router or TanStack Query dependency in the inspected snapshot. Do not assume either exists.
- The right contextual panel remains explicitly disabled by `RIGHT_PANEL_ENABLED = false` in `AppShell.tsx`.

The exact source paths `src/components/ExperienceShell.tsx` and `src/components/V5Shell.tsx` were not found when checked. Grace Plan §3B mentions classic shell, ExperienceShell, V5Shell, route tree and surface registry. Before implementation, search the entire canonical frontend for those names, exports, imports and any route/surface registries. Establish whether they exist elsewhere, are dead code, or are roadmap terminology. Do not invent missing shells or delete anything based only on the failed path lookup.

## 4. Recommended target architecture

### 4.1 One typed surface registry

Create one source of truth for navigable authenticated surfaces. The exact filename should follow the existing project structure; a likely location is `src/app/surfaces.tsx` or `src/lib/navigation/surfaces.tsx`, chosen after checking current conventions.

Each registry entry should bind:
- stable surface key / current `View`;
- canonical pathname pattern;
- page title / breadcrumb metadata;
- component or render function;
- sidebar visibility, label and icon where applicable;
- authentication requirement;
- route parameter parsing/validation where required;
- fallback behavior for unavailable or unknown routes.

Do not duplicate the registry into another route table, sidebar array and breadcrumb dictionary. Components should consume the registry or its typed selectors.

### 4.2 URL is the authority for navigable state

Recommended route shape (confirm against any existing live links before finalizing):
- `/` → Home
- `/chat` → Chat landing / conversation surface
- `/chat/:threadId` → selected conversation
- `/projects` → Projects
- `/activity` → Logs/Activity
- `/settings` → Settings
- `/studio` → Studio
- `/operations` → Operations
- `/admin` → Admin
- `/search` → Search

Use a single parser/serializer for path ↔ typed route state. The URL should be authoritative for the current page and selected deep-linkable conversation. Keep ephemeral UI state (sidebar open, command palette, modal, toast, selected local tab) out of the URL unless product behavior requires a shareable link.

Preserve the old `atlas.view` / `atlas.thread` localStorage values only as a deliberate one-time migration/fallback for users arriving at the legacy root URL. Do not allow localStorage to override an explicit pathname. Avoid storing private account-specific route state in a shared cache.

### 4.3 Router implementation choice

The current package snapshot does not declare React Router. Inspect lockfile/imports and current app patterns before choosing:
- If a router is already present in the real current branch, use that established router.
- Otherwise, a small History API adapter can be sufficient for this bounded route set, provided it handles push/replace, popstate, parameter validation, unknown paths, auth preservation and testability.
- Add a routing dependency only if it materially simplifies nested routes, loaders, error boundaries or future deep-link needs. State the trade-off in the implementation report.
- Do not add TanStack Query as part of this route-only slice. Query/cache architecture belongs to a later RG-I domain/API integration slice unless current source proves it is already present and necessary.

### 4.4 Authentication and thread identity

- Keep auth bootstrap and server authorization authoritative.
- Preserve an intended deep link through login/register without putting credentials or tokens in the URL.
- On logout/account change, clear account-scoped in-memory data and any private caches according to the existing auth lifecycle.
- A route containing a thread ID must fetch it through the authenticated API. If the current principal cannot read it or it does not exist, show an honest not-found/forbidden state and navigate to a safe surface; do not reveal its title/content.
- Never treat a thread ID in localStorage as proof of access.
- Avoid loading a prior account's thread into the new user's view.

## 5. Domain boundaries — what not to do in RG-I.0

The AppStore is 919 lines in the inspected snapshot and carries chat, projects, tasks, artifacts, sources, decisions, risks, milestones, preferences, streaming lifecycle and A9 collections/actions. It should eventually be split by domain, but a sweeping store rewrite is not the first route slice.

Examples of local/prototype state that later FE work must not misrepresent as backend integration:
- AppStore comment states tasks/artifacts have no backend entity and remain local workspace data.
- Studio's Knowledge graph generates illustrative edges with `Math.random()`; its own UI labels them preview relationships.
- Studio tags and several report/mission actions are local or prototype paths.
- Ops workflow/monitor/agent-run/evaluation controls use AppStore local actions; the Agent runs panel explicitly says the backend agent service is not connected there.
- Projects has a real projects API path, but its tasks/decisions/risks/milestones/artifacts must be traced individually before calling them durable.

RG-I.0 must not implement those domain features. It should preserve the current surfaces and establish route/shell ownership so later assignments can integrate them properly.

## 6. Test and verification recipe

Current frontend scripts (re-check before use):
```bash
npm run typecheck
npm run build
npm run test:e2e
```

The build runs typecheck then Vite. The E2E command builds then runs Playwright. The inspected package has no frontend unit-test or lint script.

Add focused browser coverage for:
1. direct navigation to every registered surface;
2. browser refresh preserving the selected surface;
3. browser back/forward changing the rendered surface;
4. chat landing and a valid `/chat/:threadId` deep link;
5. invalid/nonexistent/unreadable thread route behavior;
6. unauthenticated direct deep link → login → intended route restored;
7. legacy root + `atlas.view` migration behavior, without overriding explicit URLs;
8. mobile sidebar navigation closing the sidebar after route selection;
9. unknown path fallback and a working recovery path;
10. existing chat send/stream/reload journey remains intact.

Use real FastAPI serving the built canonical `frontend/dist`. Do not mock route data or auth for production-path acceptance.

### E2E harness caveats discovered during RG-D.2.8 review

- `global-setup.ts` recursively removes `RAMA_E2E_DATA` when supplied, or the default `rama-platform/e2e-data`. The default is test-owned. The code does not itself prove an arbitrary override is disposable. Add a fail-closed ownership/path guard before accepting any custom override; never let this harness delete an arbitrary developer, staging or production directory.
- `authz.spec.ts` hardcodes `http://127.0.0.1:8899` for principal B while Playwright config supports `RAMA_E2E_BASE_URL` and setup supports `RAMA_E2E_PORT`. Make the second principal context derive from the same configured base URL. The default-port runs reported by Devin are valid for the tested configuration; custom-port behavior is not yet proven.
- `globalTeardown()` currently sends SIGTERM to the child process. Do not claim process-exit verification unless it is actually awaited/proven.
- Keep the real two-principal authorization proof in `authz.spec.ts`. The nonexistent-document check in `assets.spec.ts` is not a substitute.

These bounded harness safety/portability corrections are appropriate if the route acceptance tests touch the harness. Do not turn them into a broad test-infrastructure rewrite.

## 7. RG-I.0 execution sequence

1. Refresh branch and read current prompt, ledger and Grace Plan.
2. Search canonical frontend for all shell, route, registry and navigation implementations/references. Report active vs unused candidates with imports/references.
3. Record current working navigation/chat/auth journeys as characterization coverage.
4. Design the smallest typed route/surface model that fits the actual source.
5. Implement URL synchronization and one registry-driven shell/navigation path.
6. Preserve current pages, chat streaming, thread adoption, local preference migration and disabled right panel.
7. Add focused browser tests, plus the bounded harness safety/portability guard where needed.
8. Run typecheck/build, focused route tests and the full Playwright suite against real FastAPI + production dist.
9. Update `progress.md` with exact SHAs, changed files, commands, exit codes, browser evidence, artifacts, limitations and stop for MA review.

## 8. Completion gate

RG-I.0 is complete only when:
- one canonical authenticated shell renders the registered surfaces;
- the typed registry is the single source for surface metadata used by shell/navigation/breadcrumbs;
- URLs support direct navigation, refresh and back/forward;
- chat thread deep links are authenticated and account-safe;
- old root/localStorage behavior migrates without overriding explicit routes;
- all existing page surfaces and core chat journeys remain working;
- right contextual panel remains disabled;
- no V4 or duplicate frontend/runtime was introduced;
- focused browser and full suite pass on the real production-serving path;
- test data-root deletion is fail-closed and the authz test honors configured base URL;
- `progress.md` contains reproducible evidence and Devin stops for MA review.

This is the first RG-I slice, not completion of all RG-I domain modularization, API/query architecture or FE workspaces.

## RG-I.0-C1 addendum — deep-link recovery contract (implemented)

- `parseRoute` never throws: malformed percent-encoding or invalid thread ids return `{view:'chat', invalidThread:true}` -> `replaceState('/chat')`.
- `openThread` uses a monotonic request id + captured pathname (`stillCurrent`) so a stale fetch can neither commit state nor rewrite the URL.
- Deep-linked failures clear the phantom conversation (`activeThreadId=null`, `messages=[]`) and `replaceState('/chat')`; 404/403 get an honest "does not exist or is not available" toast, transient errors a retry toast.
- Non-deep-linked failures (sidebar clicks) only toast — existing state preserved.
- Backend scopes conversations by `p.user_id`; cross-principal GET returns 404 (verified live in navigation.spec).
