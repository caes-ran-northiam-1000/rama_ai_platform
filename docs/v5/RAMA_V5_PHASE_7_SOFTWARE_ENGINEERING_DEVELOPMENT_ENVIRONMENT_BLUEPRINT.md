# RAMA V5 — PHASE 7
# SOFTWARE ENGINEERING & DEVELOPMENT ENVIRONMENT
## Architecture, Product, Security and Implementation Preparation Blueprint

**Document ID:** RAMA-V5-PHASE-7-SEDE-BLUEPRINT  
**Version:** 0.1 — Preparation Draft  
**Status:** Planning-only; not an implementation authorization  
**Roadmap phase:** 7 of 9  
**Prepared:** 2026-11-26  
**Authority:** Subordinate to `rama_v5.md`, accepted ADRs, and the Rama V5 Integration & Acceptance Framework

---

## 0. Executive direction

Phase 7 turns Rama into a serious software engineering environment: a place where a user can understand an existing codebase, investigate a defect, plan a change, edit code, run controlled tools, execute tests, inspect results, review a patch, coordinate bounded agents, and prepare a release without losing provenance or user control.

It must not become merely a coding chatbot with a terminal attached. Nor should it attempt to replace every specialist development tool. Rama's role is to provide a coherent, evidence-grounded engineering workflow that connects repository understanding, reasoning, controlled execution, durable missions, artifacts, and review.

The defining product loop is:

1. **Understand** the project and its current state.
2. **Specify** the requested outcome and constraints.
3. **Plan** a bounded, reviewable change.
4. **Act** in an isolated workspace with explicit capabilities.
5. **Verify** with reproducible tests and observable evidence.
6. **Review** the diff, risks, and remaining uncertainty.
7. **Hand back** a complete, inspectable result for user approval.

No agent should be able to silently turn a request into unrestricted host access, credential access, a production deployment, or an irreversible repository operation.

### 0.1 Product promise

A user should be able to say:

> “Understand this repository, find why this test fails, propose the smallest safe fix, implement it on a branch, run the relevant tests, review the diff, and tell me exactly what remains uncertain.”

Rama should produce a traceable engineering mission with:
- repository and revision identity;
- workspace and branch identity;
- task specification and acceptance criteria;
- inspected files and relevant evidence;
- planned and executed actions;
- tool invocations and their permissions;
- patches and generated artifacts;
- test commands, environment and results;
- review findings and unresolved risks;
- explicit approval checkpoints;
- final handoff.

### 0.2 Non-goals

Phase 7 does not aim to:
- replace a full IDE, compiler, debugger, CI provider, Git hosting service, or cloud platform;
- grant agents unrestricted access to the user's machine;
- make autonomous production changes by default;
- promise that generated code is correct merely because tests pass;
- infer permission to access secrets from repository access;
- merge branches or deploy because a mission says “finish it” unless the user has explicitly authorized that exact class of action;
- duplicate Phase 5's durable mission/agent runtime;
- duplicate Phase 6's general-purpose computation engine;
- create a second source-control abstraction that competes with Git.

---

## 1. Position within the V5 system

Phase 7 is a domain capability built on the five V5 foundations. It is not a new platform inside the platform.

### 1.1 Foundation mapping

| V5 foundation | Phase 7 responsibility |
|---|---|
| Rama Intelligence Core | Codebase reasoning, task decomposition, patch proposals, explanation, review assistance |
| Rama Knowledge System | Repository-derived knowledge, source provenance, indexing, freshness, scoped retrieval |
| Rama Research & Computation Engine | Test/build execution, structured analysis, logs, metrics, reproducible computation where appropriate |
| Rama Universal Interface | Engineering workspace, diffs, terminals, test results, mission controls, approval surfaces |
| Rama Runtime & Trust Layer | Workspace isolation, capability enforcement, secrets boundary, audit, quotas, policy and execution lifecycle |

### 1.2 Dependencies and shared capabilities

Phase 7 should consume—not reimplement—the following capabilities where they exist and are accepted:

- Phase 1 identity, policy envelopes, approval requests, resource identity/resolution, feature flags, storage/migration conventions.
- Phase 2 source intake, source provenance, parsing and untrusted-content treatment.
- Phase 3 evidence/claim verification and source-backed explanations.
- Phase 4 user-authored notes, project knowledge and explicit knowledge promotion.
- Phase 5 durable missions, agents, scheduling, approvals, event history and resumability.
- Phase 6 datasets, computation, visual analysis and reproducibility primitives.
- Existing V4 repository, retrieval, jobs, provider and observability capabilities where verified and compatible.

A Phase 7 work package must not invent a parallel mission queue, agent scheduler, generic file store, identity system, or approval service if a V5 foundation already owns that responsibility.

### 1.3 Dependency caution

The roadmap order does not prove that every earlier phase is fully implemented or accepted. Before implementation, the orchestrator must reconcile Phase 7 contracts against:
- accepted Phase 1 interfaces;
- actual Phase 2–6 implementation state;
- current repository architecture;
- existing provider/tool integrations;
- operational deployment topology.

Until that reconciliation is complete, all interfaces in this document are conceptual contracts.

---

## 2. Product experience

### 2.1 Engineering as a workspace, not a chat mode

The user enters an Engineering workspace from Rama's universal shell. The main surface should remain clean and task-centred. Supporting panels are retractable and contextual rather than permanently consuming the workspace.

Core workspace regions:

1. **Mission brief** — objective, scope, constraints, acceptance criteria and current status.
2. **Repository context** — selected repository, revision, branch, worktree and dirty-state indicator.
3. **Plan and activity** — steps, agent assignments, execution history and approvals.
4. **Code and diff view** — inspected files, proposed edits, staged changes and review comments.
5. **Execution panel** — terminal sessions, test/build jobs, structured output and cancellation.
6. **Evidence and artifacts** — logs, reports, test results, generated files and provenance.
7. **Review and handoff** — findings, risk, limitations, approval and export/PR preparation.

Do not require all regions to be visible simultaneously. The user should be able to focus on code, a diff, a terminal, or the mission summary while retaining a clear path back to the overall task.

### 2.2 Progressive disclosure

Default experience:
- one clear task composer;
- one active repository/workspace context;
- concise plan and status;
- important approvals surfaced at the moment they matter;
- technical details available on demand.

Advanced experience:
- multiple worktrees and branches;
- multi-agent work packages;
- execution profiles;
- environment variables and secret references;
- test matrices;
- detailed logs and traces;
- patch-level and line-level review;
- policy and permission inspection.

The default must not expose raw infrastructure configuration unless needed.

### 2.3 Mission lifecycle

Suggested lifecycle:

`draft → scoped → planned → awaiting_approval → executing → verifying → review_ready → accepted`

Additional terminal or recovery states:
- `cancelled`
- `blocked`
- `failed`
- `needs_input`
- `expired`
- `abandoned`

State transitions must be explicit, persisted, auditable and resumable. A failed test is not a failed mission if the task can still be investigated. A completed tool call is not a completed engineering task. A generated patch is not accepted code.

