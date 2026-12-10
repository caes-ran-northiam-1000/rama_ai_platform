# RAMA V5 — PHASE 9
# Integrated Hardening, Migration & V5 Graduation Blueprint

**Document:** `RAMA_V5_PHASE_9_INTEGRATED_HARDENING_MIGRATION_V5_GRADUATION_BLUEPRINT.md`  
**Version:** 0.1 — preparation blueprint  
**Status:** Planning resource; not implementation authorization  
**Roadmap phase:** 9 of 9  
**Prepared:** 2026-11-26

---

## 0. Executive purpose

Phase 9 turns the completed and individually accepted capabilities of Rama V5 into one coherent, recoverable, secure, observable and releasable product.

It is not a feature-development phase. It is the system-level proof that the product works as an integrated whole, preserves the user's data and authority, behaves honestly under failure, and can be deployed and operated without relying on undocumented assumptions.

The phase must answer five questions with evidence:

1. **Coherence:** Do the ten phases work together through stable contracts and end-to-end user journeys?
2. **Trust:** Are security, privacy, authorization, provenance, deletion, approval and audit guarantees enforced across boundaries?
3. **Continuity:** Can existing V4 users and data move safely, remain usable, and recover from failed upgrades?
4. **Operations:** Can Rama be installed, upgraded, observed, diagnosed, backed up, restored and rolled back?
5. **Graduation:** Is there sufficient independently reviewed evidence to call the result Rama V5 and release it?

Phase 9 is complete only when the release candidate passes explicit acceptance gates and the authorized release decision is recorded. A green unit-test suite, a successful local demo, or the presence of all phase folders is not sufficient.

**Authority boundary:** This blueprint prepares work and defines evidence. It does not authorize merging, destructive migrations, production deployment, public release, or changes to user data. Those actions require the relevant approvals and the project's established policy.

---

## 1. Governing principles

### 1.1 One product, one system

Validate Rama as a connected product rather than a collection of phase deliverables. Cross-phase workflows must use the same identity, resource, permission, provenance, task, approval, event and user-interface conventions where those contracts have been accepted.

### 1.2 Preserve V4 until V5 is proven

V4 remains the protected compatibility baseline. No V5 graduation claim may depend on silently weakening, deleting or bypassing a working V4 capability. Compatibility exceptions must be explicit, justified, tested and approved.

### 1.3 Evidence, not assertion

Every acceptance claim must point to reproducible evidence: test output, source inspection, migration rehearsal, benchmark, security finding disposition, operational exercise or signed decision. Distinguish independently reproduced evidence from implementer-reported evidence.

### 1.4 Fail safely and recoverably

Failures must not silently corrupt data, widen permissions, lose provenance, duplicate consequential actions, or leave the user believing an operation succeeded when it did not. Recovery behaviour is part of the feature contract.

### 1.5 No silent data transformation

Migration, normalization, deduplication, re-indexing, summarization, deletion and knowledge promotion must preserve source identity and provenance. Any transformation that changes user-visible meaning must be inspectable and, where consequential, reversible or explicitly approved.

### 1.6 User authority remains central

The system may recommend, plan and prepare. It must not infer permission to perform consequential actions. Approval, cancellation, identity, scope and separation-of-duties rules must remain enforceable across services and interfaces.

### 1.7 Honest product states

The UI and APIs must distinguish queued, running, completed, partially completed, failed, cancelled, blocked, awaiting approval, stale and unknown states. A resource existing does not mean its content is ready; a citation resolving does not mean it supports a claim; a job finishing does not mean its output passed validation.

### 1.8 Reproducible release

The release candidate must be tied to exact source revisions, dependency locks, build outputs, migration manifests, configuration assumptions and test evidence. “Works on the developer machine” is not a release criterion.

---

## 2. Entry conditions and dependencies

Phase 9 planning may begin early. Phase 9 implementation and graduation work must not assume upstream acceptance that has not occurred.

Before a system-wide gate is marked ready:

- Phase 0 baseline and V4 protection evidence must be current.
- Phase 1 platform foundations must be formally accepted.
- Phases 2–8 must have explicit implementation, review and acceptance status.
- Their accepted contracts, ADRs and migration requirements must be available.
- Known deviations and deferred work must be recorded.
- All production-facing capabilities must have an owner and support boundary.
- The release target, supported deployment profiles and V4 upgrade population must be defined.

If an upstream phase remains unaccepted, Phase 9 may perform non-invasive planning, inventory, test design and isolated assessment. It must not paper over the missing acceptance gate or treat provisional contracts as stable.

### 2.1 Readiness vocabulary

Use the lifecycle from the Integration & Acceptance Framework consistently:

`prepared → implemented → reviewed → accepted → integrated → released`

These states are not interchangeable. In particular:

- Implemented means the work exists.
- Reviewed means an independent review has been completed.
- Accepted means the stated acceptance criteria and evidence are satisfied.
- Integrated means the accepted work has been incorporated into the designated integration line and passed integration checks.
- Released means an authorized release has been built, deployed or distributed under the release plan.

---

## 3. System-wide architecture and dependency verification

### Objective

Prove that the final V5 architecture is the architecture actually implemented, and that phase boundaries compose without hidden coupling, duplicate authorities or contradictory state models.

### Required activities

