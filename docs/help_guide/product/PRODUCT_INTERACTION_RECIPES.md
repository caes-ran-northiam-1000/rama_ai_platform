# Product Interaction Recipes — Grace Plan §4

These interaction patterns are reusable product behaviors, not a commitment to implement every feature at once. Each requires real contract, permission and acceptance discovery.

## Composer and answer actions

- **Copy:** copy the selected answer/block with predictable formatting and source attribution policy.
- **Edit/regenerate:** define whether the action edits user input, reruns the answer or creates a new version; preserve the original and stable thread identity.
- **Feedback:** send structured feedback only through a real backend contract; avoid exposing private content in analytics.
- **Select text and ask:** include selected passage, source identity and scope; clearly distinguish user-selected context from hidden conversation state.
- **Branch/compare:** require durable branch/version identity and permission. Comparison should identify differences without pretending two answers share provenance.
- **Convert:** preserve semantic content, metadata, citations and source lineage; reject unsupported target formats explicitly.

## Command palette and shortcuts

- One registry for commands, labels, shortcuts, permissions and capability state.
- Searchable and keyboard accessible.
- Command invocation must call the same authorized action path as visible UI.
- Destructive commands require confirmation.
- Do not duplicate business logic inside palette handlers.

## Runnable code

- Displayed code is inert by default.
- Execution requires isolated, permissioned backend runtime, resource limits, network policy, timeout and explicit user action.
- Show environment and limits, logs and artifacts.
- Never run untrusted code in the app origin or with ambient user credentials.

## OCR and image annotation

Require ingestion/OCR contract, coordinate system, language support, privacy/retention, source/asset identity and confidence semantics. Preserve original image and link extracted text/annotations to coordinates. Do not invent confidence or silently replace source.

## Templates and workflow recipes

Require ownership, versioning, typed parameters, validation, permissions and backend execution owner. A workflow template is not a new scheduler or durable frontend state store. Reuse existing mission progression.

## Export and print

Define supported formats, attribution, pagination, accessibility, permission checks, formula-injection defense for spreadsheet formats and expiry of generated links. Export must not leak hidden/private source material.

## Unified search

Search only authorized entities. Backend must filter permissions before returning results. Define ranking, pagination, freshness and deep-link behavior. Search snippets must not leak private content. Test negative scope with two principals.

## Collaboration and sharing

No collaboration UI until backend ownership, ACL, role, invite, expiry, revocation, audit and notification semantics exist. Possession of a URL or object ID is never proof of permission.

## Interaction readiness gate

For each interaction record:
- user outcome;
- backend owner and exact contract;
- durable identity/version;
- permission/scope model;
- idempotency and failure behavior;
- user confirmation/undo semantics;
- accessibility;
- tests and evidence;
- rollout/rollback.

If a required contract is absent, register the capability as contract-blocked or deferred.
