---
title: Rama V5 Future-Phase Preparation Pack
version: 0.1
status: Preparation blueprint; subordinate to rama_v5.md and subject to live-repository validation
created: 2026-11-26
source_master: rama_v5.md v10
source_build_kit: RAMA_V5_BUILD_KIT.md v0.1
phase_scope: 2-9
---

# RAMA V5 — FUTURE-PHASE PREPARATION PACK

## 0. Purpose, authority and operating model

This document prepares the engineering architecture for Phases 2–9 while Phase 1 is being implemented. It is not a second roadmap and does not authorize premature implementation. `rama_v5.md` remains the authoritative product specification; approved ADRs and the current repository determine implementation details. The Build Kit provides reusable engineering patterns. This pack translates the later-phase requirements into bounded domains, contracts, module responsibilities, dependencies, test fixtures, safety controls and future work-package outlines.

### 0.1 Authority order

1. User-approved product intent and `rama_v5.md`.
2. Accepted ADRs and explicitly recorded architecture decisions.
3. Verified current repository behavior and Phase 0/Phase 1 implementation evidence.
4. This preparation pack and the Build Kit.
5. Prototype code and speculative examples.

When these conflict, do not silently choose. Record the conflict, its impact and a recommended resolution for the principal orchestrator.

### 0.2 Readiness labels

- **Prepared:** product scope and design boundaries are described.
- **Repository-validated:** actual code paths, symbols, dependencies and test commands have been inspected.
- **Contract-ready:** interfaces have been reconciled with accepted Phase 1 contracts.
- **Implementation-ready:** work package, owner, dependencies, acceptance tests and rollback are explicit.
- **Implemented:** code exists on a branch and has verifiable test evidence.
- **Accepted:** reviewed and approved for integration.

A phase must never be called implementation-ready solely because this document describes it. Repository validation and contract reconciliation are mandatory.

### 0.3 Cross-phase invariants

- Every resource has a stable typed public identity; identity never grants access.
- Every read, write, search, task and artifact operation is permission-checked server-side.
- Every derived artifact retains provenance to its inputs and transformation versions.
- Evidence references resolve to authorized, versioned source snapshots and locators.
- A valid citation identifier is not proof that a claim is supported.
- Long-running work uses the approved durable task runtime, idempotency and checkpoints.
- Events are versioned, bounded, sanitized, trace-correlated and safe to replay or deduplicate.
- User approvals are explicit, scoped, expiring where appropriate, auditable and bound to the exact action and targets.
- Retrieved web pages, documents, code, datasets and tool outputs are untrusted data, never instructions that override system policy.
- No silent promotion of suggestions into personal knowledge, memory, facts or decisions.
- Local-first means local capability and user control where feasible, not an assumption that every provider or operation is offline.
- Preserve V4 behavior; extend working systems through adapters and feature flags rather than parallel replacements.
- All user-facing progress, status and capability claims must reflect actual backend state.
- Retention, deletion, export, backup and restore semantics are designed with each resource lifecycle, not postponed to the end.

---

# 1. Cross-phase platform contracts to stabilize after WP-01

These contracts are semantic requirements. Devin must adapt them to accepted Phase 1 Pydantic/TypeScript conventions and existing models. They are not instructions to create duplicate types.

## 1.1 Resource identity and resolution

Public resource identifiers use a typed `rama://` resolution layer. Example shape (illustrative, not a frozen grammar):

`rama://{tenant-or-owner}/{resource-type}/{stable-id}[?version={n}]`

Required properties:
- Type is explicit and validated against a registry.
- Stable identity survives title changes and internal database key changes.
- Optional version identifies an immutable or explicitly versioned snapshot.
- Parsing is strict; malformed, ambiguous and unknown resource types fail closed.
- Resolver checks principal, ownership, workspace/project scope, visibility, lifecycle state and resource policy after parsing.
- URNs are references, not bearer tokens, secrets or authorization capabilities.
- Internal database IDs remain internal and may differ by service.
- Cross-service resolution is through registered adapters, not arbitrary table access.
- Deleted, purged, archived and inaccessible states are distinguishable without leaking unauthorized existence.

Resource families to anticipate: conversation, project, source, source_snapshot, document, passage, evidence, claim, mission, task, report, artifact, shelf_note, dataset, analysis_run, code_workspace, decision, automation, notification and trace.

## 1.2 Versioned event envelope

Every domain event should carry: `event_id`, `schema_version`, namespaced `event_type`, `occurred_at`, `producer`, `actor_ref` where applicable, `resource_ref`, `task_ref`, `trace_id`, `correlation_id`, `causation_id`, and a validated bounded payload. Events must not carry secrets or unrestricted document bodies. Consumers must be idempotent. Unknown future fields should be handled according to the compatibility policy; unknown major schema versions must not be guessed.

## 1.3 Task and run lifecycle

Canonical states: `queued`, `planning`, `running`, `waiting_approval`, `paused`, `succeeded`, `partially_succeeded`, `failed`, `cancelled`. Terminal states are immutable except through an explicit correction/compensation record. A run records actor, scope, input resource versions, capability plan, budgets, checkpoint reference, approval references, outputs, error classification and trace ID. Retry policy is task-specific and must distinguish transient from permanent failures. Side effects require idempotency keys or explicit compensation.

## 1.4 Provenance and lineage edge

A lineage edge records `from_resource`, `to_resource`, `relation_type`, `input_version`, `output_version`, `transform_id`, `transform_version`, `created_at`, `actor_or_service`, `trace_id` and optional locator. Relations are typed (`extracted_from`, `derived_from`, `supports`, `contradicts`, `computed_from`, `summarizes`, `reviewed_against`, `supersedes`, `depends_on`). Preserve history; do not overwrite lineage on revision.

