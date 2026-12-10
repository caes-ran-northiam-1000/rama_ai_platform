# Grace Plan Refinement — Execution Gates, Capability Truth and Product Coherence

**Role:** companion architecture and delivery clarification for `docs/grace_plan.md`  
**Authority:** the Grace Plan defines destination and sequence; the active Master Build Prompt alone authorizes implementation.  
**Status:** design guidance; validate every contract against the live repository before use.

## 1. What this refinement adds

The Grace Plan already defines Render / Trust / Act, RG-I, RG-R1–R8, FE-00–FE-09 and continuous RG-Q. This resource makes the transitions between those tracks explicit:

1. A capability is not ready merely because a page or component exists.
2. A workspace is not complete merely because its happy path works.
3. A renderer is not complete merely because it can display a sample.
4. A mutation is not complete merely because the button returns without throwing.
5. A release is not complete merely because the build passes.
6. A future feature is not authorized merely because its design is documented.

The product should be built as a collection of user-visible vertical slices over shared domain, rendering, trust and interaction foundations.

## 2. Capability truth model

Keep these dimensions separate. Do not compress them into a single boolean such as `enabled`.

| Dimension | States | Meaning |
|---|---|---|
| Product exposure | hidden, preview, generally exposed | Whether the UI should present the capability |
| Contract readiness | unknown, confirmed, partial, absent | Whether the required backend contract is actually established |
| Authorization | unknown, allowed, denied | Whether this principal may perform/read the operation |
| Runtime readiness | unknown, ready, degraded, unavailable | Whether the required service/runtime is usable now |
| Interaction mode | create, read-write, read-only, preview-only, unsupported | What the user can actually do |
| Evidence | untested, reported, verified, accepted, blocked | What has been proven and by whom |

A capability is actionable only when the product exposure, contract, authorization and runtime dimensions all permit it. The backend remains authoritative for authorization and execution.

Recommended presentation vocabulary:
- **Available** — the required contract and current capability checks permit the action.
- **Read-only** — real data is available, but mutation is not supported or authorized.
- **Preview** — explicitly limited preview; never imply persistence or execution.
- **Degraded** — a real dependency is impaired; preserve useful unaffected behavior.
- **Unavailable** — temporarily not usable; explain the known reason when safe.
- **Not supported** — no implementation/contract exists.
- **Access denied** — authorization denied; do not leak protected resource details.
- **Unknown** — readiness has not been established. Do not infer availability.

Illustrative UI model (not an existing Rama API):

```ts
export type CapabilityState =
  | { kind: "available"; mode: "read-write" | "read-only" }
  | { kind: "preview"; reason: string }
  | { kind: "degraded"; reason: string; fallback?: "read-only" | "text" }
  | { kind: "unavailable"; reason?: string; retryable: boolean }
  | { kind: "unsupported"; reason: string }
  | { kind: "forbidden" }
  | { kind: "unknown" };

export function canMutate(s: CapabilityState): boolean {
  return s.kind === "available" && s.mode === "read-write";
}
```

This is a frontend presentation type, not an authorization token. The server must re-check permissions on every protected operation.

## 3. Contract-readiness gate

Before implementing a workspace feature, record:

| Field | Required question |
|---|---|
| User outcome | What does the user intend to accomplish? |
| Existing owner | Which current backend service/domain owns the truth? |
| Route and operation | Which observed endpoint/method or existing service call supports it? |
| Schema | Which request/response fields are confirmed from source/OpenAPI? |
| Scope | Which account, project, conversation or resource scope applies? |
| Authorization | How does the backend enforce access? |
| Lifecycle | Is the operation synchronous, queued, streamed or persisted? |
| Failure semantics | What do 401/403/404/409/422/429/5xx mean in this actual contract? |
| Idempotency | Can a retry duplicate work or external effects? |
| Read-after-write | How does the UI learn the authoritative result? |
| Deletion/retention | What is the real deletion and cleanup behavior? |
| Evidence | Which focused test and browser journey prove it? |

