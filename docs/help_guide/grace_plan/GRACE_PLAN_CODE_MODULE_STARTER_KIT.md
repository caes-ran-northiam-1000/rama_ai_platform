# Grace Plan Code Module Starter Kit

**Important:** these are conceptual patterns, not copy-paste production modules. They intentionally avoid assuming TanStack Query, Zod, a new router, a new store or any unverified backend endpoint. Reuse the existing Rama implementations and pinned dependencies.

## 1. Domain boundary

```ts
export type Result<T, E> =
  | { ok: true; data: T }
  | { ok: false; error: E };

export type DomainError =
  | { kind: "unauthorized" }
  | { kind: "forbidden" }
  | { kind: "not-found" }
  | { kind: "validation"; fields?: Record<string, string> }
  | { kind: "conflict" }
  | { kind: "network" }
  | { kind: "server"; status?: number };

export interface ConversationSummary {
  id: string;
  title: string;
  updatedAt?: string;
}

// The implementation must call the repository's existing API adapter.
export interface ConversationPort {
  list(signal?: AbortSignal): Promise<Result<ConversationSummary[], DomainError>>;
  get(id: string, signal?: AbortSignal): Promise<Result<unknown, DomainError>>;
  delete(id: string): Promise<Result<{ id: string }, DomainError>>;
}
```

## 2. Request sequence guard

```ts
export function createLatestRequestGuard() {
  let sequence = 0;
  return {
    begin() { sequence += 1; return sequence; },
    isCurrent(id: number) { return id === sequence; },
    invalidate() { sequence += 1; },
  };
}
```

Use only where a component/store does not already have an established request/epoch guard. A new guard must not compete with the stream lifecycle epoch.

## 3. Safe list reconciliation

```ts
type ReadState<T> =
  | { kind: "loading" }
  | { kind: "ready"; data: T; refreshing: boolean }
  | { kind: "empty" }
  | { kind: "unavailable"; reason?: string }
  | { kind: "forbidden" }
  | { kind: "error"; message: string; retryable: boolean };

function reconcileList<T>(previous: T[] | undefined, result: Result<T[], DomainError>): ReadState<T[]> {
  if (result.ok) return result.data.length
    ? { kind: "ready", data: result.data, refreshing: false }
    : { kind: "empty" };

  if (result.error.kind === "forbidden") return { kind: "forbidden" };
  if (previous) return { kind: "ready", data: previous, refreshing: false };
  return {
    kind: "error",
    message: "The list could not be loaded.",
    retryable: result.error.kind === "network" || result.error.kind === "server",
  };
}
```

The real UI should also communicate that retained data may be stale after refresh failure. Do not use a prior list to bypass authorization; if scope/identity changed, clear old data before rendering.

## 4. Mutation reconciliation

```ts
async function deleteAfterConfirmation<T extends { id: string }>(
  id: string,
  removeOnServer: (id: string) => Promise<Result<{ id: string }, DomainError>>,
  refresh: () => Promise<Result<T[], DomainError>>,
): Promise<Result<{ id: string }, DomainError>> {
  const removed = await removeOnServer(id);
  if (!removed.ok) return removed; // preserve visible item until authoritative success
  const reconciled = await refresh();
  if (!reconciled.ok) {
    // The delete may have succeeded; report "completed, refresh unavailable"
    // and retain a reconciliation-needed state rather than claiming failure.
    return { ok: true, data: removed.data };
  }
  return removed;
}
```

This example is intentionally conservative. Adapt to the domain's actual delete semantics, idempotency and authoritative response. A successful DELETE followed by failed list refresh is not equivalent to a failed DELETE.

## 5. Capability presentation

