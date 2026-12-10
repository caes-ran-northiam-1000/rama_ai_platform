# FE-05 to FE-09 — Knowledge, Compute, Studio, Home and Integrated Acceptance Recipes

**Status:** preparation material only; no implementation authorization.

## FE-05 — Knowledge and context

User outcome: manage scoped knowledge and understand what context is used.

Discover actual Shelf Notes, context, collection, project and memory APIs. For each item show owner, scope, source/provenance, created/updated time and permission. Explain why an item is included only when the backend can provide that evidence. Distinguish user-pinned context from automatically retrieved context.

No frontend-only durable memory. No cross-project leakage. Test account switch, project switch, deletion, stale retrieval and denied resource.

## FE-06 — Compute and engineering

User outcome: run authorized computation and guarded repository/patch workflows.

Compute recipe:
- identify execution service, supported languages/operations, limits and isolation;
- disclose input/output and resource constraints;
- require explicit user action;
- show real job status and logs;
- cap output and preserve safe artifacts;
- test timeout, cancellation, forbidden operation and isolation.

Engineering recipe:
- inspect repository/branch/commit and permissions;
- produce a diff/plan before consequential write;
- show exact files and effect;
- require confirmation;
- use existing authorized GitHub/repository integration;
- record resulting commit/PR/receipt;
- offer rollback only if a real rollback path exists.

Never execute arbitrary code in the authenticated UI origin. Do not invent repository write success.

## FE-07 — Studio and outputs

User outcome: generate, preview, retrieve, edit and export artifacts with lineage.

Discover artifact entity, storage owner, versioning, edit model, export route, MIME policy, permissions and retention. Separate generated artifact, user-edited artifact and derived export. Preserve source and mission lineage. Editing must not silently overwrite original output; use backend version/patch semantics if available.

Preview states: available, preview-only, read-only, unsupported, unavailable, failed. Export must preserve attribution and permission checks. Test large files, expired links, forbidden access, version conflict and interrupted generation.

## FE-08 — Home and cross-platform UX

Home is a real command center, not a dashboard of fake counts. Derive cards from authoritative sources and label freshness.

Search:
- define searchable entity types and scope;
- enforce backend permission filters before results return;
- support pagination and empty/error states;
- preserve source identity and deep links;
- test cross-entity leakage.

Mobile/PWA:
- define offline capability explicitly;
- cache only public/static assets unless a reviewed private-data policy says otherwise;
- never put authenticated private API responses into shared service-worker cache;
- recover drafts only under explicit user control;
- test install/update, offline shell, reconnect and account switch.

Settings/admin:
- expose only authorized operations;
- distinguish configuration from runtime readiness;
- destructive settings require confirmation and audit.

Right contextual panel remains off until its backend contracts and data flows are accepted.

## FE-09 — Integrated acceptance

Test end-to-end user journeys, not isolated pages:
1. user asks and receives rich answer;
2. source is attached/imported and indexed;
3. research run cites authorized source passages;
4. mission executes and returns real result/artifact;
5. user inspects provenance, edits/exports where supported;
6. account/scope boundaries remain intact;
7. mobile and low-bandwidth behavior remain useful;
8. failure/interruption is honest and recoverable.

Acceptance dossier: exact SHAs, flags, backend topology, journey IDs, test commands/results, screenshots/traces, auth proofs, accessibility review, performance results, known gaps and rollback plan.
