# LetTheSelfBeReminded integration discovery

**Status:** discovery complete; integration implemented within the confirmed scope.

## Source project baseline

- Source archive: `/Users/northiamran/Downloads/LetTheSelfBeReminded.zip`; extracted unchanged to `/tmp/lsbr-discovery/LetTheSelfBeReminded` for discovery and baseline checks.
- The source is a private React 18, TypeScript, Vite, Zustand app. It exports `LetTheSelfBeReminded` from `src/index.ts`; local persistence is centralized in IndexedDB database `let-the-self-be-reminded`, object store `kv`, key `snapshot`.
- Its existing scripts were retained. Before integration, `npm ci`, `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, and `npm run build:lib` all passed. Unit baseline: 14 test files / 57 tests. The initial npm install attempt timed out; retry succeeded. E2E had not yet been run at discovery time.

## Rama workspace conventions

- `frontend/` is the active web app, managed with npm and `frontend/package-lock.json`. There is no root npm workspace configuration or separate accessory manifest.
- The `Apps and Accessories` group is registered through `frontend/src/lib/navigation/routes.ts`; its `SurfaceDef` records use `view`, `key`, `title`, `icon`, `hint`, `group`, `nav`, `order`, and `keywords`. Rendering also requires the `View` union and lazy component map in `frontend/src/lib/navigation/surfaces.tsx`.
- Existing accessory code is in `frontend/src/components/pastetome/` and `frontend/src/components/presentations/`. The reminder source is kept intact as a local private package under `frontend/packages/let-the-self-be-reminded/`, imported into a small host wrapper.

## Backend, storage and deployment

- Rama's API client in `frontend/src/lib/api/` owns same-origin authentication, session cookies, CSRF and unauthorized-session handling. No app-specific auth client or token storage is needed.
- Sibling accessory sync uses `frontend/src/lib/appDataArtifacts.ts`, which stores application payloads in the existing `/api/v5/artifact-store` API. Its `app_id` filtering and backend ownership are per-user. It does not accept a tenant/organization scope.
- The `ramaAppId`, `ramaItemId`, and `ramaAppData` spec fields are the established app-data artifact keys. The app uses those helpers, stores the full snapshot in private payload data, and exposes only list/reminder counts in the artifact's visible title/preview.
- The local deployment serves the frontend and backend on one host. No external development/staging/production resource IDs, registration flow, monitoring registry, or separate app publishing service exists in this repo. This feature is an internal workspace in the existing frontend build; no external cloud registration was introduced.
- User approved syncing reminder text, list names and metadata; approved the existing per-user ownership scope; confirmed local development/single-host deployment and internal-only distribution. Therefore there is no tenant field, cloud environment matrix, or publication step.

## Implemented design

- The new route is `/let-the-self-be-reminded`, grouped after PasteToMe and My Presentations.
- The single adapter interface has a local-only no-op and a Rama artifact implementation. The Rama wrapper is enabled only for `VITE_API_ADAPTER=rama` with a signed-in user. It uses the existing authenticated API helper and no new endpoint, URL, token, environment ID, or secret.
- IndexedDB remains the source of truth for offline use. Local snapshots are namespaced by signed-in user; snapshot schema v1 migrates to v2 with list/reminder deletion tombstones. Sync writes locally first, merges per item by `updatedAt`, and retries failed writes with backoff and on browser reconnection. Errors/status never contain reminder text.
- Rama's artifact API enforces ownership by authenticated `user_id`; the record's user binding is checked before merging. The API cannot accept organization or tenant scopes, and no such scope is needed per user approval.

## Verification status

- Source package: `npm ci`, `npm run lint`, `npm run typecheck`, `npm test` (16 files / 64 tests), `npm run build`, `npm run build:lib`, and `npm run e2e -- --workers=1` all pass. E2E: both Chromium cases pass, including persistence after reload and the mobile list switcher.
- Rama host: `npm run typecheck` and `NODE_OPTIONS=--max-old-space-size=6144 npm run build` pass; the production output includes a lazy `LetTheSelfBeRemindedPage` chunk. The changed navigation route test passes (5 tests).
- The broader Rama host `npm test` completes with 8 existing failures in three unrelated suites: preview-kit archive extraction, video-note browser storage setup (6 cases), and the image insertion assertion. The package tests are excluded from host test discovery and are run from the package itself.
- The broad host `npm run lint` reports four existing restricted-import errors in `src/components/chat/video/` (plus warnings); the package's lint passes. None of those host lint errors are in the reminder integration files.
- The standalone app's no-op/local mode was exercised. The Rama adapter was verified with mocked artifact clients only; no external environment or real reminder data was used.

No cloud environment, registration, secret, staging service, or user data was used during implementation.
