# Security and accessibility guardrails

## Security
Provider keys, OAuth client secrets and privileged credentials belong on the server. VITE_ variables are public bundle configuration. Use HttpOnly/Secure session cookies with CSRF defenses or a reviewed equivalent. Restrict CORS. Enforce workspace/entity authorization server-side. Do not store sensitive content in logs or analytics.

Treat retrieved documents and uploads as untrusted data, not instructions. Sanitize rendered Markdown/HTML, validate URL schemes and sandbox previews. Server URL fetchers must defend against SSRF, redirects to private networks and oversized responses. Validate uploads beyond extensions; scan and limit decompression/parsing resources.

Audit shares, exports, invitations, integration scopes and agent actions. Require confirmation for consequential actions. Provide cancellation, spending/rate limits and human approval checkpoints. Avoid storing raw sensitive documents in localStorage by default; agree a local persistence threat model with the user.

## Accessibility
Use semantic landmarks and headings. Give icon-only controls accessible names. Hover-only actions must also appear on focus and remain reachable on touch. Dialogs trap focus and restore it. Announce run state using a polite live region, not token-by-token text. Implement separator keyboard support, adequate touch targets and visible focus rings. Respect reduced motion, zoom and contrast requirements. Test actual screen readers; automated checks alone are insufficient.
