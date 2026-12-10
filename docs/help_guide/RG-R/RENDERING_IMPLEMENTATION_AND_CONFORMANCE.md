# RG-R — Rendering Implementation and Conformance

## Contract foundation
A block contract should define schema version, stable ID/order, discriminated type, validated payload, provenance, trust metadata, accessibility text, capability requirements, fallback and replay semantics. Coordinate schema ownership with backend. Unknown types/versions and malformed payloads must degrade to readable fallback, never blank a message.

Concept only:
```ts
type BlockEnvelope<T extends string, P> = {
  id: string; type: T; version: number; payload: P;
  provenance?: { sourceIds?: string[] };
  trust?: "trusted_metadata" | "untrusted_content";
};
```
Do not replace current protocol until the backend contract is agreed.

## Registry pattern
Centralize parsing, capability detection, lazy loading, fallback and per-block error isolation. Preserve accepted protocol and legacy Markdown fallback. Conceptual pseudocode:
```tsx
function RenderBlock({ raw }: { raw: unknown }) {
  const parsed = parseAgainstCurrentProtocol(raw);
  if (!parsed.ok) return <ReadableUnknownBlock raw={parsed.safeSummary} />;
  const Renderer = registry[parsed.block.type];
  if (!Renderer) return <UnsupportedBlock type={parsed.block.type} />;
  return <BlockErrorBoundary fallback={<BlockRenderFailure />}>
    <Renderer block={parsed.block} />
  </BlockErrorBoundary>;
}
```
All names are placeholders until mapped to actual source.

## Behavior by block
- Markdown: full supported syntax, safe links, no raw HTML by default, mixed scripts.
- Code: language label, copy, wrap/scroll, long-block collapse, unknown-language fallback, partial fence handling.
- Math: inline/display, malformed fallback, accessible output, no raw delimiter flash.
- Tables: semantic headers, keyboard navigation, mobile layout, safe export and large-data strategy.
- Charts: validated declarative data, labels/units, accessible data view, never invent values.
- Diagrams: strict syntax, hostile-label tests, source fallback, pan/zoom where useful.
- Images: alt/caption/provenance, authorized fetch, lazy/missing state, integrity per actual backend contract.
- Documents: supported format matrix, constrained conversion and explicit unsupported state.
- Citations: source identity/passage, claim-support status only when verified.
- Artifacts: version/lineage, preview/export, permissions from backend.
- Forms/activity/callouts: accessible semantics and explicit action boundaries.
- Interactive preview: isolated origin/sandbox; never execute in authenticated app origin.

## Streaming
Preserve block identity/order across start/delta/complete; reject stale events; ensure terminal events do not overwrite richer live state; keep text visible; reserve media geometry; autoscroll only when user is at bottom; test streamed vs one-shot equivalence. Resumability requires backend event IDs, replay, deduplication and auth.

## Corpus and readiness
Include every block type, unknown versions, malformed payloads, missing/denied assets, hostile HTML/links/SVG/diagram labels, long content, mobile, Devanagari/RTL, stream chunk boundaries and accessibility alternatives. Every defect becomes a permanent corpus case.

R1 needs schema agreement; R2 validated payloads and fallbacks; R3 protocol ordering/replay; R4 block isolation; R5 threat tests; R6 manual accessibility; R7 deterministic corpus; R8 measured performance.

## Dependency selection
Markdown, syntax-highlighting, math, Mermaid/Graphviz, table/virtualization, PDF and sanitization libraries are candidates only. Inspect existing packages, licensing, maintenance, security, bundle cost and corpus behavior before adding.
