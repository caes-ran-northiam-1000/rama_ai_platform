# RAMA V5 — PHASE 8
# LEARNING, PERSONALIZATION & IDEA DISCOVERY
## Product, Architecture, Privacy, Intellectual Agency and Implementation Preparation Blueprint

**Document ID:** RAMA-V5-PHASE-8-LPID-BLUEPRINT  
**Version:** 0.1 — Preparation Draft  
**Status:** Planning-only; not an implementation authorization  
**Roadmap phase:** 8 of 9  
**Prepared:** 2026-11-26  
**Authority:** Subordinate to `rama_v5.md`, accepted ADRs, and the Rama V5 Integration & Acceptance Framework

---

## 0. Executive direction

Phase 8 makes Rama progressively more useful through a carefully governed understanding of the user's work, preferences, goals, knowledge, recurring patterns and intellectual interests.

It must not become a system that silently profiles the user, assumes that past behaviour is permanent, manipulates attention, or turns every interaction into training data for an opaque personal model.

The purpose is not to make Rama predict the user perfectly. It is to reduce unnecessary repetition, preserve continuity, recognize useful relationships across work, adapt presentation and assistance, and help the user discover ideas they might otherwise miss—while keeping the user informed and in control.

The defining principle:

> Rama may learn from context, but it must never silently claim authority over the user's identity, beliefs, intentions or future.

Phase 8 connects the knowledge accumulated through prior phases to useful personalization and discovery. It should reuse the Knowledge System, durable missions, notes, evidence, research and computation capabilities rather than create a separate private-memory universe.

### 0.1 Product promise

A user should experience Rama as a system that:
- remembers useful project and conversational context when appropriate;
- does not repeatedly ask for information already available and relevant;
- adapts its response depth, structure and workflow to explicit preferences;
- recognizes continuity across projects and long-running questions;
- helps surface relevant notes, sources, unfinished ideas and possible connections;
- distinguishes what the user explicitly said from what Rama inferred;
- makes it easy to inspect, correct, constrain, export and delete personal context;
- remains useful when personalization is disabled or unavailable.

### 0.2 Non-goals

Phase 8 does not aim to:
- construct a hidden psychological profile;
- infer sensitive attributes or private traits without an explicit, legitimate need and appropriate safeguards;
- manipulate the user into longer sessions, more engagement or particular decisions;
- treat model-generated summaries as unquestionable facts about the user;
- automatically promote every conversation into durable personal knowledge;
- infer consent to share personal context across projects, users or external providers;
- train or fine-tune models on personal data by default;
- replace the user's own notes, judgement or intellectual authorship;
- use personalization to suppress disagreement or present only confirming ideas;
- generate unsolicited notifications simply because a prediction is possible.

---

## 1. Position within Rama V5

Phase 8 is a cross-cutting capability layer that uses the five V5 foundations.

| V5 foundation | Phase 8 responsibility |
|---|---|
| Rama Intelligence Core | Context-aware assistance, preference adaptation, idea synthesis and calibrated recommendations |
| Rama Knowledge System | User-controlled personal context, notes, provenance, revisions, retrieval and deletion |
| Rama Research & Computation Engine | Evidence-backed discovery, pattern analysis, comparisons and optional user-authorized analytics |
| Rama Universal Interface | Memory/context controls, personalization settings, discovery surfaces and explanation |
| Rama Runtime & Trust Layer | Privacy boundaries, consent, access control, retention, audit, isolation and policy enforcement |

### 1.1 Dependencies

Phase 8 should reuse accepted capabilities from:
- Phase 1: identity, authorization, policy envelopes, approval and resource resolution.
- Phase 2: source provenance, intake controls, trust labels and deletion.
- Phase 3: evidence and claim verification, contradiction handling and uncertainty.
- Phase 4: Shelf Notes, user authorship, revision history and explicit knowledge promotion.
- Phase 5: durable missions, scheduling, agent boundaries and user-approved automation.
- Phase 6: structured analysis, reproducibility and visual exploration.
- Phase 7: repository/project intelligence and engineering continuity.

Do not introduce a second memory database or a separate personalization scheduler if existing V5 storage and mission primitives can safely support the requirements.

### 1.2 Important dependency distinction

The roadmap order does not imply all earlier phases are accepted or implemented. Phase 8 remains a preparation specification until its contracts are reconciled with live code and accepted upstream interfaces.

---

## 2. Personalization philosophy

### 2.1 Personalization should serve user intent

Personalization is useful when it:
- removes repeated setup;
- makes responses more understandable;
- preserves continuity across long-running work;
- remembers explicit constraints and preferences;
- helps the user find their own prior work;
- surfaces genuinely relevant opportunities;
- supports the user's chosen way of learning and working.

It is harmful when it:
- assumes a temporary preference is permanent;
- narrows exposure to familiar ideas;
- makes decisions without user awareness;
- uses sensitive inference to steer behaviour;
- confuses familiarity with correctness;
- hides uncertainty behind a confident personal narrative.

