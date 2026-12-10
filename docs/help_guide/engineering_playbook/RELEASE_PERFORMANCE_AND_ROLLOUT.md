# Release, Performance and Rollout

## Baseline first
Declare browser/version, reference device/CPU, network, cold/warm cache, route/dataset, message/block count, metric boundary, repetitions and percentile. Measure initial JS/CSS, route transition, input latency, first useful text after receipt, first rich block, stable completion, long-history scrolling, renderer memory and asset loading.

## Performance strategy
Keep initial route small; lazy-load heavy math/chart/diagram/document/code renderers where justified; avoid importing all renderers into chat entry; reserve media geometry; avoid reparsing completed blocks; virtualize only after measuring and verifying accessibility; measure dependency bundle cost.

60fps and large-history performance are targets to validate on named devices, not universal guarantees.

## Release gate
- [ ] Exact frontend/backend candidate SHAs.
- [ ] Build/typecheck and required focused tests.
- [ ] Real FastAPI + production dist journeys.
- [ ] Mandatory golden corpus cases.
- [ ] Authorization/account-isolation tests.
- [ ] Keyboard/screen-reader/accessibility checks.
- [ ] Security hostile corpus.
- [ ] Performance compared to baseline.
- [ ] Feature flags and unavailable states verified.
- [ ] Rollback/disable path known.
- [ ] Limitations/blockers documented.

## Rollout and rollback
Feature flags control exposure, never authorization. Use staged cohorts only when monitoring and rollback exist. For UI-only defects disable/revert the focused feature. For schema/API changes preserve backward compatibility and explicit versions. For persisted data changes require migration/rollback plan before release.

## Browser matrix
Record supported browser versions, desktop/mobile/tablet breakpoints, light/dark, reduced motion and keyboard-only results. Do not write simply "cross-browser passed" without versions/results.