```tsx
function CapabilityNotice({ state }: { state: CapabilityState }) {
  switch (state.kind) {
    case "available": return null;
    case "preview": return <p role="note">Preview only: {state.reason}</p>;
    case "degraded": return <p role="status">Limited availability: {state.reason}</p>;
    case "unavailable": return <p role="status">{state.reason ?? "Temporarily unavailable."}</p>;
    case "unsupported": return <p role="note">{state.reason}</p>;
    case "forbidden": return <p role="alert">You do not have access to this capability.</p>;
    case "unknown": return <p role="status">Availability has not been confirmed.</p>;
  }
}
```

## 6. Renderer registry lookup

```ts
const renderers = new Map<string, RendererEntry>();

export function registerRenderer(type: string, entry: RendererEntry) {
  if (renderers.has(type)) throw new Error(`Duplicate renderer: ${type}`);
  renderers.set(type, entry);
}
export function findRenderer(type: string) {
  return renderers.get(type);
}
```

Registration happens in one controlled module. Never evaluate module paths, callbacks or HTML from untrusted block payloads.

## 7. User-facing action lifecycle

```ts
type ActionPhase =
  | "draft"
  | "preview"
  | "awaiting-confirmation"
  | "submitting"
  | "accepted"
  | "completed"
  | "failed"
  | "cancelled"
  | "undo-available"
  | "undo-expired";

interface ActionReceipt {
  actionId: string;
  phase: ActionPhase;
  summary: string;
  completedAt?: string;
  undoAvailable: boolean; // only from authoritative backend response
}
```

Flow:
1. Build intent from explicit user action.
2. Ask the backend to validate/preview if that contract exists.
3. Show target, effects, scope, permission and reversibility.
4. Require explicit confirmation for consequential operations.
5. Execute once with safe idempotency semantics.
6. Reconcile authoritative result and show receipt.
7. Offer undo only if the backend supplies a real undo capability/token/window.

## 8. Streaming invariants

- One operation identity per generation.
- Stale events cannot mutate a newer operation or conversation.
- Duplicate events are ignored only when identity/order contract permits.
- A detected event gap is not silently treated as complete.
- Terminal state is sticky.
- Pending-to-saved adoption preserves message and block identity.
- Persistence hydration replaces authoritative terminal content; it must not conceal missing persisted blocks by merging local leftovers.
- Resume is a separate contract; do not re-POST a send request to resume.

## 9. Accessibility-first control recipe

```tsx
function AsyncActionButton({
  label, pending, disabled, onActivate,
}: {
  label: string;
  pending: boolean;
  disabled?: boolean;
  onActivate: () => void;
}) {
  return (
    <button type="button" disabled={disabled || pending} onClick={onActivate}>
      {pending ? "Working…" : label}
      <span className="sr-only" role="status" aria-live="polite">
        {pending ? "Action in progress" : ""}
      </span>
    </button>
  );
}
```

Real implementation should follow the existing design system and avoid redundant live announcements on every streamed token.

## 10. IME-safe composer rule

A send-on-Enter handler must ignore composition events. The exact event implementation must be verified in the current composer:

```ts
function shouldSendOnEnter(event: {
  key: string;
  shiftKey: boolean;
  isComposing?: boolean;
}): boolean {
  return event.key === "Enter" && !event.shiftKey && !event.isComposing;
}
```

## 11. Testing contract template

```ts
describe("domain operation", () => {
  it("renders the authoritative success result", async () => {});
  it("distinguishes empty from failed", async () => {});
  it("preserves prior state on recoverable refresh failure", async () => {});
  it("does not leak data across account or scope changes", async () => {});
  it("does not commit stale request results", async () => {});
  it("does not claim mutation success before confirmation", async () => {});
});
```

## 12. Adaptation rules

- Verify package versions and installed dependencies before importing libraries.
- Use existing project naming, routing, state and API conventions.
- Keep snippets small and focused; do not paste an entire proposed repository tree.
- Confirm exact backend response fields and error semantics.
- Add a focused test for the failure mode the module is meant to prevent.
- Ask MA before changing architecture, adding a new shared runtime or broadening the active package.