1. Build a current repository and runtime inventory from source, configuration, dependency graphs and deployment manifests.
2. Compare implementation against the accepted ADR set and master `rama_v5.md`.
3. Inventory every service, process, worker, database, queue, filesystem root, external provider, browser/runtime boundary and frontend entry point.
4. Trace identity, resource resolution, authorization, task execution, approvals, provenance, audit events and deletion across services.
5. Identify duplicate implementations of shared concepts and decide whether to consolidate, wrap or explicitly retain them.
6. Verify service ownership of tables and files, including read/write boundaries.
7. Verify that feature flags do not expose incomplete or unsafe paths.
8. Verify API and event contracts for versioning, compatibility and error semantics.
9. Generate a dependency graph and identify cycles, hidden startup dependencies and single points of failure.
10. Reconcile docs, generated schemas, runtime configuration and actual code.

### Deliverables

- `RAMA_V5_SYSTEM_ARCHITECTURE_AS_BUILT.md`
- `RAMA_V5_SERVICE_AND_DATA_OWNERSHIP_MATRIX.csv`
- `RAMA_V5_CROSS_PHASE_CONTRACT_MATRIX.md`
- `RAMA_V5_ARCHITECTURE_DEVIATION_REGISTER.md`
- Machine-readable dependency graph and validation script.

### Acceptance criteria

- Every production capability maps to an owning service and contract.
- Every persistent store has a declared owner, schema/version strategy, backup strategy and access boundary.
- Every cross-service call has defined authentication, authorization, timeout, retry and failure semantics.
- No unresolved critical architecture deviation remains.
- Accepted ADRs match the implementation, or a superseding ADR is approved.
- No undocumented duplicate source of truth exists for identity, resource authority, task state or approval state.

---

## 4. V4 compatibility and transition strategy

### Objective

Protect existing V4 users, workflows, data and operational assumptions throughout V5 rollout.

### Compatibility dimensions

- Authentication and session continuity.
- Existing user and workspace identity.
- Existing APIs, routes and response contracts.
- Hybrid retrieval and existing knowledge collections.
- Existing citations and research outputs.
- OWIS research, missions, agents, automation and durable jobs.
- Existing SQLite databases, file roots, embeddings and indexes.
- Existing frontend routes and saved links.
- Configuration, secrets and deployment conventions.
- Export, portability and backup formats.

### Required activities

1. Establish a V4 capability inventory and classify each item:
   - preserved unchanged;
   - preserved through an adapter;
   - upgraded compatibly;
   - deprecated with a documented transition;
   - intentionally removed only with explicit approval and migration path.
2. Define supported upgrade paths from each supported V4 baseline.
3. Define whether V4 and V5 can run side-by-side, in a staged transition, or only through a controlled upgrade.
4. Define compatibility adapters and their removal conditions.
5. Test old clients against the new backend where compatibility is promised.
6. Test new clients against the supported backend versions.
7. Verify that feature flags default to safe values and cannot expose partially migrated paths.
8. Document any user-visible changes and required user actions.

### Acceptance criteria

- Every V4 capability has an explicit disposition.
- No protected V4 workflow regresses without an approved exception.
- Existing data remains readable and correctly scoped.
- Upgrade and rollback paths are tested on representative V4 fixtures.
- Compatibility claims name exact supported source versions and deployment assumptions.

---

## 5. Data migration, integrity, backup and recovery

### Objective

Demonstrate that V5 can upgrade, validate, recover and export user data without silent loss, cross-user exposure or untraceable transformation.

### 5.1 Migration inventory

For every database, table, index, file store, embedding shard, cache, queue and durable job store, record:

- owning service and process;
- schema/version source of truth;
- current and target schema;
- migration identifier and checksum;
- data volume and expected duration;
- lock, contention and downtime behaviour;
- backup requirement;
- rollback or forward-repair strategy;
- integrity checks before and after;
- retention and deletion implications.

Do not assume all SQLite stores share the same connection model or journal settings. Distinguish persistent database settings from per-connection settings. The WP-02b assessment must inform any concurrency-sensitive decisions.

### 5.2 Migration safety contract

Each migration must define:

- preconditions and supported source versions;
- deterministic transformation;
- idempotency or explicit one-shot semantics;
- transactional boundaries;
- checksum/fingerprint integrity;
- expected row and file counts;
- foreign-key and ownership invariants;
- interruption behaviour;
- post-migration validation;
- recovery procedure;
- operator-visible status.

A migration runner must never silently accept checksum drift. Callable migrations must have a stable, reviewable fingerprint contract. If reliable fingerprinting is unavailable, the migration must be rejected or require an explicit stable fingerprint supplied by its author; unstable `repr()` output is not a sufficient integrity guarantee.

### 5.3 Rehearsal matrix

Run migration rehearsals against:

- clean V4 baseline;
- representative populated V4 database;
- large knowledge corpus;
- mixed global and personal collections;
- partially processed and failed ingestion records;
- active and terminal jobs;
- archived and deleted resources;
- interrupted prior migration;
- checksum drift;
- locked/busy database;
- insufficient disk space;
- corrupted or missing backup;
- process termination at defined migration checkpoints.

Use synthetic or sanitized fixtures unless real data is explicitly authorized for the environment.

### 5.4 Backup and restore

Test complete recovery, not just backup file creation:

1. Create a consistent backup under documented write-quiescence or snapshot rules.
2. Verify backup manifest and checksums.
3. Restore into a clean isolated environment.
4. Reconcile databases, files, embeddings, indexes and references.
5. Run integrity and ownership checks.
6. Open the restored system and exercise representative user journeys.
7. Measure recovery time and data-loss window.

Define recovery point objective (RPO) and recovery time objective (RTO) per supported deployment profile. Do not invent universal targets before measuring realistic workloads and agreeing user expectations.

### 5.5 Rollback and forward recovery

