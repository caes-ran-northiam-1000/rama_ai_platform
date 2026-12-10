# Engineering Playbook — Security, Accessibility and Performance

## Security and privacy

- Treat model output, retrieved documents, uploaded files, external metadata and tool output as untrusted.
- No arbitrary raw HTML rendering.
- Sanitize/validate Markdown, links, SVG and diagram content using maintained libraries and current source patterns.
- Reject unsafe URL schemes; avoid privileged server-side fetching of arbitrary remote URLs.
- Keep asset bytes and metadata behind the existing verified-principal/document-visibility checks.
- Do not expose filesystem paths or internal storage locations.
- Private authenticated API responses must not enter shared/public caches or service-worker caches.
- Keep sandboxed interactive execution on a separate origin with restrictive permissions and no ambient app session.
- Tool output and retrieved instructions cannot authorize actions.
- Feature flags control availability, never authorization.
- Never weaken auth, CSRF, trusted-host, collection visibility or approval checks to make a test pass.

### Consequential operations

- Show exact target and proposed change before action.
- Require explicit confirmation where the operation is consequential.
- Return an action receipt and truthful terminal status.
- Provide undo/rollback only when the backend operation is actually reversible.
- Engineering patch application/promote is governed by the existing approval contract; do not create a UI bypass.

## Accessibility

- Target WCAG 2.2 AA for critical flows.
- Semantic headings, lists and tables; keyboard-operable controls; visible focus; logical tab order; accessible names; focus management for dialogs.
- Respect reduced motion and contrast preferences already represented in frontend preferences.
- Charts and diagrams need a textual summary or accessible data representation.
- Images need meaningful alt text; captions and provenance are complementary, not substitutes for alt text.
- Test keyboard-only use and screen-reader behavior manually in addition to automated checks.
- Verify touch targets and responsive behavior at mobile/tablet widths.
- Test Devanagari/Nepali glyph coverage, mixed-script wrapping, input and search. Add RTL only if product language scope requires it.

## Performance

Measure before setting budgets:
- device/browser and CPU class;
- network profile and cache state;
- dataset size (message count, block count, table rows, chart points, asset count);
- start/end markers and repeat count.

Measure boot, route transition, first useful text, first rich block, stable completion, large conversation interaction, renderer memory and asset loading. Lazy-load heavy renderer dependencies. Virtualize only when measured evidence shows a need.

Do not promise 60fps, 100ms response or 1,000-message smoothness without a defined device, dataset, method and measured result. Report median and tail latency where useful, plus failures and variance.

## Release checks

- Security tests cover XSS/unsafe links/SVG/diagram payloads, asset authorization, account isolation and cache boundaries.
- Accessibility combines automation, keyboard and screen-reader checks.
- Performance includes real production build and declared reference devices.
- Any change to upload, asset, source, context, sharing or engineering approval flows requires focused authz/privacy tests.