Contract statuses:
- **Confirmed:** inspected in backend source/OpenAPI and exercised or contract-tested.
- **Reported:** present in a delivery report but not independently inspected.
- **Partial:** some operations/fields exist; list missing pieces explicitly.
- **Flagged:** exists but is disabled by configuration or rollout.
- **Absent:** no backend owner/contract found after bounded source inspection.
- **Unknown:** not yet investigated.

Do not turn an absent or flagged contract into frontend-only persistence. Record the dependency and keep the workspace honest.

## 4. A workspace readiness ladder

A workspace advances through evidence-backed levels. These are readiness levels, not new work-package identifiers.

- **L0 — Mapped:** user journeys, route, existing backend owner and state ownership inventoried.
- **L1 — Contracted:** actual request/response, authorization, lifecycle and error semantics documented.
- **L2 — Readable:** real authorized data loads with loading, empty, partial, forbidden, unavailable and error states.
- **L3 — Operable:** supported mutations have validation, pending state, duplicate-submit protection and authoritative reconciliation.
- **L4 — Inspectable:** provenance, status history, evidence, permissions and limitations are visible where relevant.
- **L5 — Integrated:** workspace works through shared navigation, search, command registry, rendering and responsive behavior.
- **L6 — Accepted:** focused backend/browser, accessibility, security and performance evidence meets the package's acceptance gate.

A feature can legitimately remain at L2/read-only while another backend contract is blocked. Do not call it fully delivered.

## 5. Shared workspace anatomy

Every substantial workspace should reuse the same conceptual regions, while allowing its domain to determine the exact layout:

1. **Orientation:** title, scope/breadcrumb, concise purpose and current readiness.
2. **Primary action:** one dominant, genuinely supported next step.
3. **Navigation/context:** filters, tabs or scoped navigation only where useful.
4. **Main work area:** domain-specific list, conversation, canvas, table or editor.
5. **Inspector:** details, provenance, permissions, status and activity; avoid enabling the global right panel until its contract is ready.
6. **Feedback:** explicit loading, empty, partial, degraded, forbidden, error and success states.
7. **Responsive adaptation:** preserve the primary task on narrow screens; move secondary detail into sheets or stacked sections.

Do not force every workspace to display every region simultaneously. The anatomy is a design checklist, not a mandatory seven-column UI.

## 6. Interaction state contract

For each operation, model the lifecycle rather than sprinkling booleans through components.

```ts
type OperationState<T> =
  | { status: "idle" }
  | { status: "validating" }
  | { status: "submitting"; requestId: string }
  | { status: "reconciling"; requestId: string }
  | { status: "succeeded"; value: T }
  | { status: "failed"; error: DomainError; recoverable: boolean };

type DomainError =
  | { kind: "unauthorized" }
  | { kind: "forbidden" }
  | { kind: "not-found" }
  | { kind: "conflict"; detail?: string }
  | { kind: "validation"; fields?: Record<string, string> }
  | { kind: "rate-limited"; retryAfterMs?: number }
  | { kind: "network" }
  | { kind: "server"; status?: number };
```

Rules:
- Keep the authoritative server representation separate from optimistic/transient UI state.
- Optimistic updates are allowed only when rollback/reconciliation is reliable and the action is safe to speculate.
- For destructive or consequential operations, prefer pending confirmation and authoritative completion over optimistic disappearance.
- Every request tied to navigation or selected scope must reject stale completion.
- Retries must be explicit and safe; never retry non-idempotent actions blindly.
- Preserve user input on recoverable failure.

## 7. Domain module boundary pattern

The module owns domain-specific API mapping and error semantics, not global navigation or arbitrary UI state.