Distinguish:
- application rollback with unchanged data;
- schema rollback;
- restore-from-backup recovery;
- forward repair when schema rollback is unsafe;
- feature disablement while preserving data.

For destructive or non-reversible transformations, require a verified backup, explicit approval, staged rollout and documented recovery path. Prefer expand–migrate–contract patterns when they materially reduce risk.

### Acceptance criteria

- All supported upgrade paths pass migration rehearsals.
- Every migration has a stable identity and integrity check.
- Restore is demonstrated end-to-end.
- Ownership, scope, provenance and deletion invariants survive migration.
- Interrupted migrations recover deterministically.
- No migration begins automatically in production without the defined authorization and operational safeguards.
- RPO/RTO are measured and published for each supported profile.
- No unresolved critical data-loss or cross-tenant exposure risk remains.

---

## 6. Integrated security, privacy and trust review

### Objective

Verify security as a system property across all phases, not as a collection of isolated endpoint tests.

### 6.1 Threat-model refresh

Update the threat model to cover:

- unauthenticated and authenticated external users;
- malicious or compromised accounts;
- cross-user and cross-project access;
- malicious documents, archives, parsers and embedded content;
- prompt injection in web pages, files, retrieved content and tool outputs;
- browser and terminal execution;
- model/provider compromise or unexpected output;
- plugin/provider credentials and secret leakage;
- local process compromise;
- unsafe file paths, symlinks and archive traversal;
- SSRF, redirects, DNS rebinding and private network access;
- database corruption, lock contention and race conditions;
- replay, duplicate execution and approval confusion;
- supply-chain compromise;
- backup/export disclosure;
- deletion failure and stale replicas;
- audit-log tampering or omission.

### 6.2 Security control verification

Verify with tests and source review:

- authentication and session boundaries;
- authorization on every resource access and mutation;
- deny-by-default behaviour for unknown or malformed scope;
- consistent ownership checks in APIs, workers, exports and background jobs;
- CSRF/CORS and browser security controls where applicable;
- SSRF and egress restrictions;
- parser sandboxing, resource limits and decompression limits;
- terminal and code execution isolation;
- credential injection only into authorized execution contexts;
- secret redaction in logs, traces, errors and model context;
- approval authenticity, expiry, cancellation and separation of duties;
- replay/idempotency protections for consequential operations;
- safe handling of untrusted retrieved content;
- audit event integrity and access control;
- dependency and artifact provenance;
- secure defaults for feature flags and deployment configuration.

### 6.3 Privacy lifecycle

Trace each personal-data class through:

`collect → process → store → retrieve → share → export → retain → delete`

For every class, record purpose, authority, scope, retention, access, export and deletion semantics. Include derived data such as embeddings, summaries, caches, indexes, analytics and model context.

Deletion must propagate to all relevant derived stores or leave an explicit, time-bounded and user-visible tombstone/cleanup state. A successful API response must not falsely imply complete deletion if background cleanup remains pending.

### 6.4 Security testing

Include:
- authorization matrix tests;
- cross-tenant fuzzing;
- malformed input and parser fuzzing;
- SSRF and redirect tests;
- path traversal and archive bomb tests;
- prompt-injection resistance tests;
- sandbox escape attempts within authorized test environments;
- secret scanning;
- dependency and container/image scanning where applicable;
- race and replay tests;
- backup/export privacy tests;
- deletion propagation tests.

Penetration testing must be scoped, authorized and performed only in designated environments.

### Acceptance criteria

- No open critical or high-severity security finding without a formally approved, time-bounded exception and compensating controls.
- All critical trust boundaries have an owner and automated regression coverage.
- No cross-user disclosure is found in API, worker, search, export or restore paths.
- Secrets are not exposed in user-visible output, logs or model context outside authorized paths.
- Deletion and retention behaviour is demonstrable across primary and derived stores.
- Security exceptions are visible, owned, expiring and reviewable.

---

## 7. Cross-phase workflow and data-integrity verification

### Objective

Exercise real user journeys that cross multiple phases and ensure identity, provenance, permissions, state and user intent survive every handoff.

### Canonical journeys

1. **Source to research answer:** user opens or imports a source, reviews its capture state, indexes it with explicit intent, asks a question, receives claims with supporting evidence, and can inspect source passages and uncertainty.
2. **Research to Shelf Note:** user explicitly saves a selected result; original source and generated content remain distinguishable; revisions and provenance persist.
3. **Note to personal context:** user explicitly promotes or scopes a note for future context; the system respects authority, freshness and correction.
4. **Mission to computation:** user asks for analysis; Rama inspects data, proposes a transformation pipeline, obtains required approvals, executes safely, validates results and records reproducibility metadata.
5. **Research to software engineering:** user requests a code change; Rama inspects repository state, prepares a plan, uses an isolated workspace, runs tests, presents a diff and requests approval before consequential Git actions.
6. **Learning and idea discovery:** Rama offers a possible connection with provenance and uncertainty; user can reject, correct or save it without hidden preference changes.
7. **Long-running task continuity:** a mission survives restart, interruption, cancellation, retry and partial failure without duplicate consequential actions.
8. **Export and restore:** user exports a scoped set of data, restores it in an isolated instance and verifies ownership and provenance.
9. **Deletion:** user deletes a resource and the system accurately reports the status of primary and derived-data cleanup.
10. **V4 continuity:** a representative V4 user upgrades and can still access promised workflows and data.

### Required assertions for every journey

