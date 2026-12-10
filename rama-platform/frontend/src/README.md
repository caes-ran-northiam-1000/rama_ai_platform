# src

React source root for the canonical V5 web frontend (`atlas-thinking-workspace`).

## Layout

- `components/` — page + widget components, one folder per surface
  (chat, sources, library, missions, models, eval, compute, engineering,
  shelf, admin, activity, research, projects…). Each folder README names
  its backend wiring.
- `lib/` — domain seams: `api/` (ramaAdapter + client + ApiResult),
  `intake/` (sources/library/research/evidence), `missions/`, `compute/`,
  `engineering/`, `shelf/`, `context/`, `content/`, `store/` (AppStore),
  `navigation/` (routes + lazy surfaces).
- `types/` — shared TS types (ChatMessage, RichBlock, Citation, Source…).
- `test/` — Vitest setup.

## Conventions

- All backend access goes through `lib/api/client.ts` → `ramaAdapter.ts`
  (`rama()` same-origin fetch with auth/CSRF). Domain wrappers return
  `ApiResult` — never collapse error kinds.
- Pages render backend truth only; no mock adapters in production paths.
- Streaming chat consumes SSE via the adapter; rich blocks render through
  `components/chat/RichBlocks.tsx` registry.
