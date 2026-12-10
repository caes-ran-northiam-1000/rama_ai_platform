# Engineering Code Patterns — Reference Shelf

All snippets are teaching patterns, not drop-in patches. Verify current source, package versions, API schema, security policy and style before use. Prefer existing project utilities over adding abstractions.

## 1. Capability state as independent axes

```ts
type Availability = "available" | "preview_only" | "read_only" | "unavailable" | "unsupported";
type Authorization = "permitted" | "forbidden" | "scope_mismatch" | "unknown";
type Runtime = "ready" | "starting" | "degraded" | "offline" | "failed" | "unknown";

type CapabilityState = {
  availability: Availability;
  authorization: Authorization;
  runtime: Runtime;
  reason?: string;
};
```

Do not collapse these into `enabled: boolean`. UI visibility is not authorization.

## 2. Exhaustive UI state model

```ts
type ResourceState<T> =
  | { status: "loading" }
  | { status: "empty" }
  | { status: "success"; data: T }
  | { status: "partial"; data: T; warning: string }
  | { status: "forbidden" }
  | { status: "unavailable"; reason: string }
  | { status: "error"; retryable: boolean; message: string };
```

Map actual API errors and lifecycle values to this presentation model. Do not use a local "success" state before server confirmation.

## 3. Safe mutation sequence

```ts
async function performAction() {
  // 1. Validate current selected resource and user intent.
  // 2. Request preview if the backend supports dry-run.
  // 3. Present exact effect and required permission.
  // 4. Require explicit confirmation for consequential action.
  // 5. Submit through the shared authenticated client.
  // 6. Reconcile from authoritative response/refetch.
  // 7. Record a safe action receipt.
}
```

No direct fetch bypass of the shared auth/CSRF layer. Re-authorize on the backend at execution.

## 4. Abortable request lifecycle

```ts
const controller = new AbortController();
try {
  const response = await fetch(url, { signal: controller.signal, credentials: "same-origin" });
  // Validate status, content type, CSRF and response schema using the existing client.
} finally {
  // Abort on unmount, account change or superseding request.
}
```

Do not keep stale private requests alive after logout/account switch.

## 5. Safe parsing boundary

```ts
function parseUnknown<T>(
  raw: unknown,
  isExpected: (value: unknown) => value is T,
): T | null {
  return isExpected(raw) ? raw : null;
}
```

Use a maintained schema decoder when available. Type assertions alone are not validation.

## 6. Error boundary scope

Place an error boundary around the smallest independently recoverable unit (usually one rich block or workspace panel), not around every text node and not only around the entire application. Preserve neighboring valid content.

## 7. Idempotent stream handling

```ts
type EventEnvelope = { operationId: string; eventId?: string; sequence?: number };
function belongsToOperation(current: string | null, event: EventEnvelope) {
  return current !== null && current === event.operationId;
}
```

Use server event IDs/sequence only if the real stream protocol supplies them. Client epoch guards reject stale callbacks but do not implement replay.

## 8. Privacy-safe diagnostic event

```ts
type Diagnostic = {
  category: "api" | "stream" | "renderer" | "asset" | "auth";
  code: string;
  requestId?: string;
  durationMs?: number;
  // Never include prompt, document body, token, raw asset or secret.
};
```

Telemetry policy, retention and access controls must be defined by the actual system.

## 9. Test naming recipe

Prefer behavior-oriented tests:
- `route_refresh_restores_explicit_url`
- `account_switch_clears_private_cache`
- `unknown_block_preserves_neighboring_text`
- `stale_stream_event_cannot_mutate_current_thread`
- `principal_b_cannot_read_principal_a_asset`
- `citation_opens_the_source_it_claims_to_reference`
- `cancelled_mission_is_not_rendered_as_success`

Test the user-visible invariant, not private implementation details unless a pure helper contract is the target.