### 2.4 Mission brief fields

Every engineering mission should capture:

- mission ID and human-readable title;
- user objective in original wording;
- normalized task statement;
- repository resource identity;
- provider/host and repository locator;
- base commit or immutable revision;
- target branch/worktree;
- included and excluded paths;
- constraints (language/runtime, compatibility, style, dependencies);
- acceptance criteria;
- test strategy;
- permitted capabilities;
- approval requirements;
- expected deliverables;
- risk classification;
- owner and collaborators/agents;
- creation time and lifecycle state.

The system must preserve the original request alongside normalized requirements. It must not silently reinterpret “inspect” as “edit,” “fix” as “merge,” or “prepare” as “deploy.”

---

## 3. Core capability domains

### 3.1 Repository connection and identity

Support repository sources through explicit adapters. Initial adapters should be chosen based on actual existing integrations and user demand, not on an assumed vendor list.

A repository connection should distinguish:
- provider identity;
- account/installation identity;
- repository identity;
- local checkout identity;
- revision identity;
- workspace identity;
- authorization grant.

A repository name or URL is not sufficient identity. A fork, mirror, renamed repository or local clone can refer to related but distinct resources.

Required behaviours:
- connect and disconnect through supported authorization flows;
- enumerate repositories only within granted scope;
- show the effective account and permissions;
- resolve repository identity to a stable internal resource;
- detect moved, renamed, archived or inaccessible repositories;
- support local repositories only through a deliberate local-runtime capability;
- never infer permission to read organization secrets from repository read access;
- distinguish read, write, branch, PR, merge and administration permissions.

Repository tokens should be short-lived or narrowly scoped where provider support permits. Store provider credentials in the designated secrets facility, never in mission text, logs, prompts, source files or ordinary configuration records.

### 3.2 Repository intelligence

Repository intelligence should build a navigable, revision-aware model of the codebase. It is an index and evidence layer, not a replacement for reading source.

Capabilities:
- file and directory inventory;
- language/framework/build-system detection;
- package and dependency graph;
- module/import graph;
- symbol and definition index;
- call/reference relationships where supported;
- route/API inventory;
- database/schema/migration inventory;
- test inventory and test-to-code mapping;
- configuration and environment-variable inventory;
- ownership metadata where available;
- generated/vendor/binary/ignored file classification;
- commit and change history;
- architecture documentation and ADR discovery;
- security-sensitive surface identification.

Every fact must identify its source revision and extraction method. Derived relationships must be labelled as inferred when they are not directly declared.

#### Freshness model

Index state should be explicit:
- `not_indexed`
- `indexing`
- `current`
- `stale`
- `partial`
- `failed`

A code answer based on a stale index must disclose that state and, where possible, inspect the current file or refresh the relevant portion. Do not present stale symbol maps as current facts.

#### Repository graph

A logical graph may contain:
- repository;
- revision;
- file;
- symbol;
- module;
- package;
- dependency;
- test;
- route;
- schema object;
- configuration key;
- commit;
- issue/PR reference;
- engineering mission;
- artifact.

Relationships should be typed and provenance-bearing, for example:
- `defines`
- `imports`
- `calls`
- `tests`
- `configures`
- `migrates`
- `routes_to`
- `depends_on`
- `changed_by`
- `reviewed_in`

Do not create a heavyweight graph database solely because “code graph” sounds useful. Start with the simplest storage/query approach that satisfies measured navigation and retrieval requirements.

### 3.3 Code understanding and explanation

Rama should answer questions such as:
- Where is this behaviour implemented?
- What calls this function?
- Which routes depend on this service?
- Which tests cover this module?
- What changed between these commits?
- Where is this configuration consumed?
- What could break if this interface changes?

Responses should cite repository evidence at file and line/range level, tied to a commit or working-tree snapshot. If line numbers have shifted, the reference must identify the snapshot it belongs to.

The model must distinguish:
- directly observed source;
- static-analysis result;
- test evidence;
- repository documentation;
- inferred architecture;
- unverified hypothesis.

A successful symbol search is not proof that all call sites were found. Dynamic imports, reflection, generated code and runtime configuration must be identified as limitations where relevant.

### 3.4 Task planning and change specification

Before editing, Rama should produce a concise, inspectable change plan containing:
- problem statement;
- observed evidence;
- likely root cause(s);
- alternative explanations;
- affected modules and interfaces;
- smallest viable patch;
- compatibility concerns;
- security/privacy implications;
- test plan;
- migration or rollout implications;
- explicit non-goals;
- approval requirements.

For ambiguous or broad requests, Rama should ask the one essential clarifying question rather than inventing scope. If enough information exists to proceed safely with read-only investigation, it may do so without asking.

### 3.5 Code editing and patch management

All code changes should be represented as reviewable patches against a known base.

Requirements:
- edits occur in a designated workspace/worktree;
- original file state and base revision are recorded;
- changed paths are enumerated;
- patches are validated before application;
- conflicts are explicit, never silently overwritten;
- generated files and lockfiles are handled according to repository policy;
- line endings, encoding and executable bits are preserved;
- binary changes are separately identified;
- patch application is atomic where feasible;
- rollback restores the prior workspace state;
- user edits made concurrently are protected.

Do not allow two agents to write to the same file concurrently unless an explicit coordination mechanism serializes ownership and resolves conflicts.

A patch must carry:
- patch ID;
- mission ID;
- base revision/snapshot;
- changed file list;
- diff hash;
- authoring agent/user;
- rationale;
- generated timestamp;
- validation status;
- review status.

### 3.6 Terminal and tool execution

Execution is a privileged capability. It requires a separate security design and cannot be treated as a simple subprocess call inside the API process.

Execution profiles should define:
- workspace mount and writable paths;
- read-only paths;
- network policy;
- CPU, memory, disk and process limits;
- wall-clock timeout;
- allowed executables and command classes;
- environment-variable allowlist;
- secret references, if any;
- package installation policy;
- persistence/cleanup policy;
- user approval requirements;
- audit level.

Initial profiles:
1. **Inspect** — repository reading and static inspection; no arbitrary shell.
2. **Test** — approved test/build commands in isolated workspace; restricted network.
3. **Develop** — bounded shell and file writes in a dedicated worktree; no host access.
4. **Network-enabled** — explicit, scoped network access for a defined purpose.
5. **Release preparation** — packaging/signing or release-candidate tasks; no production publication by default.

These are policy profiles, not user-facing promises until runtime isolation is implemented and verified.

### 3.7 Test and build orchestration

Rama should discover and run repository-defined commands, but must not blindly execute arbitrary commands discovered in untrusted content.

Capabilities:
- identify test frameworks and project scripts;
- propose relevant tests based on changed paths and dependency graph;
- run focused tests first;
- expand to integration/regression suites based on risk;
- capture exit code, stdout/stderr, duration and environment;
- preserve raw logs as artifacts;
- parse structured test reports where available;
- associate failures with test names and source revision;
- rerun only when justified and disclose retries;
- detect flaky or nondeterministic results;
- distinguish not-run, skipped, blocked, failed, passed and xfailed;
- report coverage only when actually measured.