```ts
// Illustrative shape — adapt to the current API adapter and real response contracts.
export interface DomainResult<T> {
  ok: true;
  value: T;
  revision?: string;
}
export interface DomainFailure {
  ok: false;
  kind: "unauthorized" | "forbidden" | "not-found" |
        "validation" | "conflict" | "network" | "server";
  message: string;
  retryable: boolean;
}
export type Result<T> = DomainResult<T> | DomainFailure;

export interface ConversationDomain {
  list(signal?: AbortSignal): Promise<Result<ConversationSummary[]>>;
  get(id: string, signal?: AbortSignal): Promise<Result<Conversation>>;
  remove(id: string): Promise<Result<{ id: string }>>;
}
```

The exact transport, error parser, CSRF handling and cache mechanism must reuse the repository's established implementation. Do not add a second API client or a query library because a sample uses one.

## 8. User journey acceptance matrix

Every FE package should identify its critical journeys and fill this matrix for the changed surface:

| Journey | Success | Empty | Partial | Unavailable | Forbidden | Error | Reload/deep link |
|---|---:|---:|---:|---:|---:|---:|---:|
| Discover/list | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Open/detail | ✓ | n/a | ✓ | ✓ | ✓ | ✓ | ✓ |
| Create/update | ✓ | n/a | n/a | ✓ | ✓ | ✓ | n/a |
| Cancel/delete | ✓ | n/a | n/a | ✓ | ✓ | ✓ | n/a |
| Inspect/export | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

Use n/a only when the state truly cannot apply. A test must prove the actual domain behavior, not merely that a generic toast appeared.

## 9. Dependency-aware parallelism

Parallelize discovery and independent artifacts, not competing source edits or overlapping implementation authority.

Good parallel preparation:
- map actual backend contracts for separate domains;
- inventory existing UI components and journeys;
- assemble safe golden fixtures;
- research library APIs without installing them;
- draft accessibility and threat-case checklists.

Do not parallelize:
- multiple agents editing the same AppStore/domain boundary;
- independent competing render registries;
- a second API/cache/state architecture;
- implementation of downstream packages before their required contracts are known;
- work that bypasses the single active Master Build Prompt.

## 10. Metrics: define before targets

Use explicit event boundaries and denominators:
- time to first useful text: user send accepted → first meaningful text node painted;
- time to first useful block: send accepted → first validated non-text block painted;
- stable completion: send accepted → terminal state and layout settled;
- mutation success: accepted mutation → authoritative state visible;
- recovery rate: failed operations successfully retried/reconciled ÷ eligible failed operations;
- renderer failure rate: failed validated render attempts ÷ attempted renders, by block type/version;
- task completion: user journey reaches defined outcome ÷ started eligible journeys.

Do not set arbitrary numerical budgets until baseline device, dataset, browser, network and measurement procedure are recorded.

## 11. Additional product safeguards

- Search results must be authorization-filtered server-side; client filtering is not security.
- A command palette is a view over a shared command registry, not a second action system.
- Keyboard shortcuts must respect focused text inputs, IME composition and accessibility settings.
- Draft recovery must define scope, expiry, conflict handling and deletion behavior; never store credentials or private API responses in shared browser caches.
- Offline mode must distinguish cached public shell from private data and queued actions. Do not silently queue consequential actions.
- PWA update prompts must not discard unsaved work; use a deliberate reload/update boundary.
- Exports must preserve source attribution and clearly mark unsupported conversions.
- User-visible action receipts should state what actually happened, which resource changed and whether undo is truly supported.
- Telemetry must be allow-listed, redacted and retention-governed; never log full prompts, private documents or credentials by default.

## 12. Source-validation checklist

Before copying any code from either uploaded code library:
1. Confirm the current file path and owning module.
2. Inspect installed dependency versions and public API.
3. Confirm the backend contract from current source/OpenAPI.
4. Confirm existing auth/CSRF, query/cache and error conventions.
5. Confirm the current stream lifecycle and accepted RG-D.2.8 behavior.
6. Adapt to the canonical V5 app; do not recreate a proposed folder tree blindly.
7. Add a focused test before broad adoption.
8. Record the decision if it changes an architectural boundary.

**Non-goal:** this resource does not prescribe a wholesale rewrite, new API surface, new runtime, new state library or new backend scheduler.
