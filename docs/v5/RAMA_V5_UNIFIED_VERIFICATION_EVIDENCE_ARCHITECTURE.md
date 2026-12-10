# RAMA V5 — Unified Verification & Evidence Architecture
**Preparation resource · Version 0.1 · 26 November 2026**

**Status:** Planning specification. It is not an implementation authorization, phase acceptance, merge approval, or release approval.

## 1. Purpose

Rama V5 is delivered as one integrated system across ten phases. Its verification model must therefore connect product requirements, architectural decisions, implementation work, tests, security controls, operational evidence, acceptance decisions, and release records.

This document defines that shared verification and evidence architecture. It is intended to prevent four recurring failure modes:

1. A work package is declared complete because its author reports that tests pass, without an independently reviewable evidence trail.
2. A test exists but does not prove the requirement it is cited against.
3. A phase is accepted locally while its changes break a cross-phase workflow or an earlier invariant.
4. The project loses track of which claims are verified, reported, assumed, deferred, waived, or still unknown.

The system must make the status of every important claim inspectable. It must never convert missing evidence into a pass.

## 2. Governing principles

### 2.1 Evidence before status

A status is a conclusion derived from evidence, not a substitute for evidence. Every accepted requirement must point to one or more evidence records and an explicit review decision.

### 2.2 Distinguish implementation from acceptance

Use the lifecycle:

`prepared → implemented → reviewed → accepted → integrated → released`

These states are not interchangeable. A commit can be implemented but unreviewed. A work package can be accepted but not yet integrated. A phase can be integrated but not released.

### 2.3 Preserve provenance

Every evidence record identifies its origin: author, tool or system, timestamp, source commit, environment, command or procedure, artifact location, and integrity digest where practical.

### 2.4 Independent challenge

The implementer may provide evidence, but acceptance requires review by a person or role that did not author the implementation. For high-risk controls, require a separate adversarial or security review.

### 2.5 Fail closed on uncertainty

Unknown, stale, incomplete, contradictory, or unverifiable evidence must remain visibly unresolved. Do not silently treat it as a pass.

### 2.6 Verify outcomes, not just code paths

A test that invokes a method does not prove the intended security, data-integrity, usability, or recovery outcome. Acceptance evidence must assert the observable property.

### 2.7 Preserve V4

Every phase must identify its V4 compatibility surface and provide regression evidence for affected routes, services, data formats, user workflows, and deployment paths.

### 2.8 Minimize process overhead

Use a small common evidence vocabulary and reusable templates. Do not require a heavyweight ceremony for low-risk documentation-only changes. Scale evidence depth to impact and risk.

## 3. Scope

The architecture applies to:

- Product and system requirements.
- Architecture decisions and interface contracts.
- Phase plans and work packages.
- Code changes, migrations, configuration and infrastructure.
- Unit, integration, contract, end-to-end, security, performance and recovery tests.
- Manual exploratory tests and usability reviews.
- Operational runbooks and deployment records.
- Phase acceptance, integration decisions and V5 release graduation.

It does not prescribe a particular test framework, CI vendor, database, telemetry vendor, or issue tracker. Those choices must be reconciled with the live repository and accepted ADRs.

## 4. Canonical verification objects

The following entities form the logical model. They may initially be represented in Markdown/YAML/JSON and later implemented in a repository-backed registry. Do not introduce a database service solely to store these records until repository evidence demonstrates that it is needed.

### 4.1 Requirement

A requirement is a testable statement of an expected system property.

Required fields:

- `requirement_id`: stable identifier, e.g. `V5-SEC-012`.
- `title`: concise name.
- `statement`: one normative, testable claim.
- `rationale`: why it exists.
- `scope`: phase, subsystem, workflow or product-wide.
- `criticality`: `critical | high | medium | low`.
- `risk_tags`: security, privacy, data-integrity, availability, compatibility, accessibility, performance, correctness, usability.
- `acceptance_method`: test, inspection, analysis, demonstration, operational evidence, or combination.
- `owner_role`: accountable role, not necessarily an individual.
- `source_refs`: master-plan section, ADR, specification or user decision.
- `status`: derived lifecycle state.
- `last_reviewed_at`: date of last substantive review.

