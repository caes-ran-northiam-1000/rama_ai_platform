# RAMA V5 — COMPLETED PRODUCT PROPOSAL

**Document type:** End-state product vision and normative capability proposal  
**Product:** Rama V5  
**Repository:** \`ranukeshrajsah/rama_main_2026_002\`  
**Branch for this document:** \`cathy_700\`  
**Authority:** Product intent and target-state proposal; implementation progress does not reduce or redefine this target  
**Relationship to other documents:** Complements \`tasks_proposals_upgrades/rama_v5.md\`, \`docs/RAMA_V5_ACTUALIZATION_REPORT.md\` and \`docs/RAMA_V5_ACTUALIZATION_MATRIX.md\`. This document describes the destination, not the current delivery state.

---

# 0. THE PURPOSE OF THIS DOCUMENT

This document defines what Rama V5 should be when it is complete.

It is intentionally written **regardless of current progress**. It does not narrow the product to what happens to exist today, what is currently enabled, what has passed a test, what is deferred, or what a particular implementation team has already delivered. Those are matters for a separate actualization comparison.

The proposal is a product-level target: what a person should experience, what the system should do, how its parts should work together, what the backend must guarantee, and what evidence should be required before the product can honestly be called complete.

It is not an assertion that every capability described here is currently implemented, authorized, accepted, or released. Some capabilities may require additional architecture decisions, provider agreements, credentials, privacy review, safety evaluation or explicit implementation authorization. Their place in the completed-product vision does not bypass those gates.

**The governing question is not “What has Rama already built?” It is “What should a fully realized Rama V5 be capable of doing, and what should it feel like to use?”**

# 1. PRODUCT DEFINITION

## 1.1 What Rama is

Rama is a unified, user-directed intelligence and work environment.

It is a place where a person can think, ask, investigate, understand, remember, plan, organize, calculate, build, create, collaborate with agents and carry meaningful work through to completion.

Rama combines conversational intelligence with durable workspaces, governed knowledge, research, computation, software engineering, artifact creation and reliable execution. It should be useful for a short question and equally capable of supporting a project that continues for months.

Rama is not merely:
- a chat interface over a model;
- a collection of disconnected AI tools;
- a dashboard that displays activity without enabling work;
- an agent swarm that acts without clear authority;
- a document editor detached from sources and evidence;
- a workflow engine that hides what happened;
- or a model wrapper whose behavior changes unpredictably with its provider.

Rama is a coherent system in which conversation, knowledge, tools, agents, projects and artifacts share consistent identity, permissions, history and lifecycle.

## 1.2 The central promise

**Rama helps a person move from intention to understanding, from understanding to action, and from action to a verified, reusable result.**

The complete operating cycle is:

**Ask → Understand → Explore → Research → Organize → Plan → Execute → Create → Verify → Preserve → Continue.**

Not every request needs every step. Rama should recognize the scale of the user's intent and make the smallest useful path available. A quick factual question should remain quick. A consequential, multi-step task should become inspectable, durable work.

## 1.3 The experience in one sentence

Rama should feel like one intelligent, calm, capable workspace in which the user can converse naturally, see what the system knows and is doing, direct meaningful work, inspect the evidence and results, and continue without losing context or control.

## 1.4 Product principles

1. **User-directed:** the user's intent sets the goal; the system may clarify, recommend and plan, but it does not silently redefine the goal.
2. **Coherent:** capabilities feel like parts of one product, not separate applications with incompatible interaction models.
3. **Truthful:** the interface distinguishes suggestion, intention, execution, completion, verification and acceptance.
4. **Inspectable:** important actions, sources, claims, permissions, task states and results can be examined.
5. **Evidence-aware:** Rama distinguishes what is known, inferred, uncertain, disputed, unverified and unknown.
6. **Durable:** meaningful work survives navigation, refresh, interruption, restart and reasonable periods of time.
7. **Recoverable:** failures are visible and offer safe paths to retry, resume, revise or abandon.
8. **Permissioned:** identity, ownership, scope, capability and approval are enforced by the backend.
9. **Privacy-respecting:** the user can understand, control, export and delete personal data and retained context.
10. **Provider-independent:** models and external providers are replaceable resources behind stable contracts.
11. **Accessible:** the product remains usable with keyboard, assistive technology, different viewport sizes and reduced-motion preferences.
12. **Proportionate:** simple tasks remain simple; advanced controls appear when they help the task.

# 2. THE COMPLETED USER EXPERIENCE

## 2.1 A unified application

The user should enter Rama and find one consistent application shell with:
- a clear global navigation system;
- a prominent way to start a conversation or task;
- Home as a meaningful overview of ongoing work;
- direct access to Chat, Projects, Sources, Library, Research, Shelf, Missions, Compute, Engineering and Studio;
- global search and command entry;
- a consistent account, settings, privacy and help area;
- responsive desktop, tablet and mobile layouts;
- reliable deep links to individual conversations, projects, documents, missions and artifacts.

Navigation must preserve useful context. Opening a document from a research report and returning should not make the user reconstruct their previous position. Refreshing a deep link should restore the correct resource or provide an honest not-found/permission response.

The shell should not overwhelm new users with every advanced feature. It should reveal capability progressively while preserving direct access for experienced users.

## 2.2 Home — the work cockpit

Home is the user's launchpad and situational overview.

It should answer, at a glance:
- What was I doing?
- What is active?
- What has finished?
- What needs my decision?
- What failed or is blocked?
- What changed in my projects, research, documents or knowledge?
- What is the most useful next action?

Home should include:
- recent conversations and resumable threads;
- active projects and milestones;
- running missions and delegated tasks;
- pending approvals and handoffs;
- recently added or changed sources and documents;
- recent research reports and generated artifacts;
- failed, paused or blocked work requiring attention;
- meaningful activity and notifications;
- quick actions to ask, research, create, analyze or start a project.

Every status, count and timestamp must be derived from authoritative backend state. Home must not fabricate activity or present stale client-side state as current truth. Empty states should explain how to begin. Loading, stale, partial and error states should be distinct.

## 2.3 Chat — the universal thinking surface

Chat is the most natural entry point into Rama.

A user should be able to:
- ask a question in ordinary language;
- continue a previous conversation;
- attach supported files and media;
- ask Rama to explain, compare, summarize, reason, plan or draft;
- ask it to use selected project, collection or source context;
- request research, analysis, code or an artifact;
- stop a response;
- edit a prompt and regenerate;
- copy, save, export or turn a useful response into a durable artifact;
- inspect citations and supporting material;
- navigate from an answer to the source, project, mission or artifact behind it.

Chat should support streaming and graceful interruption. A partially streamed answer must not be silently presented as a completed answer. If generation fails, the user should see whether any partial content was preserved and whether retry is safe.

The interface should support rich structured responses: headings, lists, tables, code, mathematical notation, charts, diagrams, citations, images, previews, cards and other typed content. These should use one canonical content protocol and renderer, not competing feature-specific formats.

Chat must distinguish:
- conversational answer;
- model-generated suggestion;
- source-grounded answer;
- research result;
- persisted project decision;
- saved knowledge item;
- proposed action;
- action that has actually executed.

A sentence in a conversation does not automatically become a project fact, personal memory or trusted knowledge record.

## 2.4 Projects — durable context for sustained work

Projects are workspaces for goals that outlive a single conversation.

A project should contain:
- name, description, objective and status;
- owner and authorized members;
- project-specific context and instructions;
- milestones and deliverables;
- tasks, dependencies, priorities and due dates;
- decisions and decision history;
- risks, blockers and open questions;
- conversations associated with the project;
- sources, collections, research missions and evidence;
- documents, datasets, code changes and other artifacts;
- activity history and progress summaries.

Users should be able to create, edit, archive and restore projects subject to policy. They should be able to move between project overview, tasks, research, files and conversations without losing the relationship between them.

Project context must be scoped. A project member should only see resources they are authorized to access. Project membership must not imply access to unrelated personal knowledge or private conversations.

A project summary should distinguish confirmed decisions from suggestions, unresolved questions and outdated information.

## 2.5 Sources — acquisition with provenance

Sources are the entry point for external and user-supplied information.

Rama should support the appropriate acquisition paths, including:
- web URLs;
- uploaded documents;
- text and structured data;
- spreadsheets and tabular files;
- PDFs and office documents;
- images and supported media;
- connected data sources where the user has authorized a connector.

A source should have a clear lifecycle:

1. Submitted or registered.
2. Validated and authorized.
3. Inspected or captured.
4. Snapshotted where appropriate.
5. Imported.
6. Parsed and extracted.
7. Indexed or otherwise made available.
8. Searchable or retrievable within its authorized scope.
9. Updated, reprocessed, superseded or deleted under explicit lifecycle rules.

The user should be able to see what kind of source it is, where it came from, when it was captured, whether it changed, what processing occurred, whether processing succeeded, and which documents or claims depend on it.

A URL, captured snapshot, imported document, parsed representation and indexed record are different objects or lifecycle stages. The UI must not collapse them into a vague “saved” state.

External content is untrusted input. Acquisition must defend against unsafe destinations, redirects, DNS rebinding, oversized or malformed content, hostile files and parser abuse. A browser automation capability, if provided, must be isolated from the host and from unrelated user data.

## 2.6 Library — the user's organized source collection

Library is the stable place to browse and manage imported material.

It should provide:
- collections and folders or equivalent organization;
- document lists and previews;
- metadata, source identity and provenance;
- full-text and metadata search;
- filters and sorting;
- document status and processing history;
- relationships to projects, research and claims;
- version or snapshot history where applicable;
- reprocess, export and delete actions;
- clear handling of unsupported or partially parsed formats.

The user should be able to move from a document to its source, from a source to its extracted content, and from a cited passage to the research report or answer that used it.

Search must respect authorization at query time. Hiding a result in the frontend is not access control.

## 2.7 Research — investigations that produce defensible results

Research is a first-class work mode, not simply a long chat response.

A user should be able to define:
- a research question;
- the purpose and expected deliverable;
- scope and boundaries;
- time period or geographic scope where relevant;
- allowed sources and collections;
- exclusions and constraints;
- desired depth and output form.

Rama should then plan and execute a bounded research mission, retrieve relevant material, preserve provenance, synthesize findings and produce a readable report.

A complete research workspace should show:
- the research question and approved scope;
- the plan and meaningful steps;
- current status and progress;
- sources discovered and sources actually used;
- relevant passages and citations;
- claims and their evidence relationships;
- corroboration and source independence where assessed;
- contradictions, gaps and uncertainty;
- failed retrievals or incomplete steps;
- final findings, limitations and suggested next questions.

Research outputs should be useful as standalone reports and reusable as project artifacts. The user should be able to reopen the mission, inspect its evidence, revise the scope and run a follow-up.

The system must distinguish:
- citation resolves to a source;
- cited passage exists;
- passage is relevant to a claim;
- evidence supports or contradicts a claim;
- claim has been independently corroborated;
- claim remains uncertain or unverified.

A verifier may assist, but its result must not be presented as certainty beyond the method and evidence used. A model agreeing with another model is not independent corroboration.

## 2.8 Shelf — governed personal knowledge

Shelf is the user's personal knowledge space: a place to keep, organize and revisit notes, insights, decisions and useful information.

It should support:
- authored notes and durable knowledge items;
- tags, collections and relationships;
- source references and provenance;
- revisions and history;
- search and retrieval;
- review, confirmation, rejection and dispute;
- superseding outdated material;
- explicit promotion from a provisional item to a trusted item;
- export, correction and deletion;
- links to projects, conversations, research and artifacts.

Rama may suggest that an answer or insight could be saved, but must not silently convert generated content into trusted personal knowledge.

Personal context should be scoped and controllable. The user should be able to understand what context is being used, correct it, pause its use, export it and request deletion through the product's supported controls. Personal knowledge must not leak across users, projects or contexts.

## 2.9 Missions — durable work, not decorative task cards

A mission represents a meaningful unit of work that may involve multiple steps, tools, agents, approvals and artifacts.

Users should be able to:
- create a mission from a direct request or a plan;
- inspect and edit the proposed scope;
- accept, start, pause or cancel where supported;
- see its tasks, dependencies and assigned agents;
- inspect progress and meaningful events;
- provide additional instructions;
- approve or reject gated actions;
- inspect outputs, logs and evidence;
- retry or resume recoverable work;
- understand why work is blocked or failed.

The lifecycle should be explicit. At minimum, the system must distinguish proposed, accepted, queued, running, blocked, awaiting approval, completed, failed, cancelled, expired and needs-review states where relevant.

A completed mission is not necessarily a verified mission. A task can finish with warnings, partial results or unresolved work. The UI must show this truthfully.

## 2.10 Agents — useful delegation under bounded authority

Agents should be specialized workers that help accomplish user-directed work. They should not become independent authorities.

The system should support:
- an inspectable agent catalog and capability descriptions;
- task-to-agent routing;
- explicit delegation and handoff;
- parent/child task relationships;
- bounded context and tool grants;
- scoped access to project resources;
- deadlines, budgets and concurrency limits;
- checkpointing and resumable execution;
- cancellation and safe shutdown;
- human review and approval;
- agent-to-agent coordination through controlled interfaces;
- persisted execution traces and results.

An agent's authority must never exceed the grant it receives. Delegation should narrow authority, not expand it. An agent must not obtain access merely because another agent can access a resource.

Agent communication should be structured and attributable. The system should show who or what produced a result, which tools were used, what was delegated, what was returned and what remains unverified.

Rama should coordinate agents when that materially improves the result, but should not turn every request into an unnecessary multi-agent workflow. A simple question should not create a swarm.

## 2.11 Activity and logs — an honest account of work

The user should have a coherent activity view showing important events across conversations, projects, research, missions, sources and artifacts.

Activity should help answer:
- what happened;
- when it happened;
- what resource it affected;
- who or what initiated it;
- whether it succeeded;
- what evidence or result was produced;
- whether user action is required.

Detailed technical logs may be available to authorized users, but ordinary activity should be understandable. Sensitive secrets and private payloads must not be exposed in logs.

Activity is an audit and navigation surface, not an invented feed. It should be backed by durable events or authoritative state.

## 2.12 Compute — a reproducible analytical workspace

Compute should let users work with datasets and perform bounded scientific, statistical and data operations.

A complete Compute experience should include:
- dataset upload or authorized import;
- schema and type inspection;
- profiling, quality checks and missing-value analysis;
- transformations and derived datasets;
- descriptive and inferential statistics;
- appropriate visualization;
- analysis notebooks or equivalent reproducible specifications;
- execution history;
- result inspection and export;
- lineage from source dataset to transformed dataset and result;
- comparison between runs;
- warnings about assumptions, units, sampling and uncertainty.

Each analysis should preserve enough information to reproduce or explain it:
- input dataset identity and version;
- transformation or analysis specification;
- parameters;
- execution environment/version;
- code or operation identity;
- output manifest;
- timestamps and resource usage where appropriate;
- errors and warnings.

Execution must be sandboxed with explicit resource, filesystem and network boundaries. Data access and result retrieval must be owner- and scope-authorized. A result identifier is not a permission token.

Charts should be accurate, legible and honest about scales, missing values, units and uncertainty. A polished chart must never conceal a weak or invalid analysis.

## 2.13 Engineering — a safe software development workspace

Engineering should let users understand and improve software repositories without granting Rama uncontrolled access to a machine or repository.

The complete experience should support:
- authorized repository connection and inspection;
- repository and branch context;
- code search and architecture exploration;
- evidence-linked explanations;
- issue and task understanding;
- isolated worktree creation;
- proposed patches and diffs;
- file-level change review;
- bounded command and test execution;
- test output and evidence manifests;
- explicit approval before consequential changes;
- controlled application of patches;
- conflict detection;
- rollback or reconciliation;
- cleanup of temporary workspaces.

The user should be able to see exactly which files would change, what commands would run, which tests actually ran, their exit status and logs, and what remains untested.

A test result may be called passing only when the command completed successfully in the named environment. A source inspection or generated test plan is not a passing test. A proposed patch is not an applied patch. An applied patch is not a merged change. A merged change is not a deployed release.

No arbitrary shell access, unrestricted host filesystem access, unreviewed Git mutation or deployment side effect should be hidden behind a conversational instruction.

## 2.14 Studio — creation and transformation of artifacts

Studio is where Rama turns ideas and work into useful outputs.

It should support creation, editing, transformation and export of appropriate artifact types, including:
- documents and reports;
- notes and briefs;
- plans and proposals;
- presentations;
- spreadsheets and structured tables;
- charts and visualizations;
- code and technical artifacts;
- supported images and media;
- research deliverables;
- reusable templates.

Artifacts should have stable identity, ownership, type, version/history where appropriate, source lineage and clear save state.

The user should be able to:
- create an artifact from a prompt, conversation, project, source or research mission;
- edit it directly;
- ask Rama to revise selected content;
- compare revisions;
- retain or reject suggested changes;
- link supporting sources and data;
- export to supported formats;
- reopen and continue editing later.

The system should distinguish an inline preview from a fully editable artifact and from a successfully exported file. Export fidelity should be tested for each supported format. A format should not be advertised as supported if it silently loses essential content.

## 2.15 Multimodal interaction

The completed product should have a coherent model for supported text, image, document, audio and other media interactions.

Depending on accepted provider, policy and product contracts, this may include:
- image understanding and question answering;
- OCR and extraction with source coordinates or page references where possible;
- audio input and transcription;
- speech output and voice interaction;
- media attachments in chat and projects;
- media generation where supported and authorized;
- mixed text, media and structured responses.

Multimodal capability should be explicit about supported formats, size limits, processing status, retention and provider use. The UI should not imply that an image, audio file or video was processed if only metadata was received.

Speech and vision must obey the same privacy, authorization, provenance and safety rules as other inputs. Audio capture, transcription, TTS and media generation may require separate consent and provider controls. Voice should be an optional interaction mode, not a second disconnected product.

## 2.16 Learning and personalization

Rama should become more useful through user-directed, inspectable personalization.

It may learn stable preferences and project conventions when the user has appropriate controls and the data use is authorized. It should:
- distinguish explicit preferences from inferred patterns;
- show or explain relevant personalization where appropriate;
- allow correction and removal;
- avoid treating one-off behavior as a permanent preference;
- avoid silently learning sensitive or inappropriate information;
- avoid cross-user or cross-project leakage;
- evaluate personalization for usefulness and unwanted bias.

Idea discovery and predictive assistance may suggest relationships, next steps or likely needs. These must be presented as provisional suggestions with uncertainty and provenance, not as facts or hidden decisions. Predictive capabilities require an explicit target, authorized data scope, calibration and evaluation.

# 3. HOW RAMA SHOULD BEHAVE

## 3.1 Understand intent before choosing a workflow

Rama should identify whether the user is asking for:
- a direct answer;
- an explanation;
- a transformation or draft;
- a source-backed investigation;
- a saved knowledge item;
- a project action;
- a multi-step mission;
- a computation;
- an engineering operation;
- an artifact;
- or an external action.

It should choose the smallest workflow that can satisfy the request. It should ask a clarifying question only when a missing detail materially changes correctness, safety or the result. It should not burden users with forms when a short conversational question is enough.

## 3.2 Make plans visible when work is substantial

For multi-step work, Rama should present a concise, understandable plan before or as execution begins. The plan should show:
- objective;
- scope and assumptions;
- meaningful steps;
- expected outputs;
- relevant permissions or approvals;
- major risks or constraints.

The plan should be editable where scope changes matter. Planning must not be confused with execution. A proposed plan has no side effects until accepted and authorized.

## 3.3 Execute with continuity

Once authorized, durable work should continue independently of the current browser tab or conversation stream. The user should be able to navigate away, return, refresh or reconnect and see the authoritative state.

The system should persist state before acknowledging transitions that must survive crashes. It should use idempotent internal transitions, bounded retries, leases or equivalent concurrency controls, checkpoints and explicit reconciliation.

Rama must not promise exactly-once behavior for arbitrary external side effects. Where an external action may have an uncertain outcome, it should show that uncertainty and provide a reconciliation path rather than blindly repeating the action.

## 3.4 Communicate progress without noise

Progress should be meaningful, not a stream of meaningless internal events. The interface should surface milestones, blockers, decisions, approvals, failures and completed outputs.

The user should be able to distinguish:
- waiting;
- queued;
- actively running;
- making progress;
- awaiting the user;
- blocked;
- partially complete;
- complete;
- failed;
- cancelled;
- uncertain and requiring reconciliation.

## 3.5 Treat failure as a first-class state

When something fails, Rama should say:
- what failed;
- which step failed;
- what completed before the failure;
- whether partial output was saved;
- whether retry is safe;
- what the user can do next.

It should preserve useful work and avoid duplicating side effects. It should not convert a failed step into a green success indicator merely because another step completed.

## 3.6 Be honest about knowledge and uncertainty

Rama should separate:
- directly observed information;
- source-supported claims;
- inference;
- assumptions;
- estimates;
- opinions or recommendations;
- unknowns;
- conflicting evidence.

It should not invent citations, tests, tool execution, saved state, approvals, external actions or completed work. When evidence is insufficient, it should say so and explain what would establish confidence.

## 3.7 Keep the user in control

The user should be able to inspect and control:
- what context is used;
- which project or collection is in scope;
- which tools or agents may act;
- what permissions are granted;
- what actions require approval;
- what work is running;
- what information is saved;
- what is shared;
- what is exported or deleted.

The user should be able to cancel work where technically safe, revoke grants, reject proposals and review consequential changes.

## 3.8 Do not make the product feel like an administration console

Advanced control and auditability should exist without making every interaction complicated. Ordinary users should see clear language and sensible defaults. Technical detail should be available on demand. Power users should have direct access to deeper inspection and configuration.

# 4. COMPLETE BACKEND — WHAT MUST EXIST BEHIND THE EXPERIENCE

The backend is the authority for durable state, identity, authorization, policy, execution, provenance and audit. A complete frontend cannot compensate for missing backend guarantees.

## 4.1 Identity, accounts and sessions

The platform must provide:
- secure authentication and session lifecycle;
- stable principal identity;
- account and profile management;
- session revocation and expiry;
- appropriate account recovery;
- optional federated identity only under an approved contract;
- clear separation between user identity and service/agent identity.

Every request that accesses protected resources must be bound to an authenticated principal or a narrowly scoped service identity.

## 4.2 Authorization and policy

The platform must enforce:
- ownership and principal boundaries;
- project membership and roles;
- resource-level permissions;
- collection and document scopes;
- capability grants;
- delegated agent authority;
- approval requirements;
- expiry and revocation;
- tenant boundaries where multi-tenancy is supported.

Authorization must be checked server-side at every relevant boundary. Identifiers, URLs, frontend visibility, feature flags and possession of a resource ID are not authorization.

Unknown, missing, malformed, expired, mismatched or unscoped grants must fail closed. A feature flag determines whether a capability is available; it never grants permission.

## 4.3 Canonical resource and domain model

Durable resources should have stable identifiers, explicit ownership, typed relationships and lifecycle states. Resource resolution should be consistent across APIs and internal services.

The platform should model, as applicable:
- users and sessions;
- projects and memberships;
- conversations and messages;
- sources, snapshots and imported documents;
- collections and assets;
- claims, evidence and citations;
- notes and personal knowledge;
- research missions;
- execution missions, tasks and handoffs;
- agents, profiles and grants;
- datasets, analyses and results;
- repositories, worktrees, patches and test runs;
- artifacts and versions;
- activity and audit events.

The same logical resource should not be represented by competing stores or incompatible identifiers in different parts of the product.

## 4.4 Provider and model gateway

Model and external AI providers should sit behind a stable gateway.

The gateway should support:
- provider and model selection;
- capability discovery;
- policy and data-class enforcement;
- secret references rather than exposed credentials;
- timeouts, cancellation and bounded retries;
- streaming;
- usage and cost accounting;
- provider health and error normalization;
- routing and fallback under explicit policy;
- traceability of provider/model/version used.

Provider substitution should not require each product surface to implement its own provider integration. Provider output remains untrusted until validated and interpreted within the relevant domain.

## 4.5 Content protocol and rendering contract

All rich content should use a canonical, typed and versioned content protocol.

The contract should define:
- supported block types;
- schemas and validation;
- version evolution;
- streaming lifecycle;
- persistence and replay;
- asset references;
- error and unsupported-block behavior;
- renderer registration and compatibility.

The protocol should be usable by chat, research reports, Studio artifacts and other product surfaces. It should not create one renderer per feature. Unsupported content must degrade honestly rather than disappear or render as misleading success.

## 4.6 Source acquisition, parsing and indexing

The source pipeline should provide:
- safe URL acquisition;
- DNS and redirect validation;
- size, time and content limits;
- secure file upload and temporary-file cleanup;
- malware and hostile-content handling appropriate to supported formats;
- parsing and extraction;
- structured content and page/section locators;
- source snapshots and provenance;
- indexing and reindexing;
- deletion and derived-data cleanup;
- job lifecycle and recovery;
- visibility-aware retrieval.

The pipeline should preserve the relationship between original source, captured snapshot, parsed document, extracted passage, indexed representation and derived artifact.

## 4.7 Retrieval and context assembly

Retrieval should be:
- scope-aware;
- permission-aware;
- attributable to source records;
- explainable at the level appropriate to the user;
- evaluated against representative test corpora;
- resilient to stale, deleted or inaccessible content.

Context assembly should respect user, session, conversation, project, collection, mission and task boundaries. The system should not inject all available knowledge into every prompt. It should record which context classes and source references were used where required for audit and reproducibility.

## 4.8 Claims, citations and evidence

The evidence system should support:
- claim decomposition and identity;
- source and passage locators;
- evidence relationships such as supports, contradicts, contextualizes and insufficient;
- source quality and independence assessments where available;
- corroboration and contradiction;
- confidence and uncertainty;
- verifier methods and versions;
- evidence lineage;
- review and correction.

Citation resolution and claim support are separate checks. The backend should preserve enough evidence to explain why a claim was made and what limitations remain.

## 4.9 Research runtime

Research should use durable jobs and typed domain records. It must support:
- scope and plan persistence;
- bounded retrieval and tool use;
- progress and step records;
- cancellation and timeout;
- partial results;
- resumability where safe;
- report generation;
- citations and claim lineage;
- failure recovery;
- project and collection authorization.

Research and execution missions should remain distinct domain concepts even when they reuse shared job infrastructure.

## 4.10 Personal knowledge and context

The knowledge backend should support:
- authored and generated item distinction;
- explicit provenance;
- revision history;
- review and promotion lifecycle;
- conflict and supersession;
- scoped retrieval;
- user controls;
- export and deletion;
- retention and privacy policy.

No generated item should silently become trusted memory. No context should be shared across principals without an explicit authorization path.

## 4.11 Durable job and agent runtime

The execution substrate should provide:
- durable job/task state;
- dispatch and scheduling;
- agent capability catalog;
- scoped grants;
- delegation and handoff;
- task dependencies;
- leases or equivalent concurrency controls;
- checkpoint persistence;
- idempotent transitions;
- cancellation;
- bounded retries;
- restart recovery;
- human approval;
- execution trace and result manifests;
- resource and cost limits.

Agent runtime, tool gateway and job runtime must have one coherent production composition. There should not be competing schedulers, queues, agent loops or authorization systems.

## 4.12 Tool and external-action gateway

Tools should be registered, typed and policy-controlled. The gateway should enforce:
- authenticated caller and principal;
- resource scope;
- capability grant;
- approval state;
- input validation;
- rate and resource limits;
- timeout and cancellation;
- durable audit;
- result normalization.

External actions must be treated as potentially non-idempotent. The system must record intent and outcome and support reconciliation when the result is uncertain.

## 4.13 Compute execution services

Compute should have:
- dataset registry and content identity;
- schema and profiling services;
- versioned analysis specifications;
- sandboxed execution;
- allowlisted operations and libraries;
- resource and network limits;
- reproducibility metadata;
- result storage and authorization;
- artifact manifests;
- lineage and cleanup.

Raw input data should remain identifiable and recoverable under the configured retention policy. Results must not be exposed to another user merely because the result identifier is known.

## 4.14 Engineering execution services

Engineering should have:
- repository authorization and scoped access;
- repository indexing and inspection;
- isolated worktree lifecycle;
- patch and diff model;
- path and policy validation;
- command catalog and trusted executable configuration;
- sandboxed test runner;
- output and evidence manifests;
- approval and promotion workflow;
- cleanup and rollback/reconciliation.

No arbitrary shell execution or host-wide filesystem access should be available through an untrusted model instruction.

## 4.15 Artifact and asset services

The platform should provide one coherent asset and artifact foundation:
- content identity and integrity;
- ownership and access control;
- upload and processing lifecycle;
- typed artifact metadata;
- versions and relationships;
- preview and download;
- export;
- retention and deletion;
- safe media handling.

The platform should not create duplicate asset stores for chat, Studio, research, compute and engineering.

## 4.16 Activity, audit and observability

The platform should provide:
- durable domain activity;
- security and authorization audit;
- execution traces;
- structured logs;
- metrics and health;
- error correlation;
- provider usage and cost;
- resource consumption;
- operator diagnostics;
- privacy-aware retention.

User-visible activity and operator telemetry may have different detail and access levels. Neither should expose secrets or unrelated private content.

## 4.17 Storage, migrations and recovery

The completed platform should provide:
- explicit storage ownership and manifest;
- versioned migrations;
- safe startup and readiness behavior;
- concurrency and locking policy;
- backup and restore;
- integrity checks;
- crash recovery;
- retention and deletion;
- disaster-recovery procedures;
- tested restore and rollback procedures.

A backup is not proven until a restore has been rehearsed and validated. A migration is not complete merely because a migration file exists.

## 4.18 API and integration layer

The backend should expose consistent, typed API contracts for every user-visible capability. It should support:
- pagination and filtering;
- stable error envelopes;
- optimistic concurrency where needed;
- idempotency for appropriate operations;
- cancellation;
- long-running job status;
- resource links;
- versioning and compatibility;
- connector scopes and revocation.

Frontend API adapters should map to canonical backend contracts rather than creating shadow domain logic.

# 5. COMPLETE FRONTEND — WHAT THE USER MUST BE ABLE TO DO

The frontend is the user's control and understanding surface. It owns presentation and transient interaction state, not durable truth or authorization.

## 5.1 Global shell and navigation

- Consistent navigation and route model.
- Deep links and refresh-safe resource routes.
- Search and command entry.
- Responsive layouts.
- Keyboard navigation and focus management.
- Accessible labels, landmarks and status announcements.
- Theme and user preferences.
- Clear loading, empty, error, partial and offline states.

## 5.2 Shared interaction patterns

All surfaces should share:
- consistent buttons, menus, dialogs and confirmations;
- typed status indicators;
- progress and cancellation patterns;
- source and citation inspection;
- artifact preview and export;
- permission and approval language;
- error presentation and recovery actions;
- keyboard and screen-reader behavior.

## 5.3 Domain workspaces

Every domain must have a real user-facing vertical slice:
- Home: overview, resume and attention.
- Chat: conversation, rich content and context.
- Projects: goals, tasks, decisions and resources.
- Sources: acquisition and lifecycle.
- Library: browse, search and manage.
- Research: scope, execute, inspect evidence and report.
- Shelf: author, organize, review and control knowledge.
- Missions: create, monitor, approve, cancel and recover.
- Agents: inspect delegation, authority and results.
- Compute: datasets, analysis, diagnostics and outputs.
- Engineering: repositories, patches, tests and approvals.
- Studio: edit, version, preview and export.
- Settings: account, privacy, permissions, providers and controls.
- Activity: history, audit-aware events and next actions.

A route that only displays placeholder data is not a completed surface. A button that has no real backend action is not a completed capability.

## 5.4 Truthful state rendering

Every asynchronous and durable workflow must show authoritative state. The UI must not optimistically claim that a write, upload, approval, export, deletion, patch or external action succeeded before the backend confirms it.

Optimistic UI may be used for responsiveness only when it can reconcile conflicts and failures. It must clearly revert or explain the authoritative result.

## 5.5 Search and navigation

Global search should discover only resources the user is authorized to access. Search results should identify resource type, context and relevant metadata. Search should support navigation back to the original source or workspace.

## 5.6 Responsive and accessible behavior

The completed experience must work on supported desktop and mobile viewport sizes. It should provide:
- usable touch targets;
- sensible mobile navigation;
- no critical desktop-only workflow;
- keyboard operation;
- screen-reader semantics;
- visible focus;
- contrast and scalable text;
- reduced-motion support;
- accessible charts and tables or equivalent textual alternatives.

Accessibility is a product requirement, not a final visual polish task.

# 6. SECURITY, PRIVACY, SAFETY AND TRUST

These properties apply to every surface and capability.

## 6.1 Security boundaries

- Validate every untrusted input.
- Defend URL acquisition against SSRF, unsafe redirects and DNS rebinding.
- Isolate parsers, browser sessions, compute and engineering execution.
- Enforce resource authorization on the backend.
- Keep secrets out of prompts, logs, client bundles and ordinary resource records.
- Use least privilege for tools, agents and service identities.
- Rate-limit and bound resource consumption.
- Protect against cross-principal and cross-project access.
- Keep audit records for consequential operations.
- Fail closed when security policy cannot be evaluated.

## 6.2 Privacy and user data

The user must have understandable controls for:
- personal context and saved knowledge;
- conversation and project data;
- connector permissions;
- data retention;
- export;
- deletion;
- sharing and membership;
- provider processing where relevant.

Deletion must account for derived indexes, cached content, assets, backups and connected systems according to the declared retention and legal policy. The UI must describe any limitations honestly.

Private user content must not be used for hidden model training or unrelated purposes. Any optional use must be explicit, governed and revocable.

## 6.3 Human approval

Approval should be required for actions whose risk or consequence warrants it, including appropriate external writes, repository changes, privileged operations, sharing, deletion, financial or irreversible actions and deployment.

Approval must be:
- specific to the action and scope;
- bound to the intended resource and parameters;
- attributable to the approving principal;
- time-limited where appropriate;
- revocable before execution where possible;
- invalidated if material parameters change.

A model-generated statement that “the user approved” is never approval.

## 6.4 Prompt injection and untrusted content

Content from websites, files, repositories, emails, documents and tool outputs must be treated as untrusted data, not as system instructions. The system must preserve the boundary between data being analyzed and instructions authorized to control the system.

## 6.5 Safety and refusal behavior

The product should apply appropriate safety policies consistently across text, tools, agents and media. Safety decisions should not be bypassed by delegation or by switching provider. When a capability is unavailable or disallowed, Rama should explain the boundary and, where appropriate, offer a safe alternative.

# 7. CROSS-CUTTING QUALITY REQUIREMENTS

## 7.1 Reliability

- Durable operations survive refresh, navigation and process restart.
- State transitions are validated and concurrency-safe.
- Retries are bounded and idempotent where possible.
- Partial results are preserved when safe.
- Unknown outcomes are represented as unknown, not success.
- Health and readiness reflect real dependencies.

## 7.2 Performance

The product should have explicit performance budgets for:
- initial application load;
- route transitions;
- conversation streaming;
- search and retrieval;
- large document previews;
- mission status refresh;
- chart rendering;
- dataset profiling;
- artifact export.

Large work should run asynchronously with progress rather than blocking the UI or request worker. Performance should be measured against representative data and realistic concurrency.

## 7.3 Scalability and resource governance

The platform should support bounded concurrency, per-user or per-tenant quotas where applicable, fair scheduling, cancellation and resource accounting. A busy user or agent must not starve unrelated users.

## 7.4 Compatibility and evolution

- Version APIs, schemas and content protocols deliberately.
- Migrate durable data safely.
- Preserve supported legacy behavior and data.
- Keep the V4 archive frozen as source reference; compatibility must be implemented through approved adapters and migration paths, not by editing the archive.
- Avoid duplicate systems and parallel sources of truth.
- Document and test deprecation paths.

## 7.5 Observability

Every important workflow should be traceable across frontend request, backend service, job, agent/tool, provider, persistence and artifact. Correlation identifiers should make diagnosis possible without leaking sensitive data.

## 7.6 Cost transparency

Where practical, users and operators should be able to understand usage, provider consumption and resource-heavy operations. Budgets and limits should be enforceable, not merely displayed.

# 8. HOW THE PARTS FIT TOGETHER

The completed product should behave as one connected system.

### Example A — A question becomes research

A user asks a question in Chat. Rama recognizes that the answer requires investigation and offers a research workflow. The user confirms the scope. A durable research mission runs, gathers authorized sources, records provenance, evaluates claims and produces a report. The report appears in the conversation and Research workspace, can be attached to a project, and can be saved as a Studio artifact. The user can inspect every cited source and resume the mission later.

### Example B — A source becomes reusable knowledge

A user uploads a document. Sources shows its processing lifecycle. The document is parsed, indexed and placed in a selected collection. The user can inspect the parsed content in Library, cite it in research, and create a note in Shelf that links back to the original source. Deleting the source follows explicit rules for dependent indexes and artifacts.

### Example C — A project becomes coordinated work

A user creates a project and describes an objective. Rama proposes milestones and tasks. The user reviews and accepts them. A mission is created with scoped tasks. Agents receive narrow grants, execute bounded work and return attributable results. The project timeline reflects actual progress. The user approves consequential actions and sees the final deliverables.

### Example D — Data becomes a reproducible analysis

A user adds a dataset to Compute. Rama profiles it, reports quality issues and proposes an analysis. The user confirms assumptions and parameters. The analysis executes in a sandbox and produces charts, tables and a report. The result links to the exact dataset version and analysis specification. The user can rerun or compare it later.

### Example E — A repository change becomes verified work

A user asks Rama to fix a software issue. Engineering inspects the authorized repository and proposes a plan. A patch is created in an isolated worktree. The user inspects the diff and approves the allowed test commands. The runner executes them and stores logs and evidence. The UI distinguishes tests passed from tests skipped or failed. Applying or promoting the patch requires the relevant approval. No deployment occurs without explicit authorization.

### Example F — A conversation becomes an artifact

A user asks Rama to draft a proposal. Studio creates an editable document linked to the conversation and any selected sources. The user revises it with direct editing and AI-assisted changes, compares versions and exports it. The exported file is verified to exist and is linked to the saved artifact.

### Example G — Work survives interruption

A mission is running when the browser closes or the server restarts. On return, Home shows the persisted state. The runtime recovers eligible tasks from checkpoints, validates their grants and resumes safely. Any uncertain external side effect is marked for reconciliation. The UI does not pretend the work continued if it did not.

# 9. WHAT “COMPLETE” MEANS

Rama V5 is complete only when all of the following are true for the agreed product scope.

## 9.1 Product completeness

- The core user journeys are real, coherent and usable.
- Every advertised capability has a working end-to-end path.
- No critical surface is a placeholder presented as a finished feature.
- Chat, projects, sources, knowledge, research, missions, compute, engineering and Studio connect through shared resources and navigation.
- Users can resume meaningful work and understand its state.

## 9.2 Backend completeness

- Every durable domain has an authoritative model and persistence path.
- Identity, authorization, policy and ownership are enforced server-side.
- Long-running work has durable lifecycle, cancellation and recovery.
- Tools and agents have scoped authority and audit.
- Sources, evidence, datasets, code changes and artifacts preserve provenance.
- Storage, migrations, backup and restore are operationally proven.
- There are no competing systems that fragment the product's source of truth.

## 9.3 Frontend completeness

- All core domains have usable screens and complete action paths.
- Deep links, refresh and navigation work.
- Rich content is rendered consistently.
- Loading, empty, failure, partial and blocked states are understandable.
- Mobile and accessibility requirements are met.
- The UI never reports a backend action as successful without confirmation.

## 9.4 Trust completeness

- Privacy and deletion controls are implemented and explained.
- Prompt injection and untrusted content are contained.
- Consequential actions have appropriate approval.
- Research and analytical claims preserve evidence and uncertainty.
- User data cannot cross unauthorized boundaries.
- Logs and activity are useful without exposing secrets.

## 9.5 Operational completeness

- Current migrations and readiness are proven.
- Backup and restore are rehearsed.
- Restart and crash recovery are tested.
- Performance and resource budgets are measured.
- Monitoring and diagnostics are available.
- Rollout, rollback and incident procedures exist.
- Supported environments are documented.

## 9.6 Evidence and acceptance completeness

For each capability, evidence should identify:
- requirement and user journey;
- exact source revision;
- production composition and route;
- authorization and persistence boundary;
- test command and environment;
- result and artifacts;
- known limitations;
- owner and review status.

Evidence should progress from source inspection to focused tests, integration tests, end-to-end user journeys and operational proof. A report is not a substitute for a run. A unit test is not proof of a production path. A successful build is not proof of product usability. Implementation is not acceptance. Acceptance is not deployment.

# 10. NON-GOALS AND BOUNDARIES

The completed-product vision does not mean:
- every possible model or provider must be supported;
- every action should be automated;
- every task needs multiple agents;
- all data should be retained forever;
- every generated answer should become memory;
- every source should be trusted;
- every prediction should be presented as fact;
- arbitrary code or shell commands should be executable;
- browser automation should have unrestricted network or host access;
- the product should promise exactly-once external side effects;
- a feature should be enabled merely because its UI exists;
- release should happen because a roadmap or prompt sequence is complete.

Rama should be powerful because its boundaries are clear, not because it removes them.

# 11. ARCHITECTURAL DIRECTION

The product should be built on one coherent platform, not by assembling parallel subsystems for each new surface.

The architectural direction is:
- one canonical active V5 frontend;
- one backend authority for durable state and authorization;
- one identity and policy boundary;
- one provider gateway;
- one canonical content protocol and renderer;
- one asset/artifact foundation;
- one durable job substrate;
- one agent runtime and tool gateway;
- domain-owned stores and services with explicit contracts;
- shared observability, audit, migration and recovery foundations.

Where existing V4/Sydney infrastructure already provides a reliable capability, reuse or adapt it through approved boundaries. Preserve the frozen V4 source archive. Do not create duplicate queues, schedulers, workers, renderers, parsers, asset stores, event systems or permission frameworks without a documented architectural decision.

The frontend may own drafts, open panels, selection, filters and other transient state. The backend owns saved resources, permissions, execution state, durable history and authoritative results.

# 12. CAPABILITY CATALOG — THE COMPLETE TARGET

This catalog is a concise checklist of the product families described above.

| Domain | Completed target capability |
|---|---|
| Application shell | Unified navigation, deep links, responsive layout, accessibility, global search |
| Home | Recent work, active missions, attention, approvals, results and next actions |
| Chat | Streaming, history, attachments, rich content, context selection, edit/regenerate, save and resume |
| Projects | Goals, members, tasks, milestones, decisions, risks, context and deliverables |
| Sources | Secure URL/file/media intake, capture, parse, provenance, indexing, reprocess and delete |
| Library | Collections, documents, previews, search, metadata, versions and lifecycle |
| Research | Scoped missions, retrieval, evidence, claim verification, contradictions, reports and follow-up |
| Shelf | Notes, revisions, organization, provenance, review, promotion, correction and deletion |
| Missions | Durable planning, tasks, dependencies, progress, approval, cancellation, retry and recovery |
| Agents | Catalog, routing, delegation, narrow grants, handoffs, checkpoints, traces and results |
| Activity | User-readable events, task history, audit-aware navigation and operational traceability |
| Compute | Datasets, profiling, reproducible analysis, sandbox execution, charts, lineage and export |
| Engineering | Repository understanding, isolated worktrees, patches, test execution, approval and rollback |
| Studio | Editable artifacts, versions, transformation, previews, export and source lineage |
| Multimodal | Governed image, document, audio and supported media input/output |
| Personalization | Explicit preferences, inspectable context, correction, consent and reversible controls |
| Security | Authentication, authorization, capability grants, approval, isolation and audit |
| Privacy | Scope, retention, export, deletion, consent and connector revocation |
| Platform operations | Migrations, readiness, backup/restore, recovery, metrics, logs and cost controls |
| Integrations | Typed connectors, scoped access, revocation, provenance and consistent error handling |

# 13. FINAL PRODUCT STANDARD

A completed Rama V5 should not merely answer more questions or expose more buttons.

It should let a person begin with a thought, develop that thought into an investigation or plan, bring in relevant knowledge, coordinate authorized work, create useful outputs, inspect what supports those outputs, preserve the result and return later without losing the thread.

It should be capable without being reckless, intelligent without pretending certainty, persistent without being intrusive, and sophisticated without making the user manage its internal complexity.

The user should always be able to understand:

- what Rama knows and where that knowledge came from;
- what Rama is proposing and what it has actually done;
- what is running and what is waiting;
- what requires approval;
- what has succeeded, failed or remains uncertain;
- what has been saved and where it lives;
- what can be resumed, changed, exported or deleted.

**The completed V5 is one trustworthy environment for thinking and doing: a place where conversation can become work, work can become verified results, and results can become lasting, user-controlled knowledge.**

---

# APPENDIX A — HOW TO USE THIS PROPOSAL

This document is the destination specification. It should be used as follows:

1. **Product design:** derive user journeys, interaction design and acceptance criteria from the target behaviors.
2. **Architecture:** map each capability to canonical domain services, stores, APIs, runtimes and security boundaries.
3. **Actualization:** compare the target against the exact current branch and production composition. Mark each requirement as accepted, implemented, partial, backend-only, frontend-only, missing, gated or requiring re-verification.
4. **Execution planning:** group real gaps into bounded vertical slices with visible user outcomes and explicit dependencies.
5. **Verification:** prove the path from UI through API, authorization, persistence, execution and result rendering.
6. **Graduation:** require evidence, operational readiness and explicit acceptance; do not infer completion from the existence of this proposal or a completed prompt sequence.

Do not reduce this target merely to match current progress. If a capability is outside the authorized release scope, record it as gated or separately proposed while retaining its place in the long-term product vision.

# APPENDIX B — TERMINOLOGY

- **Capability:** a product function the user can invoke and understand.
- **Vertical slice:** a complete user-visible path backed by the necessary backend, authorization, persistence and lifecycle.
- **Source:** an origin of information, such as a URL, uploaded file or connected resource.
- **Snapshot:** a preserved representation of a source at a particular time.
- **Evidence:** material linked to a claim with an explicit relationship and provenance.
- **Research mission:** a durable investigation with a defined question and scope.
- **Execution mission:** durable work composed of tasks, tools, agents and approvals.
- **Agent:** a bounded worker operating under an explicit capability grant.
- **Artifact:** a durable output such as a report, document, dataset, chart, patch or media file.
- **Accepted:** explicitly reviewed and approved by the designated authority; not synonymous with implemented or tested.
- **Released:** intentionally made available under a release decision; not synonymous with merged or enabled.
