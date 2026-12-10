# Output and Platform Modules — Studio, Artifacts, Compute, Engineering and Trust

## 1. Studio and artifacts
Outcome: create, inspect, edit, version, compare and export real outputs.

Confirm artifact owner, source run, version, format, edit/save conflict, export endpoint, permission, deletion and retention. Preserve provenance and distinguish generated content from user edits. Browser-local draft is not saved.

Acceptance: generate → read → edit → save → reload → compare → export; failed save preserves draft; version conflict; forbidden export; exact content type.

## 2. Reports/documents
A report is a structured artifact, not merely long Markdown. Define sections, source refs, revision, export formats and accessibility. Preview through shared renderers.

## 3. Compute
Confirm environment, input schema, resource limits, timeout, cancellation, data access, result storage and isolation. Never execute arbitrary code in app origin. Without isolated runtime, display code/result only; do not claim it ran.

## 4. Engineering/repository
~~~text
select repo/branch → inspect scope → prepare diff → validate
→ show affected files/checks → preview → confirm
→ backend apply → authoritative revision/receipt
~~~
Backend enforces repo/branch permissions and records resulting revision. Undo only when true rollback exists.

## 5. Search/command
Search only authorized sources. Result presence does not grant mutation permission. Command palette reuses existing operations; no parallel command runtime.

## 6. Trust/privacy/account
Session, account scope, export/deletion, memory controls, sharing ACL, action receipt, audit history, telemetry redaction/retention and capability inspection require real backend policy/contracts.

## 7. Operations
Show actual service/agent/task health. Distinguish unknown, unavailable and unhealthy. No synthetic activity, random graphs or fabricated agent status.

## 8. PWA/cross-platform
Define offline/read-only behavior, draft retention, update lifecycle, service-worker cache rules, safe-area/virtual-keyboard and responsive layouts. Never cache private authenticated responses or silently queue consequential actions.