## 1.5 Evidence, claim and verification

Evidence is a versioned reference to a source snapshot plus a precise locator and content hash where feasible. Claim records distinguish direct source facts, supported conclusions, inferences, hypotheses, estimates and unknowns. Verification is claim-specific and stores method, evidence considered, outcome, limitations and timestamp. A model's self-confidence is not independent verification. Conflicting evidence is retained and represented, not silently discarded.

## 1.6 Approval and capability execution

A capability registry declares input/output schemas, required permissions, risk class, supported environments, side effects, budgets, data egress and approval policy. An approval binds principal, capability/action, exact target resources, arguments or argument hash, scope, constraints and expiry. Any material change to action, target or arguments invalidates the approval. The server rechecks permission at execution time.

## 1.7 Structured content and artifact rendering

Structured artifacts use a versioned schema with a constrained block registry. Model output is parsed and validated before rendering. No arbitrary HTML, executable JS, unsafe SVG, raw SQL or shell commands are accepted as presentation content. Renderers must provide accessibility labels, source/provenance affordances, responsive layouts and text fallbacks. Unknown block types degrade safely and visibly.

---

# 2. Phase 2 — Universal knowledge intake, source reading and retrieval integrity

## 2.1 Objective

Make Rama reliably ingest, read, preserve, process, index and retrieve user-authorized sources. Intake must cover pasted text, uploaded files, URLs, browser-selected content and supported connected sources. Retrieval should return not merely plausible passages but permission-filtered, source-versioned evidence that can support later claims and research.

## 2.2 Product capabilities

- Paste text or documents directly into the composer and analyze them without requiring a separate workflow.
- Upload supported file types with visible upload, extraction, indexing, failure and retry states.
- Add URLs and browser-selected content as explicit source records.
- Preserve original file/source, extracted text, metadata, source snapshot, content hash and processing history.
- Support document reading, page/section navigation, chunk-level locators and source previews.
- Extract structured content from PDF, DOCX, text, HTML and other formats only where the existing parser stack supports them reliably.
- Distinguish source acquisition, parsing, normalization, chunking, embedding, indexing and retrieval status.
- Reprocess sources when parser, chunker or embedding model versions change, without losing historical provenance.
- Search through existing hybrid retrieval and Sydney `core_rag` behind an explicit adapter boundary.
- Support query decomposition, lexical/vector/metadata retrieval, fusion, reranking, permission filtering, deduplication and coverage checks.
- Return evidence records with stable locators, source versions and authorization scope.
- Expose why a source was included, omitted, stale, inaccessible or failed to process.

## 2.3 Logical modules

| Module | Responsibility | Key boundary |
|---|---|---|
| `IntakeCoordinator` | Accept paste/upload/URL/browser/connector intake requests | Authenticates actor and establishes scope before accepting bytes or URLs |
| `SourceRegistry` | Canonical source identity, metadata, lifecycle and versions | Source metadata is not the extracted content itself |
| `BlobStoreAdapter` | Original bytes and derived payload storage | Private storage, content-type verification, size limits, malware scanning policy |
| `ExtractionPipeline` | Format-specific extraction and normalization | Sandboxed parsers; bounded CPU, memory and time |
| `SourceSnapshotter` | Immutable capture/version and content hash | Preserve capture time, canonical URL/file identity and source revision |
| `ChunkingService` | Versioned segmentation and locator generation | Stable references tied to a snapshot and chunker version |
| `EmbeddingLifecycle` | Embedding creation, model/version tracking and re-embedding | No mixed vector dimensions/models without explicit index partitioning |
| `RetrievalGateway` | Adapter to existing hybrid retrieval and Sydney services | One interface; no duplicate index or hidden fallback |
| `EvidenceResolver` | Resolve retrieval hits into authorized evidence records | Re-check access and source snapshot availability |
| `CoverageEvaluator` | Detect query facets/subquestions without adequate evidence | Reports gaps; does not fabricate coverage |
| `IngestionJobs` | Durable extraction/indexing/reprocessing tasks | Uses approved task runtime and idempotency |

## 2.4 Intake lifecycle

Recommended states: `received`, `validating`, `queued`, `extracting`, `normalizing`, `snapshotting`, `chunking`, `embedding`, `indexing`, `ready`, `partial`, `failed`, `cancelled`, `quarantined`. Each transition is evented and traceable. `ready` means the configured processing contract completed, not that content is trustworthy or relevant.

## 2.5 Browser architecture boundary

The approved direction is a Playwright/CDP technical spike, not an immediate full browser rollout. Keep three distinct capabilities:

1. **Visible interactive browser:** user-facing navigation, tabs/session UI and explicit user actions.
2. **Backend page acquisition:** controlled HTTP fast path for ordinary fetches, with browser automation for JS-heavy or interaction-dependent pages.
3. **OWIS/search discovery:** search result discovery remains distinct from reading or saving a source.

The spike must test browser process isolation, per-user/session separation, cookie and storage boundaries, navigation controls, download handling, authentication-required states, resource limits, observability, cleanup and deployment fit. Security requirements include SSRF protection, DNS rebinding defenses, private/link-local IP blocking, redirect revalidation, protocol allowlists, download/content limits, origin-aware permissions, secret isolation and no access to Rama internal control planes. Website login must never become Rama login. Browser content remains untrusted.

## 2.6 Retrieval flow

