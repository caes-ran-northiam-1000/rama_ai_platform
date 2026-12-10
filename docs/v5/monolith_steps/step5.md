# Rama V5 Completion Monolith — Step 5

## Unify, prove, operate, and graduate Rama V5

**Depends on:** Steps 1–4 accepted.  
**Product authority:** [`../../RAMA_V5_COMPLETED_PROPOSAL.md`](../../RAMA_V5_COMPLETED_PROPOSAL.md), §§2–13, especially §§8–9.  
**Prior steps:** [`step_1.md`](step_1.md), [`step2.md`](step2.md), [`step3.md`](step3.md), [`step4.md`](step4.md).

## Mission

Prove that the delivered capabilities form one trustworthy product under real user journeys and operational conditions. Close integration seams, run independent exact-SHA verification, rehearse recovery, reconcile every capability row, and obtain explicit acceptance. This step is graduation evidence and product hardening—not a substitute for missing features and not automatic authorization to deploy or merge.

## Work packages

### 1. Cross-domain journeys

Implement and verify end-to-end journeys that cross the canonical resource model and preserve scope, lineage, lifecycle, and navigation:

1. Question → explicit context selection → source-grounded chat → inspect citation/passage → save provisional Shelf item → explicit review/promotion.
2. URL/file/media source → safe capture/parse/index → Library search → Research mission → claim/evidence report → follow-up or export.
3. Project goal → milestones/tasks → authorized sources/research → mission/delegation → approval/handoff → artifact/deliverable → resumed project summary.
4. Dataset → profile/quality review → bounded reproducible compute run → result/visualization → lineage-preserving artifact/export.
5. Repository → architecture/intelligence → patch/diff → human approval → exact-revision test/evidence → apply/reject/reconcile.
6. Conversation/research/project → editable Studio artifact → revision comparison → save/export → reopen and continue.
7. Running mission interrupted by browser close/server restart → Home shows persisted state → safe resume or `needs_review` reconciliation with truthful explanation.
8. Connector/modality journey for every approved capability: consent/scope → execution → provenance/artifact → revoke/delete → audit.
9. User requests export/delete/revocation → all relevant stores, indexes, caches, assets, and provider references follow the documented policy.
10. Failed/partial/blocked journey → useful diagnosis, safe retry/resume/revise/abandon, and no false completion signal.

For each journey record the starting identity and scope, exact source SHA, UI route, API calls, auth decision, persistence, job/runtime path, evidence/result, failure behavior, and browser/operational artifacts.

### 2. Cohesion, truthful UX, accessibility, and search

- Ensure all domains share navigation, deep links, command/search, status vocabulary, notification behavior, typed API errors, content rendering, save state, and keyboard/screen-reader/focus patterns.
- Make global search cross-domain only where the principal is authorized. Explain result type, source, scope, freshness, and why it appears; do not leak through snippets, counts, autocomplete, caches, or timing.
- Audit every advertised action and capability flag against the actual backend path. Remove or relabel placeholders, local-only prototypes, unavailable routes, unsupported formats, and misleading status/counts.
- Verify desktop, tablet, mobile, keyboard-only, screen-reader semantics, reduced-motion, zoom, contrast, focus restoration, and long-running/empty/error states across all core surfaces.

### 3. Security, privacy, and failure testing

- Run the full authz-negative matrix across every resource family and integration, including cross-user, cross-tenant, wrong-project, stale/revoked session/grant, and admin/member projections.
- Test prompt injection and hostile documents/URLs; SSRF and redirect/DNS edge cases; parser/resource limits; sandbox escape attempts; artifact path traversal; replay/idempotency; rate/concurrency/cost limits; secret redaction; and denial-of-service boundaries.
- Validate retention, consent, export, deletion, cache/index cleanup, connector revocation, audit completeness, and data isolation from logs.
- Classify every failure as code defect, flaky timing, environment/configuration, test defect, or accepted limitation with a reproducible artifact and owner. Do not suppress failures by broad skips or weaken security to make a journey pass.

