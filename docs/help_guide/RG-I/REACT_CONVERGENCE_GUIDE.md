# RG-I — Canonical React Application Convergence Guide

**Status:** preparation only. RG-I must not start until RG-D.2 closeout is accepted by MA.

## 1. What RG-I is now

The former `v5_webapp` was promoted to `rama-platform/frontend`; the V4 app was moved to root `_old_web_app_v4` and frozen. The redundant `v5_webapp_v1` snapshot and `webapp1_template_app` scaffold were later removed from the repository. Therefore RG-I is **not** a second promotion, a new React scaffold or a replacement app. It is convergence and engineering restructuring of the already-canonical application.

## 2. Current frontend map

- Boot: `src/main.tsx` → `src/App.tsx`.
- Authentication gate and provider: `App.tsx`.
- Broad state and backend coordination: `src/lib/store/AppStore.tsx`.
- Shell/view switch: `src/components/layout/AppShell.tsx`.
- Navigation: `Sidebar.tsx`, `TopBar.tsx`.
- User workspaces: `components/home/HomePage.tsx`, `chat/ChatView.tsx`, `projects/ProjectsPage.tsx`, `studio/StudioPage.tsx`, `ops/OpsPage.tsx`, `find/FindPage.tsx`, plus logs/settings/admin.
- API: `src/lib/api/client.ts`, `src/lib/api/ramaAdapter.ts`.
- Shared domain types: `src/types/index.ts`.
- Shared styling: `src/styles/global.css`.

Refresh names and paths before work; do not use the frozen V4 tree as an implementation source.

## 3. Recommended convergence strategy

1. **Map before moving.** Inventory actual imports, view ownership, API calls, state ownership, tests and cross-domain dependencies. Build a dependency graph from source; do not infer architecture from folder names.
2. **Preserve behavior.** Identify current working browser journeys and add characterization coverage before moving a domain boundary.
3. **Separate transport from domain UI.** Keep session/CSRF and endpoint details in the existing API adapter/client layer; avoid raw fetch scattered through components.
4. **Modularize incrementally.** Extract domain hooks/services/components only when a clear owner and contract exist. Avoid a sweeping rewrite of `AppStore.tsx`.
5. **Make backend truth visible.** A workspace should render real loading/empty/partial/forbidden/unavailable/error/success states. Do not populate production UI with invented default rows.
6. **Use typed API boundaries.** Define request/response types from the actual Pydantic/OpenAPI/source contracts. Runtime-validate untrusted responses where it materially protects the UI; do not duplicate every backend validator unnecessarily.
7. **Keep durable state server-owned.** Local state is appropriate for transient view state, drafts and user-controlled preferences—not missions, approvals, source versions, task execution or artifacts that must survive devices.
8. **Keep one app and one runtime.** Do not add another frontend, mission scheduler, worker pool, job queue, RAG store or renderer.

## 4. Existing design and implementation facts

- `AppShell.tsx` uses a view switch rather than a route tree in the inspected version. Deep-link/refresh behavior must be designed against the current navigation contract, not assumed.
- `AppStore.tsx` currently carries chat, project, task, artifact, mission, workflow, monitor, model, memory, report, audit, integration and plugin state/actions. Several A9 arrays start empty and some actions are local UI state. Trace each action to its backend call before calling it integrated.
- `AppShell.tsx` hard-disables the right contextual panel. Keep it disabled until Grace Plan dependencies are satisfied.
- `api/ramaAdapter.ts` owns same-origin auth/session/CSRF, chat SSE and a number of existing compatibility APIs. Preserve compatibility while V5 workspace contracts are integrated.
- The app has a working canonical rich-content reducer/renderer foundation; RG-I should consume it, not create a parallel renderer.

## 5. Suggested RG-I work sequence (recommendation, not authorization)

- I0: baseline inventory and characterization tests for current routes/views, state, API calls and app shell.
- I1: define stable domain boundaries and typed client contracts based on live backend surfaces.
- I2: extract shared app shell, navigation, design primitives, API/error/loading patterns.
- I3: modularize AppStore responsibilities by domain without changing user-visible semantics.
- I4: wire the first prioritized backend-backed vertical workspace and preserve existing chat.
- I5: complete route/deep-link, responsive, accessibility and real-backend acceptance.
- I6: record remaining contracts and hand off RG-R foundations/FE slices.

The exact slices and sequence must be chosen after current source inspection and dependency evidence.

## 6. Verification recipe

- `npm run typecheck`
- `npm run build`
- `npm run test:e2e` plus focused browser tests for every changed journey
- backend tests for any changed API/service contract
- real FastAPI serving production `frontend/dist`
- test loading, empty, partial, forbidden, unavailable, error and success states
- verify no calls to frozen V4 frontend and no second runtime/store/scheduler

No broad refactor is complete merely because TypeScript compiles. Acceptance requires behavior preservation and a coherent, maintainable canonical app.