Requirements must be atomic enough to verify. Split compound requirements when one part could pass while another fails.

### 4.2 Contract

A contract defines an externally observable interface or invariant between components.

Fields:

- `contract_id`
- `producer` and `consumer`
- `inputs`, `outputs`, errors and state transitions
- authorization and trust assumptions
- compatibility/versioning rules
- invariants and prohibited behaviours
- contract tests and fixtures
- owner and review state

A contract must describe failure behaviour, not only the successful path.

### 4.3 Work package

A work package is a bounded implementation unit.

Fields:

- `wp_id`, title, phase and objective
- dependencies and explicit non-goals
- branch/worktree and owned paths
- implementer and reviewer roles
- requirements and contracts addressed
- deliverables
- test/evidence plan
- migration and rollback impact
- security/privacy impact
- acceptance criteria
- status and exact source commit

A work package cannot be accepted solely because its branch exists or its report says complete.

### 4.4 Evidence record

An evidence record is a specific artifact or observation that supports or challenges a requirement.

Minimum fields:

- `evidence_id`
- `evidence_type`
- `subject_refs`: requirements, contracts, work packages, risks or decisions
- `result`: `pass | fail | inconclusive | not_run`
- `claim`: exactly what this evidence demonstrates
- `source_commit`: full immutable commit SHA where code is involved
- `environment`: OS, runtime, dependency lock, configuration class, database/runtime mode as relevant
- `procedure`: command, test name, manual steps, or analysis method
- `observed_at`
- `producer`
- `artifact_ref`: log, report, test output, recording, benchmark, trace, screenshot, or repository path
- `integrity`: digest or immutable provider identifier where practical
- `limitations`: what the evidence does not prove
- `review_state`: pending, accepted, rejected, superseded

Do not store secrets, tokens, raw private user data, or sensitive production payloads in evidence artifacts. Redact or synthesize fixtures.

### 4.5 Finding

A finding records a defect, gap, ambiguity, contradiction or risk.

Fields:

- `finding_id`
- severity and affected requirements
- reproducible observation
- expected versus actual behaviour
- affected commit/environment
- exploitability or impact assessment where relevant
- owner and remediation
- retest evidence
- disposition: open, fixed-awaiting-retest, accepted-risk, deferred, closed

A finding is not closed by a code change alone. It is closed when the fix is reviewed and the relevant retest evidence passes.

### 4.6 Decision

A decision records a deliberate acceptance, rejection, waiver, deferral or scope change.

Fields:

- `decision_id`
- decision type
- exact subject and scope
- alternatives considered
- rationale
- approver and date
- supporting evidence
- expiry/revisit condition if temporary
- affected requirements and risks

Waivers must be explicit, narrow, time-bounded where possible, and never used to waive a non-negotiable safety, security or data-integrity invariant.

### 4.7 Release record

A release record binds a release candidate to the exact code, configuration, migrations, evidence set, known limitations, approvals and rollback plan.

Fields include release ID, source commit/tag, build artifact digest, dependency lock, migration set, feature-flag profile, environment, acceptance decisions, unresolved findings, rollout plan, rollback trigger, recovery owner and post-release checks.

## 5. Evidence taxonomy

Use a controlled vocabulary so reports can be compared across phases.

| Type | What it can establish | Typical limitation |
|---|---|---|
| Unit test | Local logic and boundary behaviour | Does not prove integration |
| Contract test | Producer/consumer compatibility | Does not prove full workflow |
| Integration test | Real component interaction | Depends on test environment fidelity |
| End-to-end test | User-visible workflow across components | May cover only selected paths |
| Security test | Specific threat/control behaviour | Does not prove absence of all vulnerabilities |
| Static analysis | Detectable source/configuration patterns | Tool coverage and false positives |
| Dependency audit | Known vulnerable dependency versions | Does not prove runtime safety |
| Performance benchmark | Measured behaviour under stated load | Applies only to stated environment/workload |
| Reliability/fault test | Behaviour under injected failure | Limited to tested faults |
| Migration rehearsal | Upgrade/rollback behaviour on representative data | Does not guarantee every production dataset |
| Manual inspection | Human-reviewed property or artifact | Reviewer and checklist must be recorded |
| Usability evaluation | Observed user task success/friction | Sample and context limitations |
| Operational exercise | Runbook and response readiness | Must record exercise scope |
| Provenance/trace audit | Traceability and lineage | Does not by itself establish correctness |

