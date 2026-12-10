# RG-I — Domain Boundaries, API and State Ownership Recipes

**Scope:** preparation for RG-I slices after canonical composition. Not an implementation authorization.

## 1. Domain extraction recipe

Extract one boundary only after mapping:
- all writers and readers;
- React providers/hooks/components using the state;
- API routes and backend service owner;
- durable entity and database/persistence owner;
- identity, project/workspace and tenant scope;
- tests, fixtures, feature flags and telemetry.

Suggested domain seams from Grace Plan: chat; missions/tasks; agents; intake/library; research/evidence; knowledge/context/notes; compute; engineering; studio/artifacts; activity; account/admin.

Do not split by file size alone. Split when a domain has a coherent owner, lifecycle, contract and test boundary.

### Safe extraction sequence
1. Add characterization tests for current behavior.
2. Define a typed domain interface around existing behavior.
3. Move pure selectors/mappers first.
4. Move API access into the domain adapter.
5. Move transient UI state behind a focused hook/provider only when needed.
6. Preserve compatibility exports while consumers migrate.
7. Search all imports/references before deleting old paths.
8. Verify auth/account switching, reload and streaming.
9. Remove compatibility code only after proof.

Avoid a giant AppStore rewrite. Keep the app buildable after each extraction.

## 2. Contract discovery worksheet

For every operation record:

| Field | Questions |
|---|---|
| Owner | Which router, service and durable store own it? |
| Operation | Read/list/create/update/cancel/delete/stream/export? |
| Route | Exact method and path from current source/OpenAPI |
| Request | Required/optional fields, validation, size limits |
| Response | Schema, nullability, pagination, version |
| Auth | Session, CSRF, role, scope, resource ownership |
| Lifecycle | Valid states and terminal conditions |
| Errors | 401/403/404/409/422/429/5xx semantics |
| Idempotency | Is retry safe? Idempotency key? |
| Flags | Runtime/config/feature gate |
| Freshness | Poll/stream/manual refresh and staleness |
| Tests | Existing contract and auth tests |
| Gaps | Missing contract, credentials or service |

Never infer an endpoint from a UI label. Inspect router, schema, service, tests and API docs.

## 3. Typed API boundary pattern

Illustrative only; adapt names and error model to the existing client:

```ts
type ApiResult<T> =
  | { ok: true; data: T; requestId?: string }
  | { ok: false; kind: "unauthenticated" | "forbidden" | "not_found" |
      "conflict" | "validation" | "rate_limited" | "unavailable" | "unknown";
      message: string; requestId?: string };

async function readJson<T>(
  input: RequestInfo,
  init?: RequestInit,
): Promise<ApiResult<T>> {
  const response = await fetch(input, {
    credentials: "same-origin",
    ...init,
    headers: {
      Accept: "application/json",
      ...init?.headers,
    },
  });

  if (response.status === 401) return { ok: false, kind: "unauthenticated", message: "Sign in required" };
  if (response.status === 403) return { ok: false, kind: "forbidden", message: "Access denied" };
  if (response.status === 404) return { ok: false, kind: "not_found", message: "Not found" };
  if (response.status === 409) return { ok: false, kind: "conflict", message: "State changed; refresh" };
  if (!response.ok) return { ok: false, kind: "unavailable", message: "Request failed" };

  return { ok: true, data: await response.json() as T };
}
```

This snippet omits CSRF, schema validation, abort handling, content-type checks and the repository's existing client conventions. It is a teaching pattern, not drop-in code. Do not replace the established shared auth/CSRF client.

## 4. Runtime validation at trust boundaries

TypeScript types do not validate network JSON. Validate unknown data before it reaches domain state.

```ts
type Decoder<T> = (value: unknown) =>
  | { success: true; value: T }
  | { success: false; reason: string };

function decodeResponse<T>(raw: unknown, decoder: Decoder<T>): T {
  const result = decoder(raw);
  if (!result.success) throw new Error("Invalid server response");
  return result.value;
}
```

Use the schema library already present if suitable; do not add a dependency without checking package, maintenance, bundle and license implications. Never log full invalid payloads if they may contain private content.

## 5. Query/cache ownership

If the app has an established query library, use it consistently. Otherwise decide deliberately in an RG-I assignment. Stable query keys must include all authorization-relevant scope dimensions:

```ts
const keys = {
  missionList: (accountId: string, projectId?: string) =>
    ["missions", accountId, projectId ?? "all"] as const,
  mission: (accountId: string, missionId: string) =>
    ["missions", accountId, "detail", missionId] as const,
};
```

On logout/account switch:
- abort in-flight requests;
- clear account-scoped query cache and in-memory stores;
- clear selected resource IDs and pending private UI state;
- do not retain private authenticated responses in service-worker/shared caches;
- verify that browser back/forward cannot reveal previous-account content.

Do not put credentials or secrets in query keys or URLs.

## 6. Mutations and idempotency

For a consequential mutation:
1. verify current principal and resource scope server-side;
2. validate request and current lifecycle;
3. use idempotency where duplicate submission is possible and supported;
4. return authoritative resulting state/receipt;
5. invalidate/refetch the correct scoped queries;
6. expose retry only when operation semantics make retry safe.

A disabled button is UX, not security. Confirmation is UX, not authorization.

## 7. Polling and streaming

Poll only while a real nonterminal backend state exists. Stop on terminal status, unmount, account change or abort. Use bounded backoff and a maximum wait policy. Prefer a stream only when the backend contract defines event identity, ordering, terminal semantics and authorization.

Never invent status enums. Map the actual backend states to a display model without changing their meaning.

## 8. Scope leak test recipe

Use two authenticated principals (and, where applicable, two projects/scopes):
- Principal A creates/owns a private record.
- Principal B is authenticated and identity-checked.
- B requests list/detail/asset/export/action against A's record.
- Assert the documented denial or not-found behavior.
- Verify B receives no title, count, metadata, asset bytes or side-channel detail.
- Switch browser account and ensure client caches/selected IDs are cleared.

Retain negative authorization tests permanently. Positive sharing tests require a real ACL contract.

## 9. Readiness gate for each domain

Do not begin a domain UI slice until:
- backend owner and durable entity are identified;
- actual API schema and auth/scope are known;
- lifecycle and errors are documented;
- missing flags/credentials are classified;
- one real read path and, if in scope, one real mutation path are testable;
- empty/partial/forbidden/unavailable states can be represented.

Missing contract means unavailable/read-only with a dependency record—not local fake persistence.