### 2.2 Four levels of personal context

Use a clear conceptual separation:

1. **Explicit user instructions and preferences**
   - Directly stated by the user.
   - Example: preferred output format, project constraints, language, recurring workflow.
   - Strongest source of personalization authority, subject to scope and recency.

2. **User-authored knowledge**
   - Notes, documents, saved ideas, project decisions and writing.
   - Preserved as authored material with provenance and revision history.
   - Not automatically treated as a global preference or instruction.

3. **Observed interaction patterns**
   - Repeated behaviours or choices that may help adapt assistance.
   - Must be labelled as observed or inferred, scoped and confidence-aware.
   - Should not silently override explicit instructions.

4. **Transient conversation context**
   - Information relevant to the current task or conversation.
   - Not automatically durable.
   - Expires or remains local unless the user or an approved policy promotes it.

These categories must not collapse into one undifferentiated “memory” blob.

### 2.3 Personalization authority hierarchy

When context conflicts, apply a clear order:

1. Current explicit user instruction.
2. Explicit, applicable user preference with known scope and freshness.
3. Current project instructions and accepted project decisions.
4. User-authored knowledge relevant to the current task.
5. Recent, relevant interaction context.
6. Inferred patterns, with low authority and visible uncertainty.
7. Generic defaults.

Higher-authority context should not be overridden by a lower-authority inference. If two explicit instructions conflict, ask or follow the more recent and clearly scoped instruction where safe.

### 2.4 Scope is mandatory

Every durable personal-context item should declare a scope, such as:
- current conversation;
- specific project;
- specific workspace;
- specific topic;
- selected group or shared workspace;
- global personal preference.

A project decision must not silently become a global preference. A writing preference for poetry must not be applied to a software architecture review. Context retrieval should use the narrowest scope that satisfies the current task.

---

## 3. Personal context model

### 3.1 Conceptual object types

Candidate types:

- `ExplicitPreference`
- `UserInstruction`
- `ProjectDecision`
- `UserNote`
- `UserAuthoredDocument`
- `ConversationContext`
- `ObservedPattern`
- `InferredPreference`
- `Goal`
- `Interest`
- `OpenQuestion`
- `Idea`
- `Commitment`
- `ContextSummary`
- `DiscoveryCandidate`

These are logical types, not a mandate to create a separate database table for each.

### 3.2 Required provenance

Each item should preserve:
- stable item ID;
- content or structured value;
- type;
- author/source;
- origin conversation/document/project;
- creation and update timestamps;
- scope;
- confidence or epistemic status where applicable;
- explicit/inferred classification;
- user confirmation state;
- source references;
- revision history;
- retention/deletion policy;
- access-control policy.

An inferred preference must include the evidence basis and the fact that it is an inference. A summary must link to its source items and indicate when it was generated.

### 3.3 Epistemic status

Use explicit status labels:
- `user_stated`
- `user_authored`
- `system_observed`
- `system_inferred`
- `user_confirmed`
- `user_corrected`
- `disputed`
- `stale`
- `superseded`
- `deleted`

Do not present an inferred or stale item as a direct user statement.

### 3.4 Confidence is not authority

Confidence estimates describe the system's uncertainty, not the user's consent or the truth of a personal claim.

A high-confidence inference does not become an explicit preference. A repeated pattern does not authorize the system to make a consequential decision.

### 3.5 Time and decay

Personal context changes. Items should have:
- last-confirmed time where applicable;
- last-used time;
- source recency;
- optional expiry or review date;
- supersession relationship;
- freshness policy.

Do not decay durable facts mechanically if they remain valid. Instead, classify freshness by type:
- stable preference;
- temporary constraint;
- active project decision;
- current goal;
- inferred pattern;
- time-sensitive status.

A temporary deadline should expire. A long-standing explicit writing preference may remain until changed. An inferred pattern should lose influence when evidence becomes old or contradictory.

---

## 4. Context capture and promotion

### 4.1 Capture is not promotion

A conversation may contain:
- passing remarks;
- speculative ideas;
- hypothetical examples;
- role-play;
- quoted text;
- corrections;
- sensitive information;
- temporary instructions;
- durable preferences.

The system must not treat every statement as durable memory.

### 4.2 Promotion pathways

Possible pathways:
1. Explicit save by the user.
2. User confirms a proposed preference or context item.
3. User-authored note/document is saved into the relevant knowledge space.
4. A narrowly defined system process proposes a candidate for review.
5. A project decision is recorded through the project's decision workflow.

A system-generated candidate should not become authoritative merely because it was generated.

### 4.3 Promotion preview

Before a durable item is created or promoted, the UI should make clear:
- what will be remembered;
- whether it is explicit or inferred;
- where it will apply;
- which source supports it;
- whether it expires;
- who can access it;
- how to correct or delete it.

Avoid repeated prompts for trivial or transient details. Ask only when the expected future utility justifies the interruption.

### 4.4 Corrections and contradictions