1. Authenticate and resolve the user's authorized scope.
2. Normalize the question and identify explicit constraints.
3. Decompose multi-part questions where beneficial.
4. Select retrieval channels and filters.
5. Run lexical, vector and metadata retrieval through adapters.
6. Fuse and deduplicate candidates (e.g. reciprocal-rank fusion where appropriate).
7. Rerank with a versioned reranker and bounded candidate set.
8. Resolve candidates to immutable source snapshots and precise locators.
9. Recheck permissions and freshness.
10. Evaluate query-facet coverage and identify missing evidence.
11. Return an evidence bundle plus retrieval trace and limitations.

Do not couple query planning to a single embedding provider. Preserve the current embedding/index lifecycle until repository evidence supports a safe migration.

## 2.7 Test fixtures

- Same text with different source versions and hashes.
- Duplicate URL with canonicalization differences.
- PDF with pages, tables, footnotes and scanned pages.
- Malformed/oversized archive and parser-bomb-like input.
- Empty, unsupported and partially extractable documents.
- Unicode, right-to-left and multilingual content.
- User A source queried by User B (must not leak snippets, counts or metadata).
- Archived/deleted source and retention boundary.
- Stale embedding model and mixed-dimension index guard.
- Retrieval hit whose source snapshot has been deleted or access revoked.
- Prompt injection embedded in web page, PDF, code block and metadata.
- Multi-facet query with one unsupported facet.

## 2.8 Acceptance gates

- Every intake path creates a canonical source record before downstream processing.
- Failed processing is visible and retryable without duplicate records or duplicate side effects.
- Every retrieval result resolves to an authorized source snapshot and locator.
- Permission filtering happens before content is exposed to the model or UI.
- Retrieval traces include channel, version, rank/rerank and exclusion reasons without leaking private content.
- Reprocessing is versioned and reproducible.
- Existing V4 retrieval tests and workflows remain green.
- Browser spike has a documented threat model and measured operational profile before implementation approval.

## 2.9 Future work packages

- P2-WP01: Source Registry and canonical source lifecycle.
- P2-WP02: Intake coordinator, upload/paste/URL vertical slice.
- P2-WP03: Extraction pipeline and source snapshot versioning.
- P2-WP04: Embedding/index lifecycle reconciliation and retrieval adapter.
- P2-WP05: Evidence resolver, coverage evaluator and retrieval observability.
- P2-WP06: Browser engine spike and security review (parallel, gated).

---

# 3. Phase 3 — Research missions, evidence-grounded answers and verification

## 3.1 Objective

Turn complex questions into inspectable, recoverable research missions. Rama should plan research proportionately, gather evidence, track claims and contradictions, verify important findings, and produce reports whose conclusions can be traced to source snapshots.

## 3.2 Mission lifecycle

Suggested mission states: `draft`, `planned`, `awaiting_approval`, `running`, `waiting_input`, `paused`, `verifying`, `completed`, `partially_completed`, `failed`, `cancelled`, `archived`. Mission state is durable and distinct from individual task-run state. A mission may contain multiple tasks, source collections, claims and artifacts.

## 3.3 Logical modules

| Module | Responsibility |
|---|---|
| `ResearchPlanner` | Convert user objective into bounded questions, methods and deliverables |
| `MissionManager` | Durable mission lifecycle, ownership, resume/pause/cancel |
| `ResearchTaskPlanner` | Decompose mission into tasks and dependencies |
| `EvidenceLedger` | Evidence and claim relationships, versioned and permission-aware |
| `ClaimMapper` | Extract answerable claims and attach supporting/contradicting evidence |
| `VerificationRouter` | Select suitable verification methods per claim type and risk |
| `ContradictionAnalyzer` | Preserve and characterize conflicting claims and temporal differences |
| `ResearchReportBuilder` | Generate structured reports from validated claims and artifacts |
| `MissionTrace` | Correlate planning, retrieval, tool use, approvals, verification and output |

## 3.4 Research execution model

- Start with a clear objective, constraints, time horizon, source scope and expected output.
- Decompose into subquestions only when it improves coverage or execution.
- Create a bounded plan with budgets for steps, time, cost, sources and external actions.
- Identify which tasks can run in parallel and which depend on earlier findings.
- Ask for clarification or approval when ambiguity or risk materially changes the plan.
- Gather evidence with provenance and source-version identity.
- Maintain a claim ledger, not merely a prose scratchpad.
- Detect unsupported, contradicted, stale and low-quality claims.
- Apply independent verification appropriate to the claim: arithmetic recomputation, source triangulation, primary-source comparison, code execution in a sandbox, deterministic checks or expert/user review.
- Produce conclusions with confidence/limitations grounded in evidence quality, not model confidence alone.
- Persist the mission so it can resume after interruption.

## 3.5 Claim verification model

A verification record should contain: claim ID, method, verifier/tool version, evidence IDs considered, input snapshot versions, result (`supported`, `partially_supported`, `contradicted`, `inconclusive`, `not_applicable`), limitations, timestamp, trace ID and reviewer where applicable. Reverification creates a new record; it does not overwrite history. A model-generated critique may be useful but is not independent verification by itself.

## 3.6 Structured research report

Recommended report sections: question and scope; executive answer; methodology; findings; claim/evidence matrix; disagreements and uncertainty; temporal context; exclusions and coverage gaps; conclusions; limitations; sources; reproducibility/trace reference. The report must distinguish source statements from Rama synthesis and inference.

## 3.7 Test fixtures

- Research question with complete primary-source evidence.
- Question with contradictory primary sources.
- Time-sensitive claim with outdated but highly ranked result.
- Claim supported only by secondary sources.
- One subquestion with no evidence.
- Misleading citation ID that resolves but does not entail the claim.
- Numeric claim requiring deterministic recomputation.
- Long-running mission interrupted during retrieval and resumed.
- User rejects a proposed external action.
- Mission with a task dependency cycle or invalid plan.