A test result is meaningful only when its scope, version, environment, command and assertions are available.

## 6. Evidence strength and acceptance rules

### 6.1 Evidence strength

Use four practical levels:

- **E0 — Assertion:** statement without inspectable supporting artifact. Never sufficient for acceptance.
- **E1 — Artifact:** source, report, test file or screenshot exists, but execution or outcome is not demonstrated.
- **E2 — Executed evidence:** reproducible execution output tied to a commit and environment.
- **E3 — Independently reviewed evidence:** E2 evidence reviewed by an independent reviewer, with scope and limitations assessed.

Critical and high-risk requirements generally require E3. A narrowly scoped documentation requirement may be accepted through independent inspection rather than executable tests.

### 6.2 Requirement status derivation

A requirement can be:

- `not_started`
- `in_progress`
- `implemented`
- `evidence_pending`
- `under_review`
- `accepted`
- `blocked`
- `waived`
- `deferred`
- `rejected`

Status is derived from the requirement's linked work and evidence. A manual status override must be recorded as a decision and cannot hide failed or missing evidence.

### 6.3 Acceptance logic

A requirement is accepted only if:

1. Its statement is clear and testable.
2. Its source and scope are known.
3. All mandatory acceptance methods have been executed.
4. Evidence is tied to the relevant source commit and environment.
5. Assertions demonstrate the expected outcome.
6. No unresolved finding invalidates the result.
7. An independent reviewer accepts the evidence and limitations.
8. Any exception is recorded as an authorized decision.

### 6.4 No green-by-aggregation

A large passing suite does not automatically accept every requirement. A passing suite can contain no test for a particular requirement, weak assertions, skipped cases, or tests that exercise mocks instead of the real service. Map tests to the exact properties they prove.

## 7. Traceability graph

The core graph is:

`Product goal → Requirement → Contract / ADR → Work package → Commit → Test or inspection → Evidence record → Finding / Review → Acceptance decision → Integration record → Release record`

Rules:

- Every high/critical requirement must link to at least one verification method.
- Every accepted work package must link to its exact commit and evidence.
- Every production migration must link to rehearsal, backup and rollback evidence.
- Every security control must link to a threat or risk and a test/inspection.
- Every release gate must link to accepted requirements and unresolved-risk decisions.
- Evidence may support multiple requirements, but the claim must be explicit for each mapping.
- A requirement may have multiple evidence records; contradictory evidence must remain visible.
- Superseded evidence remains historically traceable and is never silently overwritten.

## 8. Cross-phase verification

The ten phases create shared workflows. The verification architecture must test these workflows across boundaries rather than treating each phase as a silo.

### 8.1 Core cross-phase journeys

1. **Source to research answer:** user explicitly captures a source, source is safely processed, normalized content retains provenance, retrieval selects eligible evidence, claims are checked, citations resolve and support the answer.
2. **Research to Shelf Notes:** user explicitly saves selected material, authorship and source provenance remain distinct, generated synthesis is labelled, promotion is explicit and reversible.
3. **Mission to durable execution:** a mission is planned, authorization is checked, execution is persisted, interruption/restart is handled, results are verified and user-visible status remains truthful.
4. **Dataset to reproducible analysis:** source dataset is versioned, transformations are inspectable, execution is isolated, outputs trace to inputs and parameters, numerical checks are recorded.
5. **Engineering mission to reviewed patch:** repository is inspected, plan is proposed, workspace is isolated, commands are policy-controlled, tests run, patch is reviewed and user approval governs consequential actions.
6. **Personal context to answer:** relevant context is selected within scope, provenance and freshness are visible, explicit current instruction overrides inferred preference, and correction/deletion propagates.
7. **V4 continuity:** existing user journeys remain functional while V5 capabilities are progressively enabled.
8. **Export and restore:** user data and provenance are exported, integrity is checked, restoration is rehearsed and permissions/privacy boundaries remain intact.