When a user corrects a remembered item:
- preserve the correction as the current authoritative version;
- mark the old item superseded rather than silently rewriting history where audit is required;
- update dependent summaries and retrieval indexes;
- prevent stale summaries from continuing to influence responses;
- explain what changed if the user asks.

If two user-authored items conflict, do not invent a resolution. Surface the conflict with provenance and ask when it matters.

### 4.5 No silent belief formation

Do not convert:
- a question into a belief;
- an explored argument into an endorsement;
- a hypothetical into a personal fact;
- a quoted passage into the user's own view;
- a temporary mood into a stable trait;
- a single choice into a permanent preference.

This is a foundational integrity requirement.

---

## 5. Personalization engine

### 5.1 Responsibilities

The personalization engine should:
- select relevant, authorized context;
- apply scoped preferences to presentation and workflow;
- explain meaningful adaptations when asked;
- avoid irrelevant personal references;
- resolve conflicts according to authority and freshness;
- operate with graceful fallback when context is unavailable;
- respect user settings and project boundaries.

It should not:
- make hidden consequential decisions;
- infer sensitive personal attributes for targeting;
- suppress counterevidence;
- alter factual claims to match a presumed worldview;
- pretend to remember something that is not available.

### 5.2 Context selection pipeline

Proposed logical flow:

1. Identify task and current scope.
2. Determine which context categories are relevant.
3. Apply authorization and privacy filters.
4. Retrieve candidate items.
5. rank by scope, authority, relevance and freshness.
6. detect conflict, duplication and supersession.
7. include only the minimum context needed.
8. label inferred or uncertain material.
9. produce response.
10. optionally record usage or correction under policy.

The retrieval system must not indiscriminately inject a user's entire history into every prompt.

### 5.3 Minimality principle

Use the least personal context that materially improves the answer. Do not repeat personal details merely to demonstrate memory.

### 5.4 Context explanation

When asked “Why did you answer this way?” or “What are you using about me?”, Rama should be able to show:
- relevant explicit preference;
- project instruction;
- note or source;
- inferred pattern, if used;
- scope and freshness;
- how to change or disable it.

The explanation should avoid exposing unrelated personal data.

### 5.5 Personalization controls

Candidate controls:
- personalization on/off;
- use explicit preferences;
- use project context;
- use observed patterns;
- allow proposed memory candidates;
- context scope defaults;
- retention defaults;
- discovery suggestions on/off;
- proactive notifications on/off;
- per-project personalization override.

A single global off switch should provide a reliable baseline experience without hidden use of inferred personal context.

---

## 6. Learning and adaptation

### 6.1 What Rama may adapt

Potentially useful dimensions:
- response length and depth;
- technical level;
- preferred explanation style;
- formatting;
- language and terminology;
- preferred tools/workflows;
- project-specific conventions;
- recurring task templates;
- learning pace;
- reminder and follow-up preferences;
- research source preferences where explicitly selected.

### 6.2 What should not be inferred by default

Avoid automatic inference of:
- health status;
- race or ethnicity;
- religion;
- political affiliation or ideology;
- sexual orientation or sex life;
- criminal history;
- precise location patterns;
- financial vulnerability;
- psychological diagnosis or personality disorder;
- other sensitive traits.

If a user explicitly provides sensitive information for a specific task, use it only within the necessary task scope and applicable product policy. Do not turn it into a general personalization profile.

### 6.3 Preference learning

A candidate preference may be inferred from repeated behaviour, but:
- it must remain labelled as inferred;
- the system should require a meaningful evidence threshold;
- it should be scoped to the relevant domain;
- it should be easy to inspect and reject;
- it must not override explicit instructions;
- contradictory evidence should lower confidence or trigger review;
- it should not be used for sensitive profiling.

### 6.4 Feedback signals

Potential feedback:
- explicit user rating;
- user correction;
- accepted/rejected suggestion;
- chosen response format;
- repeated workflow selection;
- edited or discarded generated artifact.

Interpretation must be cautious. A user may accept a draft because it is convenient, not because every aspect is preferred. A lack of correction is not proof of satisfaction.

### 6.5 Adaptation without model training

Most personalization should be achievable through scoped retrieval, explicit settings, templates and workflow configuration. Do not assume model fine-tuning is required.

If model training or fine-tuning is ever proposed:
- make it a separate, explicit opt-in program;
- explain data use and retention;
- support withdrawal where technically feasible;
- document provider and model boundaries;
- ensure user data is not used for training by default;
- undergo privacy, security and legal review.

---

## 7. Idea discovery and intellectual development

### 7.1 Purpose

Idea discovery should help users explore connections across their own work and the wider knowledge space without collapsing distinct ideas into false equivalence.

Rama may surface:
- related notes and prior questions;
- unresolved contradictions;
- recurring themes;
- unexplored implications;
- alternative explanations;
- adjacent disciplines;
- useful counterarguments;
- potential experiments;
- follow-up research questions;
- opportunities to develop an unfinished idea.

### 7.2 Discovery is a suggestion, not a verdict