### 4. Operational graduation

- Prove clean startup and readiness with current migrations, empty/stale/corrupt/mismatched schema cases, and concurrent startup where supported.
- Rehearse backup and restore for every authoritative store, asset/blob root, index, and configuration/secret reference; measure recovery time and verify checksums, owner scope, and cross-store consistency.
- Test process restart, worker death, interrupted write, expired lease, partial external effect, checkpoint tamper, queue backlog, storage-full, provider outage, and rollback/forward recovery.
- Measure performance, memory/CPU/disk, queue/concurrency limits, provider cost, API latency, large datasets/documents, and graceful degradation on supported hardware.
- Deliver monitoring, actionable diagnostics, incident/rollback runbooks, supported-environment documentation, migration/backup schedule, and tested release/rollback artifact. No deployment occurs without a separate explicit release decision.

### 5. Evidence, matrix, and acceptance

- Re-run relevant focused tests, complete backend/frontend suites, build/type checks, contract tests, authorization-negative tests, browser E2E, and operational drills against one immutable exact SHA. Record command, environment, result, logs/artifacts, and failures.
- Independently review high-risk security, authorization, research evidence, compute reproducibility, engineering execution, privacy/deletion, recovery, and accessibility evidence.
- Reconcile all proposal catalog entries (Proposal §12) and every matrix row. Each must be accepted, implemented with evidence, partial with a named remaining slice, or explicitly gated by a recorded decision. No blank, inherited, or ambiguous statuses.
- Update the actualization report, matrix, current-state ledger, architecture/runbooks, and release notes so they name the current branch/SHA and distinguish implementation, test, acceptance, integration, and release.
- Obtain explicit acceptance from the designated product/MA authority for each capability and the integrated product. If any capability is gated, any core journey fails, operational recovery is unproven, or acceptance is outstanding, report `conditional` or `not complete`—never infer graduation.

## Final graduation gate

Rama V5 may be called complete only when all are true:

- Every capability in the completed proposal has a real, coherent, authorized, user-visible end-to-end path. A gated or deferred capability blocks a claim that the full proposal is actualized. Only a user-approved amendment to the proposal itself may redefine that target; a release-scope note alone is not full completion.
- Every exposed capability has truthful status, persistence/lifecycle, provenance, safe errors, access controls, and recovery behavior.
- All ten journeys above pass on the exact release candidate SHA; critical security-negative and cross-principal paths pass; no known high-severity defect is hidden.
- Backup/restore, migrations, restart/recovery, performance budgets, monitoring, rollback, and supported environments are operationally proven.
- The evidence bundle and actualization documents reconcile to the same SHA and explicit reviewers accept the product. Acceptance is not deployment; deployment requires its own authorization.

## Required final handoff

Deliver the ten journey evidence bundles, security/privacy review, accessibility and performance results, operational rehearsal records, final capability ledger, exact SHA, known limitations, unresolved gates, explicit acceptance records, and a clear `complete`, `conditional`, or `not complete` recommendation. Do not merge to `main`, deploy, enable external providers, or widen permissions as a side effect of writing this monolith.

## Coverage contract (added 2026-11-29)

This step owns: Proposal §§2–13 whole-product verification — all 10 cross-domain journeys, §9 completeness gates (product/backend/frontend/trust/operational/evidence), §10 non-goals enforcement, §12 full capability catalog reconciliation, §13 final standard.

§12 domains verified here: all 20 (Application shell, Home, Chat, Projects, Sources, Library, Research, Shelf, Missions, Agents, Activity, Compute, Engineering, Studio, Multimodal, Personalization, Security, Privacy, Platform operations, Integrations).

ADRs verified here: all 10 — each must be accepted/implemented-with-evidence/partial-with-named-slice/explicitly-gated. No ADR marked complete by wiring alone.
