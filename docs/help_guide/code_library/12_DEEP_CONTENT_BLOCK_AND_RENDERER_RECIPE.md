# 12 — Deep Recipe: Versioned Content Block and Renderer

**Status:** repository-adapted reference. The canonical backend protocol and frontend reducer remain authoritative.

## 1. Existing protocol first

Inspect backend rama_server/v5/content/protocol.py, frontend src/lib/rich/protocol.ts, stream adapter, Message.tsx, RichBlocks.tsx, persisted fixtures and tests. Do not create a new protocol or renderer registry if the existing implementation provides the seam.

## 2. Example payload contract

~~~py
@dataclass(frozen=True)
class MetricCardPayload:
    label: str
    value: str
    unit: str | None = None
    description: str | None = None

    def validate(self) -> None:
        if not self.label or len(self.label) > 120:
            raise ContentValidationError("Invalid metric label")
        if len(self.value) > 200:
            raise ContentValidationError("Metric value too long")
        if self.unit is not None and len(self.unit) > 24:
            raise ContentValidationError("Metric unit too long")
~~~

The real protocol uses ContentBlock with stable block_id, type, schema_version, state, text, data, provenance and truncation. A new block must fit those conventions.

## 3. Frontend runtime validation

~~~ts
type MetricCard = {
  label: string;
  value: string;
  unit?: string;
  description?: string;
};

function parseMetricCard(raw: unknown): MetricCard | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  if (typeof value.label !== "string" || value.label.length > 120) return null;
  if (typeof value.value !== "string" || value.value.length > 200) return null;
  if (value.unit !== undefined &&
      (typeof value.unit !== "string" || value.unit.length > 24)) return null;
  return {
    label: value.label,
    value: value.value,
    ...(typeof value.unit === "string" ? { unit: value.unit } : {}),
    ...(typeof value.description === "string"
      ? { description: value.description.slice(0, 500) }
      : {}),
  };
}
~~~

Use the existing validator/schema approach if one exists.

## 4. Renderer component

~~~tsx
function MetricCardRenderer({ block }: { block: ContentBlock }) {
  const payload = parseMetricCard(block.data);
  if (!payload) return <UnsupportedBlockFallback block={block} />;

  return (
    <section aria-label={payload.label} className="metric-card">
      <h3>{payload.label}</h3>
      <p>
        <strong>{payload.value}</strong>
        {payload.unit ? <span>{payload.unit}</span> : null}
      </p>
      {payload.description ? <p>{payload.description}</p> : null}
    </section>
  );
}
~~~

Use actual shared design primitives and current renderer registration path. Do not create a second registry.

## 5. Streaming invariants

- block_id is stable from start through delta/update/complete;
- updates patch the same block rather than append duplicates;
- order is preserved by canonical reducer;
- malformed block becomes safe fallback/error, not message crash;
- terminal event does not discard completed blocks;
- persisted hydration reproduces the same content.

## 6. Security and accessibility

Never render arbitrary HTML or model-provided component paths. Validate links and media IDs. Resolve assets through authorized retrieval. Charts expose labels/data alternatives; diagrams need text explanations; interactive controls require real action contracts and permission boundaries.

## 7. Golden fixtures

Normal; missing optional fields; unknown version/type; malformed/oversized payload; streaming partial; error; mixed language; narrow viewport; unsafe link/HTML/SVG. Keep visual snapshots deterministic.

## 8. Acceptance gate

Backend schema, producer, frontend validation, renderer, fallback, streaming, persistence/reload, security, accessibility, responsive behavior and tests must all exist before calling the block supported.