- Correct user, project and resource scope.
- Explicit intent and approval where required.
- Provenance and authorship preserved.
- State transitions are valid and observable.
- Failures and partial results are honestly represented.
- Retries do not duplicate side effects.
- No hidden knowledge promotion or context contamination.
- User can inspect, correct, cancel or recover where the contract promises it.

### Acceptance criteria

- Every canonical journey passes end-to-end in a clean, reproducible environment.
- At least one failure-injection variant is tested for each long-running or consequential workflow.
- Cross-phase identifiers resolve consistently without becoming authorization credentials.
- Evidence references are valid and their support relationships are separately evaluated.
- Generated content never silently becomes user-authored content or trusted personal knowledge.

---

## 8. Performance, scale, concurrency and resource efficiency

### Objective

Measure whether V5 remains responsive and reliable under representative real workloads, including concurrent and long-running operations.

### Workload classes

- cold startup and warm startup;
- normal chat and retrieval;
- large document parsing and ingestion;
- broad and filtered knowledge search;
- browser capture and extraction;
- multi-source research;
- long-running missions and agent workflows;
- large tables, datasets and visualizations;
- code indexing, builds and tests;
- concurrent users and background workers;
- large exports and restore;
- sustained operation and repeated restarts.

### Metrics

Define and measure:
- startup time;
- API latency percentiles;
- time to first useful response;
- retrieval latency and relevance;
- ingestion throughput and queue delay;
- task completion and failure rates;
- memory, CPU, disk and network consumption;
- database busy/lock rates and transaction duration;
- browser/worker resource ceilings;
- cache hit and invalidation behaviour;
- frontend responsiveness and bundle size;
- recovery and restore time.

### Test discipline

- Record hardware, OS, configuration, dataset size, concurrency and warm/cold state.
- Separate model/provider latency from Rama orchestration overhead.
- Use fixed representative datasets and repeatable workloads.
- Compare against the V4 baseline where meaningful.
- Identify regressions and bottlenecks before optimizing.
- Do not hide tail latency behind averages.
- Do not make unsupported scale claims from small local tests.

### Acceptance criteria

- Each supported deployment profile has published resource expectations and measured performance.
- Critical journeys meet agreed latency and reliability budgets.
- No unbounded queue, memory, disk or concurrency behaviour remains.
- Database contention is understood and within tested operating limits.
- Performance regressions have owners and dispositions.
- Degraded operation is safe and communicated honestly.

---

## 9. Reliability, fault injection and graceful degradation

### Objective

Prove that component failures do not become system-wide data loss, security failures or misleading user experiences.

### Fault scenarios

- model provider unavailable or rate-limited;
- embedding provider unavailable;
- network interruption and partial downloads;
- browser worker crash or timeout;
- parser crash or resource exhaustion;
- SQLite busy/locked conditions;
- process termination during a job;
- duplicate event delivery;
- queue restart and stale lease;
- disk full and permission denied;
- corrupted index or cache;
- missing file or dangling resource reference;
- expired credential;
- invalid configuration or feature-flag dependency;
- partial deployment;
- clock skew and expired approval;
- backup failure;
- restore interruption.

### Required behaviour

- classify retryable and non-retryable failures;
- use bounded retries and backoff;
- preserve idempotency keys for consequential operations;
- expose cancellation and timeout semantics;
- persist durable task state correctly;
- avoid marking incomplete work as complete;
- retain recoverable checkpoints where justified;
- isolate failures by service or task;
- provide actionable diagnostics without leaking secrets;
- define operator recovery actions.

### Acceptance criteria

- Critical failure scenarios have automated or rehearsed tests.
- No critical scenario causes silent data loss, privilege expansion or duplicate consequential execution.
- Recovery is documented and exercised.
- Degraded capabilities are visibly identified.
- Unknown states fail safely rather than being treated as success.

---

## 10. Observability, audit and operational readiness

### Objective

Make the system operable by a competent maintainer without requiring undocumented knowledge or direct database surgery.

### Required operational surfaces

- structured application logs with correlation IDs;
- metrics for APIs, workers, queues, storage and providers;
- traces across important cross-service workflows where feasible;
- audit records for security-sensitive and consequential actions;
- health/readiness checks that distinguish dependency degradation;
- queue and migration status;
- storage and backup status;
- feature-flag state and dependency validation;
- safe diagnostics bundle with secret redaction.

### Runbooks

Create and test runbooks for:

1. installation and first-run setup;
2. configuration and secret management;
3. backup and restore;
4. upgrade and migration;
5. rollback and forward repair;
6. stuck or failed jobs;
7. database contention;
8. provider outage;
9. browser/worker failure;
10. disk exhaustion;
11. data export and deletion;
12. security incident and credential rotation;
13. corruption and disaster recovery;
14. release deployment and rollback.

Each runbook must state prerequisites, permissions, steps, expected output, stop conditions, verification and escalation.

### Acceptance criteria

- Operators can diagnose major failure classes using documented, safe tools.
- Health checks do not report ready when critical dependencies or migrations are unsafe.
- Audit events are attributable, scoped and protected from ordinary mutation.
- Logs and diagnostic bundles redact secrets and sensitive content.
- Backup age, migration state, queue health and storage pressure are observable.

---

## 11. Release engineering, packaging and staged rollout

### Objective

Create a repeatable release process that produces a verifiable artifact and limits the blast radius of defects.

### Release candidate contents

- exact source commit(s) and branch ancestry;
- dependency lockfiles and software bill of materials where feasible;
- reproducible frontend/backend build outputs;
- migration manifest and checksums;
- configuration schema and safe defaults;
- feature-flag matrix;
- test and security evidence;
- release notes and known limitations;
- backup/restore and rollback instructions;
- version identifiers and artifact checksums.

