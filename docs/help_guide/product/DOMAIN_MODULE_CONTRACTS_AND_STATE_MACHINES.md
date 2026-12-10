# Domain Module Contracts and State Machines

This cookbook translates the Grace Plan's workspace map into repeatable domain boundaries. All code is illustrative and must be adapted to the current V5 source and confirmed backend contracts.

## 1. Domain module template

Each domain module should own:
- domain types derived from real backend contracts;
- API mapping and domain-specific error interpretation;
- query keys/cache policy if the existing app uses a query cache;
- mutation lifecycle and authoritative reconciliation;
- domain-specific hooks/selectors;
- focused unit/integration tests.

It should not own:
- authentication policy or authorization decisions;
- a new network client;
- global routing/shell/navigation;
- durable domain state in localStorage;
- another scheduler, queue, worker, event bus or execution runtime;
- rendering implementations duplicated from the shared renderer.

Suggested conceptual shape (not a mandate to restructure folders):

```text
domain/
  types.ts
  api.ts
  errors.ts
  queries.ts
  mutations.ts
  selectors.ts
  components/
  tests/
```

## 2. Contract-first domain adapter

```ts
type DomainError =
  | { kind: "unauthorized" }
  | { kind: "forbidden" }
  | { kind: "not-found" }
  | { kind: "validation"; fields?: Record<string, string> }
  | { kind: "conflict"; message?: string }
  | { kind: "network" }
  | { kind: "server"; status: number };

type Result<T> = { ok: true; value: T } | { ok: false; error: DomainError };

interface Transport {
  get<T>(path: string, signal?: AbortSignal): Promise<T>;
  post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T>;
  patch<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T>;
  delete<T>(path: string, signal?: AbortSignal): Promise<T>;
}

// Use the existing repository adapter. This interface documents the seam only.
```

Do not translate every non-2xx response into “network error.” Preserve meaningful distinctions while avoiding protected-resource detail leaks.

## 3. Read lifecycle

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Loading: request
  Loading --> Ready: valid response
  Loading --> Empty: valid empty response
  Loading --> Forbidden: 403
  Loading --> Unavailable: known disabled contract
  Loading --> Failed: network / server / invalid response
  Ready --> Refreshing: refresh
  Empty --> Refreshing: refresh
  Refreshing --> Ready: success
  Refreshing --> Empty: empty success
  Refreshing --> Ready: failure with prior data
  Failed --> Loading: explicit retry
```

Rules:
- Preserve previously valid data during refresh failure and mark it stale/degraded; do not silently replace it with an empty list.
- A first-load failure must be visible.
- Distinguish an empty successful response from a failed request.
- Abort or ignore stale requests when selected scope changes.
- Deep links must not expose data before authorization completes.

## 4. Mutation lifecycle

```mermaid
stateDiagram-v2
  [*] --> Idle
  Idle --> Validating
  Validating --> Invalid: local validation fails
  Validating --> Confirming: confirmation required
  Validating --> Submitting: no confirmation required
  Confirming --> Submitting: user confirms
  Confirming --> Idle: user cancels
  Submitting --> Reconciling: server accepted/completed
  Submitting --> Failed: request fails
  Reconciling --> Succeeded: authoritative state observed
  Reconciling --> Failed: reconciliation fails
  Failed --> Submitting: safe retry only
```

Never display success before the authoritative operation is known to have succeeded. For queued work, distinguish “accepted/queued” from “completed.”

## 5. Domain-specific lifecycle maps

### 5.1 Conversation

```text
list -> open -> stream/send -> pending message -> saved identity
                        └-> stop / failure / interrupted
saved thread -> refresh -> server representation
delete -> server confirmation -> remove from visible list
                  └-> failure -> preserve or reconcile prior item
```

Invariants:
- Backend owns saved conversations and messages.
- Frontend owns transient composer state and in-flight view state.
- A pending message is adopted when the server identity arrives; do not duplicate it.
- Stale stream events and stale fetches cannot mutate a newer selected conversation.
- Persistence hydration must not merge missing rich blocks in a way that hides a persistence defect.
- A delete failure must not leave the UI falsely claiming the thread was deleted.

### 5.2 Mission/task

```text
draft intent -> validate scope/permissions -> preview -> confirm
     -> existing mission API -> queued -> running -> terminal result
                                            ├-> blocked
                                            ├-> cancelled
                                            └-> failed
