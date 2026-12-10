# Contract Discovery and API Integration

## Prime directive
Backend is the source of truth for durable state, authorization, workflow progression and capability availability. Frontend must consume real contracts, not create parallel domain state.

## Discovery workflow
1. Search router, service, model, tests and existing frontend adapter.
2. Inspect OpenAPI/request-response models.
3. Trace auth dependencies, resource ownership and scope.
4. Trace persistence and lifecycle transitions.
5. Inspect feature flags, environment and runtime dependencies.
6. Exercise focused real FastAPI requests where practical.
7. Record exact route/schema/source/tests in the contract register.

A route declaration alone does not prove capability; follow route -> service -> persistence -> authorization -> tests.

## Contract status
Enabled / Read-only / Flagged / Partial / Missing / Blocked / Unknown. Unknown must never be presented as available.

For each contract record method/path, purpose, request/response, auth/CSRF, ownership, error semantics, pagination, idempotency, limits, lifecycle, flags and evidence.

## Frontend integration rules
- Reuse existing API client/auth/CSRF conventions.
- Query/cache keys must include account/scope where relevant.
- Clear private caches on logout/account switch.
- Never cache private authenticated responses in service-worker caches.
- Abort stale requests on identity/resource changes.
- Optimistic updates only with safe reconciliation semantics.
- Do not put secrets/private content in URLs, logs or telemetry.

Conceptual error/capability shape (adapt to actual source):
```ts
type Availability =
 | { state: "available" }
 | { state: "read_only"; reason: string }
 | { state: "unavailable"; reason: string }
 | { state: "forbidden" }
 | { state: "error"; requestId?: string };
```

## UI states
Distinguish loading, empty, partial, unavailable, forbidden, not found, validation, conflict, rate-limited, offline and server error. Retry only when safe and supported. Do not expose another user's resource existence if backend intentionally uses 404 concealment.

## Current known constraints
- Reuse existing mission progression; no second scheduler.
- Provider-backed chat is blocked pending credentials; echo is infrastructure-only.
- Positive shared asset access is blocked pending real ACL contract.
- Asset `/meta` currently has no `content_hash`; do not invent it.
