# Porting candidate_9 (Atlas Studio) to the Rama Platform

This document explains how candidate_9's design was adjusted so it can run on
top of the Rama platform (`rama_full_platform_package`), and how to deploy it.

## 1. What was examined in Rama

- **Backend**: FastAPI `rama_server` (port 8798 in dev) with namespaces
  `/api/auth`, `/api/chat` (SSE streaming), `/api/conversations`,
  `/api/knowledge`, `/api/v3`, `/api/v4` (feature-flagged), `/api/sydney`,
  `/api/models`, `/api/logs`, `/api/admin` — 342 paths / 419 operations.
- **Connection model** (from `MAPPINGS.md`): same-origin requests, session-cookie
  auth, `X-CSRF-Token` header on mutations (token from `GET /api/auth/me`),
  errors as `{ "detail": ... }`, V4 endpoints 404 when their feature flag is off
  (probe `GET /api/v4/health` first).
- **Streaming**: `POST /api/chat/stream` returns SSE events
  `start / plan / sources / token / done / error / saved` (parser reference:
  `rama-platform/frontend/src/api.ts -> streamChat`).
- **Frontend reference client**: `rama-platform/frontend/src/api.ts`
  (cookie + CSRF + SSE handling) — the Rama adapter in candidate_9 mirrors it.

## 2. What was adjusted in candidate_9

| Change | File | Purpose |
|---|---|---|
| New Rama adapter implementing the full `api` facade | `src/lib/api/ramaAdapter.ts` | Replaces the mock backend with live Rama calls while keeping candidate_9's component/store design untouched |
| Adapter selection switch | `src/lib/api/client.ts` | `VITE_API_ADAPTER=rama` (or any `VITE_API_BASE_URL`) selects the Rama adapter; otherwise the original demo adapter runs unchanged |
| Environment defaults | `.env.example` | Documents `VITE_API_ADAPTER=rama` and same-origin requirement |
| Porting guide | `docs/RAMA_PORTING.md` | This document |

No component, store, styling, or Atlas 9 module code was changed — the port is
confined to the API boundary (`src/lib/api/`), which is exactly the seam
candidate_9's README designates for backend integration.

## 3. Endpoint mapping (candidate_9 facade -> Rama)

| candidate_9 operation | Rama endpoint | Notes |
|---|---|---|
| `chat.listThreads` | `GET /api/conversations` | Shape conversion `RamaConversation -> ChatThread` |
| `chat.createThread` | (lazy) first `POST /api/chat/stream` | Rama creates conversations on first message; title rides on `ChatBody.title`. Placeholder id `pending:<title>` is reconciled by the `saved` SSE event |
| `chat.getMessages` | `GET /api/conversations/{id}` | `messages[].text/role -> ChatMessage` |
| `chat.updateThread` | `PATCH /api/conversations/{id}` | title/pinned; archive maps to `folder: "archived"` |
| `chat.deleteThread` / `restoreThread` | `DELETE` / `PATCH` `/api/conversations/{id}` | |
| `chat.streamAnswer` | `POST /api/chat/stream` (SSE) | `token` -> `onToken`, `sources` -> collected `Source[]`, `done.citations/follow_ups` -> `ChatMessage.citations/followUps` |
| `chat.share` | `POST /api/v4/collab/shares` | Requires the `v4` feature flag to be enabled |
| `sources.get` | `GET /api/knowledge/documents/{id}` | |
| `sources.annotate` | `POST /api/v4/evidence/entries` | Atlas annotations become evidence entries |
| `sources.ask` | `POST /api/chat/stream` scoped to the document's collection | Rama has no per-source endpoint; pass `collection_ids=[doc.collection_id]` |
| `projects.*` | `GET/POST /api/sydney/workspace/projects` | Atlas projects = Sydney workspace projects |
| `tasks.*` | `GET/POST/PATCH /api/v4/memory` (`kind=task`) | Rama has no first-class task entity; alternative mapping is v4 mission steps |
| `artifacts.*` | `GET/POST /api/v4/studio/reports` | Atlas artifacts = studio reports |
| `logs.list` | `GET /api/logs` | |
| `system.activity` | `GET /api/v4/events?limit=20` | Flag-gated (v4) |
| `system.usage` | `GET /api/account/usage` | |
| `system.exportThread` | `POST /api/sydney/workspace/chats/{id}/export` | Formats: markdown / pdf / txt |

## 4. Deliberate design adjustments in candidate_9

1. **Thread creation is lazy.** candidate_9's mock created a thread up front;
   Rama's chat API creates the conversation on the first streamed message. The
   adapter returns a `pending:` placeholder and relies on Rama's `saved` event,
   so `AppStore` keeps working without changes.
2. **Regenerate is not directly supported.** Rama has no regenerate endpoint on
   `/api/conversations`; the adapter surfaces a clear error so the UI can
   re-issue the last question through `streamAnswer`.
3. **Per-source Q&A is collection-scoped.** `sources.ask` maps to the main chat
   stream restricted to the source document's knowledge collection.
4. **Tasks use v4 memory.** Until Rama exposes a task entity, tasks persist as
   `kind=task` memory items; swap to v4 missions later if workflow tracking is
   needed.
5. **Feature-flag awareness.** `share`, `activity`, `annotate`, and `tasks`
   depend on v4 endpoints. Call `GET /api/v4/health` at startup and degrade to
   the mock adapter (or hide the controls) when `available` is false.

## 5. Deployment steps

1. Start the Rama backend:
   `cd rama-platform/backend && python -m uvicorn rama_server.app:app --port 8798`
2. Build candidate_9 with the Rama adapter:
   `VITE_API_ADAPTER=rama npm run build`
3. Serve `atlas-thinking-workspace/dist` from the **same origin** as the Rama
   backend (e.g. copy to `rama-platform/frontend/dist` or point Caddy/nginx at
   it) so session cookies and CSRF work — cross-origin calls will fail auth.
4. Log in via the Rama auth flow (`POST /api/auth/login`) before using the
   workspace; the adapter picks up the CSRF token automatically from
   `GET /api/auth/me`.
5. Verify `GET /api/v4/health` returns `available: true` if you rely on shares,
   annotations, tasks, or activity.