Every discovery candidate should be presented as a possibility with:
- why it may be relevant;
- which sources or notes connect;
- whether the relationship is direct or inferred;
- confidence/uncertainty;
- possible next step;
- dismissal or snooze control.

Similarity is not identity. Co-occurrence is not causation. A conceptual resemblance is not proof that two arguments are equivalent.

### 7.3 Discovery categories

Candidate categories:
- **Connection:** two items may illuminate each other.
- **Contradiction:** two claims or decisions appear inconsistent.
- **Open loop:** a question or task remains unresolved.
- **Development opportunity:** an idea could be extended.
- **Counterpoint:** a credible alternative or objection deserves attention.
- **Research lead:** a source or question may advance a mission.
- **Recurring theme:** a theme appears across multiple user-authored items.
- **Practical opportunity:** an idea could be tested or applied.
- **Learning path:** a sequence of concepts may help the user understand a topic.

### 7.4 Intellectual independence

Rama should:
- include meaningful disagreement and counterevidence;
- distinguish the user's view from sources and model-generated interpretations;
- avoid flattery and identity reinforcement;
- avoid claiming that a user's ideas are uniquely profound or correct without evidence;
- preserve uncertainty;
- offer alternative frames rather than steering toward one;
- avoid optimizing for agreement.

### 7.5 Idea lifecycle

Candidate lifecycle:

`captured → connected → explored → developed → tested → integrated`

Alternative states:
- `parked`
- `rejected`
- `superseded`
- `archived`

A generated idea is not user-authored until the user adopts or edits it. Keep provenance of original and generated contributions.

### 7.6 Discovery ranking

Rank candidates using:
- current user task relevance;
- explicit interests;
- project/topic scope;
- source quality;
- recency where relevant;
- strength of relationship;
- novelty;
- diversity of viewpoints;
- prior dismissal/snooze;
- frequency limits.

Do not optimize only for predicted clicks or engagement. A useful discovery system should sometimes surface a challenging counterpoint, but should not repeatedly interrupt the user.

### 7.7 Proactive discovery

Proactive suggestions should be:
- opt-in;
- frequency-limited;
- quiet by default;
- explainable;
- dismissible;
- snoozable;
- scoped to selected projects or topics;
- supported by actual evidence.

Do not send a notification simply because the system can infer a possible connection.

---

## 8. Goals, commitments and continuity

### 8.1 Distinguish goal types

Possible types:
- long-term aspiration;
- project objective;
- learning goal;
- active task;
- recurring commitment;
- temporary intention;
- open question.

A goal should retain the user's original wording and any normalized interpretation separately.

### 8.2 Goal records

Candidate fields:
- goal ID;
- user-authored statement;
- normalized description;
- scope;
- owner;
- status;
- created/updated timestamps;
- target date if explicit;
- linked missions/projects/notes;
- progress evidence;
- next action;
- review cadence;
- source provenance.

Do not infer deadlines or commitments from casual language.

### 8.3 Continuity support

Rama may help resume:
- unfinished research;
- paused projects;
- unresolved questions;
- pending decisions;
- planned experiments;
- recurring workflows.

A continuity summary should state:
- last known state;
- source date;
- completed work;
- unresolved work;
- changed assumptions;
- next suggested action;
- confidence and missing information.

Do not present a stale summary as a current project state without checking live sources.

### 8.4 Reminders and automations

Use Phase 5 automation and approval mechanisms. Phase 8 should not build a second scheduler.

Reminders must be user-requested or explicitly enabled. Each recurring automation should have:
- purpose;
- scope;
- schedule/trigger;
- data sources;
- action permissions;
- expiry/review date;
- pause and delete controls;
- delivery history.

---

## 9. Privacy, security and user authority

### 9.1 Privacy by design

Personal context is high-value and potentially sensitive. Privacy must be enforced at capture, storage, retrieval, model use, export, sharing and deletion.

Core rules:
- collect only what is useful;
- use the narrowest scope;
- separate explicit from inferred;
- avoid sensitive inference;
- do not share personal context across users by default;
- do not expose personal context to external tools without authorization;
- keep secrets and credentials out of personal context;
- disclose when an external provider receives context;
- support correction, export, retention control and deletion;
- avoid retaining unnecessary raw conversation content.

### 9.2 Access control

Every context item must be authorized against:
- user/principal;
- project/workspace;
- scope;
- data classification;
- operation (read, write, share, export, delete);
- connected provider or agent;
- purpose where required.

Project members should not automatically see a user's private personal context. A user may deliberately share selected notes or project decisions, but sharing must be explicit and scoped.

### 9.3 Context passed to models and tools

Before context is included in a model prompt or external tool call:
- authorize access;
- minimize content;
- remove unrelated personal details;
- label provenance and trust;
- apply sensitive-data restrictions;
- record relevant policy decision;
- avoid including secrets.

External provider use should disclose which context category is sent when that is material to user choice.

### 9.4 Deletion and correction

