# Product Capability Dependency Map — Second Edition

**Purpose:** turn the Rama V5 strategic phases into a usable planning map for future full-stack prompts.  
**Authority:** rama_v5.md and second_edition_v5.md.  
**Status:** roadmap guidance only; every build still needs explicit MA authorization.

## 1. Dependency-first product sequence

| Order | Product capability | Existing foundations | Missing product integration | Readiness / caution |
|---|---|---|---|---|
| 1 | Sources + Library | V5 intake, knowledge index/parser, Sydney parse jobs, assets | Complete file/source linkage, lifecycle status, rich previews, robust search | Prompt 08 in progress; do not duplicate parser/index. |
| 2 | Research missions and reports | V5 research service/store/runner/jobs, citations, claim ledger | polished report rendering, scope confirmation, citation resolution, evidence UI | Prompt 08 in progress; research flag may be off in isolated environments. |
| 3 | Projects as durable workspaces | Sydney projects, V5 context, mission execution | durable tasks/decisions/risks/milestones/artifacts and activity cross-links | Map current project membership and stores before adding tables. |
| 4 | Personal knowledge / Shelf | Shelf notes, context revisions, retrieval, consent hooks | authored notes UX, provenance, confirmation and scoped use | Keep separate from implicit model memory. |
| 5 | Mission and agent workbench | Sydney runtime, V5 execution graph, AgentRuntime, ToolGateway, observability | user-safe mission creation/progress, approvals, cancellation, traces | Do not expose admin-only endpoints to members. |
| 6 | Compute and analysis | V5 compute contracts/executor/jobs, rich chart/table blocks | dataset intake, schema/profile, reproducible runs, result artifacts | Sandbox roots/resource limits are hard boundaries. |
| 7 | Engineering workspace | repo intelligence, worktrees, patch store, approval-gated apply/promote | polished repo/project UI, diff/review, safe test execution and recovery | Consequential Git/FS operations require approval and audit. |
| 8 | Studio and artifact production | rich content protocol, assets, report/mission/evidence services | real document/report authoring, chart composition, export workflow | Replace local prototype data and random graph edges. |
| 9 | Search and global navigation | knowledge search, conversation index and domain endpoints | cross-domain search contract, permission-aware result adapters | Do not claim "search everything" prematurely. |
| 10 | Personalization and learning | context, feedback, evaluation, consent foundations | user controls, reversible preferences, benchmarks and measured adaptation | Separate proposal from implementation; privacy review. |
| 11 | Trust and release operations | flags, trust summary, activity, audit, observability | integrated user/admin views, backup/restore and rollout evidence | Release is an explicit evidence decision, not feature count. |

## 2. Vertical-slice dependencies

Knowledge → Research:
- collection/document authorization;
- scoped retrieval;
- source/citation resolution;
- durable mission state and job link;
- report result persistence;
- claim/evidence linkage if enabled.

Research → Projects:
- persisted report/artifact identity;
- project membership and owner scope;
- link mission to project;
- activity event for state changes;
- task/decision/milestone domain contracts.

Projects → Agents:
- project-scoped mission/task contracts;
- capability policy and approvals;
- job status projection;
- human handoff and cancellation;
- audit and observability.

Compute → Artifacts:
- dataset identity/version;
- execution environment and parameters;
- reproducibility metadata;
- safe asset storage;
- validated chart/table blocks.

Engineering → Trust:
- repo/worktree isolation;
- diff identity and immutable review target;
- approval state;
- apply/promote audit;
- rollback/recovery and exact test evidence.

## 3. Prompt design rule

Every future Master Build Prompt should normally include:
1. user-visible frontend outcome;
2. backend route/service/store contract;
3. durable state and lifecycle;
4. identity/authorization and scope;
5. job/event/approval behavior;
6. failure and recovery;
7. shared renderer/assets integration;
8. end-to-end journey and proportionate verification;
9. migration/rollback when persistence changes;
10. delivery report and MA stop point.

A frontend-only prompt is appropriate only for a truly presentation-only change whose backend contract already exists and is verified. A backend-only prompt is appropriate only for a deliberate foundation task that is not yet ready to expose to users.
