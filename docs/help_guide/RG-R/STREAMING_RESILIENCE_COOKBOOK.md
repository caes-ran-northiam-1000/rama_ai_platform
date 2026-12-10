# RG-R R3–R4 — Streaming and Resilience Cookbook

## 1. Stream model

Streaming correctness is a protocol property, not just a React rendering detail. First document the actual backend event names, IDs, ordering, terminal events, reconnect behavior and auth semantics. Do not invent events.

A conceptual state machine:

```text
idle
  → connecting
  → streaming
  → completed
       ↘ cancelled
       ↘ interrupted
       ↘ failed
```

Only map backend events that really exist. Keep transport state separate from mission/task lifecycle and from block-render state.

## 2. Event handling recipe

For each event:
1. Validate event envelope and operation/thread identity.
2. Reject stale stream epoch or mismatched operation.
3. Deduplicate only using stable backend event identity, if provided.
4. Apply delta to the correct stable block/message ID.
5. Preserve ordering and already-completed rich content.
6. Keep text visible during renderer failure.
7. Process terminal semantics exactly once.
8. Persist/adopt the final message without replacing richer state with an empty snapshot.

Conceptual reducer:

```ts
type StreamState<T> = {
  operationId: string | null;
  epoch: number;
  status: "idle" | "streaming" | "completed" | "cancelled" | "interrupted" | "failed";
  value: T;
};

function isCurrentEvent<T>(
  state: StreamState<T>,
  event: { operationId: string; epoch: number },
): boolean {
  return state.operationId === event.operationId && state.epoch === event.epoch;
}
```

The epoch here is a client-side stale-event guard, not a substitute for server event IDs or replay.

## 3. Lifecycle invariants

- One active operation identity per stream.
- Thread switch invalidates stale callbacks.
- Stop/regenerate cannot accept old operation deltas.
- Pending message adoption preserves blocks, citations and thread identity.
- Completion does not overwrite accumulated blocks with a partial/empty terminal payload.
- Reload reconstructs the same persisted content as the completed stream.
- Repeated terminal events are idempotent.
- Cancellation is not success.
- Connection loss is not success.
- A retry starts a new operation unless backend contract explicitly resumes.

## 4. Streaming equivalence tests

For the same logical answer compare:
- one-shot persisted response;
- streamed partial sequence;
- streamed sequence with chunk boundaries shifted;
- replay after reload;
- thread switch during stream;
- stop/regenerate;
- duplicate/stale event;
- malformed block event;
- asset request delayed or denied.

Assert semantic equality of final content, block IDs/order, citations and provenance—not byte-for-byte transient UI snapshots.

## 5. UX and metrics

Measure separately:
- request start → first useful text;
- request start → first useful rich block;
- first event → stable completion;
- reconnect/interruption frequency;
- renderer failure rate;
- time spent in nonterminal states.

Define device, network, sample size, percentile and timestamp boundary. Do not claim a metric based on browser paint if measurement starts at backend receipt.

Autoscroll only while the user remains near the bottom; do not wrest control from a reader scrolling older content. Reserve image/chart geometry to reduce layout shift.

## 6. R4 graceful degradation

Failure classes:
- transport failure;
- invalid/unknown block;
- renderer exception;
- missing/denied asset;
- unsupported document;
- timeout/interruption;
- backend unavailable.

For each class define:
- what content remains visible;
- whether retry is safe;
- user-facing message;
- whether a recovery action exists;
- privacy-safe diagnostic category;
- permanent regression case.

Never use an infinite spinner, fabricated preview, silent omission or false completion.

## 7. Asset failure recipe

1. Distinguish missing block from missing image request.
2. Inspect authorized asset URL and principal.
3. Observe request status and response type.
4. Verify integrity only using fields the real contract supplies.
5. Preserve text/caption and neighboring blocks.
6. Show missing media state without exposing private storage paths.
7. Add a deterministic fixture and browser assertion.

## 8. Resume/replay gate

Do not implement resumable streaming until backend provides:
- stable event IDs/cursors;
- replay window/retention semantics;
- authorization on replay;
- deduplication rules;
- ordering guarantees;
- terminal event semantics;
- behavior after expiry or missing cursor.

Without those, reconnect means honest interruption/retry, not pretend resume.