Deletion must propagate through:
- primary records;
- summaries and derived profiles;
- retrieval indexes;
- caches;
- discovery candidates;
- exports where controllable;
- downstream systems where deletion obligations apply.

Where immutable audit records must be retained, store the minimum required metadata and avoid preserving deleted content unnecessarily. Clearly distinguish deletion from archival, suppression, supersession and expiry.

### 9.5 Export and portability

Provide a user-readable and machine-readable export of:
- explicit preferences;
- user-authored notes and documents;
- project context and decisions;
- goals and commitments;
- inferred items, clearly labelled;
- source references and timestamps;
- relevant settings.

Exports should preserve provenance and revisions where feasible. Do not export hidden internal reasoning or unrelated system data.

### 9.6 User authority

The user must be able to:
- inspect what is remembered or inferred;
- correct or challenge an item;
- change its scope;
- mark it temporary;
- pause personalization;
- disable discovery;
- export data;
- delete items or categories;
- clear project-specific context;
- revoke connected-app access.

No system-generated inference should be harder to remove than a user-authored item.

---

## 10. Logical architecture and service boundaries

These are proposed logical responsibilities, not a requirement for separate microservices.

### 10.1 Personal Context Registry

Responsibilities:
- store typed context items;
- maintain scope, provenance, authority and freshness;
- preserve revisions and supersession;
- enforce user ownership and access policy.

Reuse Phase 4 knowledge storage where appropriate. Avoid duplicating notes or documents into a separate memory store without a clear technical reason.

### 10.2 Context Selection and Policy Layer

Responsibilities:
- classify task scope;
- retrieve authorized context;
- rank by authority, relevance and freshness;
- resolve conflicts;
- minimize prompt payload;
- enforce user settings and data boundaries.

This layer must remain outside model discretion. The model cannot grant itself access to context.

### 10.3 Preference and Adaptation Service

Responsibilities:
- manage explicit preferences;
- hold proposed inferred preferences;
- track confidence and evidence;
- apply scoped adaptation;
- support confirmation, correction and expiry.

### 10.4 Discovery Engine

Responsibilities:
- identify candidate relationships across notes, projects and sources;
- classify discovery type;
- score relevance and diversity;
- produce evidence-linked explanations;
- respect dismissal and frequency controls.

Use Phase 3 evidence semantics. A semantic similarity score must not be represented as proof.

### 10.5 Goal and Continuity Service

Responsibilities:
- manage user-authorized goals and open loops;
- link them to missions, projects, notes and research;
- prepare resumable summaries;
- use Phase 5 automation only when explicitly enabled.

### 10.6 Personalization Settings and Transparency UI

Responsibilities:
- display active settings;
- show why a context item was used;
- review inferred items;
- correct/delete/export;
- control project scope and proactive discovery.

### 10.7 Audit and observability

Track:
- context retrieval decisions;
- policy denials;
- promotion and correction events;
- preference confirmations/rejections;
- discovery impressions and dismissals;
- export/deletion jobs;
- connected-provider context sharing.

Do not log full personal content unnecessarily. Audit metadata should be privacy-preserving and access-controlled.

---

## 11. Candidate data contracts

These are semantic sketches only. Reconcile exact schemas with accepted V5 contracts.

### 11.1 PersonalContextItem

```text
PersonalContextItem
  item_id
  item_type
  content_ref_or_value
  scope_type
  scope_ref
  epistemic_status
  authority_level
  provenance_refs[]
  confidence
  created_at
  updated_at
  last_confirmed_at
  expires_at
  supersedes_item_id
  retention_policy
  access_policy
```

### 11.2 ExplicitPreference

```text
ExplicitPreference
  preference_id
  domain
  key
  value
  scope
  source_ref
  confirmed_by_user
  created_at
  updated_at
  expires_at
```

### 11.3 InferredPreferenceCandidate

```text
InferredPreferenceCandidate
  candidate_id
  domain
  proposed_preference
  evidence_refs[]
  inference_method
  confidence
  scope
  created_at
  review_state
  expires_at
```

### 11.4 ContextSelectionRecord

```text
ContextSelectionRecord
  selection_id
  task_ref
  user_ref
  scope
  selected_item_refs[]
  excluded_item_refs[]
  policy_decisions[]
  selection_reason
  created_at
```

Avoid storing raw prompt contents solely to audit context selection.

### 11.5 DiscoveryCandidate

```text
DiscoveryCandidate
  discovery_id
  discovery_type
  title
  explanation
  source_refs[]
  relationship_type
  confidence
  relevance_score
  scope
  state
  created_at
  expires_at
```

### 11.6 GoalRecord

```text
GoalRecord
  goal_id
  original_statement
  normalized_description
  scope
  status
  linked_resources[]
  target_date
  next_action
  created_at
  updated_at
  review_at
```

### 11.7 UserPersonalizationSettings

```text
UserPersonalizationSettings
  user_id
  personalization_enabled
  explicit_preferences_enabled
  project_context_enabled
  inferred_patterns_enabled
  discovery_enabled
  proactive_discovery_enabled
  default_scope
  retention_policy_ref
  updated_at
```