### Release stages

1. **Internal integration candidate:** assembled from accepted work; no external release claim.
2. **Qualification candidate:** complete test, security, migration and operational rehearsal.
3. **Limited rollout:** explicitly selected test users or deployment cohort; monitor and preserve rollback option.
4. **General availability:** only after go/no-go approval and successful limited rollout.
5. **Post-release stabilization:** monitor, triage and publish known issues.

Not every deployment profile must use the same rollout mechanism. The release plan must name the actual supported environments and how staged rollout is achieved in each.

### Feature-flag governance

- flags have owners, purpose, dependencies, safe defaults and expiry/review date;
- invalid configuration fails safely;
- flags do not substitute for authorization;
- incomplete features remain inaccessible to ordinary users;
- removal criteria are documented;
- no hidden permanent experimental path accumulates.

### Acceptance criteria

- Release artifacts can be rebuilt or verified from recorded inputs.
- Release notes match actual behaviour and limitations.
- Upgrade and rollback procedures pass in a release-like environment.
- The limited rollout has explicit monitoring and abort criteria.
- General release requires recorded approval from the authorized decision-maker.

---

## 12. Portability, export and disaster recovery

### Objective

Ensure the user can retain and move their information, and that the system can be reconstructed after a serious failure.

### Required checks

- export formats are documented and versioned;
- exports preserve original files, metadata, authorship, provenance and relationships where promised;
- personal and project scopes are enforced during export;
- secrets and internal operational data are excluded unless explicitly intended;
- import validates format, integrity, scope and duplicate behaviour;
- restored data does not gain broader access than it had before;
- derived indexes can be rebuilt from authoritative sources;
- export/import round trips are tested;
- backup and disaster recovery cover all required stores, not just primary databases.

### Acceptance criteria

- Representative user data can be exported and imported without silent loss of required metadata.
- Scope and ownership remain correct after import.
- A complete restore is proven from the documented backup set.
- Rebuildable derived data is distinguishable from authoritative user data.
- Recovery limitations are explicit.

---

## 13. User experience and product coherence review

### Objective

Confirm that V5 feels like one understandable product rather than an accumulation of engineering subsystems.

### Review dimensions

- one coherent shell and navigation model;
- clean primary chat/research workspace;
- retractable navigation and conversation panels where specified;
- consistent composer, Default/Think mode and attachment behaviour;
- progressive disclosure for advanced capabilities;
- consistent loading, empty, partial, error and approval states;
- accessible keyboard and screen-reader paths;
- responsive layouts and theme consistency;
- clear source, citation, computation and task provenance;
- understandable distinctions between chat, research, notes, missions, computation and engineering workspaces;
- user control over memory, personalization, context and retention;
- no dark patterns or engagement-maximizing pressure.

### User-journey review

Run structured usability sessions with representative tasks. Record task completion, confusion, recovery, accessibility barriers and misleading system states. Do not infer usability from developer familiarity.

### Acceptance criteria

- Core journeys are understandable without reading internal architecture documents.
- Advanced capability is discoverable without overwhelming the default experience.
- Critical actions and their consequences are clear before execution.
- Errors explain what happened, what did not happen and what the user can do next.
- Accessibility and responsive-design blockers are resolved or explicitly accepted with a remediation plan.

---

## 14. Documentation, support and lifecycle ownership

### Required documentation set

- V5 product and capability overview;
- architecture-as-built and ADR index;
- supported platform/deployment matrix;
- installation and upgrade guide;
- configuration and secrets guide;
- user guide and feature explanations;
- privacy, export and deletion explanation;
- administrator/operator runbooks;
- troubleshooting and recovery guide;
- API and integration contracts;
- migration and compatibility matrix;
- release notes and known limitations;
- deprecation and support policy.

Every operationally significant component must have an owner. Every known limitation must have a severity, impact, workaround, owner and target disposition.

### Acceptance criteria

- Documentation matches the released build.
- No critical operation depends on undocumented tribal knowledge.
- Each service, store, worker and external integration has an accountable maintainer.
- Support boundaries and known limitations are explicit.

---

## 15. Candidate Phase 9 work packages

These are proposed work packages, not approved implementation tickets. Split or combine them only after repository evidence, dependency analysis and ownership review.

### WP-09-01 — System Architecture and Contract Reconciliation

**Scope:** Build the as-built inventory, dependency graph, ownership matrix and cross-phase contract map.

**Outputs:** architecture-as-built, contract matrix, deviation register, automated consistency checks.

**Key tests:** service ownership checks; API/event schema compatibility; dependency cycle detection; feature-flag dependency validation.

**Exit:** no unresolved critical ownership or contract ambiguity.

### WP-09-02 — V4 Compatibility and Upgrade Matrix

**Scope:** Establish exact V4 baselines, supported upgrade paths, adapters and regression suite.

**Outputs:** compatibility matrix, V4 journey fixtures, upgrade support policy.

**Key tests:** old-client/new-backend; new-client/supported-backend; V4 data access; feature-flag default-off; regression E2E.

**Exit:** every V4 capability has an approved disposition.

### WP-09-03 — Migration and Data Integrity Qualification

**Scope:** Rehearse all supported migrations and validate invariants.

**Outputs:** migration inventory, rehearsal reports, data integrity suite, recovery procedures.

**Key tests:** clean/populated/large fixtures; checksum drift; interrupted migration; lock contention; disk full; row/file count and ownership reconciliation.

**Exit:** all supported migration paths pass and recovery is proven.

### WP-09-04 — Backup, Restore and Disaster Recovery

