# Grace Code Library


> **Repository classification:** Engineering/product reference. It describes evidence and guidance but does not authorize implementation. **Scope:** Current-state, architecture, code-pattern, or product-design reference material.

Curated implementation patterns for the complete Rama AI product. It helps the implementer find the correct layer, adapt a safe pattern and prove the behavior.

## Rules before copying code
1. Patterns are not automatically drop-in patches.
2. The active Master Build Prompt defines scope; this library never authorizes a feature.
3. Inspect source, pinned dependencies, API schemas, flags and tests first.
4. Prefer canonical V5 frontend, backend domain service, API adapter, content protocol, asset pipeline and mission/agent runtime.
5. Backend owns durable state and authorization. UI state is transient unless a real contract says otherwise.
6. Do not introduce parallel routers, query/cache systems, stream protocols, job systems, schedulers, workers, renderers, asset stores or permission systems.
7. Mutations are authorized server-side and reconciled against authoritative results.
8. Treat user, model, retrieved, uploaded and tool content as untrusted.
9. Mark missing contracts blocked; never fake persistence or success.
10. Record source revision and tests before promoting a recipe to verified.

## Related capability resources

- [AI Capability Library](../ai_capability_library/README.md) — 30 individual resources from builder_codes2.md (23 code-bearing, unrun patterns and 7 proposal-only briefs). Use alongside these codebooks; it is study material, not implementation authorization.

## Codebooks
| Book | Focus |
|---|---|
| [01_SHARED_CONTRACTS_AND_BOUNDARIES](01_SHARED_CONTRACTS_AND_BOUNDARIES.md) | typed seams, API results, schema evolution, ownership |
| [02_FRONTEND_REACT_AND_STATE](02_FRONTEND_REACT_AND_STATE.md) | domain adapters, async reconciliation, navigation, UX |
| [03_BACKEND_FASTAPI_DOMAIN_SERVICES](03_BACKEND_FASTAPI_DOMAIN_SERVICES.md) | routers, services, authz, transactions, persistence |
| [04_STREAMING_RUNS_AND_ORCHESTRATION](04_STREAMING_RUNS_AND_ORCHESTRATION.md) | event lifecycle, replay, jobs, missions, cancellation |
| [05_RENDERING_AND_MULTIMODAL](05_RENDERING_AND_MULTIMODAL.md) | blocks, registries, assets, resilience, safe previews |
| [06_RESEARCH_RAG_EVIDENCE](06_RESEARCH_RAG_EVIDENCE.md) | scoped retrieval, claims, citations, verification |
| [07_AGENTS_TOOLS_AND_SAFETY](07_AGENTS_TOOLS_AND_SAFETY.md) | bounded agents, scoped tools, handoffs, injection defense |
| [08_ARTIFACTS_WORKSPACES_AND_ACTIONS](08_ARTIFACTS_WORKSPACES_AND_ACTIONS.md) | workspace composition, action lifecycle, artifacts |
| [09_TESTING_EVALUATION_OBSERVABILITY](09_TESTING_EVALUATION_OBSERVABILITY.md) | contract, journey, corpus, security, performance |

Pattern status: verified repository pattern; repository-adapted recipe; reference implementation; contract-dependent; experimental; rejected/unsafe. State category, revision and unproven aspects.

Source examples inspected at branch head 863a178c include ApiResult, conversation/activity seams, canonical rich protocol/reducer, real logs API, durable mission service and scoped agent retrieval. Recheck live source.

## Reading by task
- API/domain: 01 → 02 or 03 → module frame → tests.
- Conversation/stream: 01 → 02 → 04 → RG-R streaming guide.
- Rich block: 01 → 05 → renderer frame → golden corpus.
- Research: 03 → 06 → 07 → claim/citation module.
- Mission/agent: 03 → 04 → 07 → execution module.
- Workspace: 01 → 02 → 03 → 08 → relevant FE recipe.
- New capability: module blueprint → contract frame → decision tree → active prompt.
- Release: 09 → release/evidence playbooks.

The active prompt selects the minimum useful reading set. The deep recipes (10–14) are intended for substantial cross-layer work; use them selectively rather than making every task read the entire library.

---

*Last updated: 2026-11-27*
