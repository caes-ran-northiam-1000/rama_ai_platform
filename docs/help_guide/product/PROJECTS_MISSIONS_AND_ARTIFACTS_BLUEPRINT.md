# Projects, Missions and Artifacts — Product Blueprint

## 1. Separate the concepts

- **Project:** a durable container for an outcome and its related work.
- **Task:** a bounded action with owner, status and dependencies.
- **Mission:** a durable execution/research process with steps, job linkage and result.
- **Decision:** a recorded choice with rationale, alternatives and provenance.
- **Risk:** an identified uncertainty/threat with impact, likelihood, mitigation and status.
- **Milestone:** a dated checkpoint or outcome.
- **Artifact:** a persisted deliverable with type, content/version and provenance.
- **Activity:** an event stream showing what changed and what needs attention.

Do not use one local object shape for all of these. They have different lifecycles and authority.

## 2. Current code observations

ProjectsPage currently creates projects through the existing AppStore project method. It displays decisions, risks, milestones, tasks and artifacts from AppStore collections. The current API client visibly has project list/create, but the task and artifact methods shown in the client are not sufficient proof that every Projects tab mutation is persisted. Verify each method and backend route before calling it durable.

Studio currently includes local-state reports, missions, tags and a graph with randomly generated edges. These should be treated as prototype behavior. A graph must only render edges returned by a real graph/relationship service or user-authored relationship records.

## 3. Recommended project workspace

### Overview
- outcome/objective;
- owner and membership scope;
- status and next milestone;
- active tasks;
- decisions needing attention;
- material risks;
- recent activity;
- linked research and deliverables.

### Work board
- tasks grouped by status;
- clear owner, due date and dependencies;
- optimistic drag only if backend transitions can be reconciled;
- activity/history for important changes.

### Decisions
- decision statement;
- options considered;
- rationale and evidence;
- owner and decision date;
- superseded/changed state.

### Risks
- risk statement, likelihood, impact, mitigation, owner;
- links to tasks, decisions and evidence;
- clear unresolved/accepted/mitigated status.

### Timeline
- milestones with target dates and actual completion;
- dependencies and blocked state;
- no invented completion percentages.

### Deliverables
- persisted artifacts with preview, version, export and source lineage;
- distinguish generated draft, saved artifact and approved/published output.

## 4. Backend contract path

Before building these tabs, map:
- existing Sydney project endpoints and project membership;
- available task/milestone/decision/risk stores and event models;
- artifact storage and rich-content block contracts;
- V5 mission service for durable execution;
- approval APIs for publish/export or other consequential actions.

If a domain has no backend owner, create a narrow full-stack proposal: schema, service, authorization, lifecycle, events, API, typed adapter, UI and migration/rollback. Do not persist domain facts only in AppStore or localStorage.

## 5. Mission orchestration

Rama has more than one mission concept:
- research missions under v5/research;
- execution graph missions under v5/execution and routers/v5_missions.py.

Do not merge these concepts because both are called "mission". A user journey should select the correct domain and explain the difference. Reuse the canonical Sydney job runtime and approval boundary.

## 6. Artifact rules

A generated answer is not automatically an artifact. An artifact becomes durable only when a backend persistence operation returns an identity/version. Its metadata should include owner/scope, kind, title, content reference, source lineage, created/updated time and status. Export/publish must follow existing approval and safety policies.

## 7. Delivery order

1. Finish knowledge/research foundations and their real cross-links.
2. Define a project aggregate contract around existing project identity/membership.
3. Add durable task/decision/risk/milestone transitions only where product needs them.
4. Connect artifacts to the canonical rich-content protocol and asset store.
5. Integrate project activity and mission references.
6. Build one complete project journey before adding advanced collaboration.
