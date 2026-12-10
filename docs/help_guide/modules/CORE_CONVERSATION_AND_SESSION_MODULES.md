# Core Modules — Conversation, Session and Interaction

## 1. Conversation
**Outcome:** create, open, continue, rename, delete and revisit conversations without losing history or crossing account boundaries.

Anchors: canonical conversation APIs, frontend conversation seam, AppStore and accepted URL-first navigation.

Frontend: route identity, list/detail, loading/empty/forbidden/missing/transient failure, shared rich renderer, operation-scoped stream state, reconciliation and draft preservation.

Backend: durable conversation/message ownership, principal-scoped reads/mutations, stable IDs/order, persisted terminal content, stream lifecycle/cancel semantics.

Invariants: explicit URL wins; failed list does not erase known threads; missing/forbidden saved thread recovers safely; transient failure is not “missing”; persisted delete waits for server success; stale request/stream cannot overwrite newer conversation.

Acceptance: create → stream → persist → reload → reopen; cross-principal denial; list failure; delete failure/success; deep-link recovery; thread switch during stream.

## 2. Session and identity
**Outcome:** trustworthy login, refresh, logout and account switch.

Anchors: canonical auth/session/CSRF adapter and backend Principal dependencies.

Bootstrap session before private data; handle expiry centrally; use same-origin cookie auth and CSRF-aware mutations; clear principal state on logout/switch; stale requests cannot commit after identity changes.

Never put bearer tokens in local storage as shortcut, duplicate session stores, trust frontend roles for authz or cache private responses in shared service-worker storage.

Acceptance: unauthenticated bootstrap, login, refresh, expired session, logout, A→B switch, stale request, CSRF mutation.

## 3. Composer and attachments
**Outcome:** submit text and supported attachments while preserving intent and showing actual processing.

IME-safe input; existing intake/asset contracts; upload receipt distinct from parse/index completion; preserve text/files on recoverable failure; existing chat lifecycle.

Contract questions: types, max bytes, authz, deduplication, processing states, cancellation, association and retention.

Acceptance: supported/invalid/oversized file, interruption, partial processing, retry, send, reload, missing asset.

## 4. Activity and logs
**Outcome:** inspect scoped activity, export accurately and clear only permitted records.

Verified anchors: backend routers/logs.py and frontend activityLog seam.
- GET /api/logs is principal-scoped; members see own rows, admins may see broader data.
- GET /api/logs/export?format=csv|json uses the same authorization scope.
- DELETE /api/logs?scope=own permits member self-purge; broader scope is denied.
- GET /api/logs/stream provides a scoped live tail.
- Home system.activity() is a distinct projection and should not be merged casually.

Acceptance: list failure/retry; empty success; real CSV content type; export failure no false download; clear failure preserves rows; clear success reconciles; scope proof.

## 5. Search and command
**Outcome:** locate authorized resources and invoke supported commands.

Confirm indexed domains, ranking, filters, pagination, freshness, permission filtering, command registry and action confirmation. Search scope is enforced server-side. Command availability does not imply permission; destructive commands require confirmation.

Acceptance: authorized results, empty, stale, forbidden, account switch, cancellation, keyboard/IME and confirmation.
