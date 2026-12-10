# Security, Authorization and Data Lifecycle — Full-Stack Recipes

## 1. Principal first

The server derives identity from the authenticated session and verified Principal. Browser-supplied user_id, owner_id, role, tenant or workspace claims are untrusted. A request may carry a resource ID or desired scope; the server resolves whether the principal can use it.

## 2. Resource authorization

For every read and mutation:
1. Load the domain record through its service.
2. Resolve owner, tenant, workspace and visibility.
3. Authorize the exact action (read, write, delete, share, export, run).
4. Return a non-disclosing not-found response where cross-user existence must remain hidden.
5. Apply the action only after authorization.

Do not authorize by knowing an ID. Do not expose job links, citations, assets, preview text or error payloads before checking the parent resource.

## 3. Scope and retrieval

- Resolve collection IDs against collections visible to the principal.
- Validate that every document/source in a mission scope belongs to an allowed collection or source.
- Enforce scope in the backend retrieval call.
- Empty scope must have an explicit semantic contract. Never silently widen a failed explicit scope to global retrieval.
- Report the resolved scope to the user before consequential or costly execution.
- Test with at least two principals when private data is involved.

## 4. File and URL intake

File upload:
- enforce maximum bytes and supported formats on the server;
- reject empty files and unsafe names;
- generate temporary paths server-side;
- prevent path traversal and never accept arbitrary server paths from a client;
- clean temporary files in finally/compensation paths;
- preserve content hash and source/document linkage;
- do not mark processing complete before the parser/index confirms it.

URL intake:
- use the existing safe-fetch/SSRF controls;
- reject loopback, private, link-local and metadata destinations as required by policy;
- validate redirects and DNS resolution at each relevant hop;
- do not add a proxy or bypass around existing protections;
- retain provenance, capture time, URL and content hash.

## 5. Assets and content

Asset metadata and bytes must use the same visibility policy as their associated documents. Do not serve private assets through guessed static URLs. Use the canonical asset route, nosniff behavior and safe renderer. Sanitize untrusted HTML/SVG/Markdown and preserve renderer block validation/caps.

## 6. Context, memory and personal knowledge

- Separate authored notes, extracted context, inferred preferences and verified facts.
- Require explicit consent/confirmation where the domain contract requires it.
- Preserve revisions and supersede/dispute/reject history.
- Never silently promote model output or research findings into trusted memory.
- Respect delete/export/retention semantics across linked derived records.

## 7. Consequential actions

Publish, export, apply, promote, external side effects and other consequential actions must use their established approval and audit flow. A model-generated plan is not approval. Never bypass approval because a button is blocked.

## 8. Privacy-aware observability

Logs, traces and job status should exclude credentials, raw private content, filesystem paths and unnecessary personal data. A member-facing status view should be a minimal domain projection. Admin-only diagnostics remain admin-only.

## 9. Security acceptance

For a sensitive full-stack slice, demonstrate:
- owner can perform the intended operation;
- another principal cannot enumerate, read or mutate the resource;
- explicit scope cannot escape its allowed collections;
- assets and job links obey parent-resource visibility;
- malformed/oversized/unsupported inputs fail safely;
- cleanup/compensation works on failure;
- no sensitive fields leak in logs or API errors.
