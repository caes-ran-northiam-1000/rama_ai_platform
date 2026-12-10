# Rendering Security and Privacy Threat Model

## Trust boundaries
Model output, retrieved pages, uploaded files, OCR, tool/agent output, chart labels, diagram syntax, SVG, external links and preview source are untrusted. Displaying content grants it no authority to invoke tools or consequential actions.

## Threat/control matrix
| Threat | Required controls |
|---|---|
| Markdown/HTML script injection | No raw HTML by default; allow-list sanitizer only if required; hostile corpus |
| Unsafe URLs | Allow-list schemes; reject javascript/data and malformed URLs |
| SVG/diagram script | Strict rendering mode, validation/sanitization, hostile-label browser tests |
| Preview escape | Separate origin preferred; restrictive sandbox/CSP; no ambient cookies/storage; validated message bridge |
| Cross-account asset leak | Backend authorization per request; two-principal tests; no shared private cache |
| Prompt injection | Mark retrieved/tool content untrusted; tool policy separate; explicit user confirmation |
| Upload abuse | Backend signature/MIME/size/quotas and constrained parsing |
| CSV formula injection | Neutralize formula-leading cells; test = + - @ tab and CR |
| Telemetry leakage | Redact tokens/content; request IDs only where safe; retention/access control |
| Service-worker leakage | Never cache private authenticated API responses |

## Safe URL example (illustrative)
```ts
const allowed = new Set(["https:", "http:", "mailto:"]);
export function safeHref(raw: string, base: string): string | null {
  try {
    const u = new URL(raw, base);
    return allowed.has(u.protocol) ? u.toString() : null;
  } catch { return null; }
}
```
Adapt to the app's existing utility and runtime constraints.

## Interactive previews
Prefer a separately-originated preview host. A sandboxed iframe with `srcdoc` is only an interim option after threat review and browser testing. Never combine `allow-scripts` and `allow-same-origin` for untrusted content. Do not grant top navigation, popups, downloads, forms or network by default. CSP alone is not proof of isolation.

## Assets and privacy
Use authorized backend asset routes or approved trusted origins. Never make privileged backend requests to arbitrary user URLs. Verify only metadata the backend actually provides. Preserve text when media fails. Clear private caches on logout/account switch; avoid private telemetry; implement memory/export/deletion only according to real backend policy.

## Release gate
No renderer/preview is accepted without hostile fixtures, browser execution tests, accessible alternatives, dependency review and disable/rollback behavior.
