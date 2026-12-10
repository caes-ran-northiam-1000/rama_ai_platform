---
title: Rama V5 Integration & Acceptance Framework
version: 0.1
status: Orchestration standard; applies immediately as a review framework
created: 2026-11-26
authority: Subordinate to rama_v5.md, accepted ADRs, and verified repository state
---

# RAMA V5 — INTEGRATION & ACCEPTANCE FRAMEWORK

## 0. Purpose

This document defines how Rama V5 work is verified, accepted, integrated and released. It supplements—not replaces—the authoritative `rama_v5.md`, accepted ADRs, the Build Kit, and the Future-Phase Preparation Pack.

Its purpose is to prevent a common failure in large software programmes: individually plausible work packages that do not compose into one secure, maintainable, recoverable product.

The framework applies to every V5 work package, parallel implementation lane, phase exit and release candidate. It is an orchestration and review standard, not a claim that repository automation already enforces every gate.

## 1. Authority and conflict resolution

Use this order when sources disagree:

1. Explicit user-approved product intent and `rama_v5.md`.
2. Accepted ADRs and subsequently approved decision records.
3. Verified current repository behavior, production paths and test evidence.
4. Accepted interface contracts and phase plans.
5. Build Kit and Future-Phase Preparation Pack.
6. Prototype examples, implementation reports and assumptions.

A lower-level document cannot silently override a higher-level authority. If two authoritative sources conflict, pause the affected scope, describe the conflict and impact, recommend a resolution, and obtain an explicit decision before irreversible work.

A report is evidence to inspect, not proof of acceptance. A green test count is useful only when the test command, environment, scope and actual result are known.

## 2. Work-package lifecycle and status vocabulary

Every package must have one explicit status:

- **Proposed** — outcome and rationale identified; not authorized for implementation.
- **Prepared** — scope, likely interfaces and acceptance intent described.
- **Repository-validated** — current code paths, existing equivalents, dependencies and test commands inspected.
- **Contract-ready** — required interfaces and compatibility rules reconciled with accepted contracts.
- **Implementation-ready** — owner, base commit, scope, tests, rollout and rollback are explicit.
- **In progress** — implementation is underway on a named branch/worktree.
- **Implemented** — code is present on a branch with a reproducible report; not yet accepted.
- **Reviewing** — independent source and test review is underway.
- **Accepted** — all applicable gates passed and the orchestrator explicitly approved the package.
- **Integrated** — accepted changes are merged or otherwise integrated at a recorded commit and integration checks pass.
- **Released** — the capability is enabled for the stated cohort/environment with operational evidence.
- **Deferred / Rejected** — not proceeding; rationale and conditions for reconsideration recorded.

Never use “done”, “complete”, “ready” or “shipped” without naming which of these states is meant.

## 3. Evidence standard

Each claim in an implementation report should be classified:

| Evidence class | Meaning | Acceptance use |
|---|---|---|
| E0 — Assertion | A person or report says it works | Leads only; never sufficient by itself |
| E1 — Static inspection | Relevant source, config, schema or diff inspected | Supports design and implementation review |
| E2 — Focused test | Reproducible unit or focused test with command and output | Supports local behavior claims |
| E3 — Integration test | Real application components, persistence and boundaries exercised | Required for cross-component behavior |
| E4 — System / E2E test | User-visible workflow exercised in a representative environment | Required for critical end-to-end journeys |
| E5 — Operational proof | Failure, recovery, backup/restore, load, rollout or rollback demonstrated | Required where the risk is operational or data-critical |

Evidence must be relevant to the claim. A unit test cannot prove production authorization. A schema test cannot prove migration recovery. A successful backup command cannot prove restore works.

Every test claim should include:
- exact commit SHA and branch;
- command and working directory;
- environment/runtime version and relevant configuration;
- pass/fail/skip counts and exit code;
- whether the result was run by CI or locally;
- known exclusions, unavailable secrets and untested paths;
- artifact/log reference where available.

Do not inflate confidence by adding test counts from unrelated suites. Distinguish tests written, tests executed, tests passed, tests skipped and tests not run.

## 4. Universal acceptance gates

Every package passes all applicable gates below. A package may be accepted with an explicit, bounded exception only when the risk is non-critical, the limitation is documented, a mitigation and owner exist, and the orchestrator records the exception. Critical security, data-integrity or V4-protection failures cannot be waived casually.

### G1 — Product and scope fidelity
- Maps to exact master-plan requirements and phase outcomes.
- Delivers the promised user capability without inventing unavailable backend behavior.
- Included and excluded scope is explicit.
- No hidden scope expansion or duplicate subsystem is introduced.