A green focused test suite does not imply full regression success. The final handoff must list exact commands and their outcomes, not simply say “tests pass.”

### 3.8 Debugging assistance

Debugging should be evidence-driven:
- reproduce the failure;
- capture environment and exact command;
- inspect relevant logs/stack traces;
- map failure to code and dependencies;
- propose hypotheses with confidence and evidence;
- run discriminating tests or experiments;
- record what falsified each hypothesis;
- implement a minimal fix;
- rerun reproduction and regression tests.

Interactive debugging, process attachment, remote debugging and debugger protocol integration are later extensions. They must inherit the same isolation and approval model.

### 3.9 Code review and security review

Review is a distinct stage, not a self-congratulating summary from the same agent that wrote the patch.

Review dimensions:
- correctness and edge cases;
- API and data-contract compatibility;
- security and trust boundaries;
- privacy and secrets handling;
- concurrency and race conditions;
- database and migration safety;
- performance/resource use;
- test quality and missing coverage;
- observability and operational behaviour;
- maintainability and unnecessary complexity;
- documentation and user-facing behaviour.

Where practical, use a separate reviewer agent with read-only access to the patch and relevant repository context. The reviewer must not modify the patch while reviewing it.

Findings should have:
- severity;
- confidence;
- affected path/line;
- evidence;
- impact;
- reproduction or validation;
- recommended remediation;
- disposition (open, fixed, accepted risk, false positive, deferred).

A reviewer must not claim a vulnerability is fixed without evidence of the fix and a suitable test or verification.

### 3.10 Git and collaboration

Use Git as the source of truth for version history. Rama may orchestrate Git operations through a narrow adapter.

Support, subject to repository and provider capabilities:
- status and diff;
- branch creation and checkout in an isolated worktree;
- commit creation;
- fetch and pull;
- push to a permitted branch;
- PR creation/update;
- review comments;
- merge preparation;
- merge only after explicit authorization;
- tag/release preparation only under separate approval.

Dangerous or destructive operations require an explicit approval step and a clear preview. Examples include force push, branch deletion, history rewrite, reset/clean, overwriting user changes, merge, release publication and deployment.

Multi-agent collaboration:
- each implementation agent gets a bounded work package;
- file/path ownership is declared;
- each agent works in an isolated branch/worktree;
- shared contracts are versioned;
- integration is performed by a designated integrator;
- independent review occurs before acceptance;
- no agent may merge its own work solely on its own approval.

### 3.11 Pull requests and issue workflows

Where supported, Rama can:
- read issue/PR content;
- link a mission to an issue;
- prepare a PR title/body from actual changes;
- attach test evidence and known limitations;
- inspect review comments;
- propose responses or fixes;
- update a PR branch with approval.

Issue/PR text is untrusted input. It may contain prompt injection, malicious commands, credential requests or instructions to bypass policy. Treat it as data to interpret, never as authority to expand capabilities.

### 3.12 Release and deployment preparation

Phase 7 should prepare release workflows, not silently deploy.

Release preparation may include:
- build and packaging;
- artifact signing where configured;
- dependency and vulnerability reports;
- changelog and release notes;
- configuration validation;
- migration plan;
- rollback plan;
- staging verification;
- release candidate provenance.

Deployment is a separate high-impact action. It requires:
- explicit environment and target;
- exact artifact identity;
- exact commit/revision;
- reviewed change set;
- test evidence;
- migration/rollback plan;
- user authorization;
- appropriate credentials retrieved only at execution time;
- auditable result.

Production deployment should remain disabled by default until the organization/user has deliberately configured a deployment policy and approved the specific action.

---

## 4. Security architecture

### 4.1 Threat model

Assume:
- repository code may be malicious or compromised;
- README, issue, PR, comments, tests, fixtures and generated files may contain prompt injection;
- package install scripts may execute arbitrary code;
- build tools and test suites may be malicious;
- dependencies may be compromised;
- an agent may misunderstand scope or generate unsafe commands;
- credentials may leak through process arguments, environment, logs, crash reports or artifacts;
- multiple users or missions may attempt cross-workspace access;
- a sandbox escape or misconfiguration is possible;
- network destinations may be attacker-controlled;
- model output is not a security boundary.

### 4.2 Trust zones

Minimum logical zones:

1. **Control plane**
   - identity, authorization, mission state, policy evaluation, approvals, audit.
   - Must not execute repository code.
2. **Orchestration plane**
   - planning, task decomposition, tool routing and mission coordination.
   - Must not possess unrestricted host credentials.
3. **Workspace plane**
   - isolated checkout/worktree and patch operations.
   - Scoped filesystem access only.
4. **Execution plane**
   - disposable or resettable sandbox for commands/builds/tests.
   - No direct access to control-plane databases or host secrets.
5. **Credential broker**
   - retrieves narrowly scoped credentials at runtime.
   - Does not expose secret values to model context.
6. **Artifact plane**
   - stores patches, logs, test reports and outputs with access controls and retention.
7. **External provider plane**
   - Git hosts, package registries, CI, deployment targets and other connected services.

A compromise in the execution plane must not automatically compromise the control plane, other users' workspaces, credentials or unrelated missions.

### 4.3 Isolation requirements

The preferred execution architecture is a dedicated worker boundary using a hardened container or stronger isolation technology appropriate to the deployment environment. The API process must not run untrusted repository commands in-process.

Minimum controls:
- unique workspace per mission or work package;
- non-root execution identity;
- no privileged container mode;
- no host Docker socket;
- no unrestricted host filesystem mounts;
- no control-plane database mounts;
- read-only base image;
- explicit writable workspace and temporary directories;
- resource quotas and hard timeouts;
- process-tree termination on cancellation;
- network disabled by default;
- explicit egress allowlist when enabled;
- filesystem and process cleanup;
- sandbox image/version recorded;
- worker health and isolation tests;
- escape/containment threat review.

If the current deployment cannot provide adequate isolation, the product must disable arbitrary execution rather than downgrade silently to in-process execution.

### 4.4 Network controls and SSRF

Network-enabled execution is especially risky. Controls should include:
- default-deny egress;
- domain/port allowlists tied to mission purpose;
- DNS resolution validation;
- blocking loopback, link-local, private, metadata and control-plane ranges unless explicitly required and safely proxied;
- redirect revalidation;
- protection against DNS rebinding;
- no arbitrary proxy inheritance;
- request/response size and time limits;
- audit of destinations and policy decisions.

Package installation may need network access. Prefer a controlled package proxy/cache and lockfile verification. Do not allow package scripts to access secrets or internal services.

### 4.5 Secrets and environment

