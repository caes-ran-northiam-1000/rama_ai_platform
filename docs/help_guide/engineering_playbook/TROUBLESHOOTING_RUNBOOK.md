# Troubleshooting Runbook

## Method
Reproduce -> capture evidence -> isolate layer -> state hypothesis -> test one hypothesis -> fix locally -> add regression case -> rerun focused checks -> record. Do not start by inflating timeouts or weakening assertions.

## Symptom recipes

### Text streams but rich blocks disappear
Capture SSE; confirm block events; trace adapter -> reducer/store -> message snapshot -> renderer; check stable IDs and pending-to-saved adoption; inspect rAF epoch guards; ensure terminal event does not replace rich state with empty snapshot; inspect DOM and lazy asset fetch separately.

### Card exists but image request does not
Check mount state, lazy loading and viewport position. Distinguish no block, no card, no request, HTTP error and integrity error. Scroll into view only when the test is intended to exercise the actual fetch/error journey.

### Unexpected 403 on stream
Check same-session cookie and CSRF token. Avoid second login in same browser context if it rotates cookies while a cached token remains. Confirm auth adapter and UI share session. Never bypass CSRF.

### Retrieval misses expected assets
Inspect test root, fixture ingestion, collection/doc selection and retrieval filters. Old persistent E2E data is not deterministic. Restore only test-owned fixtures and verify exact restoration.

### Suite-first failures
Reproduce with fresh backend and disposable data root; capture startup/auth/rate-limit readiness; keep serial execution until isolation proven. Do not mask with broad timeout increases.

### Custom-port authz failure
Derive second-principal origin from configured baseURL. Preserve actual identity check and denial assertions.

### Refresh route returns 404
Check FastAPI SPA fallback/static serving, route base path and history fallback. Test production dist, not only Vite dev server.

### Renderer increases bundle
Inspect chunks/eager imports/duplicate libraries; measure same route/device/dataset; lazy-load heavy renderers only when justified.

## Destructive test data
Before recursive deletion canonicalize path, require an explicit disposable-root contract, reject repository/home/temp/production/staging ancestors, verify ownership policy and fail closed. A marker created inside an arbitrary existing directory is not proof of ownership.

## Report
Record observations, command, environment, trace, hypothesis, experiment, result, fix and regression case. Retain disproven hypotheses if they explain earlier misleading reports.