```

Use actual backend status values. Do not assume every mission has tasks, every task has an agent, or every result has an artifact. A cancel request is not the same as confirmed cancellation.

### 5.3 Agent/delegation

```text
discover -> capability details -> permission/scope check -> delegate
   -> accepted/queued -> handoff -> observed progress -> result
   -> unavailable / denied / failed
```

Agent configured, connected, healthy, authorized and currently available are separate facts. Never infer one from another.

### 5.4 Source/intake

```text
select -> validate -> upload -> received -> processing -> indexed
                                              └-> failed / partial
```

Show the last confirmed backend stage. Do not present upload completion as indexing completion. Retry must respect content-addressing and backend idempotency.

### 5.5 Research/evidence

```text
question -> run -> source retrieval -> claims -> support checks
                                  -> synthesis -> report/artifact
```

Represent missing evidence, conflicting sources and unchecked claims explicitly. Source provenance and factual claim support are distinct checks.

### 5.6 Artifact editing

```text
open version -> edit draft -> validate -> save request
                               -> saved new version / conflict / failure
compare versions -> export supported format
```

Preserve user edits on failure. Conflict resolution must not silently overwrite a newer server version. Distinguish generated content, user edits and derived/exported versions.

## 6. Cache and scope isolation

If the existing app uses a query cache, use its existing account/scope key conventions. If it does not, do not add a cache framework solely because this example shows one.

A conceptual key shape:

```ts
type Scope = { accountId: string; projectId?: string };
const key = (scope: Scope, domain: string, resource?: string) =>
  ["rama", scope.accountId, scope.projectId ?? "account", domain, resource ?? "list"] as const;
```

Required tests:
- account A data never appears in account B;
- project-scoped data never leaks into account-level or other-project views;
- logout/account switch clears private in-memory data;
- stale requests from old scope cannot commit after scope change;
- private authenticated responses are not stored in shared service-worker caches.

## 7. API contract register template

```yaml
- id: conversations.list
  owner: backend-domain-owner-to-confirm
  method: GET
  path: /observed/path
  status: unknown # confirmed | partial | flagged | absent | unknown
  auth:
    principal_scope: to-confirm
    authorization: to-confirm
  request_schema: to-confirm
  response_schema: to-confirm
  lifecycle: synchronous # or queued | streamed | persisted
  idempotency: safe-read
  errors:
    - status: 401
      meaning: unauthenticated
    - status: 403
      meaning: forbidden
  evidence:
    source_files: []
    tests: []
    inspected_at: null
  notes: "Do not copy this placeholder into the live register without source inspection."
```

A contract register should contain real evidence paths, not speculative endpoint lists.

## 8. Conversation boundary regression cases

The following focused tests are mandatory for any change to conversation list/open/delete boundaries:
- successful list populates authoritative summaries;
- first-load failure is visible and retryable;
- refresh failure preserves prior list and communicates stale state;
- inaccessible deep link recovers without leaking title/content;
- transient open failure does not create a phantom active thread;
- stale open response cannot override newer navigation;
- successful delete removes the item after server confirmation;
- failed delete preserves or restores the item;
- active-thread deletion updates URL and selection safely;
- stream/send/adoption/epoch/rAF behavior remains unchanged.

This list extends the existing RG-I.1 review findings; it does not authorize work beyond the active corrective prompt.

## 9. Error-to-UX mapping

| Error | Read behavior | Mutation behavior |
|---|---|---|
| 401 | session recovery; no private data shown | do not retry blindly; restore auth |
| 403 | access-denied state, no protected detail | no optimistic success |
| 404 | unavailable/not-found recovery | reconcile list/detail; no phantom delete |
| 409 | show conflict and current version if safe | preserve draft; require resolution |
| 422 | field-level validation where contract provides it | preserve input and show actionable errors |
| 429 | respect real retry-after if provided | no rapid automatic retry |
| network | preserve stale data/draft; explicit retry | preserve prior state; retry only if safe |
| 5xx | honest service error | no false success; reconcile if outcome uncertain |

## 10. Review questions

Before accepting a domain module, ask:
1. Is there exactly one backend owner for durable state?
2. Is the API contract confirmed rather than guessed?
3. Are authorization and resource scope enforced by the backend?
4. Does the module preserve distinctions among empty, unavailable, forbidden and failed?
5. Are mutations reconciled with authoritative server state?
6. Can stale async work overwrite newer scope/navigation?
7. Does the UI preserve user input after recoverable failure?
8. Are there focused tests for the exact failure modes?
9. Did this introduce duplicate state, client, runtime or scheduler infrastructure?
10. Is the module integrated through the existing shell and shared components?
