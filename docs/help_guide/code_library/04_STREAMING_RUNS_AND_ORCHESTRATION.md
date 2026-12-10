# 04 — Streaming, Runs and Orchestration

## 1. Keep concepts distinct
| Concept | Meaning |
|---|---|
| Chat stream | transport for one conversation response |
| Job | existing worker-owned unit of execution |
| Mission | durable objective/task graph coordinated over existing jobs |
| Agent task | bounded work by a registered implementation |
| Handoff | validated result transfer |
| Artifact | durable output with owner/version/provenance |

They connect, but are not interchangeable.

## 2. Lifecycle invariants
One stable identity per operation; server authoritative for durable status; queued/accepted/running/waiting/succeeded/failed/cancelled/interrupted/blocked are distinct; cancellation requested is not confirmed; terminal states are sticky; failed dependencies are never success; retries do not duplicate work; recovery uses persisted state.

## 3. Existing Rama foundations
Chat uses existing /api/chat/stream and cancel path through canonical adapter. Content events use canonical backend protocol and frontend RichReducer. Missions use MissionExecutionService over JobRuntimePort and live Sydney adapter/JobStore. Agents use canonical AgentRuntime, registered provider, scoped tool gateway and handoff validation. A production mission progression driver exists; do not add a scheduler.

## 4. Event envelope sketch
~~~ts
type EventEnvelope<TType extends string, TPayload> = {
  operation_id: string;
  sequence: number;
  type: TType;
  payload: TPayload;
};
~~~
Illustrative only. Canonical Rama content protocol already has schema/version and sequence/event model. Extend it through compatibility, not a parallel workspace event schema.

## 5. Reducer and replay
Reject events for another operation; deduplicate only where ordering permits; detect gaps if contract supports sequence; update blocks by stable ID; preserve order; make terminal state sticky; preserve valid neighbors on block error; never infer completion from socket close.

Replay requires persisted events or authoritative snapshot. Define IDs, ordering, auth on reconnect, retention, cursor semantics, duplicate behavior, reset/snapshot, gap recovery and terminal replay. SSE alone does not guarantee replay. Never re-POST a send to resume.

## 6. Cancellation and missions
Cancellation targets an authorized operation, is idempotent, stops new dispatch, signals active work, preserves completed tasks/handoffs and reports terminal cancellation only after owner confirmation.

Reuse mission graph validation, dependency evaluation, task/job association, Sydney adapter and durable store. Mission owner/actor/correlation are server-controlled; task payload cannot override parent correlation.

## 7. Agent orchestration
Use registered profiles and implementations. Bound steps, calls, wall time, tokens, tools, resource scope, retries and output. Parallel tool calls only when independent and authorized. Writes/deletes/external side effects need backend permission and confirmation where consequential.

## 8. Tests
Out-of-order/duplicate/gap events; terminal replay; disconnect/reconnect; cancel races; restart; dependency failure; duplicate dispatch; principal isolation; rejected handoff; partial results. Keep chat stream tests distinct from mission/job tests.
