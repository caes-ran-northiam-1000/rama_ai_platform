# RG-R R7–R8 — Corpus, Performance and Release Cookbook

## 1. Golden corpus structure

A corpus case should be deterministic, versioned and traceable to a defect or requirement.

Suggested record:

```json
{
  "id": "chart-basic-001",
  "blockType": "chart",
  "schemaVersion": 1,
  "fixture": "fixtures/chart-basic.json",
  "viewport": "desktop-1280",
  "locale": "en",
  "mode": "static",
  "expected": ["title-visible", "axis-labels-visible", "accessible-data-view"],
  "securityTags": [],
  "owner": "RG-R",
  "status": "mandatory"
}
```

Example only. Match actual fixture runner and schema. Never put secrets or private user records in fixtures.

Corpus dimensions:
- every supported block type and common combinations;
- old and unknown versions;
- malformed/oversized/deep payloads;
- streaming chunk boundaries and replay;
- missing/denied assets;
- hostile HTML, URLs, SVG and diagram labels;
- long text, code, tables and 1,000+ message histories;
- narrow/mobile/tablet/desktop viewports;
- English, Nepali/Devanagari and mixed-script content;
- keyboard and screen-reader behavior;
- loading/empty/partial/unavailable/forbidden/error/success states.

## 2. Visual regression recipe

1. Pin browser and viewport.
2. Use deterministic fonts, time, fixtures and data.
3. Wait for defined stable state, not arbitrary sleep.
4. Mask only genuinely nondeterministic regions and document why.
5. Capture baseline after review.
6. Compare screenshot diffs with component/browser semantics.
7. Keep artifacts for failures.
8. Update baseline only with reason and reviewer.

Never silence a mismatch by widening thresholds without understanding it.

## 3. Fuzz/property testing

Fuzz:
- envelope parsing;
- schema version dispatch;
- nested payload depth/size;
- Markdown links and HTML-like input;
- diagram grammar;
- URL normalization;
- stream event order/duplicates/stale IDs.

Properties:
- parser never crashes the app;
- invalid block cannot erase sibling content;
- unknown type remains safely visible as unsupported;
- repeated identical event is idempotent where protocol says so;
- stale event never mutates current operation;
- serialization/deserialization preserves supported block identity/order.

## 4. Performance measurement contract

Before setting budgets declare:
- device/CPU and browser version;
- network profile;
- cold/warm cache;
- route and dataset;
- message/block/table/chart counts;
- metric start/end boundary;
- repetitions and percentile;
- feature flags and backend revision.

Measure:
- initial JS/CSS and route chunk sizes;
- route transition;
- input responsiveness;
- first useful text and first rich block;
- stable completion;
- long-history scroll;
- renderer memory and asset fetch;
- chart/table interaction.

60fps and large-history targets are hypotheses until measured on named reference devices. Virtualize only when evidence justifies it and accessibility remains intact.

## 5. Release acceptance checklist

- exact frontend/backend SHAs and flags;
- typecheck/build and focused tests;
- real FastAPI serving canonical production dist;
- mandatory golden corpus;
- authorization and account/scope isolation;
- hostile security corpus;
- manual keyboard/screen-reader checks;
- performance comparison to baseline;
- mobile/tablet and supported browsers;
- graceful degradation and feature disable;
- rollback plan;
- honest unresolved limitations.

A green CI badge alone is not renderer acceptance.