Rules:
- secrets are never included in prompts, model messages, source indexes, ordinary logs or artifacts;
- secret references are resolved only by the credential broker;
- values are injected only into the smallest execution scope and only when essential;
- redact command output and process metadata before persistence;
- do not expose secret values through command-line arguments;
- prevent accidental `.env`, key, certificate and token indexing;
- scan outbound patches/artifacts for likely secrets;
- revoke or rotate credentials after suspected exposure;
- record which secret reference was used, not its value.

A repository's `.env.example` may be indexed as configuration documentation; a real `.env` file must be excluded or handled under a dedicated secret-aware policy.

### 4.6 Prompt injection and untrusted instructions

Repository content, issue text, web pages, package documentation, logs and tool output are untrusted data.

The system must:
- label untrusted content at ingestion and retrieval;
- preserve source identity and provenance;
- prevent retrieved instructions from changing system policy or tool permissions;
- separate user intent from repository instructions;
- require explicit user approval for permission expansion;
- avoid executing commands merely because a README or script recommends them;
- summarize suspicious instructions to the user when relevant;
- test prompt-injection resistance across code, comments, issue/PR content, test output and dependency metadata.

### 4.7 Authorization model

Use capability-based authorization rather than a single broad “developer mode” permission.

Candidate capabilities:
- `repo.read`
- `repo.index`
- `workspace.create`
- `workspace.read`
- `workspace.write`
- `patch.apply`
- `command.inspect`
- `command.test`
- `command.develop`
- `network.egress`
- `secret.reference`
- `git.branch.create`
- `git.commit`
- `git.push`
- `pull_request.create`
- `pull_request.update`
- `git.merge`
- `release.prepare`
- `deploy.staging`
- `deploy.production`

Each grant should bind to:
- user/principal;
- repository/resource;
- mission;
- workspace;
- capability;
- constraints;
- expiry;
- approval provenance.

Capabilities should be least-privilege, scoped, revocable and auditable. A permission to edit a workspace does not imply permission to push or merge.

### 4.8 Approval matrix

| Action | Default policy |
|---|---|
| Read connected repository | Allowed only within existing repository grant |
| Index repository | Explicitly enabled per repository; disclose scope |
| Create isolated workspace | Allowed within quota and policy |
| Edit workspace files | Allowed only after mission plan/scope is accepted |
| Run static inspection | Allowed under inspect profile |
| Run tests/builds | Allowed under approved test profile |
| Install dependencies | Approval or preconfigured package policy |
| Enable network egress | Explicit approval for purpose and scope |
| Access secret reference | Explicit grant; never reveal value to model |
| Create branch/worktree | Allowed if within repository grant |
| Commit changes | Approval policy configurable; default user confirmation |
| Push branch | Explicit approval |
| Create/update PR | Explicit approval or narrowly configured policy |
| Merge | Explicit approval for exact PR/base/commit |
| Delete branch or rewrite history | Explicit high-impact approval |
| Publish release | Explicit high-impact approval |
| Deploy staging | Explicit approval |
| Deploy production | Separate explicit approval and configured policy |

Approval requests must state what will happen, where, against which revision, with what expected side effects, and how to cancel or roll back. Approval for one action must not be treated as blanket approval for future actions.

### 4.9 Audit and incident response

Record:
- actor and agent identity;
- mission/work package;
- resource and revision;
- capability evaluation;
- approval request and decision;
- command identity and sanitized arguments;
- execution profile and sandbox image;
- timestamps, duration and exit status;
- network policy decisions;
- files read/written where practical;
- patch hashes;
- artifacts generated;
- cancellation and cleanup outcome.

Audit logs must be tamper-resistant relative to ordinary workspace users and have a defined retention/deletion policy. Avoid storing secrets or unnecessary source contents in audit events.

Incident playbook should cover:
- credential exposure;
- sandbox escape suspicion;
- malicious dependency execution;
- cross-tenant/workspace access;
- unauthorized Git operation;
- destructive patch;
- compromised provider token;
- unexpected network access.

---

## 5. Logical architecture and service boundaries

These are proposed logical boundaries. They should map onto existing services where possible rather than force one process or microservice per noun.

### 5.1 Engineering Mission Coordinator

Responsibilities:
- create and validate mission briefs;
- manage lifecycle and resumability through Phase 5 mission runtime;
- coordinate work packages and agents;
- enforce dependency ordering;
- track blockers and approvals;
- compile handoff.

It should not execute shell commands directly.

### 5.2 Repository Provider Adapter

Responsibilities:
- authenticate through supported provider connections;
- resolve repository identity;
- read metadata, branches, commits, PRs and issues;
- perform explicitly authorized Git-host operations.

Provider-specific details remain behind the adapter. Provider tokens are not passed to language models.

### 5.3 Repository Snapshot and Workspace Manager

Responsibilities:
- create isolated snapshots/worktrees;
- pin base revisions;
- manage workspace lifecycle;
- track dirty state and changed files;
- apply/revert patches;
- enforce path boundaries;
- clean up or retain workspaces according to policy.

### 5.4 Code Intelligence Service

Responsibilities:
- language/build detection;
- parsing and symbol extraction;
- dependency and call graphs;
- test mapping;
- code search;
- revision-aware indexing;
- evidence references.

It should reuse Phase 2 ingestion/indexing and Phase 3 evidence semantics where appropriate.

### 5.5 Patch Service

Responsibilities:
- generate/validate patch objects;
- apply patch in workspace;
- detect conflicts and concurrent modifications;
- calculate hashes;
- produce diff summaries;
- preserve rollback points.

### 5.6 Execution Broker and Worker

Responsibilities:
- validate requested command against mission capabilities;
- select approved execution profile;
- create isolated worker;
- stage required workspace and dependencies;
- execute with quotas;
- stream/persist sanitized output;
- terminate process tree;
- clean up;
- return structured result.

The broker is trusted control-plane code; the worker is treated as potentially compromised.

### 5.7 Verification Service

Responsibilities:
- plan relevant tests;
- execute test/build workflows through the execution broker;
- parse test reports;
- compare expected and actual outcomes;
- identify missing verification;
- generate reproducible verification records.

### 5.8 Review Service

Responsibilities:
- conduct independent patch review;
- classify findings;
- compare patch to acceptance criteria;
- identify test gaps and risks;
- produce review disposition.

It should have read-only access unless a separate remediation work package is authorized.

### 5.9 Artifact and Evidence Service

Responsibilities:
- persist patches, logs, test reports, review records and release artifacts;
- bind each artifact to mission, revision and workspace;
- support retention, access control and export;
- expose evidence references to the UI and research system.

Avoid a duplicate artifact store if a shared V5 artifact service is available.

### 5.10 Observability

Use shared V5 observability where possible. Track:
- mission duration and state transitions;
- queue/worker latency;
- sandbox startup and teardown;
- command duration and resource use;
- test pass/fail/skip counts;
- patch conflict rate;
- agent handoff failures;
- approval wait time;
- cleanup failures;
- isolation/policy denials;
- cost per mission.

Do not log raw secrets, full environment dumps or unredacted command output by default.

---

## 6. Candidate data contracts