### G2 — Repository fit and architecture
- Existing V4/V5 services and patterns were inspected before creating equivalents.
- Ownership boundaries and dependency direction are clear.
- No unnecessary service, database, queue, identity system or parallel source of truth is introduced.
- Contracts are versioned where compatibility requires it.
- Decisions conform to accepted ADRs or are raised as proposed deviations.

### G3 — Security and authorization
- Authorization is enforced server-side at the authoritative boundary.
- Actor, tenant/workspace/project and resource scope are checked for every protected operation.
- Negative tests cover unauthenticated, unauthorized, cross-user and cross-project access as applicable.
- Untrusted documents, web content, tool output, code and model output cannot override policy or gain privileged execution.
- Secrets, credentials and sensitive payloads are not leaked through APIs, logs, traces, events, errors or exports.
- Remote processing respects data classification, provider policy and explicit approval requirements.

### G4 — Data integrity and lifecycle
- Data ownership, schema, versioning and migration path are documented.
- Writes are transactional where supported; partial failure semantics are explicit.
- Idempotency, duplicate delivery and concurrency behavior are tested where relevant.
- Retention, deletion, export, backup and restore effects are covered.
- Destructive or irreversible transformations require a reviewed migration and recovery plan.

### G5 — Contracts and integration
- API, event, resource, task and artifact contracts are compatible with accepted versions.
- Producers and consumers are identified; contract tests cover both sides where practical.
- Error, timeout, retry, cancellation and partial-success semantics are explicit.
- Stable IDs, provenance, timestamps, correlation and trace context survive handoffs.
- Feature flags and configuration defaults are safe and deterministic.

### G6 — Functional and quality tests
- Unit tests cover core logic and edge cases.
- Integration tests exercise actual boundaries, not only mocks or hand-built stubs.
- Security and negative tests cover the threat model.
- Regression tests cover affected V4 behavior and adjacent V5 contracts.
- E2E tests cover critical user journeys when user-visible behavior changes.
- Tests are deterministic, isolated and reproducible; flaky tests are reported rather than hidden.

### G7 — Reliability and operations
- Failure behavior is defined and observable.
- Background work uses the approved durable runtime when required; no hidden in-process substitute is represented as durable.
- Retry is bounded and safe; cancellation and restart behavior are defined.
- Metrics and logs are useful, privacy-conscious and redacted.
- Health, readiness and degraded states are truthful.
- Resource limits and cleanup behavior are covered for workers, browser sessions and temporary artifacts.

### G8 — UX, accessibility and user control
- UI reflects actual backend state and does not simulate completion.
- Loading, empty, partial, error, denied and recovery states are defined.
- User choices, approvals, overrides and destructive actions are explicit and reversible where possible.
- Keyboard, focus, responsive behavior and accessibility are tested for changed surfaces.
- Default interaction remains simple; advanced capability does not overwhelm ordinary use.

### G9 — Rollout and reversibility
- New capability is behind the agreed feature flag or rollout control where appropriate.
- Default state is safe; kill switch behavior is verified.
- Rollback or forward-recovery procedure is written and tested according to risk.
- Data changes remain compatible with the supported V4/V5 transition strategy.
- Telemetry can detect regressions without collecting unnecessary sensitive content.

### G10 — Documentation and honest handoff
- Implementation report, architecture notes and operator/user documentation match actual behavior.
- Known limitations, deferred work, external dependencies and residual risks are listed.
- Exact commits, paths, commands and test evidence are provided.
- Next dependency and any required decision are explicit.

## 5. Risk-tiered evidence requirements

Classify each package before implementation. If multiple tiers apply, use the highest.

| Tier | Typical changes | Minimum evidence before acceptance |
|---|---|---|
| T0 — Low | Copy, styling, isolated non-functional UI | E1 + E2; accessibility/snapshot check as relevant |
| T1 — Standard | Pure logic, non-sensitive read-only feature | E1 + E2 + targeted E3 |
| T2 — Boundary | API, auth, resource identity, provider routing, events, indexing | E1 + E2 + E3; security negatives; compatibility regression |
| T3 — Critical | Migrations, deletion, approvals, agent execution, secrets, cross-tenant data, browser/network fetch, code execution | E1 + E2 + E3 + relevant E4/E5; threat review; recovery/rollback proof |

No tier is exempt from honest reporting or V4 regression where V4 paths may be affected.

## 6. Branch and parallel-work integration protocol

### 6.1 Before work begins
Every branch must record:
- package ID and owner;
- exact base branch and base SHA;
- prerequisite package/contract commits;
- files and interfaces it expects to own;
- files/interfaces shared with other lanes;
- excluded scope;
- merge order dependencies.