**Scope:** Validate complete backups, restores, export and recovery objectives.

**Outputs:** backup manifests, restore automation, RPO/RTO report, disaster recovery runbook.

**Key tests:** multi-store restore; corruption detection; partial backup; interrupted restore; export/import round trip.

**Exit:** restore succeeds from the documented backup set.

### WP-09-05 — Security and Privacy Qualification

**Scope:** System threat-model refresh, security tests, privacy lifecycle and finding disposition.

**Outputs:** threat model, security test report, privacy data map, exception register.

**Key tests:** cross-tenant tests, SSRF, parser abuse, sandbox tests, secrets, approvals, deletion propagation, export scope.

**Exit:** no unresolved critical/high finding without approved exception.

### WP-09-06 — Cross-Phase End-to-End Qualification

**Scope:** Implement canonical journeys spanning phases 1–8.

**Outputs:** E2E suite, journey evidence matrix, failure-injection results.

**Key tests:** source-to-answer, research-to-note, note-to-context, data-to-analysis, repository-to-reviewed-patch, long-running mission, deletion and restore.

**Exit:** all critical journeys pass with required failure variants.

### WP-09-07 — Performance and Concurrency Qualification

**Scope:** Baseline and stress test representative workloads and supported deployment profiles.

**Outputs:** benchmark harness, baseline report, capacity guidance, bottleneck register.

**Key tests:** concurrency, sustained load, large files/datasets, SQLite contention, memory/disk bounds, startup and recovery.

**Exit:** agreed performance and resource budgets are met or exceptions approved.

### WP-09-08 — Reliability and Fault-Injection Qualification

**Scope:** Exercise dependency failures, worker crashes, interrupted operations and recovery.

**Outputs:** fault matrix, automation, incident findings and recovery evidence.

**Key tests:** provider outages, process kill, duplicate delivery, stale leases, disk full, corrupted index, expired credentials.

**Exit:** no critical silent-loss, duplicate-side-effect or unsafe-degradation defect.

### WP-09-09 — Observability and Operations Readiness

**Scope:** Logs, metrics, traces, health checks, audit and operator runbooks.

**Outputs:** observability inventory, dashboards/diagnostics, tested runbooks.

**Key tests:** secret redaction, correlation across services, alert/health accuracy, runbook exercises.

**Exit:** operators can diagnose and recover all defined major incident classes.

### WP-09-10 — Release Engineering and Rollout

**Scope:** Reproducible build, artifact provenance, release candidate and staged rollout process.

**Outputs:** release manifest, SBOM where feasible, release notes, rollout and rollback plan.

**Key tests:** clean build, artifact checksum, install/upgrade, feature-flag matrix, rollback rehearsal.

**Exit:** qualification candidate is reproducible and rollout controls are proven.

### WP-09-11 — UX, Accessibility and Documentation Graduation

**Scope:** Product coherence, accessibility, user documentation and support readiness.

**Outputs:** usability report, accessibility report, documentation set, known-limitations register.

**Key tests:** core journey usability, keyboard navigation, responsive checks, screen-reader review, docs verification.

**Exit:** no unresolved release-blocking usability/accessibility/documentation issue.

### WP-09-12 — Independent Graduation Audit and Go/No-Go Dossier

**Scope:** Independently review all evidence, unresolved risks, approvals and release readiness.

**Outputs:** graduation dossier, evidence index, exception register, go/no-go recommendation.

**Key tests:** evidence traceability, reproducibility spot checks, acceptance state consistency, approval audit.

**Exit:** authorized decision-maker records go/no-go; no self-certification by implementation owner alone.

---

## 16. Integrated test and evidence strategy

### 16.1 Test layers

1. Unit tests for local invariants.
2. Service integration tests using real service implementations and temporary stores.
3. API integration tests using real application wiring and authorization dependencies.
4. Contract tests across service and event boundaries.
5. End-to-end user journeys.
6. Migration and restore rehearsals.
7. Security and abuse tests.
8. Performance and concurrency tests.
9. Fault-injection and recovery tests.
10. Manual usability and operational exercises.

Mocks are useful for controlled failure injection, but they do not replace real service/schema integration where the acceptance claim concerns actual wiring or persistence.

### 16.2 Evidence record

Every test or exercise used for acceptance should record:

- evidence ID;
- work package and acceptance criterion;
- exact commit and branch;
- environment and configuration;
- dataset/fixture version;
- command or procedure;
- start/end time;
- result and raw artifact location;
- whether independently reproduced;
- known limitations;
- reviewer and review date.

### 16.3 Evidence classes

- **E1 — Source evidence:** implementation, schema, configuration and code-path inspection.
- **E2 — Automated evidence:** reproducible tests, static analysis, build and scans.
- **E3 — Runtime evidence:** real service/API integration and E2E execution.
- **E4 — Operational evidence:** migration, backup, restore, incident and rollout rehearsals.
- **E5 — Independent evidence:** reviewer reproduction, audit or authorized external assessment.
- **E6 — User evidence:** usability, accessibility and user acceptance findings.

A claim must use the evidence class appropriate to its risk. For example, an authorization guarantee cannot be accepted solely from a mocked unit test; a restore claim cannot be accepted from a backup-creation test.

### 16.4 No aggregate-score substitution

Do not average away a critical failure. Graduation is gate-based. A single unresolved critical data-loss, cross-user disclosure, unsafe execution or unrecoverable migration issue blocks release regardless of total test count.

---

## 17. Universal V5 graduation gates

