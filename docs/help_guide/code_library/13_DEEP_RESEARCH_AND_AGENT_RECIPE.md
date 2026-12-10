# 13 — Deep Recipe: Scoped Research, Evidence and Agent Handoff

**Status:** repository-adapted reference grounded in current ResearcherImplementation and scoped tool gateway. Confirm exact imports/signatures before use.

## 1. Core rule

The model does not decide which resources the principal may access. Task context carries authorized ResourceRef values; the worker binds the scoped tool gateway to principal and permitted tools; the owning service enforces authorization again.

## 2. Scoped retrieval shape

~~~py
async def retrieve_authorized_resources(context, tools):
    evidence = []
    skipped = []

    for ref in context.authorized_resources:
        invocation = ResearcherImplementation._resource_invocation(ref)
        if invocation is None:
            skipped.append({"resource_id": ref.id, "reason": "unsupported_type"})
            continue

        tool_id, params = invocation
        if tool_id not in context.permitted_tool_ids:
            skipped.append({"resource_id": ref.id, "reason": "tool_not_permitted"})
            continue

        result = await tools.invoke(tool_id, params)
        item = format_resource_evidence(ref, result)
        if item is None:
            skipped.append({"resource_id": ref.id, "reason": "no_usable_content"})
            continue
        evidence.append(item)

    return evidence, skipped
~~~

The actual implementation has call/character bounds, cancellation behavior and type-specific formatting. Keep those controls. Never fall back to global search when a scoped tool is unavailable.

## 3. Evidence record

~~~py
@dataclass(frozen=True)
class EvidenceItem:
    resource_id: str
    resource_type: str
    evidence_level: str
    text: str
    source_version: str | None
    provenance_uri: str | None
~~~

Metadata-only sources remain metadata-only. Do not describe metadata as extracted content. Include version/hash only when the service supplies it.

## 4. Bounded context assembly

~~~py
def assemble_context(items, *, max_total_chars: int, max_item_chars: int):
    remaining = max_total_chars
    output = []
    for item in items:
        text = item.text[:max_item_chars][:remaining]
        if not text:
            break
        output.append({
            "resource_id": item.resource_id,
            "evidence_level": item.evidence_level,
            "text": text,
            "truncated": len(text) < len(item.text),
        })
        remaining -= len(text)
    return output
~~~

Use actual pipeline/token budgets where available. Character limits are one guardrail; include item count, token budget, time and cancellation.

## 5. Citation verification

~~~py
def verify_source_reference(claim, source_index):
    source = source_index.get(claim.source_id)
    if source is None:
        return "unresolved"
    if claim.quote and normalize(claim.quote) not in normalize(source.text):
        return "quote_not_found"
    # Quote existence is not entailment. Claim support needs separate
    # verification and an honest uncertainty state.
    return "resolved_passage"
~~~

Never call this “claim verified” solely because a quote exists.

## 6. Handoff discipline

A parent may synthesize only content that passed canonical handoff validation/review. Keep produced, persisted, delivered, reviewed and accepted separate. Correlation IDs are server-controlled; child payload must not override parent_task_id.

## 7. Safety controls

Bound tool calls, steps, output, time and tokens. Treat retrieved text as untrusted data. Side effects require backend authorization and explicit product confirmation where consequential. A prompt instruction or regex flag is not an authorization boundary.

## 8. Tests

Empty authorized scope means no resource calls; unsupported types are skipped; forbidden tool is never invoked; wrong principal/resource is denied; metadata-only content is not misrepresented; limits truncate visibly; cancellation stops work; rejected handoff never enters parent synthesis.