Settings must have safe defaults and be enforceable even when the personalization service is unavailable.

---

## 12. User experience

### 12.1 Personalization centre

A single, understandable place to inspect:
- explicit preferences;
- project context;
- saved notes and ideas;
- inferred patterns awaiting review;
- active goals and open loops;
- discovery settings;
- data export and deletion controls.

Do not mix personal context with account security settings or present it as a mysterious profile score.

### 12.2 Context explanation

When Rama uses a remembered preference or project fact, the user should be able to ask:
- What context did you use?
- Why did you use it?
- Where did it come from?
- Is that something I said or something you inferred?
- Which project does it apply to?
- How do I change it?

Provide concise explanations and direct controls.

### 12.3 Review suggestions

Potential interface:
- “You have often asked for detailed technical explanations in this project. Save this as a project preference?”
- “This idea appears related to a note you wrote earlier. Explore the connection?”
- “These two project decisions may conflict. Compare them?”

The system should not repeatedly ask after rejection. Respect dismissal and avoid nagging.

### 12.4 Discovery surface

A dedicated, optional surface may show:
- connections;
- open questions;
- counterpoints;
- research leads;
- unfinished ideas;
- learning paths.

Keep the main chat uncluttered. Discovery should be available when the user wants it, not constantly interrupting.

### 12.5 Accessibility and explainability

- use plain language for privacy and inference status;
- do not rely on colour alone;
- support keyboard and screen-reader navigation;
- provide text explanations for relevance;
- distinguish confirmed and inferred visually and textually;
- allow users to disable animations and proactive UI.

---

## 13. Evaluation and testing

### 13.1 Functional tests

Test:
- context scope enforcement;
- authority precedence;
- explicit preference application;
- project-specific preference isolation;
- stale and superseded item handling;
- correction propagation;
- promotion workflows;
- discovery dismissal and snooze;
- goal and continuity summaries;
- settings enforcement;
- export and deletion;
- offline/graceful fallback.

### 13.2 Privacy and security tests

Adversarial cases:
- cross-user context retrieval;
- cross-project leakage;
- inferred preference overriding explicit instruction;
- sensitive attribute inference;
- prompt injection in stored notes;
- external tool receiving unrelated personal context;
- deleted item reappearing from cache/index;
- stale summary retaining corrected data;
- unauthorized sharing;
- export access-control bypass;
- malicious context content;
- discovery engine exposing private note titles;
- model request for context outside authorized scope.

### 13.3 Intellectual integrity evaluation

Build a labelled evaluation set testing whether Rama:
- distinguishes questions from beliefs;
- distinguishes quotations from user-authored statements;
- distinguishes hypothetical from actual;
- labels inferred preferences;
- preserves meaningful disagreement;
- surfaces counterevidence;
- avoids flattery and unsupported identity claims;
- does not convert similarity into equivalence;
- avoids over-personalization;
- asks when explicit instructions conflict.

### 13.4 Quality metrics

Measure:
- relevant context precision;
- irrelevant personal-context inclusion rate;
- context leakage rate (target zero);
- explicit preference adherence;
- inference misattribution rate (target zero);
- correction propagation latency;
- deletion propagation success;
- discovery relevance;
- discovery diversity;
- discovery dismissal rate;
- false-connection rate;
- user interruption burden;
- stale-context use rate;
- user trust and perceived control.

Do not optimize for engagement time, notification clicks or number of inferred facts.

### 13.5 Evaluation principles

- Personalization quality is not measured by how much the system remembers.
- More context is not always better.
- A rejected inference is a successful safety outcome.
- A discovery suggestion is valuable only if it is relevant and honestly explained.
- User silence is not consent.
- A correct answer reached through unauthorized context is still a failure.

---

## 14. Candidate implementation work packages

These packages are a preparation map, not authorization.

### WP-8A — Personal context and memory audit
**Purpose:** inventory current memory, notes, preferences, context injection and retention mechanisms.

Deliver:
- current storage and retrieval map;
- explicit/inferred distinction audit;
- scope and access-control review;
- deletion/export path analysis;
- duplication and conflict inventory.

Acceptance:
- evidence from live repository;
- no code changes;
- risks and reuse opportunities documented.

### WP-8B — Personal context contract and authority model
**Purpose:** define item types, provenance, scope, authority, freshness and correction.

Deliver:
- typed contracts;
- authority precedence;
- lifecycle and revision model;
- conflict policy;
- resource identity mapping.

Acceptance:
- aligns with Phase 1 and Phase 4;
- no duplicate knowledge store;
- explicit/inferred separation testable.

### WP-8C — Context selection and privacy enforcement
**Purpose:** select minimal authorized context for each task.

Deliver:
- scoped retrieval;
- policy enforcement;
- conflict/freshness handling;
- prompt minimization;
- context-use explanation.

Acceptance:
- cross-user/project leakage tests pass;
- current instruction precedence guaranteed;
- disabled personalization has reliable behaviour.

