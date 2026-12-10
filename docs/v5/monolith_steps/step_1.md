# Rama V5 Completion Monolith — Step 1

## Unify the product foundation and trust boundary

**Depends on:** none. This is the first execution step.  
**Product authority:** [`../../RAMA_V5_COMPLETED_PROPOSAL.md`](../../RAMA_V5_COMPLETED_PROPOSAL.md), especially §§1, 2.1, 3, 4.1–4.8, 4.15–4.18, 5.1–5.2, 6, 7, 11 and 13.  
**Current-state references:** [`../INTEGRATION_GAP_REGISTER.md`](../INTEGRATION_GAP_REGISTER.md), [`../../RAMA_V5_ACTUALIZATION_REPORT.md`](../../RAMA_V5_ACTUALIZATION_REPORT.md), [`../../RAMA_V5_ACTUALIZATION_MATRIX.md`](../../RAMA_V5_ACTUALIZATION_MATRIX.md), and [`../../../help_guide/CURRENT_STATE.md`](../../../help_guide/CURRENT_STATE.md).

## Mission

Make Rama one coherent, secure, inspectable V5 platform on which the later user journeys can rely. Establish the exact baseline first, then close or explicitly disposition the shared identity, authorization, resource, provider, content, artifact, storage, and frontend-shell contracts. Do not create parallel frameworks to satisfy a surface requirement when an existing canonical service can be completed through its owner contract.

This step lays the product spine; it does not claim the product is complete. A control is not authorization, a resource ID is not permission, a feature flag is not authorization, and a page existing is not a completed user journey.

## Baseline and preservation protocol

1. Record branch, exact HEAD, remote relationship, clean/dirty state, launch configuration, active frontend/backend entrypoints, migrations, feature flags, persistence roots, and running service topology.
2. Reconcile the current `ran_800`/`main` source tree with the older `cathy_700` checkpoint language in the actualization documents. Recheck every status that will drive implementation at the exact starting SHA. Do not copy historical acceptance or test counts forward as fresh evidence.
3. Preserve any user changes already present in the worktree, including the current Launchpad/V4/V5 routing and service configuration edits. Inventory them and decide whether to retain, refine, or formally integrate them; do not reset, overwrite, or silently reclassify them.
4. Preserve `_old_web_app_v4/` as a legacy product surface. V5 remains the primary product. Any V4 compatibility behavior must use explicit boundaries and the shared authorized backend; do not resurrect a second V4 service, frontend source tree, identity system, or data store.
5. Build a proposal-to-source ledger for every capability in Proposal §§2, 4, 5, 6, 7 and 12. Label each `accepted`, `implemented`, `partial`, `backend-only`, `frontend-only`, `missing`, `gated`, or `reverify`; attach exact source paths and evidence. Mark unresolved product decisions as decisions, not implementation tasks disguised as settled requirements.

## Work packages

### 1. Canonical application and runtime map

- Confirm one canonical V5 frontend, one V5 backend authority, one identity/session boundary, one provider/model gateway, one content protocol/renderer, one artifact/asset foundation, and one durable execution substrate.
- Map every registered route and navigation item to its frontend surface, API operation, authorization rule, persistence owner, lifecycle, and feature gate. Remove dead or misleading routes only after confirming their consumers and migration path.
- Map every backend router and data store to an explicit domain owner. Identify duplicate implementations and settle each with a small architecture decision record before consolidating.
- Ensure Launchpad clearly names the V5 app as primary; V4 remains an explicit open-only legacy choice. Starting the V5 UI must target the V5 API, and no V4 browser page or server may start implicitly.

### 2. Identity, authorization, policy, privacy, and resources

- Trace sign-in, registration, sessions, CSRF, logout, account settings, scopes, admin boundaries, tenant/project membership, and API keys end to end.
- Define and enforce canonical ownership checks for every durable resource. Apply deny-by-default authorization in backend services and routes, not just UI visibility.
- Create or reconcile the canonical resource identity/reference contract used by conversations, projects, sources, collections, research missions, notes, jobs, datasets, code work, and artifacts. Identifiers and signed capability tokens must not bypass owner/project authorization.
- Define the product's consent, retention, export, deletion, connector-revocation, and audit contracts. Make untrusted source content and prompt injection unable to grant authority or alter system policy.
- Produce a negative authorization matrix covering unauthenticated, wrong owner, wrong project, wrong tenant, read-only, revoked grant, stale session, and admin-only requests. Prove resource isolation with at least two distinct principals.

