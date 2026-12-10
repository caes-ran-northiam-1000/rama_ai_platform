# Frontend ↔ Backend Contract Recipes

## 1. The standard request path

For current V5 work, follow the existing path:
React page/component → domain wrapper → existing api client → ramaAdapter → same-origin FastAPI route → domain service/store.

Use the existing authenticated session-cookie and CSRF behavior. Do not add a second fetch client, token store or auth provider. For newer V5 boundaries, use ApiResult and preserve distinct error classes such as unauthorized, forbidden, not_found/feature-off, validation, conflict, network and server failure.

## 2. Typed API seams

- Define request and response types near the domain boundary, not duplicated across components.
- Normalize backend response envelopes once in the domain wrapper.
- Keep unknown fields only where forward compatibility is intentional.
- Do not cast arbitrary JSON into a rich domain object without validating required identifiers and states.
- Keep endpoint paths in the adapter, not scattered through React pages.
- Preserve same-origin credentials and CSRF on mutations.
- Ensure 401 triggers the established unauthorized/session flow.

## 3. Multipart upload

- Do not set Content-Type manually for browser FormData; the browser must add the multipart boundary.
- Use the authenticated same-origin client and include CSRF.
- Let backend format discovery and upload limits define supported types and sizes.
- Show server validation errors in the form.
- Keep upload progress honest; do not show 100% processing when the server only accepted the upload.
- Treat 202 as accepted/queued, not parsed/indexed.
- Ensure temporary file cleanup and durable object linkage on backend failure.

## 4. Streaming

- Reuse the canonical chat SSE and V5 content protocol.
- Preserve ordered sequence numbers, stable block IDs, block states, provenance and truncation signals.
- Handle stream errors, cancellation and partial content explicitly.
- Do not create a second block/event protocol for research reports or agent output.
- Unknown block types should degrade safely through the existing renderer contract.

## 5. Job status and refresh

Prefer a domain-specific status projection over a generic job endpoint:
- verify access to the owning source/mission/project first;
- return only status, timestamps, safe progress, safe error and allowed result metadata;
- do not return filesystem paths, credentials, arbitrary payloads or other users' job records.

Polling should be bounded and page-aware. Refresh after mutations, stop on terminal state, unmount and hidden page, and never convert a missing response into a completed state. If realtime events are available and authorized, use the existing event channel.

## 6. Deep links and navigation

- Add surfaces only through routes.ts and surfaces.tsx.
- Preserve canonical path and browser history behavior.
- Route params must be validated and malformed paths must recover safely.
- Entity detail state should be recoverable after refresh where the route contract supports it.
- Do not add a second router or keep route metadata in a component-specific array.

## 7. Error mapping

| Backend result | UI meaning |
|---|---|
| 401 | session expired; use shared auth recovery |
| 403 | caller lacks permission; do not leak resource details |
| 404 | resource absent or feature hidden; wording depends on contract |
| 409 | conflict/stale state; refresh and explain next action |
| 422 | validation or invalid transition; show actionable message |
| 429 | rate/usage limit; show retry guidance if supplied |
| 5xx/network | temporary failure; preserve last good state and retry safely |

A 404 must not always be labelled "feature off"; inspect the route contract because it may also mean not found. Avoid exposing raw stack traces.

## 8. Cache and state reconciliation

- Backend response is authoritative after mutation.
- Preserve last known-good state on failed list/detail refresh.
- Prevent stale async responses from replacing a newer selection.
- Cancel/ignore in-flight work when route/entity changes.
- Clear sensitive cached state on logout or principal change.
- Never put private domain data in unscoped browser persistence.

## 9. Common anti-patterns

- one generic api() function for every domain with unchecked JSON casts;
- UI-only filtering used as authorization;
- broad catch returning empty list;
- treating 202 as completion;
- optimistic state that is never reconciled;
- polling all jobs continuously;
- using admin task routes for member views;
- direct database access from route components;
- parallel renderer, queue, index or state store.
