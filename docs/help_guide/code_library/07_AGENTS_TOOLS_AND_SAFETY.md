# 07 — Agents, Tools and Safety

## 1. Architecture
~~~text
Mission/task owner → registered agent profile → canonical AgentRuntime
 → bounded implementation → scoped tool gateway
 → existing domain services → validated result/handoff
 → parent review and durable outcome
~~~
An agent is not an independent server, scheduler or superuser.

## 2. Capability profile
Declare only registered capabilities: agent type/implementation, allowed tool IDs, resource kinds/scope, input/output contract, time/step/call budgets, cancellation, side-effect class and handoff criteria. Natural-language descriptions do not grant tool authority.

## 3. Scoped gateway
~~~py
async def execute_scoped(tool_gateway, tool_id: str, params: dict):
    # Gateway is bound to task principal and permitted tool set.
    return await tool_gateway.invoke(tool_id, params)
~~~
Illustrative interface only. Use current gateway protocol. Never pass raw DB handles, filesystem roots or unrestricted service containers.

## 4. Loop controls
Bound steps, calls, total time, model/token budget, per-tool timeout, duplicate-call guard, output size, retrieval count and cancellation. A model may request a tool; it cannot authorize itself.

## 5. Side effects
Separate reads from writes, deletes, external sends and repository changes. Require backend authorization at execution, explicit user intent/confirmation where policy requires, target/effect preview, idempotency, audit receipt and rollback only if real. UI confirmation is not backend authorization.

## 6. Prompt injection
Retrieved documents, pages, tools, uploads and artifacts are untrusted data. Delimit/label them, but tags or regex are not security boundaries.

Use least privilege, scoped authorization, typed arguments, side-effect gates outside the model, secrets outside prompts, output validation, safe rendering, confirmation and adversarial tests.

## 7. Handoffs
Distinguish produced, persisted, delivered, reviewed and accepted/rejected. Preserve parent/child correlation, criteria, evidence refs and validation. Only accepted/reviewed content enters parent synthesis.

## 8. Structured output and failure
Strict schema, bounded strings/lists, explicit unknown-field policy, bounded repair and observable failure. Never convert malformed output into a prose plan and continue. Cancellation is cooperative through existing runtime; preserve completed work.

## 9. Tests
Unauthorized tool; wrong resource; unknown tool; malformed args; repeated call; budget exhaustion; timeout; cancellation; prompt injection; rejected handoff; side effect without confirmation; cross-principal denial.