### 3. Shared backend contracts and durability

- Reconcile the provider/model gateway so every production model/provider path has stable typed contracts, policy evaluation, scoped secret references, data-class limits, timeout/cancellation behavior, and attributable usage/error records.
- Keep one canonical structured content protocol and renderer contract. Ensure typed blocks, citations, errors, streamed partial content, persistence, and previews preserve semantics without parallel renderers.
- Reconcile asset/artifact storage and resource lineage. Define owner, project scope, content type, version/hash, source lineage, retention, export, and delete behavior before surfaces add more artifact types.
- Make migrations deterministic, checksummed, ordered, fail-closed before readiness, and safe for concurrent startup. Document store ownership and forward-recovery behavior. Reuse the existing platform/Sydney stores and job runtime where they meet the contract; do not add a second queue or worker system.
- Define API error, pagination, idempotency, optimistic concurrency, partial result, and status vocabulary consistently across the typed frontend client and backend.

### 4. Unified shell and shared interaction patterns

- Make the V5 shell the obvious primary entry: clear navigation for Chat, Home, Projects, Sources, Library, Research, Shelf, Missions, Compute, Engineering, and Studio; global search/command entry; account, privacy, settings, help, and activity access.
- Establish deep-link, refresh, back-navigation, route authorization, not-found, loading, empty, stale, partial, blocked, failed, and retry patterns. No UI action may imply persistence or execution before the backend confirms it.
- Establish keyboard and screen-reader semantics, focus handling, reduced-motion behavior, responsive breakpoints, and shared form/dialog/table patterns as shell-level contracts rather than per-page exceptions.
- Ensure V5's frontend API target is explicit and configurable per environment. Development proxying must terminate at the canonical V5 backend; production origins and CORS/trusted-host settings must be deliberate.

## Step 1 completion gate

Do not start Step 2 until all are true:

- The current-HEAD capability ledger and route/store/authorization map exist and agree with the source tree.
- All product-wide architecture decisions needed by Steps 2–5 are recorded, including which proposals are approved, which require owner choice, and what evidence will decide acceptance.
- The canonical identity, resource, authorization, provider, content, artifact, API, migration, and shell contracts are implemented or have a specifically accepted continuation in a later step. No unresolved ambiguity is hidden as a feature flag.
- Cross-principal and cross-project negative authorization paths fail closed; privacy/export/delete boundaries have executable acceptance criteria.
- Existing focused backend checks, frontend typecheck/build/unit checks, and contract checks pass on the exact SHA; regressions are classified with logs and ownership.
- The updated matrix identifies exact remaining work, owners, dependencies, and evidence. No prior reported test result is represented as a fresh run.

## Required handoff

Deliver the baseline ledger, architecture decisions, route/resource/authorization map, migration and deployment topology, updated capability matrix, test evidence, unresolved decisions, and the exact commit/SHA. Stop for owner decisions where provider, consent, retention, compatibility, or security boundaries are not settled; do not silently choose irreversible product policy.

## Coverage contract (added 2026-11-29)

This step owns: Proposal §§1–2.1 (product intent/principles), 3 (orchestration UX), 4.1–4.8 + 4.15–4.18 (identity/authz/resources/provider/content/artifacts/activity/storage/API), 5.1–5.2 + 5.4–5.6 (shell/truthful rendering/accessibility), 6 (security/privacy/safety), 7 (reliability/perf/scale/cost), 11 (architecture), 13 (final standard).

§12 domains owned here: Application shell, Security, Privacy, Platform operations, Integrations (contract layer only — connector implementations land in Step 4).

ADRs owned here: ADR-01 (identity), ADR-03 (provider gateway), ADR-04 (URNs), ADR-05 (storage), ADR-07 (flags). ADR-02/06/08/09/10 contracts are consumed here but implemented in later steps.
