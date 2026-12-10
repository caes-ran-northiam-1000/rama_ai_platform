# Durable streaming protocol

Proposed mapping, not a description of an implemented server.

1. POST /api/v1/threads/:id/runs with clientRequestId, content and explicit contextSourceIds.
2. Receive runId, messageId and authenticated same-origin eventsUrl.
3. GET eventsUrl as text/event-stream, with credentials. Never place bearer tokens in query strings.
4. Events have monotonic `id`, `event` and JSON `data` fields.

Event payloads:
- status: {runId, state: queued|searching|reading|writing}
- delta: {runId, messageId, seq, text}
- citation: {messageId, claimId, sourceId, locator, quote, supportType}
- completed: {runId, messageId, finishReason, usage}
- failed: {runId, code, message, retryable, requestId}

Deduplicate by event ID/sequence. Reconnect with Last-Event-ID where supported; on gaps, fetch canonical message state. Handle UTF-8 and SSE frames split across network chunks. A client disconnect does not imply cancellation. POST /runs/:id/cancel requests cancellation; terminal state remains cancelled with partial content preserved. Never replay a POST blindly.

Batch UI updates to animation frames or short intervals; keep stream state keyed by threadId/messageId. Abort subscription on cleanup, not durable jobs unless requested. Mark truncated/error/cancelled responses accurately.
