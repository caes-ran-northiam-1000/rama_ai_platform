# AI Capability Library — Builder Codes, Curated Resources


> **Repository classification:** Engineering/product reference. It describes evidence and guidance but does not authorize implementation. **Scope:** Current-state, architecture, code-pattern, or product-design reference material.

**Coverage:** 30 individual resources derived from the user-provided builder_codes2.md (uploaded 2026-11-27): **23 code-bearing patterns** and **7 proposal-only briefs**. The original source explicitly says its code has not been run. None of the examples is a verified drop-in patch.

## How Kevin should use this library
1. Read the selected resource's integration review and proof requirements before copying code.
2. Inspect live source paths, pinned dependencies, API contracts, feature flags and tests.
3. Reuse canonical V5 services, content protocol, renderer, asset store, artifact/document store, AgentRuntime, ToolGateway and Sydney durable runtime.
4. Backend authorization owns durable state and permissions. Treat uploaded, retrieved, model and tool content as untrusted.
5. Label adoption as proposed, repository-validated, contract-ready, implemented, test-verified or accepted. A code sample is not proof.
6. For another AI system, replace Rama paths with that system's canonical authority boundaries.

## A. Intelligence and agent foundations
- [01 — Hybrid retrieval and evidence packing](01-hybrid-retrieval-and-evidence-packing.md)
- [02 — Claim-level grounding gate](02-claim-grounding-gate.md)
- [03 — Structured generation and repair](03-structured-generation-and-repair.md)
- [04 — Guarded tool-using agent loop](04-guarded-tool-agent-loop.md)
- [05 — Token-budgeted context assembly](05-token-budgeted-context-assembly.md)

## B. Collaborative document foundations
- [06 — Block document model and operation engine](06-block-document-model-and-operation-engine.md)
- [07 — Versioned document API and events](07-versioned-document-api-and-events.md)
- [08 — AI co-author and incremental document writer](08-ai-coauthor-and-incremental-document-writer.md)
- [09 — Frontend document sync](09-frontend-document-sync-and-conflict-state.md)
- [10 — Resizable work panel](10-resizable-work-panel-and-document-interaction.md)

## C. Document workspace extensions
- [11 — Version history, diff and restore](11-document-history-diff-and-restore.md)
- [12 — Document E2E journeys](12-document-end-to-end-journeys.md)
- [13 — Markdown import and safe export](13-markdown-import-and-safe-export.md)
- [14 — Per-user undo/redo](14-per-user-document-undo-redo.md)
- [15 — Anchored comments and @Rama](15-anchored-comments-and-ai-mentions.md)
- [16 — Human and agent presence](16-human-and-agent-presence.md)
- [17 — Artifact library search and pinning](17-artifact-library-search-and-pinning.md)
- [18 — Bounded safe attachment previews](18-bounded-safe-attachment-previews.md)
- [19 — Agent document tools](19-agent-document-tools.md)
- [20 — Three-way document merge](20-three-way-document-merge.md)

## D. Mixed-response and multimodal modules
- [21 — Mixed-response contract and artifact materializer](21-mixed-response-contract-and-artifact-materialization.md)
- [22 — Mixed-response renderer and stream reducer](22-mixed-response-streaming-renderer.md)
- [23 — Image intake normalization and deduplication](23-image-intake-normalization-and-deduplication.md)
- [24 — Vision analysis service brief](24-vision-analysis-service-brief.md)
- [25 — OCR and overlay brief](25-ocr-and-overlay-brief.md)
- [26 — Text-to-speech brief](26-text-to-speech-engine-brief.md)
- [27 — Prompt cleaner/refiner brief](27-prompt-cleaner-and-refiner-brief.md)
- [28 — Smart composer brief](28-smart-composer-brief.md)
- [29 — Safety engine brief](29-safety-and-neutral-response-engine-brief.md)
- [30 — Turn orchestrator brief](30-turn-orchestrator-brief.md)

## Reconciliation rules
- Compare intelligence patterns with existing retrieval, evidence, provider, context and AgentRuntime services.
- Document patterns are optional; do not introduce a second durable document store.
- Mixed response must reconcile with the canonical rich-content protocol, RichReducer and RichBlocks; no parallel stream protocol.
- Image intake must use the existing asset pipeline and server-side byte sniffing; backend WebP support is called out in the source.
- TTS is a scope change relative to Grace Plan Max and requires an ADR.
- Safety decisions belong on the server; country-specific crisis resources require human verification.

## Limitations
- Source code is unrun; examples may be incomplete or incompatible with current dependencies.
- Some snippets assume in-memory/single-worker behavior and need shared/durable coordination in production.
- Lexical grounding and model judges require labelled evaluation; neither proves truth.
- The source does not contain a dedicated prediction module. Predictive capability must be separately specified and evaluated rather than implied.

---

*Last updated: 2026-11-27*