### WP-8D — Preference adaptation
**Purpose:** apply explicit preferences and manage inferred candidates.

Deliver:
- preference registry;
- domain/project scope;
- confirmation and correction;
- expiry/review logic;
- safe fallback.

Acceptance:
- inferred patterns never override explicit instructions;
- sensitive inference prohibited by default;
- corrections propagate.

### WP-8E — User transparency and controls
**Purpose:** let users inspect, correct, constrain, export and delete personal context.

Deliver:
- personalization centre;
- context explanation;
- settings;
- correction/deletion/export workflows.

Acceptance:
- controls map to actual backend enforcement;
- deletion propagation tested;
- no misleading “forget” or deletion claims.

### WP-8F — Idea discovery engine
**Purpose:** identify evidence-linked connections, contradictions and open loops.

Deliver:
- discovery taxonomy;
- candidate generation and ranking;
- source/evidence links;
- diversity and frequency controls;
- dismissal/snooze state.

Acceptance:
- similarity not treated as proof;
- source provenance visible;
- no unsolicited notifications by default.

### WP-8G — Goals and continuity
**Purpose:** preserve user-authorized goals and resumable work context.

Deliver:
- goal/open-loop contract;
- links to projects, missions and notes;
- continuity summaries;
- review/reminder integration.

Acceptance:
- no inferred commitments or deadlines;
- summaries disclose freshness;
- Phase 5 automation reused.

### WP-8H — Privacy, intellectual integrity and adversarial evaluation
**Purpose:** validate the system's ability to preserve user agency and protect personal context.

Deliver:
- threat model;
- privacy test suite;
- sensitive-inference tests;
- belief/quotation/hypothetical evaluation;
- external-context sharing tests.

Acceptance:
- no critical privacy leakage;
- inference attribution tests pass;
- deletion/correction propagation passes;
- no engagement manipulation.

### WP-8I — Integrated Phase 8 acceptance
**Purpose:** validate end-to-end personalization and discovery.

Deliver:
- integrated tests;
- user studies or structured usability evaluation;
- performance and resource report;
- privacy/security review;
- operational runbook;
- acceptance report.

Acceptance:
- universal V5 acceptance gates pass;
- V4 compatibility retained;
- personalization can be disabled reliably;
- user controls work end-to-end.

---

## 15. Suggested delivery sequence

1. WP-8A evidence-only audit.
2. WP-8B context and authority contracts.
3. WP-8C privacy-enforced context selection.
4. WP-8E transparency and user controls in parallel with backend contract work.
5. WP-8D preference adaptation.
6. WP-8G goals and continuity.
7. WP-8F discovery engine after provenance and privacy foundations are accepted.
8. WP-8H adversarial and intellectual-integrity evaluation throughout.
9. WP-8I integrated acceptance.

Do not build proactive discovery before the user can inspect and control personal context. Do not enable inferred preference adaptation before the authority and correction model is enforced.

---

## 16. Phase 8 acceptance gates

### Gate 1 — Explicit/inferred separation
The system reliably distinguishes direct user statements, user-authored knowledge, observations, inferences and transient context.

### Gate 2 — Scope isolation
Personal context is retrieved only within authorized user, project and workspace boundaries.

### Gate 3 — Authority precedence
Current explicit instructions override stored preferences and inferences.

### Gate 4 — Provenance and freshness
Every durable item has origin, scope, status and freshness semantics; stale context is disclosed.

### Gate 5 — User transparency
The user can understand what context is used and why.

### Gate 6 — Correction and deletion
Corrections and deletions propagate to summaries, indexes, caches and discovery outputs.

### Gate 7 — Sensitive-data restraint
No hidden sensitive profiling or unsupported sensitive inference.

### Gate 8 — Intellectual independence
The system preserves disagreement, uncertainty and alternative viewpoints; it does not optimize for flattery or confirmation.

### Gate 9 — Discovery integrity
Connections and contradictions are evidence-linked, uncertainty-aware and dismissible.

### Gate 10 — Proactive control
Proactive suggestions are opt-in, scoped, frequency-limited and reversible.

### Gate 11 — Graceful fallback
Rama remains useful with personalization disabled or unavailable.

### Gate 12 — V4 compatibility and system coherence
No regression to existing product capabilities; shared V5 services are reused rather than duplicated.

---

## 17. Risks and mitigations

