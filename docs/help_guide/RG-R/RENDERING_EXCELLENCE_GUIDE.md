# RG-R — Rendering Excellence Technical Guide

**Status:** future foundation/slices. RG-R foundations may be prepared alongside RG-I only when MA authorizes the relevant assignment. This guide is not permission to begin them.

## 1. Existing rendering foundation

Current inspected source:
- Backend schema/reducer: `rama-platform/backend/rama_server/v5/content/protocol.py`.
- Frontend mirror/reducer: `rama-platform/frontend/src/lib/rich/protocol.ts`.
- SSE adapter: `frontend/src/lib/api/ramaAdapter.ts`.
- Store/stream lifecycle: `frontend/src/lib/store/AppStore.tsx`.
- Message body: `frontend/src/components/chat/Message.tsx`.
- Universal renderer: `frontend/src/components/chat/RichBlocks.tsx`.
- Markdown/fence integration: `frontend/src/components/chat/Markdown.tsx` and its registered fence components.

The current block shape includes stable `block_id`, `type`, `schema_version`, state, text, structured data, provenance and truncation metadata. The backend protocol declares `v5.content/1`; frontend types mirror the shape. Verify the current exact contract before changing it.

The renderer registry currently covers Markdown-family content, callout/divider/footnote/list/details, table, property card, code, chart, Mermaid, math, ASCII, diff, image/gallery, citation/source, warning, task status and an unknown fallback.

This is a working foundation, not evidence that every Grace Plan renderer is complete, polished, accessible, secure or performant.

## 2. R1 — Typed/versioned block contract and renderer registry

- Treat backend protocol as canonical; frontend is a compatibility mirror.
- Add block types only with schema/version, producer, validation, rendering, persistence and fallback behavior considered together.
- Preserve stable IDs, order, bounded accumulation and terminal semantics.
- Unknown future types must survive safely and degrade without crashing the whole answer.
- Define migration/compatibility for old persisted blocks; do not silently reinterpret data.
- Keep capability state explicit: supported, preview, read-only, unavailable or unsupported.
- Do not duplicate the protocol or create a second renderer registry that disagrees with `RichBlocks.tsx`.

## 3. R2 — Core rich-content renderer

Extend the existing registry and fence infrastructure, not the chat component itself. Prioritize by actual product demand and backend data:
- Markdown, headings, lists, tables, code and diffs.
- Math, charts and diagrams.
- Images/galleries with alt text, captions, source locator and authorized asset retrieval.
- Citations/evidence cards and generated artifacts.
- Status/warning/error callouts and task activity.
- Document previews and interactive previews only after contracts and sandboxing exist.

Current implementation observations:
- Code block renders escaped text in `pre/code` with copy; language-aware highlighting is not demonstrated by this component.
- Table renderer consumes simple `columns` and `rows` arrays.
- Chart/Mermaid/math/ASCII/diff delegate to existing fence registry.
- Image block uses item-provided `src`, lazy-loads and shows a missing state on error; locators currently display page, line or record id.
- Unknown blocks use a safe disclosure/fallback path.

## 4. R3 — Streaming excellence

Preserve the end-to-end path:
`SSE → adapter/parser → RichReducer → onRichUpdate → AppStore epoch/rAF → ChatMessage.blocks → Message → RichBlocks`.

Test event ordering, stable block identity, finalization, duplicate/drop behavior, cancellation, regeneration, thread switching, saved-thread adoption, persistence/reload and legacy Markdown fallback. A successful SSE capture is not proof of DOM rendering. A DOM card is not proof that the asset bytes are authorized.

Measure first useful text, first useful rich block and stable completion with explicit start/end boundaries. Resumable streams require backend event IDs, replay, deduplication and authorization semantics first.

## 5. R4 — Per-block graceful degradation

- A failed image or malformed chart must not suppress adjacent valid text.
- Show honest unsupported/missing/error states; avoid fake placeholders and endless spinners.
- Preserve the underlying answer if an asset cannot load.
- Retry only when the operation is safe and idempotent.
- Keep diagnostic details useful but avoid leaking private content or tokens.

## 6. R5 — Rendering security and privacy

- All model, user, retrieved and tool-returned content is untrusted.
- No arbitrary raw HTML.
- Validate/sanitize Markdown links, SVG, Mermaid/diagram input and any generated markup.
- Block unsafe URL schemes and privileged server-side arbitrary URL fetching.
- Asset URLs must remain authorized through the backend; never expose filesystem paths.
- Interactive previews must use a separate-origin sandbox with restrictive permissions and no ambient app session.
- Keep private API responses out of public/shared caches.
- Test XSS, malicious Markdown/SVG, unsafe links, iframe escape, asset authz and cross-account cache leakage.
- Displayed tool/retrieved content has no authority to invoke actions.

## 7. R6 — Accessibility and internationalization

- Target WCAG 2.2 AA for critical journeys; combine automated checks with manual keyboard and screen-reader tests.
- Semantic headings/tables, focus visibility, keyboard controls, contrast, reduced motion and correct accessible names.
- Charts/diagrams need text summaries or accessible data alternatives.
- Test mobile/tablet layouts, touch targets and long content.
- Prepare Nepali/Devanagari font coverage, wrapping, input/search and mixed-script rendering; support RTL only when product language scope requires it.

## 8. R7 — Golden corpus and visual regression

Create versioned fixtures for:
- every supported block and combinations;
- long content, large tables, charts and code;
- partial/incomplete streams and terminal replay;
- malformed/unknown schema versions;
- missing assets and denied assets;
- persistence/reload and legacy messages;
- narrow/mobile viewports and long-script text.

Use deterministic screenshots, schema tests, stream replay, property/fuzz tests and security cases. Mandatory release corpus cases must pass; do not claim universal 100% coverage without a defined corpus and results.

## 9. R8 — Performance and release acceptance

Define benchmark device/browser/network and dataset sizes before setting thresholds. Measure:
- app boot and route transition;
- first useful text/block and stable stream completion;
- large messages and 1,000+ message history;
- table/chart interaction and image loading;
- memory and long-session behavior.

Lazy-load heavy renderers. Aim for smooth interaction on declared reference devices but report measured results, not unsupported 60fps claims. Test supported Chrome/Safari/Firefox and mobile breakpoints.

## 10. Acceptance rule

A renderer is not “done” because it exists in a registry. Prove producer contract → validated block → persistence → stream → renderer → accessible UI → authorized assets → reload/compatibility. Each mission must state which of these boundaries it actually changes and test only the proportionate scope plus required integration gates.
