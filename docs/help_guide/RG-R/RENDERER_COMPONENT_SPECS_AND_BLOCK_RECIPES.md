# Renderer Component Specifications and Block Recipes

This resource complements the RG-R cookbooks with a component-by-component contract and visual behavior checklist. All payloads below are illustrative; the canonical Rama block protocol and real backend schema remain authoritative.

## 1. Common block envelope

A future/confirmed block envelope should preserve stable identity, type/version, validated payload and provenance. Do not migrate the wire format until the current protocol is inspected and an explicit decision is accepted.

```ts
type BlockEnvelope<T> = {
  id: string;                 // stable across partial updates and persistence
  type: string;               // registry key; never trust as executable code
  version: number;            // schema version
  status: "streaming" | "complete" | "interrupted" | "failed";
  payload: T;                 // runtime-validated before renderer access
  provenance?: {
    sourceIds?: string[];
    operationId?: string;
  };
};
```

## 2. Renderer contract

```tsx
type RenderOutcome =
  | { kind: "rendered"; node: React.ReactNode }
  | { kind: "unsupported"; label: string }
  | { kind: "invalid"; safeMessage: string }
  | { kind: "failed"; errorId: string };

type BlockRendererProps<T> = {
  block: BlockEnvelope<T>;
  streaming: boolean;
};

type RegistryEntry = {
  validate: (value: unknown) => boolean;
  load: () => Promise<{ default: React.ComponentType<any> }>;
  fallback: "text" | "unsupported" | "hidden-with-notice";
};
```

Principles:
- Registry lookup uses own properties / Map, not prototype-chain membership.
- Validate before calling a specialized renderer.
- Unknown block types never crash the parent message.
- Each block has its own error boundary and stable DOM identity for tests.
- Keep safe textual fallback when the underlying payload includes a meaningful text representation.
- Lazy-load expensive renderers only after measuring bundle impact.
- No raw model-generated HTML injection.

## 3. Component specifications

### 3.1 Markdown / structured text
- CommonMark/GFM subset declared and tested.
- Streaming parser behavior tested on unfinished lists, links, tables and code fences.
- Sanitization order fixed and version-pinned.
- Safe URL schemes only; external links are explicit.
- Long text does not force horizontal page overflow.
- Preserve semantic headings/lists/quotes and copy behavior.

### 3.2 Code
- Plain text remains usable if highlighting fails.
- Copy action copies source code only, never line numbers.
- Long code stays scrollable and does not block the main thread.
- Language labels are treated as data, not dynamic imports from arbitrary user strings.
- No `innerHTML` token injection.
- Runnable execution is a separate isolated, permissioned capability; code display does not imply execution.

### 3.3 Table
- Semantic table markup with header associations.
- Wide table region has keyboard focus and horizontal scrolling.
- Cell values remain text unless a separate safe typed cell renderer exists.
- Mobile mode preserves relationships and can use stacked rows with labels.
- Virtualization only after benchmark evidence and with accessible semantics.

### 3.4 Chart
- Validate chart type, series, keys, domains and finite numeric values before chart-library input.
- Never trust arbitrary colors, HTML or callback fields from payload.
- Include title, units, labels, accessible summary and data table/view.
- Do not encode meaning by color alone.
- Invalid chart must not remove surrounding answer text.

Illustrative validation boundary:

```ts
type SimpleChart = {
  kind: "bar" | "line";
  xKey: string;
  series: Array<{ dataKey: string; label: string; unit?: string }>;
  data: Array<Record<string, string | number>>;
};
function isFiniteChart(value: unknown): value is SimpleChart {
  // Implement schema validation against the chosen canonical contract.
  // Reject non-finite numbers, unknown keys, oversized datasets and unsafe labels.
  return typeof value === "object" && value !== null;
}
```

### 3.5 Diagram
- Prefer a constrained declarative grammar.
- Never execute arbitrary diagram directives or remote includes.
- Render through a strict image/text mode or isolated sandbox according to an explicit ADR.
- Preserve source text as a fallback.
- Limit node count, depth and render time.

