# Remaining backend mapping checklist

Use /api/v1 consistently. Existing scaffold paths differ; choose one mapping and update client, mocks and tests together.

| Domain | Required operations | Important constraints |
|---|---|---|
| Sessions | login, session, logout, refresh | HttpOnly cookie, CSRF defense, no browser provider secrets |
| Threads | list/create/read/patch/archive/delete | cursor pagination, workspace ACL, optimistic version |
| Messages | history/edit-branch/regenerate/feedback | immutable history, parent IDs, idempotency |
| Sources | list/read/ask/annotate/collect/refresh | locator provenance, access checks, unavailable states |
| Uploads | authorize/upload/status/delete | MIME validation, size limits, malware scanning, signed URLs |
| Projects | CRUD/members/invites | roles enforced server-side |
| Tasks/decisions | CRUD/status/assign | audit and optimistic concurrency |
| Artifacts | CRUD/versions/export | type-specific validation, safe rendering |
| Shares | create/list/revoke | expiry, access scope, snapshot/live distinction |
| Jobs | start/status/events/cancel/retry | durable queue, approvals, bounded cost |
| Monitors | create/pause/delete/events | schedule/timezone, dedup, crawler policy |
| Memory | inspect/create/edit/delete | explicit opt-in and project scope |
| Integrations | connect/callback/status/disconnect | server OAuth, encrypted token storage, scope display |
| Logs | list/detail/export | filters, cursor, redaction, access controls |
| Privacy | export/retention/delete | durable jobs, deletion status, documented backups |

All errors use a stable code, safe message, requestId and retryable flag. Define 401/403/404/409/413/422/429/5xx behavior. Respect Retry-After. Retries for writes require idempotency keys. Currency, usage and source-quality metadata must come from the server, not fabricated client inference.

Realtime collaboration: authenticated workspace channels; event IDs, version numbers and reconnect resync; presence is ephemeral. Use server-enforced entity authorization, not merely hidden frontend buttons. Start with conflict detection and explicit reload; add CRDT only where concurrent document editing justifies it.