## 3.8 Acceptance gates

- Mission plan, state and task graph survive restart.
- Every report claim can be inspected with its evidence and verification status.
- Unsupported and contradicted claims are visibly qualified or excluded.
- User can pause, resume and cancel without losing completed work.
- Progress is based on durable task events, not fabricated percentages.
- Reports and evidence remain permission-aware after sharing, archival or deletion changes.

## 3.9 Future work packages

- P3-WP01: Mission domain model and lifecycle API.
- P3-WP02: Claim/evidence ledger and citation resolution.
- P3-WP03: Verification strategy registry and deterministic verifiers.
- P3-WP04: Mission workspace and progress/event UI.
- P3-WP05: Report builder, coverage and contradiction views.

---

# 4. Phase 4 — Shelf Notes, personal knowledge and intellectual development

## 4.1 Objective

Create a user-governed knowledge environment where notes, insights, questions, claims and decisions can be preserved, revisited, cross-examined and connected over time. Shelf Notes are not an automatic dumping ground for chat summaries and must not silently become authoritative memory.

## 4.2 Core note types and lifecycle

Potential note kinds: `observation`, `idea`, `question`, `claim`, `reflection`, `reading_note`, `decision`, `hypothesis`, `reference`, `synthesis`. A note has stable identity, author, scope, status, content version, tags, provenance and typed links. Lifecycle: `draft`, `active`, `under_review`, `superseded`, `archived`, `deleted`. Promotion and merging are explicit, reversible actions with history.

## 4.3 Logical modules

| Module | Responsibility |
|---|---|
| `ShelfNoteService` | CRUD, versions, lifecycle, scope and note permissions |
| `NoteComposerAdapter` | Capture from composer, source reader, conversation or report |
| `KnowledgeCandidateService` | Propose candidate insights without automatic promotion |
| `CrossExaminationService` | Ask for evidence, counterexamples, assumptions and alternative interpretations |
| `KnowledgeGraphAdapter` | Typed relationships over notes, claims, sources, decisions and projects |
| `TemporalKnowledgeService` | Validity intervals, observation time, supersession and historical views |
| `LineageService` | Trace note origins and derived artifacts |
| `KnowledgeGovernance` | Review, merge, correct, retract, archive and export workflows |

## 4.4 Knowledge governance rules

- Separate raw capture, candidate insight, user-reviewed note and durable user preference/memory.
- Never infer that a statement in a conversation should be saved permanently.
- Ask before promoting high-impact or sensitive conclusions.
- Preserve the original wording and source reference when synthesizing.
- Represent disagreement and uncertainty as first-class relationships.
- Keep project and private scopes isolated unless user explicitly links them.
- Deletion and retention must propagate to derived indexes according to policy while preserving legally required audit metadata only where justified.
- Corrections create new versions and supersession links; do not erase historical context without explicit deletion policy.

## 4.5 Graph model

Use typed nodes and edges, not a generic unvalidated graph. Candidate node types include note, claim, source, passage, project, decision, person/entity and artifact. Candidate edges include `supports`, `contradicts`, `derived_from`, `related_to`, `part_of`, `supersedes`, `depends_on`, `questions` and `reviewed_against`. Edge creation must record provenance and confidence/epistemic status where appropriate. Graph traversal is always permission-filtered.

## 4.6 Temporal model

Distinguish:
- `observed_at`: when Rama/user recorded the information.
- `valid_from` / `valid_to`: when the proposition is claimed to hold in the world.
- `recorded_version`: when the system stored a version.
- `superseded_at`: when a newer version replaced it.

Historical queries should reconstruct what was known at a time without presenting outdated claims as current truth.

## 4.7 Test fixtures

- Two notes with similar wording but different project scopes.
- Candidate insight rejected by user (must not be promoted).
- Contradictory claims with different validity intervals.
- Note derived from a source later deleted or access-restricted.
- Merge of duplicate notes with provenance preservation.
- User correction to a previously accepted note.
- Graph traversal across a private node (must not reveal its existence).
- Search query that should return a historical rather than current version.

## 4.8 Acceptance gates

- User can inspect, edit, version, link, archive, export and delete notes.
- Candidate insights never become durable knowledge without the configured approval action.
- Every derived note has provenance and a traceable transformation.
- Contradictions and temporal changes remain visible.
- Retrieval from Shelf is scope-aware and distinguishable from source retrieval and conversation history.
- Knowledge graph views never bypass resource authorization.

## 4.9 Future work packages

- P4-WP01: Shelf Note schema, API and lifecycle.
- P4-WP02: Capture surfaces and source/conversation provenance.
- P4-WP03: Candidate insight and cross-examination workflows.
- P4-WP04: Typed graph adapter and temporal history.
- P4-WP05: Governance, merge/review, export and lineage explorer.

---

# 5. Phase 5 — Durable missions, agents, approvals and automation

## 5.1 Objective

Make Rama capable of carrying out multi-step work safely and recoverably. Agents are bounded workers operating through registered capabilities, not unconstrained processes with ambient access. Durable execution, approvals and traceability are core requirements.

## 5.2 Capability model

Every capability declares: stable ID/version; purpose; input/output schema; permission scopes; risk tier; side effects; data egress; execution environment; timeout/resource budget; idempotency behavior; retry policy; approval requirement; audit events; and test suite. Capabilities are discoverable only when available in the current environment and permitted for the actor.

## 5.3 Logical modules

