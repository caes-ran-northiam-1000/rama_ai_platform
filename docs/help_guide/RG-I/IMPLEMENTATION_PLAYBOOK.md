# RG-I — React Convergence Implementation Playbook

## Destination
Converge the promoted app at `rama-platform/frontend`; this is not a greenfield rewrite. Root `_old_web_app_v4` remains frozen. Do not recreate removed frontend snapshots.

## Planned slices (not authorization)
- I.0: canonical composition, typed surface registry and URL-driven navigation — current active assignment; dedicated prompt/guide governs.
- I.1: incremental domain boundaries.
- I.2: real FastAPI typed API/data access.
- I.3: backend durable state and frontend transient state ownership.
- I.4: shared UI system.
- I.5: real composer/uploads.
- I.6: build/PWA/static serving and privacy-safe caching.
- I.7: integrated shell acceptance.
MA issues one assignment at a time.

## Surface registry concept
```ts
type SurfaceDefinition = {
  id: string;
  path: string;
  title: string;
  nav?: { label: string; icon: string; order: number };
  requiresAuth: boolean;
};
```
Concept only: use actual React typing, route parser and component contract after source inspection. Do not maintain separate route/nav/title registries.

## URL and local state
URL is authoritative for shareable page/thread state. LocalStorage is only a deliberate migration fallback for legacy root entry. Explicit URLs must not be overwritten by stale `atlas.view`/`atlas.thread`. Validate thread access through authenticated backend. Keep ephemeral modal/sidebar/tab state local.

## Domain extraction
Identify owners/consumers, durable entities, API/auth contracts and current tests. Move one boundary at a time, preserve compatibility exports temporarily and remove old code only after reference search and journey proof.

## Identity and cache
Backend owns durable entities. Clear private state on logout/account switch. Never make prototype local state appear persisted. Never cache authenticated private API responses in service worker.

## Historical source observations
Prior snapshot showed AppProvider -> Gate -> AppShell; conditional page rendering; duplicated Sidebar/TopBar metadata; nine-value View union; localStorage route state; no React Router/TanStack Query declared; illustrative Studio graph and local prototype actions; disabled right panel. Refresh source before relying on any observation.

## Acceptance principles
One shell; direct navigation/refresh/back/forward; account-safe deep links; localStorage migration does not override explicit URL; existing chat streaming preserved; unknown routes handled; mobile navigation; production FastAPI serves dist.