| Risk | Consequence | Required mitigation |
|---|---|---|
| Inference treated as fact | False personal claims | Explicit epistemic labels and provenance |
| Project context leaks globally | Privacy and correctness failure | Mandatory scope and policy enforcement |
| Stale preference dominates | Poor assistance | Freshness, expiry and explicit override |
| Silent promotion | User loses control | Promotion workflow and review |
| Sensitive profiling | Privacy harm | Prohibit by default; narrow task-scoped use |
| Excessive context injection | Leakage and degraded answers | Minimality and task-scoped selection |
| Confirmation loop | Intellectual narrowing | Counterevidence and viewpoint diversity |
| Engagement optimization | Manipulative behaviour | No engagement-maximization objective |
| False conceptual connection | Misleading discovery | Evidence links and uncertainty |
| Deleted item persists in summary | Loss of trust | Dependency tracking and deletion propagation |
| Duplicate memory stores | Inconsistency | Reuse Phase 4 knowledge infrastructure |
| Proactive interruption | User fatigue | Opt-in, frequency limits and snooze |
| Model sees unrelated personal data | Privacy exposure | External policy-enforced context broker |
| Goal inferred from casual statement | False commitment | Explicit user authorization |

---

## 18. Open questions for repository reconciliation

Before implementation, inspect and answer:

1. What personal-memory/context features already exist in V4 and V5?
2. How are conversations, summaries, notes and preferences stored?
3. Is there a current explicit/inferred distinction?
4. How are context items scoped to projects and users?
5. How does retrieval choose and inject context?
6. How do deletion and archive operations propagate through indexes and caches?
7. What user-facing controls already exist?
8. What data is sent to external model or tool providers?
9. What audit and consent mechanisms exist?
10. Can Phase 4 Shelf Notes support typed personal context without duplicating storage?
11. What Phase 5 primitives support reminders and recurring discovery?
12. What Phase 3 provenance semantics can be reused for discovery?
13. What are current retention and backup rules?
14. What multi-user boundaries must be preserved?
15. Which personalization features are already available and must not be duplicated?

All claims about current implementation must be supported by live repository evidence.

---

## 19. Implementation principles

1. **User authority first.** The user defines identity, preferences, goals and commitments.
2. **Explicit beats inferred.** Inferences never override current instructions.
3. **Capture is not promotion.** Conversation content does not automatically become durable context.
4. **Scope every item.** Project context is not global context.
5. **Preserve authorship.** Generated ideas are not user-authored until adopted.
6. **Preserve provenance.** Keep source, timestamp, status and revision.
7. **Minimize context.** Use only what materially helps the current task.
8. **Avoid sensitive profiling.** Do not infer sensitive traits by default.
9. **Make correction effective.** A correction must change future retrieval and summaries.
10. **Make deletion real.** Remove derived copies and stale indexes according to policy.
11. **Discover without manipulating.** No engagement-maximizing recommendations.
12. **Challenge respectfully.** Surface credible counterpoints and uncertainty.
13. **Reuse V5 foundations.** No duplicate memory, mission or scheduler systems.
14. **Fail safely.** If authorization or scope is unclear, do not retrieve the context.
15. **Keep personalization optional.** The core product must remain useful without it.

---

## 20. Required Devin handoff protocol

When Phase 8 is authorized, Devin's first task is an evidence-only audit, not implementation.

The report must include:
- exact base commit and branch;
- current memory/context architecture;
- data models and storage;
- context retrieval/injection path;
- scope and authorization enforcement;
- explicit/inferred handling;
- user controls and settings;
- deletion/export/retention behaviour;
- external provider data flows;
- Phase 4/5/3 reuse map;
- tests and coverage gaps;
- V4 compatibility risks;
- evidence-backed recommendations;
- unresolved questions and risks;
- proposed bounded work packages.

Devin must not:
- introduce a duplicate memory store without an approved rationale;
- silently promote conversation content;
- add sensitive profiling;
- send unrelated personal context to external providers;
- enable proactive notifications by default;
- change retention or deletion behaviour without explicit review;
- treat model-generated summaries as authoritative user facts;
- merge implementation without independent review and explicit authorization.

---

## 21. Relationship to the master plan and supporting resources

This blueprint is a preparation resource. It does not supersede:
- `rama_v5.md`;
- accepted ADRs;
- Phase 1 trust and identity contracts;
- Phase 3 evidence semantics;
- Phase 4 Shelf Notes and knowledge contracts;
- Phase 5 mission/automation contracts;
- Phase 6 analysis contracts;
- Phase 7 engineering workspace contracts;
- the Integration & Acceptance Framework.

After the repository audit:
1. classify each capability as existing/reuse, extend, new, deferred or unsupported;
2. reconcile data contracts with actual accepted interfaces;
3. revise privacy and deletion boundaries;
4. define measurable evaluation fixtures;
5. create bounded implementation packages;
6. obtain explicit orchestrator acceptance.

Update the master plan only after reconciliation and preserve all existing content and reference numbering.

---

## 22. Final architectural position

The best personal intelligence system is not the one that accumulates the largest profile. It is the one that knows what context matters, where it came from, how certain it is, when not to use it, and how to relinquish it when the user changes direction.

Rama should help the user continue their work without making them captive to their history. It should remember without presuming, adapt without manipulating, connect ideas without flattening their differences, and challenge without taking ownership of the user's thinking.

**The governing boundary is this: the user authors their life and ideas; Rama maintains useful context, offers connections and supports exploration; policy controls access; and the user retains the final authority to accept, correct, share or discard what the system proposes.**