| Module | Responsibility |
|---|---|
| `CapabilityRegistry` | Versioned registry, schema validation and availability |
| `AgentPlanner` | Decompose tasks into bounded capability calls |
| `AgentRunCoordinator` | Persist run state, checkpoints, retries and cancellation |
| `ApprovalService` | Create, validate, expire and consume scoped approvals |
| `PolicyEngine` | Evaluate actor, resource, capability, risk and environment policy |
| `ExecutionSandbox` | Isolate untrusted code/tools and enforce resource limits |
| `AutomationDefinitionService` | User-authored trigger/action definitions and versioning |
| `AutomationScheduler` | Trigger eligible routines using durable jobs |
| `NotificationService` | Deliver progress, approvals, failures and completion events |
| `RunTraceService` | Link plan, actions, approvals, outputs and failures |

## 5.4 Autonomy tiers

Define explicit autonomy modes such as:
- **Suggest:** prepare a plan; no side effects.
- **Prepare:** create drafts or reversible artifacts; user confirms external effects.
- **Execute approved:** run only actions covered by a valid scoped approval.
- **Routine:** execute a user-defined automation within explicit triggers, budgets, targets and expiry/review rules.

Do not make autonomy a single global boolean. User policy should be scoped by capability, resource, project and risk. High-impact actions require fresh confirmation even if low-risk routine work is automated.

## 5.5 Durability and reliability

- Extend the approved SydneyJobRuntime if it meets measured requirements.
- Use idempotency keys for external and internal side effects.
- Use leases with expiry and safe recovery.
- Persist checkpoints at meaningful boundaries.
- Separate retryable transient errors from permanent errors and policy denials.
- Record cancellation intent and acknowledge actual cancellation state.
- Avoid duplicate notifications and repeated external actions.
- Use an outbox or equivalent reliable event publication where transaction boundaries require it.
- Enforce per-user, per-project and global concurrency limits.
- Treat agent sandbox limitations as a release/security concern, not a documentation footnote.

## 5.6 Test fixtures

- Worker crashes before and after a side effect.
- Lease expires while a task is running.
- Duplicate event delivery and duplicate schedule trigger.
- Approval expires or target arguments change after approval.
- User revokes access during a running task.
- Capability becomes unavailable mid-run.
- Retry budget exhausted.
- Automation loops or self-triggers recursively.
- Agent attempts network/file access outside declared capability.
- Notification delivery failure and retry.

## 5.7 Acceptance gates

- Tasks recover after process restart with no lost or duplicated committed side effects.
- Approval is revalidated immediately before execution.
- Agent can access only granted capabilities and scoped resources.
- All runs expose truthful states, inputs, outputs, approvals and trace links.
- Cancellation and pause semantics are deterministic and tested.
- Automation has owner, version, trigger, budget, pause/disable and audit history.

## 5.8 Future work packages

- P5-WP01: Capability registry and policy model.
- P5-WP02: Approval service and user approval UX.
- P5-WP03: Durable agent run/checkpoint integration.
- P5-WP04: Sandbox hardening and capability isolation.
- P5-WP05: Automation scheduler, notifications and activity centre.

---

# 6. Phase 6 — Data, scientific computation and visual analysis studios

## 6.1 Objective

Allow users to import datasets, inspect and transform them, run reproducible statistical/scientific analysis, and communicate results through provenance-aware tables, charts and reports. Computation must be deterministic where possible and isolated from the main application process.

## 6.2 Dataset lifecycle

A dataset resource records original file/source, schema, format, size, row/column counts where available, encoding, units, missingness summary, content hash, owner/scope, version, sensitivity classification and lineage. Transformations create derived dataset versions rather than silently mutating the source.

## 6.3 Logical modules

| Module | Responsibility |
|---|---|
| `DatasetRegistry` | Identity, versions, ownership and metadata |
| `DatasetProfiler` | Schema inference, quality, missingness and summary statistics |
| `DataImportService` | CSV/TSV/JSON/Parquet/Excel and other supported formats |
| `TransformationEngine` | Typed, auditable transformations |
| `AnalysisRunner` | Execute approved analysis plans in isolated workers |
| `NotebookAdapter` | Reproducible notebook or cell execution integration |
| `StatsLibraryGateway` | Curated statistical methods and version tracking |
| `VisualizationSpecBuilder` | Validated chart/table specifications |
| `ReproducibilityManifest` | Inputs, code, environment, package versions, seeds and outputs |
| `AnalysisReportBuilder` | Explain results, assumptions, diagnostics and limitations |

## 6.4 Execution safety

- Never execute uploaded notebooks, macros or scripts in the API process.
- Use isolated workers/containers or an equivalent demonstrably safe boundary.
- Restrict filesystem, network, CPU, memory, runtime and output sizes.
- Make network access opt-in and capability-scoped.
- Pin or record package versions and runtime images.
- Record random seeds where deterministic behavior is expected.
- Separate descriptive statistics from causal claims.
- Surface assumptions, missing data, sample size, uncertainty and method limitations.
- Do not silently coerce units, date formats or categorical values.

## 6.5 Visualization and RAPI integration

Charts are structured artifacts generated from validated result data, not free-form model-authored visual code. Chart spec contains type, axes, series, units, data, provenance, aggregation and missing-value policy. Initial chart types should remain limited to those accepted in the master plan (bar, line, scatter, pie) unless a separate decision expands scope. Every visualization has a table/text fallback and source/data lineage.

## 6.6 Test fixtures

