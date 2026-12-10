# Testing, Golden Corpus and Evidence

## Test layers
1. Typecheck/static checks that actually exist.
2. Unit tests for deterministic parsing, mapping, reducers and validation.
3. Contract tests for schema/request-response compatibility.
4. Integration tests against real backend/persistence.
5. Playwright against real FastAPI serving production frontend dist.
6. Visual regression, accessibility, security and performance tests as relevant.

Inspect package scripts first; never invent lint/unit/e2e commands.

## Golden corpus
Each case needs stable ID, intent, schema version, safe fixture/provenance, expected semantic output, accessibility behavior, security expectation, viewport/theme/browser and visual baseline. Cover prose/Markdown; code; math; tables; charts; diagrams; images/assets; documents; citations; unknown/malformed blocks; long content; Devanagari/RTL/IME; stream boundaries; cancellation; permissions; missing assets.

Every rendering defect fixed becomes a permanent corpus case before or alongside the fix.

## Streaming equivalence
Compare complete one-shot rendering with valid streamed event sequences. Normalize unstable IDs/markup; compare semantic DOM and accessible output. Test arbitrary chunk boundaries, duplicate/stale events, terminal ordering, stop/regenerate/thread switch, pending-to-saved adoption, reload and malformed events. Resumable streams require backend event IDs, replay, deduplication and authorization contracts.

## Visual regression
Pin browser versions and viewport. Wait for deterministic fonts/assets. Mask only documented nondeterminism. Keep mobile/desktop and theme baselines separate where supported. Review diffs; never inflate thresholds to hide regressions. Save traces/screenshots/reports.

## Authorization
Use real distinct principals and auth flows. Preserve positive and negative proofs. A fake 404 or same-principal test is not a two-principal authorization test.

## Performance
Declare device, browser, CPU/network, dataset, cold/warm state, metric boundary, repetitions and percentile. Measure first useful text, first rich block, stable completion, route transition, input latency, large-history scroll, chunk size and memory.

## Current E2E caveats
- Custom `RAMA_E2E_DATA` needs fail-closed ownership/path protection before recursive deletion; never delete arbitrary developer/staging/production paths.
- Second-principal authz origin should derive from configured test baseURL, not a hardcoded port.
- Await and verify child process exit before claiming teardown completion.
- Preserve serial workers unless isolation is proven.
- RG-D.2.8 acceptance is for reported default-config evidence; MA did not independently rerun the suite.
