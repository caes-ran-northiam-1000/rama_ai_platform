# RG-R R5–R6 — Security, Accessibility and Internationalization Cookbook

## 1. Security boundary map

Treat model output, retrieved text, user uploads, filenames, document metadata, diagram labels, tool results and remote content as untrusted. Displaying content does not grant it authority to execute actions.

Security boundaries:
- browser renderer;
- authenticated API client;
- backend authorization and resource scope;
- upload/ingestion pipeline;
- asset serving;
- service worker/cache;
- interactive preview origin;
- telemetry/logging;
- tool/plugin action layer.

## 2. Renderer threat checklist

| Threat | Required control and proof |
|---|---|
| HTML/script injection | No arbitrary raw HTML; sanitizer and hostile browser fixtures |
| Unsafe URL schemes | Parse and allowlist protocols; block javascript/data where not explicitly safe |
| SVG payload | Sanitize/convert under strict policy; script/event handler fixtures |
| Diagram injection | Strict grammar; hostile labels; no arbitrary directives |
| Markdown link spoof | Clear destination and external-navigation behavior |
| Iframe escape | Separate origin, restrictive sandbox/CSP; test top navigation and storage access |
| Remote fetch abuse | No privileged backend fetch of arbitrary URLs; approved origin policy |
| Cross-account cache leak | Authenticated two-principal tests; clear private caches on account change |
| Upload abuse | Backend type/size/authorization validation and safe processing |
| Prompt injection | Retrieved/displayed content cannot trigger tool actions or override policy |
| Telemetry leak | Redact tokens, private content, prompts, filenames and secrets |
| CSV formula injection | Neutralize formula-leading cells before spreadsheet export |

Illustrative URL helper; use the existing project's tested utility if present:

```ts
const SAFE_PROTOCOLS = new Set(["https:", "http:", "mailto:"]);

function safeExternalUrl(raw: string, base: string): string | null {
  try {
    const parsed = new URL(raw, base);
    return SAFE_PROTOCOLS.has(parsed.protocol) ? parsed.href : null;
  } catch {
    return null;
  }
}
```

Relative internal routes need a separate deliberate policy. Do not turn this helper into an allow-all parser.

## 3. Interactive preview isolation

- Prefer a separate origin with no ambient application cookies.
- Use a restrictive sandbox and CSP.
- Do not grant same-origin plus scripts to untrusted content.
- Deny top navigation, popups, downloads, forms and network by default.
- Pass only the minimum explicit data across the boundary.
- Test attempts to read parent DOM/storage, navigate top, open popups and reach authenticated APIs.
- Provide a disable/rollback switch.

An iframe with `srcdoc` is not automatically a secure sandbox. CSP alone is not proof.

## 4. Upload and asset controls

- Backend enforces authenticated ownership, size, type and processing policy.
- Treat MIME type and filename as claims, not proof.
- Avoid path traversal and unsafe archive extraction.
- Keep private bytes behind authorized routes.
- Do not fetch remote media from a privileged server using user-controlled URLs.
- Verify content hashes only when authoritative metadata exists.
- Missing asset must not erase the text answer.
- Never infer share permission from possession of an asset ID.

## 5. Accessibility recipe (WCAG 2.2 AA target)

For each critical journey:
1. keyboard-only completion;
2. visible focus and logical order;
3. semantic headings, landmarks and form labels;
4. focus return after dialogs/popovers;
5. status/error announcements without noisy repetition;
6. contrast and non-color-only status;
7. reduced-motion behavior;
8. zoom/reflow and narrow viewport;
9. screen-reader review of dynamic content;
10. accessible alternatives for chart/diagram/media.

Automated scans are useful but insufficient. Record browser, assistive technology and exact journey.

## 6. Complex content alternatives

- Chart: concise summary plus data table/download where permitted.
- Diagram: textual outline/source representation.
- Image: meaningful alt text, caption and provenance.
- Code: language and copy control announced.
- Diff: textual change summary and line semantics.
- Streaming: announce meaningful milestones, not every token.
- Table: caption, headers, keyboard navigation and mobile strategy.

## 7. Nepali/Devanagari and English

Test actual mixed-script content:
- Devanagari font coverage and conjunct shaping;
- English + Nepali punctuation and numbers;
- text selection/copy/paste;
- search normalization and indexing behavior;
- input IME composition;
- line wrapping in narrow cards/tables;
- code blocks mixed with prose;
- dates/numbers and locale formatting.

Do not assume font fallback, character count or cursor position equals visible glyph count. Localization is not just translating labels.

## 8. Release rule

A renderer or preview is not accepted without hostile fixtures, browser execution tests, accessible alternatives, dependency review and a tested disable path.