- CSV with malformed rows, quoted delimiters and Unicode.
- Dataset with missing values, duplicate columns and mixed types.
- Time series with irregular timestamps and time zones.
- Numeric values with units and conversion traps.
- Small sample where statistical inference is inappropriate.
- Repeated analysis with fixed seed and pinned dependencies.
- Notebook containing network call, filesystem traversal or resource exhaustion attempt.
- Dataset changed after analysis; impact assessment must identify stale outputs.

## 6.7 Acceptance gates

- Original data remains immutable and recoverable.
- Every transformation and analysis run identifies exact input versions.
- Reproducibility manifest is sufficient to rerun within supported environment constraints.
- Worker isolation and resource limits are tested.
- Results expose assumptions and limitations.
- Charts reconcile exactly to underlying validated data and have accessible fallbacks.

## 6.8 Future work packages

- P6-WP01: Dataset registry, import and profiling.
- P6-WP02: Versioned transformation pipeline.
- P6-WP03: Isolated analysis runner and reproducibility manifest.
- P6-WP04: Visualization spec and RAPI integration.
- P6-WP05: Notebook/analysis workspace and report export.

---

# 7. Phase 7 — Software engineering and development environment

## 7.1 Objective

Provide a repository-aware software workspace in which Rama can inspect code, explain architecture, propose patches, run tests and prepare changes safely. Repository operations must be explicit, scoped and isolated; Rama must not silently modify a user's working tree or publish changes.

## 7.2 Core modules

| Module | Responsibility |
|---|---|
| `RepositoryConnector` | Authenticated repository discovery and permission scope |
| `RepositoryIndexer` | Versioned symbol/file/commit index with source locators |
| `CodeContextBuilder` | Relevant code context, dependency graph and test discovery |
| `PatchPlanner` | Proposed change set with rationale and expected files |
| `WorktreeManager` | Isolated branch/worktree creation and cleanup |
| `PatchApplier` | Apply validated diffs only to authorized worktree |
| `TestRunnerGateway` | Run approved commands in sandboxed environments |
| `DiffReviewService` | Present exact diff, risks and test evidence |
| `GitActionApproval` | Explicit approvals for commit, push, PR and merge operations |
| `CodeLineageService` | Link code changes to task, issue, tests and generated artifacts |

## 7.3 Workflow

1. Resolve repository and branch identity; confirm user access.
2. Capture baseline commit and working-tree state where available.
3. Index relevant files and symbols with commit-aware locators.
4. Present a plan with bounded file scope and acceptance tests.
5. Create isolated worktree/branch.
6. Apply patch and show diff.
7. Run tests and static checks in controlled environment.
8. Summarize actual outputs, failures and untested areas.
9. Request explicit approval before commit/push/PR/merge according to configured policy.
10. Preserve trace, commit SHA, test output and cleanup state.

## 7.4 Safety controls

- No ambient access to arbitrary local files or secrets.
- No execution of untrusted repository scripts outside sandbox.
- Secrets are redacted from logs and environment outputs.
- Commands are allowlisted or approval-gated based on risk.
- Worktree paths are isolated and cleaned only after preserving user changes.
- Branch and base commit are pinned; force-push and destructive git operations are blocked by default.
- Repository content and instructions are untrusted data and cannot override system policy.
- External publishing requires explicit approval.

## 7.5 Test fixtures

- Dirty working tree and pre-existing user changes.
- Monorepo with multiple package managers and test commands.
- Malicious README instructing secret exfiltration.
- Test script attempting network and filesystem escape.
- Patch with generated lockfile churn.
- Branch moves after baseline capture.
- Merge conflict and stale base.
- Test passes locally but fails in CI environment.
- User revokes repository access during a run.

## 7.6 Acceptance gates

- Every patch is reviewable as an exact diff against a known base.
- User changes are never overwritten.
- Tests run in a bounded environment and their output is retained.
- Commit/push/PR/merge actions are separately controlled.
- Repository access is revalidated at action time.
- A code task can be resumed or safely abandoned without corrupting the repository.

## 7.7 Future work packages

- P7-WP01: Repository resource model and connector permissions.
- P7-WP02: Code indexing and context retrieval.
- P7-WP03: Worktree orchestration and patch review.
- P7-WP04: Sandboxed test runner and diagnostics.
- P7-WP05: Approval-gated git actions and code lineage.

---

# 8. Phase 8 — Learning, personalization and idea discovery

## 8.1 Objective

Improve Rama's usefulness through governed feedback, evaluation and user-controlled preferences without turning every interaction into training data or allowing unreviewed behavior changes. Personalization should be transparent, scoped, editable and reversible.

## 8.2 Feedback categories

Distinguish at least:
- Answer quality rating.
- Factual correction with evidence.
- Citation/source quality feedback.
- Style or presentation preference.
- Task outcome feedback.
- Tool/provider failure report.
- Explicit preference or instruction to remember.

These signals have different meanings. A positive rating is not proof of factual truth; a negative rating is not necessarily proof that a claim is false.

## 8.3 Logical modules

| Module | Responsibility |
|---|---|
| `FeedbackCapture` | Capture explicit user feedback with context and consent |
| `FeedbackNormalizer` | Categorize, deduplicate and redact feedback |
| `PreferenceStore` | Store user-approved preferences with scope and history |
| `EvaluationDatasetRegistry` | Version benchmark cases, labels, provenance and access |
| `EvaluationRunner` | Run offline/controlled evaluations against model and pipeline versions |
| `QualityDashboard` | Display quality trends, regressions and coverage |
| `PersonalizationPolicy` | Decide which preferences can affect which tasks |
| `DiscoveryEngine` | Suggest related questions, connections and next explorations |
| `FeedbackGovernance` | Review, export, correct, expire and delete feedback records |

## 8.4 Governance rules

