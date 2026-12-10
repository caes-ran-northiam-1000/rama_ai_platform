# Turn orchestrator

**Status:** Proposal-only brief; no implementation code supplied.

## Purpose
Define one lifecycle across intent, authorization, context, retrieval, provider/model, optional tools, response validation, safety, persistence and streaming. Use versioned events and truthful terminal states; do not expose hidden chain-of-thought.

## Dependencies and proof
Needs canonical chat stream, content protocol, provider gateway, AgentRuntime/ToolGateway, Sydney durable runtime, safety and evidence. Test simple/tool turns, fallback, partial failure, cancellation, retries, idempotency, permissions, budget and restart. Do not create a parallel queue, worker, scheduler, runtime or renderer.

## Portability
This capability can help other AI systems when adapted to their own permission, privacy, persistence, evaluation and operational contracts. A proposal is not an implementation or authorization.
