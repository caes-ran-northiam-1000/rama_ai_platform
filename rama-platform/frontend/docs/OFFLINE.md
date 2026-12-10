# Offline behavior contract

What works without a connection, what queues, and what does not.

## Works fully offline (localStorage / sessionStorage)

- **Canvas artifacts** — the artifact list, working copies, and per-artifact
  drafts persist in `localStorage` (`useLocalDrafts`, debounced + flushed on
  `pagehide`/unmount). Editing, previewing, comparing versions, exporting,
  branching locally, and AI-edit review all work offline; saves queue as
  local state and reconcile on reconnect.
- **Composer drafts** — per-thread draft text persists locally and flushes on
  hide/unmount.
- **Canvas workspace state** — selected artifact, mode, panel width
  (`rama.canvasWorkspace.*`).
- **Scroll position memory** — per-thread reading position (`rama.scroll.v1`,
  sessionStorage).
- **Artifact job queue** — queued/running job records persist in
  sessionStorage; running jobs are rehydrated as failed on reload (stream
  can't resume).
- **Preferences** — theme, sidebar, panel widths sync to `/api/v5/prefs` when
  online; local copy always wins offline.

## Queued until reconnect

- **Chat sends** — `failedSends`/send queue retries automatically; the UI
  shows "Queued — will send when you're back online".
- **Artifact mutations** — create/update/version/delete are applied locally
  first, then `api.artifacts.*` calls fire-and-forget; failures are silent
  (local state is canonical until the next successful sync).
- **Share links** — require the server; the menu action surfaces an error
  announcement when offline.

## Requires connectivity (no offline fallback)

- Chat streaming answers, AI edits, regenerations, source search, projects,
  missions, research, compute, admin surfaces.
- Pyodide Python execution — the runtime loads from CDN on first use; once
  warm it survives briefly offline (worker kept alive ~3 min).
- Share-link resolve (`/share/:token`), exports that call server APIs.

## Known gaps

- No service worker / CacheStorage layer — the app shell itself needs one
  fetch to load. Offline = already-loaded SPA session only.
- Artifact server reconciliation is last-write-wins per artifact; concurrent
  edits in two tabs resolve via BroadcastChannel refresh, not CRDT.
