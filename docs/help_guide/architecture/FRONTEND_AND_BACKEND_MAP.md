# Frontend and Backend Architecture Map

**Inspection branch:** `v5/presentation-build`  
**Inspection anchor:** see [CURRENT_STATE.md](../CURRENT_STATE.md). Refresh source before implementation.

## 1. Repository boundaries

```text
rama_main_2026_002/
├── docs/grace_plan.md
├── progress.md
├── help_guide/                 # this engineering knowledge base
├── _old_web_app_v4/            # frozen V4 frontend archive; do not edit
└── rama-platform/
    ├── frontend/               # sole active V5 React app
    └── backend/
        └── rama_server/        # FastAPI app + V5 domains
```

Do not revive `v5_webapp_v1` or `webapp1_template_app`; the latest repository housecleaning removed those redundant snapshots/scaffolds.

## 2. Frontend boot and shell

Verified path:
1. `src/main.tsx` mounts `App`.
2. `src/App.tsx` wraps the app in `AppProvider`; `Gate` waits for auth bootstrap, shows `AuthPage` when unauthenticated and `AppShell` when signed in.
3. `src/lib/store/AppStore.tsx` owns the broad application state and coordinates the API adapter.
4. `src/components/layout/AppShell.tsx` composes `Sidebar`, `TopBar`, page views, command palette, toast, onboarding and offline banner.
5. Current view switch: HomePage, ChatView, ProjectsPage, LogsPage, SettingsPage, StudioPage, OpsPage, AdminPage and FindPage.
6. The contextual/right panel is intentionally disabled by `RIGHT_PANEL_ENABLED = false`.

The current app is already a promoted React V5 application. RG-I is not another frontend promotion. It is the planned convergence/refactoring of the canonical application into coherent, maintainable, contract-backed V5 workspaces.

## 3. Frontend package and commands

Inspected `rama-platform/frontend/package.json`:
- React / React DOM 18.3.1
- Vite 5.4.11
- TypeScript 5.6.3
- `@playwright/test` 1.65.1
- Renderer dependencies include `react-markdown`, `remark-gfm`, `remark-math`, `rehype-katex`, `katex`, `mermaid`, `recharts`, `dompurify`, `zod`.

Scripts:
- `npm run dev`
- `npm run typecheck`
- `npm run build` (typecheck + Vite)
- `npm run test:e2e` (build + Playwright)
- `npm run test:e2e:headed`
- `npm run test:e2e:ui`

No frontend lint or unit-test script/framework was present in this package at inspection. Re-check before future missions.

## 4. Chat and rich-content path

```text
User composer
  → ChatView / Composer
  → AppStore.send or regenerate
  → ramaAdapter streamChat
  → POST /api/chat/stream (same-origin session + CSRF)
  → backend canonical content protocol / legacy event adapter
  → frontend RichReducer
  → StreamHandlers.onRichUpdate
  → AppStore pendingBlocksRef + requestAnimationFrame flush
  → streaming ChatMessage.blocks
  → Message / AssistantBody
  → RichBlocks registry
  → typed block component
  → authorized asset URL when image block is used
```

Important source files:
- `frontend/src/lib/rich/protocol.ts`
- `frontend/src/lib/api/ramaAdapter.ts`
- `frontend/src/lib/store/AppStore.tsx`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/Message.tsx`
- `frontend/src/components/chat/RichBlocks.tsx`
- `frontend/src/components/chat/Markdown.tsx`
- `frontend/src/components/chat/fences.tsx` (verify exact current filename before use)

The backend protocol lives at `backend/rama_server/v5/content/protocol.py`. It defines the canonical schema/version, block types, stream events, validation and reducer semantics. The frontend reducer is a mirror; preserve backend/frontend parity.

## 5. Asset and source flow

- Intake routes: `backend/rama_server/routers/v5_intake.py`.
- Source capture/import/index services: inspect `backend/rama_server/v5/intake/` and linked service modules before changing behavior.
- Asset routes: `backend/rama_server/routers/v5_assets.py`.
- Asset authorization is checked against verified principal and document/collection visibility.
- Frontend image/gallery rendering: `RichBlocks.tsx` consumes the block's item data; each item may carry asset id, source URL, alt, caption and provenance locator.
- Never infer that a stored asset is retrievable by every principal. Preserve collection visibility and same-origin authorization.

## 6. Production static serving

Inspected `backend/rama_server/app.py`:
- Uses explicit `frontend_dist` when supplied, else `RAMA_FRONTEND_DIST`, else the backend package's default frontend dist.
- Serves built files and SPA fallback from that dist.
- API and `/v1/` paths are excluded from SPA fallback.
- Fingerprinted files under `/assets/` receive immutable public caching; other frontend responses are no-cache.

For browser acceptance, build the canonical frontend and run the real FastAPI application serving `rama-platform/frontend/dist`. Vite dev server or `vite preview` is not production static-serving proof.

## 7. State ownership

- Backend services/stores own durable missions, tasks, source snapshots, assets, context, claims, approvals and compute results.
- Frontend AppStore owns view state, transient streaming drafts, local preferences and UI interaction state.
- The presence of a frontend type, tab, card, local action or empty A9 collection is not proof of a real backend integration.
- Before implementing a workspace, trace its full read/write API contract and ownership/authorization rules. Do not make browser localStorage the new durable source of truth.

## 8. Existing domain architecture to reuse

- Mission execution: `MissionExecutionService` over existing Sydney `JobStore`; mission progression driver already exists.
- Agent execution: existing agent runtime, scoped tool gateway, durable handoffs and parent review.
- Research missions: existing research service/pipeline/store and Sydney job kind.
- Engineering: existing repo intelligence, patch store and approval boundary.
- Compute: existing allowlisted compute service/sandbox and job integration.
- Context/Shelf Notes: existing scoped context service and ShelfNoteService.
- Do not create duplicate queues, schedulers, worker pools, stores or execution engines to simplify a frontend feature.