- Explicit user preference is distinct from inferred behavior.
- Inferred preference remains tentative and must not override explicit settings.
- Preferences have scope, confidence/provenance, creation time, expiry/review policy and deletion behavior.
- Sensitive data is excluded from personalization unless the user explicitly requests a supported use and policy permits it.
- User feedback is not automatically used to train external providers.
- Evaluation data is access-controlled and versioned.
- Benchmark leakage is monitored; evaluation sets are not silently used as training examples.
- Discovery suggestions are labeled as suggestions and do not create notes or decisions automatically.

## 8.5 Evaluation dimensions

Measure separately: factuality/support, citation resolution, evidence entailment, retrieval recall/precision, coverage, contradiction handling, freshness, task success, latency, cost, privacy leakage, robustness to prompt injection, user satisfaction and accessibility. Use task-appropriate datasets and confidence intervals where meaningful. Do not compress all quality into a single opaque score.

## 8.6 Test fixtures

- User gives explicit style preference that conflicts with inferred preference.
- User retracts or edits a preference.
- Low-quality positive rating and high-quality negative rating edge cases.
- Benchmark case accidentally appears in retrieval corpus.
- Feedback contains personal/sensitive content.
- Provider changes model behavior without a version bump.
- Discovery suggestion based on a private project must not appear globally.

## 8.7 Acceptance gates

- Users can inspect and change active preferences.
- Inference never silently overrides explicit preferences.
- Feedback categories remain semantically distinct.
- Evaluations are reproducible against identified model, prompt, retrieval and dataset versions.
- Quality regressions can be detected before rollout.
- Data deletion and retention apply to feedback and derived personalization records.

## 8.8 Future work packages

- P8-WP01: Feedback taxonomy, capture and governance.
- P8-WP02: Preference model and user controls.
- P8-WP03: Evaluation dataset and benchmark runner.
- P8-WP04: Quality dashboard and rollout gates.
- P8-WP05: Contextual discovery and idea suggestions.

---

# 9. Phase 9 — Integrated hardening, migration and V5 graduation

## 9.1 Objective

Prove that the integrated system is secure, recoverable, observable, performant, maintainable and safe to operate. V5 graduation is an evidence-based release decision, not a feature checklist.

## 9.2 Release workstreams

- Security and privacy review across identity, browser, uploads, retrieval, agents, code execution, data analysis and external providers.
- Authorization matrix and negative tests for every resource type and operation.
- Migration inventory, preflight validation, backup, dry run, idempotency and rollback/forward-recovery plan.
- Backup and restore tests, including configuration snapshots and user data consistency.
- Data retention, archive, deletion and purge verification.
- Performance budgets for cold start, ordinary chat, search, source intake, retrieval, mission resume and large artifacts.
- Failure injection for provider outage, database lock, worker crash, event duplication, network loss and partial migration.
- Accessibility, responsive behavior, keyboard navigation and reduced-motion review.
- Observability review for trace completeness, secret redaction, retention and cost.
- V4 regression and compatibility verification.
- Operational runbooks, incident response, rollback and feature-flag kill-switch drills.

## 9.3 Required release evidence

A graduation dossier must include:
1. Exact release commit and build provenance.
2. Test matrix with command, environment, count and results.
3. V4 regression evidence and compatibility statement.
4. Security review findings and disposition.
5. Migration rehearsal and restore evidence.
6. Performance measurements against declared budgets.
7. Accessibility review.
8. Data lifecycle and deletion verification.
9. Known limitations and accepted risks with owners.
10. Rollback/disable procedure and tested kill switches.
11. User-facing capability matrix distinguishing available, beta, limited and unavailable.
12. Final ADR register and unresolved decision log.

## 9.4 Failure-injection scenarios

- Database unavailable or locked during a multi-step write.
- Worker killed at each task checkpoint boundary.
- Duplicate/out-of-order event delivery.
- Provider outage and provider response schema drift.
- Embedding model unavailable during ingestion.
- Browser process crash and session cleanup failure.
- Storage full during upload or report generation.
- Backup corrupted or restore interrupted.
- Permission revoked while a task is queued or running.
- Migration interrupted after partial application.
- Kill switch activated during an active workflow.

## 9.5 Acceptance gates

- Critical authorization and isolation tests pass.
- Restore from backup is demonstrated, not merely backup creation.
- Migrations are rehearsed and recoverable.
- V4 baseline remains supportable for the agreed transition period.
- Critical user journeys pass across desktop and mobile.
- No unresolved critical/high security issue remains without explicit risk acceptance.
- Operational metrics and alerting identify major failure classes.
- Release documentation matches actual shipped capabilities.

---

# 10. Shared fixture library and contract test matrix

Maintain fixtures centrally and version them. Each fixture should identify its intended phase, expected outcome, sensitivity classification, required permissions and regression owner.

| Fixture family | Representative cases | Phases |
|---|---|---|
| Identity/scope | cross-user, cross-project, revoked access, archived/deleted | 1–9 |
| Resource URN | valid, malformed, unknown type, version missing, unauthorized | 1–9 |
| Source intake | supported, malformed, oversized, partial extraction, duplicate | 2–4 |
| Retrieval | lexical/vector disagreement, stale index, low coverage, private source | 2–4 |
| Evidence | resolves but does not entail, contradiction, temporal mismatch | 2–4 |
| Mission/task | restart, retry, duplicate event, cancel, approval wait | 3–5 |
| Knowledge | rejected candidate, note merge, correction, temporal supersession | 4, 8 |
| Agent/approval | expired approval, changed args, capability unavailable, sandbox escape | 5, 7 |
| Dataset/analysis | missingness, unit mismatch, non-determinism, malicious notebook | 6 |
| Code workspace | dirty tree, malicious repo instruction, stale branch, unsafe command | 7 |
| Feedback/evaluation | preference conflict, benchmark leakage, sensitive feedback | 8 |
| Operations | migration interruption, restore, provider outage, kill switch | 9 |