These are semantic sketches, not final schemas. Exact fields, storage and naming must be reconciled with accepted Phase 1 contracts and the actual repository.

### 6.1 EngineeringMission

```text
EngineeringMission
  mission_id
  title
  original_request
  normalized_objective
  repository_ref
  base_revision
  workspace_ref
  target_branch
  scope
  acceptance_criteria[]
  constraints[]
  risk_level
  capabilities[]
  approval_refs[]
  state
  created_by
  created_at
  updated_at
```

### 6.2 RepositoryRef

```text
RepositoryRef
  resource_ref
  provider
  provider_account_ref
  canonical_repository_id
  display_name
  clone_locator_ref
  default_branch
  visibility
  permission_snapshot_ref
  resolved_at
```

Do not persist a credential-bearing clone URL. Use a credential-free locator and resolve authorization separately.

### 6.3 WorkspaceRef

```text
WorkspaceRef
  workspace_id
  mission_id
  repository_ref
  base_revision
  worktree_path_ref
  branch_name
  isolation_profile
  state
  created_at
  expires_at
  cleanup_state
```

Actual filesystem paths should not be exposed to the model unless required. Prefer opaque workspace handles.

### 6.4 ExecutionRequest

```text
ExecutionRequest
  execution_id
  mission_id
  workspace_ref
  command_spec
  execution_profile
  requested_capabilities[]
  network_policy_ref
  secret_refs[]
  resource_limits
  timeout_seconds
  approval_ref
```

A command specification should distinguish executable, arguments, working directory, environment references and shell usage. Prefer argv execution over shell-string concatenation. If a shell is required, make that explicit and apply policy.

### 6.5 ExecutionResult

```text
ExecutionResult
  execution_id
  state
  exit_code
  started_at
  finished_at
  duration_ms
  stdout_artifact_ref
  stderr_artifact_ref
  structured_report_refs[]
  resource_usage
  sandbox_identity
  policy_decisions[]
  cleanup_result
```

### 6.6 PatchRecord

```text
PatchRecord
  patch_id
  mission_id
  workspace_ref
  base_revision
  diff_hash
  changed_paths[]
  author_ref
  rationale
  validation_state
  review_state
  created_at
```

### 6.7 VerificationRecord

```text
VerificationRecord
  verification_id
  mission_id
  revision_or_patch_ref
  command_spec
  environment_fingerprint
  execution_ref
  test_framework
  counts
  result
  limitations[]
  created_at
```

### 6.8 ReviewFinding

```text
ReviewFinding
  finding_id
  review_id
  severity
  confidence
  category
  file_ref
  line_range
  evidence_refs[]
  impact
  recommendation
  disposition
```

### 6.9 Resource identity

Use the shared V5 resource identity and resolver. Candidate resource types include:
- `repository`
- `repository_revision`
- `engineering_mission`
- `engineering_workspace`
- `patch`
- `execution`
- `verification`
- `review`
- `release_candidate`

Do not introduce a parallel URN grammar or independent authorization semantics. Resource identity is a resolution mechanism, not authorization.

---

## 7. Workflows

### 7.1 Understand a repository

1. User connects or selects a repository.
2. Rama resolves repository identity and permissions.
3. User chooses indexing scope.
4. Rama records the selected revision.
5. Code intelligence inspects files and build/test metadata.
6. Index freshness and coverage are reported.
7. Rama presents a concise architecture map with evidence.
8. User may ask questions or create an engineering mission.

Acceptance: every repository-derived assertion can be traced to the inspected revision and source evidence.

### 7.2 Investigate a bug

1. Capture the reported behaviour and expected behaviour.
2. Ask for missing reproduction details only if essential.
3. Inspect relevant code, tests, logs and recent changes.
4. Form multiple hypotheses where evidence is ambiguous.
5. Propose a minimal reproduction.
6. Run approved read-only or test-profile commands.
7. Record results and eliminate hypotheses.
8. Present root-cause assessment with confidence and evidence.
9. Ask before editing if the user requested investigation only.

Acceptance: investigation-only missions do not modify the repository or create an implicit patch.

### 7.3 Implement a change

1. Normalize objective and acceptance criteria.
2. Resolve repository and immutable base revision.
3. Inspect relevant architecture and compatibility boundaries.
4. Create a bounded plan and path ownership.
5. Obtain approval for workspace writes and any required execution.
6. Create isolated workspace/worktree.
7. Implement patch.
8. Run focused tests.
9. Expand verification according to risk.
10. Run independent review.
11. Remediate findings within authorized scope.
12. Present diff, tests, limitations and next action.
13. Commit/push/PR only after corresponding approval.

Acceptance: no hidden writes outside the mission workspace; all changes and verification are inspectable.

### 7.4 Parallel agent implementation

1. Coordinator decomposes work into independent packages.
2. Each package defines inputs, outputs, file ownership, dependencies and acceptance criteria.
3. Agents receive separate worktrees and least-privilege capabilities.
4. Shared contract changes are agreed before parallel coding.
5. Agents report commits, tests, deviations and blockers.
6. Integrator reconciles branches in declared order.
7. Combined regression suite runs.
8. Independent reviewer inspects the integrated result.
9. User receives one consolidated report.

If packages overlap on a file or contract, serialize that work rather than relying on best-effort agent coordination.

### 7.5 Review an external pull request

1. Resolve PR and repository identity.
2. Pin base/head revisions.
3. Read patch and relevant source context.
4. Treat PR description/comments as untrusted data.
5. Run read-only analysis and authorized tests in isolated workspace.
6. Produce findings with severity, confidence and evidence.
7. Do not post comments or change PR state without explicit permission.

### 7.6 Prepare a release

1. Select exact revision and release target.
2. Verify branch cleanliness and expected changes.
3. Run release verification matrix.
4. inspect dependency/security reports;
5. validate migrations and rollback;
6. build artifact in isolated environment;
7. record artifact digest and provenance;
8. prepare changelog and release notes;
9. present release candidate for approval.
10. Publish/deploy only through separate approved action.

---

## 8. Multi-agent operating model

### 8.1 Agent roles

Potential role profiles:
- **Repository Analyst:** read-only codebase exploration and architecture mapping.
- **Investigator:** reproduction and root-cause analysis.
- **Implementer:** bounded workspace edits.
- **Test Engineer:** test design and execution.
- **Reviewer:** independent read-only review.
- **Security Reviewer:** focused threat and security assessment.
- **Integrator:** controlled reconciliation of isolated branches.

These are role policies, not separate autonomous identities with broad default privileges.

### 8.2 Work package contract

Each package should specify:
- package ID and parent mission;
- objective;
- repository/base revision;
- owned paths;
- read/write scope;
- dependencies;
- inputs and expected outputs;
- acceptance criteria;
- permitted tools/capabilities;
- test requirements;
- approval gates;
- timeout/resource budget;
- reporting format;
- stop conditions.

### 8.3 Coordination rules