Branches must not silently change base assumptions. If the base branch advances or a prerequisite contract changes, the owner reports the delta and rebases/reconciles deliberately.

### 6.2 Parallel lanes
- Use isolated branches/worktrees for independent work.
- Assign one clear owner per shared file or contract at a time.
- Parallelize discovery, tests and documentation freely; parallelize implementation only where interfaces and file ownership are stable.
- Do not let multiple agents independently redefine the same canonical model, migration runner, authorization helper or event schema.
- Shared-file conflicts are resolved by the package owner and orchestrator, not by accepting whichever branch merges first.
- Subagents report findings and commits to the lead; they do not merge or redefine scope.

### 6.3 Integration order
1. Validate prerequisites and accepted contract versions.
2. Review branch diff against its declared base.
3. Run package-specific tests.
4. Run contract tests across producer/consumer boundaries.
5. Integrate the lowest-level shared contract/foundation first.
6. Rebase dependent branches onto the accepted integration commit.
7. Run the combined affected suite and V4 regression subset.
8. Run full relevant CI and E2E before enabling the feature.
9. Record the integration SHA and evidence bundle.

A branch being “one commit ahead” or having no merge conflicts is not proof of safe integration.

### 6.4 Merge policy
- Implementation branches are not merged solely on the implementer's recommendation.
- Acceptance is a separate explicit decision from implementation completion.
- Do not merge a package with unresolved critical security, data-integrity or compatibility findings.
- Do not merge a dependent package before its prerequisite contract is accepted.
- Prefer small, reviewable integration units over a large all-at-once merge.
- Preserve a known-good V4 tag/branch and a recoverable V5 integration point.

## 7. V4 protection and compatibility gate

V4 is the protected baseline until an explicit V5 graduation decision. For every package, classify impact:

- **No V4 impact:** isolated additive change; prove import/build/test compatibility.
- **Indirect V4 impact:** shared module, settings, router, dependency, DB helper or frontend shell; run targeted V4 tests and relevant end-to-end smoke.
- **Direct V4 behavior/data impact:** route, schema, retrieval, provider, auth, job, migration or user workflow changes; require expanded V4 regression and data recovery evidence.

Required safeguards:
- V5 flags default OFF unless an accepted rollout decision says otherwise.
- V4 routes, registries, jobs and settings do not accidentally consume V5 behavior.
- V5 does not rewrite or reinterpret V4 data without a reviewed migration.
- No shared dependency upgrade is accepted without compatibility tests.
- V4 baseline commands and current stable tag are re-verified from the live repository; historical reports are not assumed current.
- Preserve V4 deployability and rollback throughout the agreed transition period.

## 8. Contract and dependency governance

Maintain a contract register containing:
- contract name and purpose;
- canonical owner and source path;
- schema/version;
- producers and consumers;
- authorization and data-classification semantics;
- compatibility/deprecation policy;
- test fixtures and contract-test location;
- status: proposed, accepted, deprecated or retired.

A contract is not stable merely because a Pydantic or TypeScript type exists. It is stable when semantics, validation, authorization, error behavior, versioning and consumer expectations are understood and tested.

Dependency rules:
- Downstream phases consume accepted contracts; they do not invent replacements.
- If a contract is incomplete, downstream preparation may continue, but implementation must use a narrow adapter or wait.
- Avoid speculative schema freezing. Version only after real consumers and invariants are known.
- Breaking changes require a migration/deprecation plan and explicit approval.

## 9. Decision and deviation control

A deviation report must state:
1. Original requirement/ADR and exact reference.
2. Repository evidence that makes the original approach unsuitable.
3. Proposed alternative and at least one rejected option where material.
4. Security, data, UX, performance and operational impact.
5. Migration/compatibility implications.
6. Tests needed to prove the alternative.
7. Whether the change is reversible.
8. Decision owner and required approval.

No implementation report may quietly relabel a deviation as an implementation detail.

## 10. Defect severity and acceptance disposition

| Severity | Definition | Default disposition |
|---|---|---|
| S0 — Critical | Exploitable auth bypass, cross-tenant exposure, secret compromise, destructive data loss, arbitrary privileged execution | Block acceptance and integration; remediate immediately |
| S1 — High | Material security weakness, broken recovery/migration, major data corruption, core workflow unusable | Block acceptance unless a narrowly scoped temporary containment is explicitly approved |
| S2 — Medium | Important behavior incorrect, significant regression, incomplete failure handling or accessibility issue | Normally block package acceptance; exception requires owner and deadline |
| S3 — Low | Limited defect with workaround and no material trust/data risk | May accept with tracked issue and release note |
| S4 — Polish | Cosmetic or minor refinement | May defer to backlog |