Each journey needs:
- Preconditions and user intent.
- Component boundaries and contracts.
- Expected state transitions.
- Security/privacy checks.
- Positive and negative paths.
- Fault/interruption path.
- Observable success criteria.
- Test data and cleanup.
- Evidence capture and reviewer.

### 8.2 Cross-phase test ownership

Assign one journey owner and named component owners. No team may declare a journey passed by testing only its own service. The journey owner coordinates integration evidence; each component owner supplies contract evidence.

## 9. Test architecture

### 9.1 Test pyramid, with explicit integration depth

- Fast unit tests for deterministic local logic.
- Contract tests for service and API boundaries.
- Real-service integration tests for databases, queues, retrieval and policy enforcement.
- End-to-end tests for user journeys and progressive disclosure.
- Targeted adversarial, performance, fault and migration tests.

Do not optimize solely for the number of unit tests. Real-service tests are mandatory where mocks could conceal authorization, persistence, transaction, schema or lifecycle defects.

### 9.2 Test quality requirements

Tests should:
- Assert the security or product property, not merely status code or method invocation.
- Include negative and adversarial cases.
- Use realistic schema and production-like service boundaries.
- Avoid shared mutable state and order dependence.
- Be deterministic or document controlled nondeterminism.
- Clean up temporary databases, files, browser profiles and processes.
- Record skips, xfails and xpasses; explain each.
- Avoid relying on private implementation details unless testing a deliberate invariant.
- Include regression tests for every accepted defect.

### 9.3 Test result interpretation

Report at minimum:
- total collected, passed, failed, skipped, xfailed, xpassed;
- exact command and working directory;
- commit SHA;
- environment and dependency lock;
- duration;
- warnings and flaky/retried tests;
- test subsets and whether the full suite ran;
- whether results were produced by implementer or independently reproduced.

An `xpass` is not a pass to ignore. Review whether the expected failure condition has been fixed and remove or update the marker intentionally.

## 10. Security and trust evidence

Every phase must maintain a lightweight threat/control/evidence mapping.

Minimum domains:
- Identity, authentication and authorization.
- Tenant and resource-scope isolation.
- Secrets and credential handling.
- Untrusted source content and prompt injection.
- SSRF, file parsing and browser isolation.
- Tool execution, terminal and code sandbox boundaries.
- Approval and separation of duties.
- Data retention, deletion, export and privacy.
- Supply chain, dependency and build integrity.
- Logs, traces and evidence redaction.
- Backup, restore and incident response.

For each control record:
- threat scenario;
- trust boundary;
- preventive control;
- detection/monitoring control;
- failure mode;
- test or inspection;
- evidence;
- residual risk and owner.

Do not describe a control as “secure” in the abstract. State which threat it mitigates and what has been tested.

## 11. Data integrity and migration evidence

All schema or persistent-data changes must provide:
- data ownership and lifecycle;
- migration preconditions and postconditions;
- idempotence expectations;
- transaction and concurrency assumptions;
- backup method and integrity check;
- dry-run or plan output where applicable;
- representative upgrade rehearsal;
- interruption/failure test;
- rollback or forward-recovery procedure;
- compatibility with old application versions during rollout;
- post-migration verification queries;
- retention and deletion impact.

For SQLite-backed stores, evidence must distinguish persistent journal settings from per-connection settings, identify actual connection owners, and include cross-process contention tests where concurrent access is expected.

Never run destructive migration experiments on user or production data to create acceptance evidence.

## 12. Performance and reliability evidence

Benchmarks must state:
- workload shape and dataset size;
- concurrency and duration;
- hardware/OS/runtime;
- warm/cold cache conditions;
- measurement method and sample count;
- percentile latency, throughput and resource use;
- baseline and target;
- error rate and saturation behaviour;
- limitations and repeatability.

