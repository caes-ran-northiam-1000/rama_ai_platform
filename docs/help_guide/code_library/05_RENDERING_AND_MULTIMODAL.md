# 05 — Rendering and Multimodal Content

**Purpose:** evolve one canonical Rama content protocol and renderer shared by workspaces.

## 1. Existing foundation
Backend: rama_server/v5/content/protocol.py. Frontend mirror/reducer: frontend/src/lib/rich/protocol.ts. Current renderer path includes Message.tsx → RichBlocks.tsx.

The protocol already defines schema version, block identity/type/state/text/data/provenance/truncation, bounded payloads and legacy adaptation. The frontend reducer preserves ordered blocks by stable ID. Extend this; do not create a second protocol or dynamic component loader.

## 2. Block lifecycle
~~~text
declared → validated → streamed → complete
                 └────→ error / unsupported / degraded
complete → persisted → hydrated → rendered
~~~
Define stable ID, type/version, bounded payload, state, provenance, safety metadata, unknown-version behavior and persistence/replay semantics.

## 3. Registry sketch
~~~ts
type RendererEntry<T> = {
  validate: (payload: unknown) => T | null;
  Component: React.ComponentType<{ block: ContentBlock; payload: T }>;
  fallback: "text" | "metadata" | "unsupported";
};
const registry = new Map<string, RendererEntry<unknown>>();
~~~
Design sketch, not a mandate to add a registry if current renderer has equivalent. Registration is static and controlled. Never resolve components, HTML, scripts or callbacks from model payloads.

## 4. Per-block recipe
Define purpose; payload schema; producer/consumer; runtime validation; shared primitives; fallback/error boundary; accessibility; responsive behavior; streaming semantics; golden/security/visual tests.

## 5. Renderer families
Text/Markdown; code/diff/math/diagram; table/data grid/chart; image/gallery/audio/video/document; citation/source/artifact; task status/warning/action receipt; forms only with real interaction contract; maps only with grounded locations/route data.

A type in a backend enum does not prove a complete renderer is ready.

## 6. Security
Treat payloads as untrusted. No arbitrary HTML; strict URL scheme policy; maintained sanitizer; no untrusted SVG/script execution; no privileged server fetch of arbitrary URLs; assets through authorized retrieval; explicit external links; code not executed in app origin. Active previews require separate-origin sandboxing, restrictive permissions and resource limits. Regex-only injection filters are not security boundaries.

## 7. Resilience, accessibility and performance
One malformed block cannot crash a message. Preserve neighbors and text when an asset fails. Unsupported schemas get fallback. Truncation is visible. Keep terminal events immediate. Lazy-load heavy renderers. Use semantic/keyboard UI, chart/table alternatives, reduced motion, lifecycle announcements and Devanagari/mixed-script fixtures.

## 8. Release gate
Schema, producer, consumer, fallback, security, accessibility, responsive behavior, streaming, corpus, visual tests and performance evidence must exist before a block is release-ready.