### 3.6 Math
- Render only validated math syntax.
- Bound expression length/complexity.
- Sanitize before trusted renderer output according to the library's documented integration.
- Provide readable fallback for unsupported expressions.
- Include accessible text or source representation.

### 3.7 Image and gallery
- Reserve aspect ratio to avoid layout shift.
- Show loading, ready, missing, forbidden, integrity-failed and generic error distinctly.
- Use authorized asset URLs/bytes; do not fetch arbitrary remote URLs with privileged credentials.
- Verify only integrity facts that the backend contract actually supplies.
- Gallery navigation is keyboard accessible and does not hide the original source identity.

### 3.8 Document preview
- Explicitly list supported file formats and preview modes.
- Isolate preview parsing and preserve original download where permitted.
- A preview failure must not imply the source file is corrupt.
- Never execute active document content inside the application origin.

### 3.9 Diff / patch
- Parse hunk counts and boundaries, not naïve line-prefix heuristics.
- Display additions/deletions and file identity clearly.
- Read-only diff is the default.
- Applying a patch requires separate preview, scope, permission, confirmation and authoritative receipt.
- Large diffs remain navigable and accessible.

### 3.10 Citation / source card
- Citation marker resolves to the exact displayed source.
- Preserve identity, version and access scope where available.
- Show source type and concise metadata without fabricating unavailable fields.
- Separate “citation resolves” from “source supports claim.”
- A deleted/forbidden source is shown as unavailable without exposing private metadata.

### 3.11 Execution steps / activity
- Display only observed events and confirmed timestamps.
- Separate planned, queued, running, blocked, failed, cancelled and completed.
- Avoid implying a step succeeded because it disappeared from a pending list.
- Provide details progressively and redact sensitive output.

### 3.12 Form / structured input
- Runtime-validate schema and allowed choices.
- Label every input and connect errors accessibly.
- Preserve input after server validation failure.
- Do not let untrusted schema create arbitrary executable behavior.
- Consequential submit actions follow preview/confirmation rules.

## 4. Per-block failure containment pattern

```tsx
function SafeBlock({ block, streaming }: { block: BlockEnvelope<unknown>; streaming: boolean }) {
  const entry = registry.get(block.type);
  if (!entry) return <UnsupportedBlock type={block.type} />;
  if (!entry.validate(block.payload)) return <InvalidBlockFallback />;
  return (
    <BlockErrorBoundary fallback={<BlockRenderFailure />}>
      <LazyBlock entry={entry} block={block} streaming={streaming} />
    </BlockErrorBoundary>
  );
}
```

The actual registry, validator and boundary should be built once and shared across chat, research, missions and Studio.

## 5. Golden corpus fixture shape

```yaml
id: markdown.streaming.open-fence.001
block_type: markdown
version: 1
category: mandatory
input_fixture: fixtures/markdown/open-fence.json
expected:
  render_state: streaming
  fallback: text
  no_horizontal_page_overflow: true
  keyboard_scroll_required: false
  security_case: none
viewports: [desktop, tablet, mobile]
languages: [en, ne]
```

Every fixed defect becomes a permanent fixture. Keep mandatory, experimental and unsupported cases distinct.

## 6. Component acceptance card

For each block type, document:
- schema/version and source of truth;
- validator and size/complexity limits;
- renderer and fallback;
- loading/streaming/complete/interrupted/invalid/error states;
- accessibility alternative;
- security threat cases;
- corpus fixture IDs;
- performance measurement;
- supported browsers and responsive behavior;
- known limitations.

## 7. Suggested block inventory

Core: markdown, code, table, image, gallery, citation, status, warning, error, math, chart, diagram, diff, document preview, form, execution steps, artifact preview, map.

This is a planning inventory, not a claim that every type is currently supported. Prioritize by actual user journeys and backend output contracts.