Acceptance outcomes:
- **Accept:** all applicable gates pass.
- **Accept with conditions:** only non-blocking bounded issues remain; conditions, owner and deadline recorded.
- **Remediate:** changes required on the same branch/package before acceptance.
- **Defer:** dependency or evidence is not ready.
- **Reject:** approach violates product intent, architecture or trust requirements.

## 11. Required implementation handoff report

Every Devin handoff should use this exact outline:

1. Package ID, title and status.
2. Branch, base SHA, implementation SHA and whether pushed.
3. Objective and exact scope delivered.
4. Files changed and why.
5. Existing repository paths/services reused.
6. Contract/schema changes and version impact.
7. Authorization, trust and data-lifecycle behavior.
8. Tests added, with exact commands, environment, counts and exit codes.
9. Regression suites run and not run; explain omissions.
10. Runtime/API/E2E evidence and screenshots/logs where relevant.
11. V4 compatibility statement with evidence.
12. Feature-flag defaults, rollout, kill switch and rollback.
13. Deviations from ADRs, plans or work-package scope.
14. Known defects, risks, limitations and external dependencies.
15. Next dependency and recommended action.

The report must distinguish “implemented” from “accepted” and must never claim a test passed if it was not executed.

## 12. Orchestrator review sequence

For each returned package, the orchestrator performs the following sequence:

1. **Provenance check:** verify repository, branch, base SHA, commit SHA and changed paths.
2. **Diff review:** inspect actual source and tests; do not rely only on the report.
3. **Requirement trace:** map delivered behavior to master-plan requirements and package acceptance criteria.
4. **Architecture review:** check reuse, boundaries, dependency direction and ADR compliance.
5. **Trust review:** inspect auth, tenant scope, input trust, secrets, provider routing and approval enforcement.
6. **Data review:** inspect persistence, migrations, idempotency, concurrency, retention, deletion and recovery.
7. **Test review:** inspect test quality and run evidence; identify mock-only or untested boundaries.
8. **Regression review:** verify impact classification and V4 test coverage.
9. **Operational review:** inspect flags, observability, failure handling and rollback.
10. **Disposition:** record accept/remediate/defer/reject with reasons and next action.

The reviewer should actively search for negative cases and bypass paths, not merely confirm the happy path.

## 13. Phase exit gate

A phase exits only when:
- all committed phase outcomes are delivered or explicitly deferred;
- cross-package contracts are accepted and integrated;
- critical user journeys pass end to end;
- security and data-lifecycle requirements for that phase pass;
- V4 compatibility impact is demonstrated;
- operational, observability and rollback requirements are met;
- unresolved risks have owners and explicit dispositions;
- documentation and capability status match reality;
- the orchestrator records a phase acceptance decision against an exact integration commit.

A phase may be partially usable before exit, but it must be labelled accordingly and must not imply the whole phase is complete.

## 14. V5 graduation gate

V5 graduation is a separate product/release decision. It requires the complete Phase 9 dossier described in the master plan and Future-Phase Preparation Pack, including:
- exact release commit and build provenance;
- full relevant test matrix and CI evidence;
- independent security review and disposition of findings;
- V4 regression and transition/recovery statement;
- migration rehearsal, backup and demonstrated restore;
- performance measurements against declared budgets;
- accessibility and critical-journey review;
- data retention/deletion/export verification;
- operational runbooks, alerting and incident/rollback drills;
- known limitations and accepted risks;
- truthful capability matrix;
- explicit graduation approval.

No feature count, elapsed schedule or green unit-test total substitutes for this evidence.

## 15. Current application to Phase 1

This framework is effective immediately as the orchestrator's review standard. It does not change Devin's active scope or imply that WP-01R or WP-02 has passed.

For the current work:
- WP-01R remains a remediation/acceptance task on its existing branch; inspect the actual updated diff and tests before acceptance.
- WP-02 remains an independent storage-foundations branch; review the live database inventory, manifest completeness, migration runner safety and recovery tests before acceptance.
- Neither branch is merged merely because implementation reports say it is complete.
- Reconcile both branches against the accepted Phase 1 contracts and current `main` before integration.
- Keep V5 feature flags safe by default and preserve V4 behavior.

## 16. Change control for this framework

This framework is version 0.1. It may be refined as real V5 integration exposes gaps. Changes must preserve the core principles: evidence-based acceptance, explicit status, secure boundaries, data recoverability, V4 protection and one coherent architecture.

It is subordinate to `rama_v5.md` and accepted ADRs. If a later accepted ADR changes a gate, update this document and record the rationale rather than allowing silent drift.