Reliability evidence should include relevant:
- process restart;
- service timeout;
- database busy/locked conditions;
- network loss;
- partial write/interrupted task;
- worker crash;
- disk pressure;
- corrupted or malformed input;
- recovery and retry behaviour.

Do not claim a universal performance improvement from a single machine benchmark.

## 13. Observability and operational evidence

For each production-capable subsystem define:
- health and readiness semantics;
- structured logs with correlation IDs;
- metrics and meaningful alert thresholds;
- trace propagation across service boundaries where appropriate;
- audit events for consequential actions;
- redaction and retention rules;
- operator runbook;
- incident escalation and recovery owner.

Observability must not leak private content or credentials. A health endpoint must distinguish process liveness from dependency readiness and actual user-facing capability.

## 14. CI and evidence automation

### 14.1 Appropriate automation

Automate repeatable checks:
- formatting, linting and type checks;
- unit and contract suites;
- selected real-service integration suites;
- dependency and secret scanning;
- static security checks;
- migration-plan validation;
- frontend build and route checks;
- selected end-to-end journeys;
- artifact and dependency-lock provenance.

### 14.2 What automation cannot decide alone

CI cannot independently decide:
- whether a requirement is well specified;
- whether evidence actually proves a product claim;
- whether residual risk is acceptable;
- whether a UX workflow is understandable;
- whether a migration is safe for every real dataset;
- whether V5 is ready for release.

Those require review and explicit decisions.

### 14.3 CI evidence bundle

For each candidate commit, produce a compact bundle containing:
- commit SHA and branch;
- workflow identity and run URL/ID;
- job matrix and environment;
- test summary with skips/xfails/xpasses;
- static/security/dependency results;
- build artifact digest;
- migration validation result;
- linked requirement IDs;
- generated findings;
- timestamp.

If CI is unavailable, report the gap. Do not substitute a local run and label it CI.

## 15. Phase acceptance protocol

Every phase follows the same sequence:

1. **Preparation:** scope, dependencies, contracts, requirements, risks and evidence plan are reviewed.
2. **Implementation:** bounded work packages are implemented on isolated branches/worktrees.
3. **Submission:** implementer supplies commit, changed paths, tests, evidence, deviations, risks and known limitations.
4. **Independent review:** reviewer inspects code, contracts, tests and evidence; challenges weak assertions and missing cases.
5. **Remediation:** findings are fixed on the branch; regression evidence is added.
6. **Acceptance decision:** orchestrator records accepted, conditionally accepted, rejected or blocked, with exact scope.
7. **Integration:** accepted work is integrated under the approved merge procedure; integration tests rerun against the resulting commit.
8. **Post-integration review:** verify no conflict-resolution regressions, lost tests or changed assumptions.
9. **Phase exit:** all mandatory gates and cross-phase dependencies are satisfied.
10. **Archive:** preserve evidence and decision records for later audits and V5 graduation.

A conditionally accepted phase is not a fully accepted phase. Conditions must be finite, explicit and testable.

## 16. Phase-level acceptance matrix

Each phase must produce the following evidence:

| Phase | Minimum verification focus |
|---|---|
| 0 — Baseline | V4 inventory, baseline test/build, route and workflow inventory, data ownership, known risks |
| 1 — Foundations | policy contracts, flags default-off, approval invariants, migration runner, resource resolution, V4 regression |
| 2 — Intake | source lifecycle, parser isolation, SSRF/browser controls, provenance, dedup/versioning, explicit ingestion |
| 3 — Research | claim/evidence relations, citation support, source independence, contradiction and uncertainty |
| 4 — Shelf Notes | authorship, provenance, revisions, explicit promotion, scope, export/deletion |
| 5 — Missions | durable state, restart/retry, authorization, cancellation, audit and truthful progress |
| 6 — Computation | reproducible transformations, isolation, numerical validation, provenance and resource limits |
| 7 — Engineering | repository/workspace isolation, command policy, patch integrity, tests, review and approval |
| 8 — Learning | context authority/scope/freshness, user correction, consent, privacy and non-manipulative discovery |
| 9 — Graduation | integrated journeys, V4 compatibility, migration/restore, security, performance, release and rollback |