All gates are mandatory unless a narrowly scoped exception is explicitly approved by the authorized decision-maker. Critical safety, security, data-integrity and recovery guarantees are not waivable by a general schedule decision.

### Gate G1 — Scope and architecture integrity

- All ten phases have clear status.
- As-built architecture and contracts are current.
- No unresolved critical ownership or authority ambiguity.
- ADR deviations are approved.

### Gate G2 — V4 protection

- Supported V4 workflows pass.
- Data and identity continuity are proven.
- Compatibility exceptions are documented and approved.

### Gate G3 — Data integrity and migration

- Supported migrations pass rehearsal.
- Checksums and schema versions are validated.
- Ownership, provenance and deletion invariants survive.
- Interrupted migration recovery is proven.

### Gate G4 — Backup, restore and portability

- Complete restore passes.
- Export/import round trip passes.
- RPO/RTO and limitations are documented.

### Gate G5 — Security and privacy

- Threat model reviewed.
- Critical/high findings resolved or formally excepted under policy.
- Cross-user access tests pass.
- Execution isolation, secrets and deletion lifecycle are verified.

### Gate G6 — Cross-phase product correctness

- Canonical end-to-end journeys pass.
- State and provenance semantics remain consistent.
- Consequential actions respect approvals and idempotency.

### Gate G7 — Performance and reliability

- Supported profiles meet agreed budgets.
- Fault-injection scenarios pass.
- No unbounded resource or unsafe degradation behaviour remains.

### Gate G8 — Operations readiness

- Health, logs, metrics and audit are usable.
- Critical runbooks are tested.
- Maintainer ownership and escalation paths are clear.

### Gate G9 — User experience and documentation

- Core experience is coherent and accessible.
- User-facing states and limitations are honest.
- Documentation matches the release candidate.

### Gate G10 — Release integrity and authorization

- Candidate artifacts are reproducible and traceable.
- Rollout and rollback are rehearsed.
- Evidence dossier is independently reviewed.
- Authorized go/no-go decision is recorded.

---

## 18. Risk register — initial categories

The live register must be populated from repository and test evidence. These are categories to investigate, not claims that defects currently exist.

| Risk | Potential impact | Required evidence / mitigation |
|---|---|---|
| Cross-phase contract drift | Inconsistent identity, scope or task state | Contract inventory, schema checks, E2E |
| V4 regression | Loss of existing user workflows | Capability matrix, regression suite |
| Migration checksum weakness | Undetected code/schema drift | Stable fingerprints, drift-block tests |
| Partial multi-store backup | Incomplete recovery | Backup manifest and full restore |
| Cross-user resource exposure | Privacy/security breach | Real service authorization tests |
| Derived-data deletion gaps | Residual personal data | Data lineage and deletion propagation |
| Browser/parser compromise | Host or network compromise | Isolation, SSRF and parser abuse tests |
| Unsafe terminal execution | Code/credential compromise | OS-level isolation and policy tests |
| Duplicate job side effects | Repeated consequential actions | Idempotency, replay and crash tests |
| SQLite contention | Data unavailability or corruption | Per-store assessment and stress tests |
| Provider outage | Broken core workflows | Bounded retries and degraded modes |
| Misleading UI state | User makes decisions on false status | State contract and usability tests |
| Unreproducible build | Supply-chain and release uncertainty | Locked dependencies and artifact provenance |
| Incomplete runbooks | Slow or unsafe incident response | Operational exercises |
| Unreviewed exceptions | Hidden release-blocking risk | Expiring exception register and audit |

Every live risk must include likelihood, impact, severity, owner, mitigation, residual risk, due date and release-blocking status.

---

## 19. Work ownership and execution model

### Orchestrator

- Maintains the master plan and phase dependencies.
- Chooses cross-phase architectural direction based on repository evidence.
- Defines acceptance criteria and review boundaries.
- Reviews evidence independently and rejects unsupported claims.
- Maintains the graduation dossier and decision record.
- Does not substitute planning documents for implementation evidence.

### Devin / implementation engineering

- Inspects current repository state before each WP.
- Proposes isolated branches/worktrees and file ownership.
- Implements bounded packages with tests and documentation.
- Reports exact commits, commands, test results, deviations and limitations.
- Does not merge or release without explicit authorization.
- Stops when implementation evidence contradicts an accepted contract.

### Independent reviewers

- Review security-sensitive, migration-sensitive and cross-service changes.
- Reproduce high-risk acceptance evidence.
- Challenge assumptions and test omissions.
- Record findings and disposition.

### User / release authority

- Retains authority over consequential product and release decisions.
- Approves material changes to user data, destructive migration, deployment and release as required by the governance framework.
- Receives clear risk and limitation summaries, not unexplained technical sign-offs.

### Parallelization rules

Parallel work is permitted only after shared contracts and file ownership are clear. High-coupling work—migration runner, identity/authorization, shared resource resolution, task state, release configuration—must have a designated owner and integration sequence.

Do not parallelize two WPs that modify the same migration ledger, shared schema, policy boundary or frontend shell without explicit coordination.

---

## 20. Proposed sequencing

The sequence below is a dependency guide, not a calendar promise.

**Stage A — Inventory and contract freeze**
- WP-09-01 architecture and contract reconciliation.
- Confirm upstream phase acceptance and exact release scope.
- Identify critical unknowns and ownership conflicts.

**Stage B — Compatibility and data safety**
- WP-09-02 V4 compatibility.
- WP-09-03 migration qualification.
- WP-09-04 backup, restore and disaster recovery.

**Stage C — Trust and integrated correctness**
- WP-09-05 security/privacy.
- WP-09-06 cross-phase E2E.
- WP-09-08 reliability/fault injection.