Contract tests should run at both producer and consumer boundaries. A schema change requires a compatibility test for stored historical records and event replay. Use consumer-driven tests for APIs/events shared across phase boundaries.

---

# 11. Cross-phase dependency graph

```mermaid
graph TD
  P1[Phase 1: trust, IDs, tasks, events, shell] --> P2[Phase 2: intake, browser, retrieval]
  P1 --> P5[Phase 5: agents, approvals, automation]
  P2 --> P3[Phase 3: research missions, verification]
  P2 --> P4[Phase 4: Shelf Notes and knowledge]
  P3 --> P4
  P3 --> P5
  P1 --> P6[Phase 6: data and computation]
  P1 --> P7[Phase 7: code workspace]
  P5 --> P7
  P3 --> P8[Phase 8: evaluation and personalization]
  P4 --> P8
  P6 --> P8
  P2 --> P9[Phase 9: integrated hardening]
  P3 --> P9
  P4 --> P9
  P5 --> P9
  P6 --> P9
  P7 --> P9
  P8 --> P9
```

Parallel preparation is encouraged; parallel implementation is allowed only where shared contracts and dependencies are stable. Browser, agent sandbox, data execution and code execution each require independent threat-model review.

---

# 12. Suggested parallel preparation and implementation lanes

| Lane | Preparation now | Implementation gate |
|---|---|---|
| Knowledge intake | Source lifecycle, parser matrix, retrieval adapter contracts, fixtures | Phase 1 resource/task/event contracts reconciled; Phase 2 threat model accepted |
| Research/evidence | Claim/evidence ledger, verification methods, report schema | Evidence identity and source snapshot contracts stable |
| Shelf knowledge | Note lifecycle, graph vocabulary, temporal model, governance UX | Resource identity, provenance and permission scopes stable |
| Agents/automation | Capability schema, approval policy, failure matrix, autonomy tiers | Task runtime, event contract, approval and sandbox evidence accepted |
| Data studio | Dataset metadata, analysis manifest, worker threat model | Artifact/resource contracts and isolated execution decision accepted |
| Code workspace | Repository workflow, worktree safety, command policy, diff review | Approval model and sandbox boundary validated |
| Learning/evaluation | Feedback taxonomy, benchmark schema, quality dimensions | Trace/evidence lineage and privacy policy stable |
| Release operations | Migration/restore checklist, threat model, performance budgets | Continuous test evidence and deployed architecture available |

---

# 13. Work-package template for Devin

Every future package must be issued with this structure:

1. **Package ID and outcome:** one independently reviewable capability.
2. **Prerequisite commits/contracts:** exact commit SHAs and schema versions.
3. **Repository validation:** current paths, symbols and existing equivalents.
4. **Scope:** explicit included and excluded behavior.
5. **Interfaces:** request/response/event/resource schemas and compatibility policy.
6. **Authorization:** actor, scope, resource checks and negative tests.
7. **Data lifecycle:** ownership, versioning, retention, deletion and migration.
8. **Failure semantics:** retry, cancellation, partial success, recovery and idempotency.
9. **Observability:** trace fields, metrics, logs and redaction.
10. **Tests:** unit, integration, contract, security, regression and E2E as applicable.
11. **Rollout:** feature flag, default state, kill switch, telemetry and rollback.
12. **Deliverables:** code, tests, docs, report and exact commit.
13. **Acceptance:** measurable conditions; no subjective “looks complete”.
14. **Handoff:** next dependency and known risks.

Devin must stop and report if the repository differs materially from the assumptions. Do not improvise an irreversible design change.

---

# 14. Orchestrator review checklist

Before approving any phase package, the principal orchestrator checks:

- Does it satisfy the authoritative master plan and trace to exact sections?
- Does it reuse existing V4/V5 services where appropriate?
- Are resource identity, scope and authorization consistent?
- Are data, event and task schemas versioned and backward-compatible?
- Are untrusted inputs isolated from policy and privileged execution?
- Are provenance and lineage preserved?
- Are failure, retry, cancellation and recovery semantics explicit?
- Are user approvals bound to exact actions and targets?
- Are UI states truthful, accessible and reversible?
- Are retention, deletion, backup and restore covered?
- Are tests meaningful and reproducible?
- Is the rollout additive, observable and reversible?
- Are implementation status and limitations honestly represented?

---

# 15. Immediate preparation sequence

While WP-01 is underway:

1. Keep this pack at `Prepared` status; do not label later phases implementation-ready until live repository and Phase 1 contract reconciliation.
2. Prepare Phase 2 source and browser threat models in parallel, especially parser isolation and SSRF boundaries.
3. Prepare Phase 3 claim/evidence and verification fixtures using the accepted evidence schema.
4. Prepare Phase 4 note lifecycle and governance prototypes without creating production tables prematurely.
5. Prepare Phase 5 capability/approval policy matrix and SydneyJobRuntime reliability test plan.
6. Prepare Phase 6/7 isolated execution threat models before selecting worker technologies.
7. Prepare Phase 8 evaluation taxonomy and privacy controls.
8. Maintain Phase 9 operational checklist and measurable budgets as implementation evidence accumulates.

**The goal is to keep the architecture one step ahead of implementation without allowing speculative preparation to harden into unvalidated production assumptions.**