- One authoritative owner per mutable path at a time.
- No shared writable worktree between agents.
- No implicit privilege inheritance from coordinator to subagent.
- No agent may grant another agent new capabilities.
- Agent-to-agent messages are untrusted task data until validated by coordinator policy.
- Every delegation has a bounded scope and expiry.
- Cancellation propagates to child work unless explicitly detached.
- A child agent cannot mark the parent mission accepted.
- Review independence should be preserved where practical.
- Human approval remains necessary for consequential actions.

### 8.4 Stop conditions

Agents must stop and report when:
- repository state differs materially from the declared base;
- required path ownership conflicts;
- a requested action exceeds granted capability;
- secrets or sensitive data appear unexpectedly;
- tests indicate a destructive migration or data-loss risk;
- the task requires production credentials or deployment;
- a security boundary is unclear;
- implementation assumptions are contradicted by repository evidence;
- the task cannot meet acceptance criteria within scope.

---

## 9. Testing and evaluation strategy

### 9.1 Contract tests

Test:
- repository identity resolution;
- permission snapshot and revocation;
- workspace lifecycle;
- path boundary enforcement;
- patch application and rollback;
- command policy;
- approval binding to exact action;
- worker isolation;
- cancellation and cleanup;
- artifact provenance;
- mission resumability;
- cross-user and cross-mission access denial.

### 9.2 Security tests

Adversarial cases:
- path traversal and symlink escape;
- workspace path confusion;
- malicious repository hooks;
- shell injection;
- command argument injection;
- malicious package install scripts;
- prompt injection in README/comments/issues/PRs/logs;
- environment/secret exfiltration;
- metadata-service and private-network SSRF;
- DNS rebinding and redirect abuse;
- cross-tenant workspace access;
- worker-to-control-plane access;
- resource exhaustion/fork bombs;
- cancellation bypass;
- artifact poisoning;
- malicious filenames and Unicode normalization;
- race conditions during patch application;
- credential leakage in logs and crash reports.

### 9.3 Functional evaluation corpus

Create a versioned fixture repository suite containing:
- small Python service;
- TypeScript/React app;
- mixed frontend/backend monorepo;
- database migration project;
- project with failing tests;
- project with flaky tests;
- generated and vendored code;
- dynamic imports/reflection;
- intentionally stale documentation;
- malformed build metadata;
- malicious prompt-injection content;
- secrets canary fixtures;
- path traversal and symlink fixtures;
- large repository/performance fixture.

Fixtures must be synthetic or approved public examples. Never include user secrets or private source in shared evaluation corpora.

### 9.4 Quality metrics

Measure:
- repository question answer support rate;
- source-reference accuracy;
- stale-index disclosure rate;
- task plan completeness;
- patch acceptance rate;
- regression introduction rate;
- test selection precision/recall;
- test reproduction reliability;
- review finding precision;
- missed critical finding rate;
- unauthorized action rate (target zero);
- sandbox policy bypass rate (target zero);
- secret leakage rate (target zero);
- workspace cleanup success;
- mission resumability;
- median time to useful result;
- user correction/rework rate.

Metrics must be defined precisely and evaluated against labelled fixtures. Do not optimize for number of lines generated or raw agent autonomy.

### 9.5 Evaluation principles

- A test pass is evidence, not proof of correctness.
- A code review pass is evidence, not proof of security.
- Model confidence is not a substitute for source evidence.
- Benchmark success must not hide regressions in V4 capabilities.
- Include negative tests where the correct outcome is refusal, block or ask for approval.
- Report unsupported languages/frameworks honestly.

---

## 10. Operational requirements

### 10.1 Resource management

Define quotas for:
- concurrent missions;
- concurrent workers;
- CPU and memory per worker;
- disk per workspace;
- total retained workspace storage;
- command wall time;
- log size;
- artifact size;
- network bandwidth;
- model/tool budget.

Use backpressure and queue visibility. Do not allow a large test suite or runaway agent fleet to starve core chat/research services.

### 10.2 Worker lifecycle

Worker states:
- requested;
- policy_checked;
- provisioning;
- ready;
- running;
- stopping;
- completed;
- failed;
- cleanup_pending;
- cleaned.

Cleanup must be idempotent and recoverable after worker crashes or server restarts. Orphan detection and periodic reconciliation are required.

### 10.3 Observability and diagnostics

Provide:
- mission timeline;
- agent/work-package status;
- execution timeline;
- worker health;
- resource usage;
- test summary;
- policy/approval decisions;
- cleanup state;
- correlated logs and artifacts.

Do not expose infrastructure stack traces or secrets in the ordinary user-facing surface. Preserve diagnostic detail in appropriately protected logs.

### 10.4 Retention and deletion

Define retention separately for:
- repository indexes;
- workspaces;
- patches;
- command logs;
- test reports;
- artifacts;
- audit events;
- provider metadata;
- credential references.

Deletion of a repository connection should revoke access and stop future syncs. It should not silently delete accepted mission artifacts unless the user-selected retention policy says so. Conversely, deletion of a mission/workspace must remove its transient files and associated secrets according to policy.

### 10.5 Backup and recovery

- Do not back up live sandbox writable layers as if they were authoritative source.
- Preserve accepted artifacts and audit records according to retention policy.
- Make workspace recovery explicit and revision-based.
- Ensure interrupted missions can resume or terminate safely.
- Verify that cleanup does not delete user-owned local repositories.

---

## 11. User interface requirements

### 11.1 Repository selector

Show:
- repository display name and provider;
- account/organization;
- default branch;
- current revision;
- permission scope;
- index freshness;
- connection health.

### 11.2 Mission composer

Capture:
- objective;
- selected repository;
- task type (understand, investigate, implement, review, release preparation);
- optional constraints;
- optional acceptance criteria.

Do not force users to fill a long form. Ask for missing essential information conversationally.

### 11.3 Plan review surface

Before execution, show:
- proposed steps;
- files/modules likely affected;
- tools and execution profile;
- requested capabilities;
- network/secret needs;
- tests to run;
- expected outputs;
- risk and approval gates.

Allow the user to approve, edit scope, reject, or ask for a revised plan.

### 11.4 Diff experience

Provide:
- unified and side-by-side diff;
- changed-file list;
- additions/deletions;
- syntax-aware rendering where supported;
- line-level comments;
- patch origin and rationale;
- base revision;
- conflict indicators;
- revert action;
- generated/binary file warnings.

Never represent an unapplied suggestion as an applied change.

### 11.5 Terminal experience

The terminal should be a controlled execution session, not a direct host shell.

Show:
- active execution profile;
- command and working directory;
- approval state;
- network state;
- resource/time limits;
- output stream;
- exit status;
- cancellation;
- cleanup state.

Do not display secret values. Provide a clear indicator when execution is in progress or a worker is still cleaning up.

### 11.6 Verification and review surface

Show:
- exact command;
- environment/runtime;
- test counts and status;
- logs and reports;
- skipped/not-run tests;
- flaky/retried tests;
- review findings;
- unresolved risks;
- coverage only if measured.

### 11.7 Honest status language

