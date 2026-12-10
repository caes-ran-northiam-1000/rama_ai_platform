# RG-R R1–R2 — Block Contract and Renderer Cookbook

**Purpose:** prepare the shared renderer foundation. The current protocol in backend and frontend remains authoritative until a reviewed migration changes it.

## R1. Contract design

A block envelope needs stable identity, explicit type/version, validated payload and the metadata required to preserve trust and rendering semantics.

Conceptual shape only:

```ts
type BlockBase = {
  id: string;
  type: string;
  version: number;
  order?: number;
  provenance?: {
    sourceIds?: string[];
    sourceVersion?: string;
    origin?: "user" | "retrieval" | "model" | "tool" | "system";
  };
  accessibility?: { label?: string; description?: string };
};

type BlockResult<TType extends string, TPayload> = BlockBase & {
  type: TType;
  payload: TPayload;
};
```

Do not retrofit these fields blindly. Reconcile with the existing canonical content protocol, backend schema, persistence and replay format first.

### Contract checklist
- Stable ID across partial stream updates and persistence.
- Discriminated type and explicit schema version.
- Strict payload validation and size/depth limits.
- Provenance and resource scope where applicable.
- Trust/safety metadata that cannot be forged by displayed content.
- Accessibility label/description or a defined alternative.
- Unknown type/version behavior.
- Migration and backward-compatibility policy.
- Ordering, deduplication and replay semantics.
- Backend/frontend ownership and test fixtures.

### Evolution policy
- Additive optional field: safe only if old readers ignore it and new readers default correctly.
- New required field: needs migration/version strategy.
- Changed meaning: new version or type; never silently reinterpret.
- Removed field/type: preserve read compatibility for retained history or define migration.
- Unknown block: keep surrounding text and show safe unsupported fallback; never crash the message.

## R2. Renderer registry

One registry should own parsing, capability detection, lazy loading, fallback and error isolation. Workspaces should consume the shared renderer rather than implement their own chart/image/citation renderers.

Conceptual pattern:

```tsx
type RenderCapability =
  | "available" | "preview_only" | "read_only"
  | "unavailable" | "unsupported";

type RendererEntry<T> = {
  decode: (raw: unknown) => { ok: true; value: T } | { ok: false };
  capability: (context: RenderContext) => RenderCapability;
  render: React.ComponentType<{ block: T }>;
  fallback: React.ComponentType<{ reason: string }>;
};
```

A production registry also needs type-safe generic dispatch, lazy import strategy, feature/runtime requirements and an error boundary per block. Avoid a registry typed as `any` that erases the schema guarantee.

### Render pipeline recipe
1. Receive unknown block data.
2. Validate envelope and schema version.
3. Resolve known renderer.
4. Check capability separately from authorization.
5. Apply safe normalization; never execute embedded instructions.
6. Render inside a block-level error boundary.
7. Preserve neighboring blocks and message text on failure.
8. Provide accessible fallback and concise user state.
9. Record privacy-safe diagnostic category and block type/version only.
10. Add a corpus case for every discovered defect.

### Block-specific implementation recipes

| Type | Required behavior |
|---|---|
| Markdown | Safe subset, explicit link policy, mixed-script support, no arbitrary raw HTML |
| Code | Language label, copy, overflow, partial fence handling, no execution by default |
| Diff | Clear additions/removals, accessible text, mobile horizontal/stacked mode |
| Math | Inline/display, malformed fallback, accessible alternative |
| Table | Semantic headers, keyboard navigation, mobile mode, bounded large-data strategy |
| Chart | Validated declarative data, units, labels, accessible table/data view |
| Diagram | Strict parser, hostile-label tests, text fallback, no arbitrary directives |
| Image/gallery | Alt/caption/provenance, authorized fetch, missing state, reserved geometry |
| Document | Explicit supported formats and preview-only/read-only/unsupported status |
| Citation | Exact source identity and passage; support status only if verified |
| Artifact | Version/lineage/permissions from backend; edit/export only if contracts exist |
| Activity | User-facing action summary; no hidden reasoning or unsafe tool invocation |
| Form | Schema validation, labels, focus/errors and explicit submit semantics |
| Map | Validated coordinates/labels; privacy and permission-aware data |

## 3. Safe unknown fallback

```tsx
function UnsupportedBlock({ label }: { label: string }) {
  return (
    <section role="note" aria-label="Unsupported content">
      <p>This content type is not supported in this version.</p>
      <small>{label}</small>
    </section>
  );
}
```

Do not dump raw payloads into the DOM or logs. The label must be a safe type/version summary.

## 4. Error isolation

A renderer exception should replace only its block. The message, valid text and adjacent blocks remain visible. A fallback should offer retry only if the underlying operation is safe, idempotent and supported.

## 5. Renderer conformance matrix

For every renderer test:
- valid current schema;
- old supported schema;
- unknown future schema;
- missing required field;
- invalid field type;
- oversized/deep payload;
- empty content;
- long content;
- hostile strings;
- narrow viewport;
- keyboard-only interaction;
- screen-reader name/description;
- stream partial → complete → persisted replay;
- failure without sibling loss.

## 6. Dependency discipline

Before adding a Markdown, syntax, math, chart, diagram, PDF, sanitizer or virtualization package:
- inspect existing lockfile and imports;
- check maintenance, security history, license and browser support;
- measure bundle impact and lazy-load strategy;
- test it against the corpus;
- document why native/current dependencies are insufficient.

No library is selected by this guide. Source and package evidence decide.