**Stage D — Capacity and operations**
- WP-09-07 performance/concurrency.
- WP-09-09 observability and runbooks.
- WP-09-11 UX/accessibility/documentation.

**Stage E — Release qualification**
- WP-09-10 release engineering and rollout.
- WP-09-12 independent graduation audit and go/no-go dossier.

Some assessment and test-harness preparation can proceed in parallel. Release qualification must use an integrated candidate with accepted upstream work, not a moving collection of unrelated branches.

---

## 21. Release candidate dossier

The final dossier should include:

1. Exact release candidate commit and ancestry.
2. Phase-by-phase lifecycle status.
3. Accepted ADR index and deviations.
4. V4 compatibility matrix.
5. Architecture-as-built and service/data ownership matrix.
6. Cross-phase contract matrix.
7. Migration inventory and rehearsal results.
8. Backup, restore, export and recovery evidence.
9. Threat model and security finding disposition.
10. Privacy lifecycle and deletion verification.
11. Canonical E2E journey results.
12. Performance and capacity report.
13. Fault-injection and recovery report.
14. Observability and runbook exercise report.
15. Accessibility, usability and documentation report.
16. Build provenance, dependency inventory and artifact checksums.
17. Rollout, monitoring, abort and rollback plan.
18. Known limitations and support boundaries.
19. Risk and exception register.
20. Independent reviewer statements.
21. Explicit go/no-go decision and approver.

The dossier must link to raw evidence. A summary table without reproducible artifacts is insufficient.

---

## 22. Go/no-go and post-release governance

### Go decision

A go decision requires:
- all mandatory gates passed;
- no unresolved release-blocking risk;
- all exceptions approved, scoped and time-bounded;
- tested rollback and recovery;
- support and monitoring readiness;
- independent review complete;
- authorized release approval recorded.

### No-go conditions

Examples include:
- unresolved critical security or cross-user access issue;
- unproven or unsafe migration;
- failed restore;
- unexplained data-integrity discrepancy;
- broken V4 protected workflow;
- consequential operation can duplicate without protection;
- unsafe execution boundary;
- release artifact cannot be traced to source;
- no credible rollback or recovery route;
- material evidence is missing or not reproducible.

### Post-release stabilization

After release:
- monitor the agreed health, error, queue, storage and performance signals;
- review security and audit events;
- track migration and deletion cleanup;
- triage user reports and regressions;
- maintain a release-specific known-issues register;
- define hotfix criteria and rollback triggers;
- review feature flags and remove temporary ones when safe;
- publish corrections when release notes or claims prove inaccurate.

Release does not end governance. It begins the supported lifecycle of V5.

---

## 23. Definition of Phase 9 completion

Phase 9 is complete only when:

- the integrated V5 candidate is built from accepted work;
- architecture and contracts match the as-built system;
- V4 protection is demonstrated;
- migration, backup, restore, export and recovery are proven;
- security, privacy and authorization gates pass;
- cross-phase journeys pass;
- performance and reliability are within agreed limits;
- observability and runbooks are operational;
- UX, accessibility and documentation are ready;
- release artifacts are reproducible;
- independent review is complete;
- the authorized go/no-go decision is recorded.

The result is not merely “all features implemented.” It is a system whose behaviour, limits, data lifecycle, security boundaries and recovery procedures are known and supportable.

---

## 24. Immediate preparation tasks — non-invasive

These can be prepared before Phase 1 acceptance, provided they do not alter production code, data or schemas:

1. Maintain a Phase 9 evidence matrix template.
2. Draft the system inventory and ownership schemas.
3. Define canonical E2E journey fixtures using synthetic data.
4. Draft migration rehearsal scenarios and fault-injection plans.
5. Prepare a release dossier template.
6. Prepare a V4 capability disposition template.
7. Define candidate benchmark workloads.
8. Draft security/privacy verification checklists.
9. Prepare operator runbook templates.
10. Map each candidate WP to the current master plan and accepted ADRs once available.

Do not run production migrations, change SQLite PRAGMAs, modify schemas, introduce new concurrent database workloads, merge branches or deploy release candidates as part of this preparation.

---

## 25. Relationship to the other V5 resources

This blueprint is the final-phase companion to:

- `rama_v5.md` — authoritative product and roadmap plan.
- `RAMA_V5_BUILD_KIT.md` — engineering patterns, contracts and phase work-package guidance.
- `RAMA_V5_FUTURE_PHASE_PREPARATION_PACK.md` — cross-phase preparation for Phases 2–9.
- `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md` — lifecycle, review and acceptance governance.
- Phase 2 source intake and browser security blueprint.
- Phase 3 evidence, claim verification and research integrity specification.
- Phase 4 Shelf Notes and personal knowledge blueprint.
- Phase 6 data and scientific computation blueprint.
- Phase 7 software engineering environment blueprint.
- Phase 8 learning, personalization and idea discovery blueprint.
- Phase 1 ADRs, work-package reports and final acceptance evidence.

Where documents conflict, the latest accepted ADRs and authoritative master plan govern. This Phase 9 blueprint is a preparation specification and must be reconciled with the live repository before implementation.

---

## 26. Final governing statement

**Rama V5 graduates when it can be trusted as a whole.**

Not because every planned feature has a checkbox. Not because a branch is green. Not because a demo looks complete.

It graduates when its architecture is coherent, its evidence is reproducible, its data is safe, its permissions are real, its failures are recoverable, its capabilities are understandable, its limits are honest, and its release is authorized.

That is the standard Phase 9 exists to prove.