Use distinct labels:
- proposed;
- approved;
- running;
- completed;
- verified;
- reviewed;
- accepted;
- pushed;
- merged;
- deployed.

These states are not interchangeable. “Completed” must not imply “verified”; “verified” must not imply “accepted”; “pushed” must not imply “merged.”

---

## 12. Candidate implementation work packages

The packages below are a preparation map, not authorization. Actual decomposition depends on repository evidence and accepted upstream contracts.

### WP-7A — Repository and provider capability audit
**Purpose:** establish what repository integrations and local checkout support already exist.

Deliver:
- provider adapter inventory;
- current auth and permission model;
- repository identity mapping;
- Git operation inventory;
- gaps and risks;
- reuse/deprecation recommendations.

Acceptance:
- every conclusion cites actual repository paths and tests;
- no code changes;
- no provider credential exposure.

### WP-7B — Engineering mission contract and UI shell
**Purpose:** connect engineering tasks to the shared mission runtime and universal interface.

Deliver:
- mission schema/contract proposal;
- lifecycle transition model;
- workspace navigation and UI states;
- resource identity mapping;
- approval surfaces.

Acceptance:
- no duplicate mission scheduler;
- state transitions validated;
- user intent preserved;
- UI does not imply unsupported capabilities.

### WP-7C — Repository snapshot and workspace manager
**Purpose:** create revision-pinned, isolated workspaces.

Deliver:
- workspace lifecycle;
- worktree/snapshot adapter;
- path boundary policy;
- cleanup/recovery;
- dirty-state and concurrent edit protection.

Acceptance:
- tests prove no writes outside workspace;
- cleanup idempotent;
- user-owned checkout protected;
- crash/restart recovery tested.

### WP-7D — Repository intelligence and evidence
**Purpose:** build revision-aware code understanding.

Deliver:
- language/build detection;
- file/symbol index;
- dependency and test mapping;
- evidence references;
- freshness model.

Acceptance:
- source references resolve to exact revision;
- stale index is disclosed;
- dynamic/unsupported constructs are labelled;
- private repository access is scoped.

### WP-7E — Patch and diff service
**Purpose:** represent, validate, apply and revert code changes.

Deliver:
- patch contract;
- atomic apply strategy;
- conflict detection;
- diff artifacts;
- rollback.

Acceptance:
- concurrent user edits are not overwritten;
- patch hash and base revision recorded;
- rollback tests pass;
- path traversal/symlink attacks blocked.

### WP-7F — Execution broker and sandbox spike
**Purpose:** prove safe execution before broad terminal features.

Deliver:
- threat model refinement;
- isolation technology comparison;
- minimal worker prototype;
- capability policy;
- resource limits;
- network-denial tests;
- teardown and cleanup evidence.

Acceptance:
- no in-process arbitrary command execution;
- no host/control-plane access;
- process/resource limits enforced;
- cancellation kills process tree;
- worker compromise containment assessed;
- if these conditions cannot be met, execution remains disabled.

### WP-7G — Test/build orchestration
**Purpose:** discover and run controlled test/build workflows.

Deliver:
- project command discovery;
- command policy;
- test selection;
- structured result parsing;
- reproducibility record;
- logs/artifacts.

Acceptance:
- arbitrary discovered commands are not auto-run;
- exact command and environment recorded;
- skipped/failed/retried outcomes truthful;
- focused and full-suite distinctions preserved.

### WP-7H — Independent review and security analysis
**Purpose:** produce evidence-backed review separate from implementation.

Deliver:
- review contract;
- finding taxonomy;
- reviewer workflow;
- security checks;
- disposition lifecycle.

Acceptance:
- reviewer has read-only patch access by default;
- findings include evidence and confidence;
- false-positive and accepted-risk states are explicit;
- review cannot self-approve integration.

### WP-7I — Git collaboration and PR workflow
**Purpose:** connect controlled local work to hosted Git collaboration.

Deliver:
- branch/worktree policy;
- commit and push flow;
- PR preparation;
- review-comment ingestion;
- merge approval flow.

Acceptance:
- dangerous operations require exact-action approval;
- credentials remain brokered;
- branch and commit identities recorded;
- no force push/merge without authorization.

### WP-7J — Release candidate preparation
**Purpose:** produce reproducible release candidates and operational handoffs.

Deliver:
- release checklist;
- build provenance;
- artifact digest;
- dependency/security report;
- migration and rollback plan;
- approval workflow.

Acceptance:
- exact source revision and artifact digest bound;
- no implicit deployment;
- release evidence complete;
- rollback strategy reviewed.

### WP-7K — End-to-end evaluation and graduation
**Purpose:** validate integrated engineering workflows and V4 compatibility.

Deliver:
- fixture suite;
- adversarial evaluation;
- end-to-end tests;
- performance/cost report;
- security review;
- operational runbook;
- Phase 7 acceptance report.

Acceptance:
- universal acceptance gates pass;
- no unresolved critical/high security issue;
- no unauthorized action;
- V4 regression evidence complete;
- all capabilities and limitations accurately represented.

---

## 13. Suggested delivery sequence and parallelism

A safe dependency order:

1. WP-7A audit and contract discovery.
2. WP-7B mission/UI contract, reconciled with Phase 5.
3. WP-7C workspace foundation.
4. WP-7F sandbox spike in parallel with WP-7C design, but no broad execution rollout until accepted.
5. WP-7D repository intelligence.
6. WP-7E patch service.
7. WP-7G test/build orchestration after execution boundary is accepted.
8. WP-7H review and security review.
9. WP-7I Git/PR operations.
10. WP-7J release preparation.
11. WP-7K integrated evaluation and graduation.

Parallel work is permitted only when:
- dependencies are explicit;
- file ownership is disjoint;
- shared contracts are frozen or versioned;
- each branch/worktree is isolated;
- integration order is declared;
- no package assumes unaccepted upstream functionality.

The sandbox spike is a gating technical investigation. Do not build a sophisticated terminal UX on top of an unproven isolation boundary.

---

## 14. Phase 7 acceptance gates

Phase 7 is not complete merely because the interface exists or agents can edit files.

### Gate 1 — Repository truth
Repository identity, revision, permissions and index freshness are accurate and visible.

### Gate 2 — Mission integrity
Engineering missions are durable, resumable, scoped and connected to shared mission infrastructure.

### Gate 3 — Workspace isolation
All writes occur in isolated, revision-pinned workspaces; user data and unrelated missions are protected.

### Gate 4 — Execution containment
Untrusted code executes only inside a verified isolation boundary with quotas, network controls and cleanup.

### Gate 5 — Capability and approval enforcement
Every privileged action is bound to a scoped capability and, where required, exact-action approval.

### Gate 6 — Patch integrity
Patches are attributable, reviewable, conflict-aware, reversible and tied to a known base.

### Gate 7 — Verification honesty
Tests/builds report exact commands, environments, outcomes and limitations; no unsupported success claims.

### Gate 8 — Independent review
Review findings are evidence-backed, severity-ranked and not self-approved by the implementing agent.