This matrix is a floor, not a substitute for each phase's detailed blueprint and repository-derived tests.

## 17. V5 graduation gates

V5 may be proposed for release only when all mandatory gates have evidence and explicit approval.

### Gate G1 — Product coherence
The ten phases form one coherent user experience. Core journeys work end-to-end without contradictory state or duplicated sources of truth.

### Gate G2 — V4 compatibility and migration
Supported V4 upgrade paths are rehearsed. Existing workflows, data and rollback/recovery are verified. Known compatibility limitations are documented.

### Gate G3 — Security and trust
Threat model is current; critical/high findings are closed or explicitly dispositioned by authorized decision-makers. No unapproved critical vulnerability or boundary bypass remains.

### Gate G4 — Data integrity and user control
Ownership, provenance, deletion, export, backup and restoration work as specified. No silent promotion or unauthorized cross-scope access.

### Gate G5 — Intelligence and evidence integrity
Research claims, citations, computed results and generated artifacts retain traceability. The system distinguishes sourced facts, inference, uncertainty and computation.

### Gate G6 — Reliability and recovery
Relevant failures, interruption, restart, retry and restore paths have been exercised. Operational owners and runbooks exist.

### Gate G7 — Performance and resource control
Representative workloads meet approved targets or have explicitly accepted limitations. Resource limits and graceful degradation are verified.

### Gate G8 — UX and accessibility
Primary workflows are usable, accessible to the agreed baseline, and progressively disclose complexity without hiding important states or permissions.

### Gate G9 — Operational and release readiness
Builds are reproducible, configuration is documented, observability is adequate, deployment and rollback are rehearsed, and support procedures are ready.

### Gate G10 — Governance and evidence completeness
All mandatory requirements map to reviewed evidence. Findings, waivers, deferred items and residual risks are visible. The final go/no-go decision is recorded by the authorized approver.

No weighted average can compensate for a failed mandatory gate.

## 18. Release candidate governance

A release candidate must be immutable and identified by:
- source commit/tag;
- build artifact digest;
- dependency lock and build environment;
- migration bundle;
- configuration/feature-flag profile;
- evidence bundle;
- open findings and waivers;
- rollout and rollback plan.

### 18.1 Go/no-go checklist

Before rollout:
- all mandatory gates pass;
- no unapproved critical/high finding remains;
- backup and restore evidence is current;
- migration plan and rollback/forward recovery are approved;
- monitoring and alerts are active;
- support/on-call ownership is assigned;
- feature flags and kill switches are verified;
- user communication and known limitations are prepared;
- explicit go decision is recorded.

### 18.2 Staged rollout

Use stages appropriate to the deployment model, for example:
1. internal verification environment;
2. controlled opt-in cohort;
3. limited production exposure;
4. broader rollout;
5. general availability.

At each stage, define observation period, health indicators, abort thresholds, responsible decision-maker and rollback procedure. Do not infer rollout safety from elapsed time alone.

### 18.3 Rollback

Rollback planning must distinguish:
- application rollback;
- configuration/feature-flag rollback;
- schema rollback;
- data restoration;
- forward repair when destructive schema reversal is unsafe.

Never promise a database rollback unless the migration is demonstrably reversible. Where rollback is unsafe, define tested forward recovery and restore options before rollout.

## 19. Roles and separation of duties

| Role | Responsibility |
|---|---|
| Product/orchestration owner | Scope, priorities, architecture coherence, acceptance and release recommendation |
| Implementer | Code, tests, implementation report and first-line evidence |
| Independent reviewer | Code, contracts, test quality, evidence sufficiency and findings |
| Security reviewer | Threat/control assessment and adversarial validation for high-risk changes |
| Data/migration owner | Data lifecycle, migration rehearsal, backup/restore and integrity |
| Operations owner | Deployment, observability, runbooks, incident and rollback readiness |
| Release approver | Explicit go/no-go decision within granted authority |

