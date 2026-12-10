# 01 — Shared Contracts and Boundaries

**Purpose:** make frontend/backend integration explicit, typed, scoped and reconcilable.

## 1. Boundary
~~~text
React view → domain seam → authenticated API client → observed contract
 → authenticated router → domain service → durable owner
 → authoritative response → view reconciliation
~~~
A component should not scatter endpoint details. A router should not become a second business-logic layer.

## 2. Repository-grounded ApiResult
The current frontend has src/lib/api/result.ts with ApiResult<T> and callApi(). It classifies not_found (404), forbidden (403), unauthorized (401), validation (other 4xx), network and server (5xx). Preserve endpoint-specific semantics; do not create a competing helper.

~~~ts
type ApiResult<T> =
  | { ok: true; value: T }
  | { ok: false; kind: ApiErrorKind; message: string };

async function callApi<T>(operation: () => Promise<T>): Promise<ApiResult<T>> {
  try { return { ok: true, value: await operation() }; }
  catch (error) { return { ok: false, ...classifyApiError(error) }; }
}
~~~

## 3. Domain seam
Current conversation and activity-log modules delegate to the canonical adapter and normalize failures.

~~~ts
export const exampleDomain = {
  list: () => callApi(() => api.example.list()),
  get: (id: string) => callApi(() => api.example.get(id)),
  update: (id: string, patch: ExamplePatch) =>
    callApi(() => api.example.update(id, patch)),
};
~~~

Keep request semantics here and presentation in view/store. Do not duplicate auth, CSRF, cookie or base-URL logic. Empty success differs from failed read. A resolved {ok:false} is not caught by Promise.catch(); inspect the discriminant.

## 4. Contract register
| Field | Required detail |
|---|---|
| Operation | stable domain name |
| Route | observed method/path or service boundary |
| Request/response | confirmed fields, types, limits, defaults |
| Auth/scope | principal, owner, resource scope, admin rules |
| Authorization | allow/deny and existence-leak policy |
| Lifecycle | states and terminal meanings |
| Errors | 401/403/404/409/422/429/5xx |
| Retry/idempotency | safe retry and operation key |
| Persistence | durable owner and read-after-write |
| Flags | required feature flag/default |
| Evidence | source, tests, revision |

## 5. State ownership
Backend: durable records, permissions, versions, jobs, results, audit history, assets/sources.
Frontend: panels, selection, filters, loading, request identity, stream accumulator, policy-bound drafts.
Shared boundary: typed request/response, identity/scope, errors, idempotency, reconciliation and receipt.

A frontend cache represents backend truth; it is not a new truth owner. Clear/scope on logout. Never put private authenticated responses in shared service-worker caches.

## 6. Mutation and reconciliation
~~~ts
const result = await domain.remove(id);
if (!result.ok) { showError(result.message); return; }
await reloadDomain();
~~~
If mutation succeeded but refresh failed, report “change completed; refresh unavailable,” not “mutation failed.” Model mutation and refresh outcomes separately.

## 7. Schema evolution
Prefer additive changes; define unknown enum/block behavior; version persisted content; keep compatibility adapters at one boundary; test old/new/missing/unknown values. Do not claim forward compatibility if unknown data is dropped.

## 8. Stop conditions
Stop when route, owner, auth scope, persistence, destructive semantics, idempotency or lifecycle is unknown. Do not substitute a mock and call it integration.