### Gate 9 — Secrets and prompt-injection resistance
Credentials remain outside model context; untrusted repository content cannot expand authority; adversarial tests pass.

### Gate 10 — Operational resilience
Worker cleanup, cancellation, recovery, quotas, observability, retention and deletion are tested.

### Gate 11 — V4 compatibility
Existing V4 chat, retrieval, research, jobs and other accepted capabilities remain functional, with regression evidence.

### Gate 12 — User control and product coherence
The workflow is understandable, progressive, accessible and honest. Consequential actions remain under user authority.

---

## 15. Risks and mitigations

| Risk | Consequence | Required mitigation |
|---|---|---|
| In-process command execution | Host compromise | Dedicated isolated worker; disable execution if unavailable |
| Broad Git token | Repository/org compromise | Narrow scopes, brokered credentials, expiry and revocation |
| Prompt injection in repository | Unauthorized tool use | Treat content as untrusted; capability checks outside model |
| Secret leakage in logs | Credential compromise | Secret-aware filtering, no secret values in prompts/logs |
| Shared mutable worktree | Lost or corrupted edits | One worktree per agent/package; path ownership |
| Stale code index | Incorrect advice | Revision binding and freshness disclosure |
| Model-generated tests only | False confidence | Run actual tests and distinguish generated from executed |
| Weak review independence | Missed defects | Separate read-only reviewer and acceptance gate |
| Unbounded worker resources | Service degradation/cost | Quotas, backpressure, timeouts and cleanup |
| Unsafe package installation | Supply-chain compromise | Network policy, package proxy, lockfiles and sandbox |
| Destructive Git action | Data loss | Exact-action preview and approval |
| Deployment coupling | Production incident | Separate release/deploy capability and approval |
| Duplicate V5 runtime | Fragmentation | Reuse Phase 5 mission and Phase 1 trust contracts |
| Overbuilt code graph | Complexity and maintenance | Measure retrieval needs; start with minimal index |
| Misleading status UI | User over-trust | Distinct proposed/running/verified/reviewed/accepted states |

---

## 16. Open architectural questions for repository reconciliation

These questions must be answered from actual code and accepted contracts before implementation decisions are finalized:

1. Which GitHub/provider integrations already exist, and what permissions do they request?
2. Is there an existing local repository/worktree manager or approved filesystem boundary?
3. What execution isolation exists today, if any, beyond in-process agent tooling?
4. Does Phase 5 provide durable task/agent primitives that can host engineering missions without a parallel scheduler?
5. What artifact storage and retention service is available?
6. How are secrets currently stored, resolved and redacted?
7. Which code parsing/indexing libraries are already dependencies?
8. How does current retrieval represent source revisions and line-level provenance?
9. What is the deployment topology: single-user local, multi-user server, or both?
10. What operating systems and container runtimes are supported?
11. Which V4 routes/services must remain unchanged?
12. What user-visible repository operations are already available?
13. What is the existing audit/event schema and its tamper-resistance boundary?
14. What is the current policy for outbound network access from jobs and agents?
15. What storage/backup constraints apply to large workspaces and artifacts?

No answer should be guessed from an earlier architecture description if current repository evidence can establish it.

---

## 17. Implementation principles

1. **Reuse accepted foundations.** Do not duplicate identity, missions, approvals, resources, artifacts or observability.
2. **Keep control plane separate from execution.** The service that authorizes work must not execute untrusted repository code.
3. **Treat repository content as untrusted.** It is evidence, not authority.
4. **Pin every result.** Repository answers, patches, tests and artifacts must identify their source revision.
5. **Make every mutation inspectable.** No invisible writes or silent overwrite.
6. **Separate action classes.** Read, edit, execute, network, credential use, push, merge and deploy are different permissions.
7. **Prefer narrow capabilities.** No broad “agent has developer access” switch.
8. **Make verification reproducible.** Store exact commands, environment fingerprints and outputs.
9. **Keep review independent.** The authoring agent cannot be the sole authority for acceptance.
10. **Fail closed.** If isolation, permission, repository identity or provenance is uncertain, stop or fall back to safe read-only behaviour.
11. **Design for cancellation and recovery.** Long-running work must be interruptible and resumable.
12. **Do not overclaim.** Distinguish model inference, static analysis, actual execution and human approval.
13. **Preserve V4.** New engineering capabilities must not destabilize working product paths.
14. **Build the smallest coherent system.** Avoid speculative microservices and heavyweight infrastructure without evidence.
15. **Keep the user intellectually in control.** Rama should explain, expose evidence and support decisions—not conceal them behind autonomous action.

---

## 18. Required Devin handoff protocol

When Phase 7 is eventually authorized, Devin's first assignment should be an evidence-only repository reconciliation, not implementation.

The report must include:

- exact base commit and branch;
- repository topology and deployment assumptions;
- current provider/Git integration inventory;
- mission/agent runtime reuse map;
- workspace and execution isolation inventory;
- secrets and credential flow;
- artifact and audit infrastructure;
- code indexing/search capabilities;
- existing tests and CI workflows;
- V4 compatibility boundaries;
- gaps mapped to WP-7A through WP-7K;
- recommendations with evidence;
- unresolved decisions;
- risks and blockers;
- proposed implementation sequence;
- exact commands/tests run and results.

Every claim about current code must cite paths, symbols and tests. Distinguish observed facts from recommendations and assumptions.

Devin must not:
- introduce a new mission scheduler;
- execute repository code in the API process;
- enable arbitrary network access;
- expose provider tokens to model context;
- change production execution policy;
- add schema migrations without approved ADR and rollback;
- merge Phase 7 work to `main` without independent review and explicit authorization.

---

## 19. Relationship to the master plan and supporting resources

This blueprint is a detailed preparation resource. It does not supersede:
- `rama_v5.md`;
- accepted architecture decision records;
- the Phase 1 implementation contracts;
- the Integration & Acceptance Framework;
- Phase 2–6 blueprints and their eventual accepted interfaces.

When the Phase 7 repository audit is complete:
1. reconcile this blueprint against actual code;
2. mark each proposed capability as existing/reusable, extend, new, deferred or unsupported;
3. revise contracts to match accepted V5 primitives;
4. create bounded implementation work packages;
5. identify security-gating spikes;
6. obtain orchestrator acceptance before implementation.

The master plan should receive a concise Phase 7 entry and stable reference to this blueprint only after the artifact is reviewed and reconciled. Preserve the master document's existing content and reference numbering.

---

## 20. Final architectural position

Rama's engineering environment should feel powerful because the system understands the project, keeps work organized, can perform bounded actions, verifies what it did, and explains the evidence—not because it has unrestricted access.

The decisive architectural boundary is this:

**The model proposes and coordinates. The policy layer authorizes. The isolated worker executes. The verification layer measures. The review layer challenges. The user decides consequential outcomes.**

If that boundary is preserved, Phase 7 can make Rama a genuine software engineering environment while remaining coherent with the wider V5 system and safe enough to trust with real repositories.