One person may hold multiple roles on low-risk work, but the implementer must not be the sole approver of their own high-risk change. Consequential actions remain subject to user authorization and established policy.

## 20. Parallel work and integration discipline

Parallel work is encouraged only when ownership and integration boundaries are explicit.

Every parallel work package must declare:
- branch/worktree;
- exclusive file ownership or agreed shared-interface protocol;
- contracts consumed and produced;
- dependencies and expected commit base;
- fixture/schema ownership;
- integration order;
- test responsibilities;
- conflict-resolution owner.

Shared contract changes require coordination before implementation. No branch should silently redefine a shared schema or state machine.

Integration sequence:
1. freeze and record candidate commits;
2. verify each branch's base and ancestry;
3. integrate in dependency order;
4. resolve conflicts with contract owners;
5. run focused regression suites;
6. run cross-phase integration journeys;
7. inspect final diff and generated artifacts;
8. record resulting commit and evidence;
9. accept integration separately from work-package acceptance.

## 21. Repository implementation strategy

Start with a lightweight repository-native representation. Candidate structure, subject to live-repository validation:

```text
docs/v5/verification/
  README.md
  requirements/
  contracts/
  work-packages/
  evidence/
  findings/
  decisions/
  journeys/
  phase-gates/
  release-candidates/
  schemas/
  templates/
```

Potential machine-readable schemas:
- `requirement.schema.json`
- `evidence.schema.json`
- `finding.schema.json`
- `decision.schema.json`
- `release_record.schema.json`

Do not duplicate authoritative requirements already maintained in `rama_v5.md`. Use stable IDs and references. If records are mirrored, define one source of truth and a validation process to prevent drift.

### 21.1 Suggested first implementation slice

1. Agree stable ID conventions.
2. Inventory existing Phase 0/1 reports and ADRs.
3. Create requirement/evidence/finding/decision templates.
4. Map Phase 1 acceptance requirements to tests and evidence.
5. Add a small validation script for required fields and dangling references.
6. Demonstrate the workflow on one accepted and one rejected finding.
7. Review usability before expanding across all phases.

This slice should not introduce a database, dashboard, service, or new runtime unless the repository demonstrates a real need.

## 22. Proposed work packages

These are candidate work packages, not authorized implementation tasks.

### VFY-01 — Repository and artifact inventory
Locate existing specs, ADRs, work-package reports, tests, acceptance records and release notes. Identify duplicates and source-of-truth conflicts.

### VFY-02 — Stable identifiers and traceability conventions
Define IDs for requirements, contracts, work packages, evidence, findings, decisions, journeys and release candidates.

### VFY-03 — Evidence record schema and templates
Create minimal human- and machine-readable evidence templates, including provenance and limitations.

### VFY-04 — Requirement-to-test mapping
Map current Phase 1 requirements to exact tests, commits, reports and review outcomes. Identify gaps.

### VFY-05 — Findings and decision ledger
Define finding lifecycle, severity, retest rules, waivers and decision records.

### VFY-06 — Contract and cross-phase journey catalogue
Inventory shared contracts and define end-to-end journeys with owners and acceptance assertions.

### VFY-07 — CI evidence bundle
Determine what existing CI can publish reliably; add a compact provenance-rich evidence summary without duplicating CI's own reporting.

### VFY-08 — Security/control evidence mapping
Map threats, controls, tests, findings and residual risks across phases.

### VFY-09 — Migration/recovery evidence standard
Define required rehearsal, backup, restore, interruption and rollback/forward-recovery records.

### VFY-10 — Phase acceptance and release gate templates
Standardize phase decisions and V5 graduation records.

### VFY-11 — Evidence validator
Build a small validator for schemas, references, required fields, stale commits and missing evidence. It must report errors honestly and never auto-accept.

### VFY-12 — Pilot and governance review
Pilot on Phase 1 and one later-phase preparation pack; assess overhead, clarity and auditability before broad adoption.

## 23. Acceptance criteria for this resource

This preparation resource is ready for repository reconciliation when:

- [ ] The live repository and current documentation inventory have been inspected.
- [ ] Existing acceptance/report conventions are reused where suitable.
- [ ] Stable identifiers do not conflict with existing IDs.
- [ ] Each evidence type has a clear claim boundary and limitations.
- [ ] Status derivation cannot hide missing or contradictory evidence.
- [ ] Phase 1 is used as the first pilot without retroactively changing its acceptance decision.
- [ ] Cross-phase journeys have explicit owners and observable assertions.
- [ ] Security, migration, V4 compatibility and recovery evidence are represented.
- [ ] CI automation is limited to verifiable machine checks.
- [ ] Human approval remains explicit for acceptance and release.
- [ ] The proposal does not introduce unnecessary infrastructure or duplicate sources of truth.
- [ ] Devin provides implementation cost, repository fit, risks and recommended sequencing before any implementation authorization.

## 24. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Process becomes bureaucratic | Keep schemas minimal; scale evidence to risk; pilot before expansion |
| Status becomes performative | Derive status from linked evidence and decisions |
| Test mapping becomes superficial | Record exact assertion and limitation for each mapping |
| Duplicate documentation drifts | Stable references and one authoritative source |
| CI green is mistaken for acceptance | Separate automated results from independent review |
| Sensitive data leaks into artifacts | Synthetic fixtures, redaction, access control and retention |
| Evidence becomes stale | Bind to commit/environment and mark superseded evidence |
| Parallel branches conflict | Explicit ownership, contracts and integration order |
| Waivers normalize unresolved risk | Narrow scope, rationale, approver, expiry and visible register |
| Release gates become subjective | Observable criteria and mandatory non-compensable gates |

## 25. Devin handoff protocol

When this resource is ready for repository review, Devin should:

1. Inspect the current repository and existing docs before proposing paths or schemas.
2. Identify any existing evidence, test-report, ADR, issue or acceptance conventions to reuse.
3. Compare the proposal with current Phase 1 acceptance workflow and the Phase 2–9 preparation packs.
4. Report conflicts, missing repository facts, duplicate sources of truth and implementation cost.
5. Recommend the smallest useful repository-native first slice.
6. Propose bounded work packages with file ownership and tests.
7. Make no implementation changes until separately authorized.
8. Preserve the exact distinction between implementer-reported, independently reproduced and independently reviewed evidence.

Required report:
- inspected commit and branch;
- files and conventions inspected;
- proposed repository layout and schema changes;
- existing assets to reuse;
- gaps and risks;
- implementation estimate and dependencies;
- test/validation plan;
- explicit questions requiring an architectural decision.

## 26. Orchestrator review checklist

Before approving implementation:
- Does this duplicate or conflict with `rama_v5.md`?
- Are the existing ADRs and accepted Phase 1 contracts respected?
- Is the model lightweight and repository-native?
- Are claims tied to exact evidence and commits?
- Can the system represent failure, uncertainty, contradiction and stale evidence?
- Are independent review and separation of duties preserved?
- Are user approvals explicit for consequential actions?
- Are V4 compatibility and migration evidence included?
- Are privacy and evidence redaction designed in?
- Does the proposal avoid a new runtime or database without justification?
- Can Phase 1 be represented faithfully without rewriting its historical decision record?
- Is there a clear, low-risk pilot and rollback plan?

## 27. Final architectural position

Rama V5 should not rely on memory, confidence, test counts, status badges or implementation reports to decide whether it is ready.

It should be able to answer, for every important claim:

- What exactly are we claiming?
- Why does the claim matter?
- Which requirement and contract define it?
- Which commit implements it?
- Which test or inspection verifies it?
- What did the test actually assert?
- In what environment did it run?
- Who produced and who reviewed the evidence?
- What does the evidence not prove?
- What findings or risks remain?
- Who accepted the result, and within what scope?
- Is it integrated and released, or merely implemented?

That is the purpose of the unified verification and evidence architecture: not paperwork for its own sake, but a reliable memory of what Rama V5 is, what it can do, what has been proven, what remains uncertain, and who authorized the next step.

**End of preparation resource.**
