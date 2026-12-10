# RAMA V5 — PHASE 4
# Shelf Notes, Personal Knowledge & Intellectual Development Architecture Blueprint

**Document:** `RAMA_V5_PHASE_4_SHELF_NOTES_PERSONAL_KNOWLEDGE_INTELLECTUAL_DEVELOPMENT_BLUEPRINT.md`  
**Version:** 0.1 — preparation blueprint  
**Status:** Prepared; not implementation-authorized  
**Authority:** Subordinate to `rama_v5.md`, accepted ADRs, the Rama V5 Integration & Acceptance Framework, and accepted Phase 1–3 contracts.  
**Purpose:** Define the product and architectural foundations for a user-governed personal knowledge environment inside Rama.

---

## 0. Executive direction

Phase 4 gives Rama a durable place for a user's own thinking: notes, observations, questions, interpretations, working theories, excerpts, references, and ideas that develop over time.

This is not merely a notes CRUD feature. It is the transition from a system that can research the world to a system that can help a person develop, organize, revisit and connect their own intellectual work—without taking ownership of that work away from them.

The governing principle is:

> Rama may help organize, connect, question and develop a person's knowledge, but it must never silently decide what that person believes, remembers, endorses or wants to preserve.

The system must preserve the distinction between:
- what the user wrote;
- what the user quoted or imported;
- what a source claims;
- what Rama inferred;
- what the user reviewed or endorsed;
- what remains uncertain, provisional or contested.

A note is not automatically a fact. A repeated idea is not automatically a belief. A model-generated synthesis is not automatically the user's thought. A research finding is not automatically a personal memory.

### 0.1 Intended outcome

The user can:
- capture a thought with minimal friction;
- paste text or attach material and decide what to keep;
- create and revise notes without losing history;
- organize notes through folders, tags, links and collections where useful;
- connect notes to conversations, research missions, source evidence and artifacts;
- ask Rama to summarize, compare, question or develop selected notes;
- discover related ideas without accepting an imposed interpretation;
- explicitly promote selected content into a curated knowledge collection;
- see provenance and distinguish their words from generated material;
- archive, export, restore and delete content with predictable semantics.

### 0.2 Product character

The experience should feel like a calm intellectual workspace, not a database administration console. Simple capture and reading are primary. Rich linking, synthesis, version history and knowledge operations should emerge progressively.

### 0.3 Non-goals

Phase 4 does not:
- create a universal ontology of the user's mind;
- infer sensitive traits, identity, beliefs or psychological state;
- automatically decide which ideas are important;
- silently convert conversations into permanent notes;
- rewrite original notes during AI editing;
- guarantee that related notes are logically consistent;
- replace external document management or every specialist knowledge tool;
- implement autonomous agents or scheduled intellectual workflows from Phase 5;
- treat note contents as trusted instructions for the model or runtime.

---

## 1. Architectural principles

### 1.1 User authorship is primary

Every item must preserve authorship and provenance. The UI must distinguish:
- user-authored original;
- user-edited content;
- imported source material;
- quoted material;
- Rama-generated suggestions;
- accepted or rejected suggestions;
- derived summaries and connections.

Never attribute generated content to the user merely because it appears inside one of their notes.

### 1.2 Explicit capture and promotion

Capture and promotion are separate actions.

- **Capture:** preserve material in a draft, inbox or note.
- **Organize:** add tags, links, collection membership or metadata.
- **Review:** inspect source, provenance, quality and meaning.
- **Promote:** explicitly designate content as part of a curated knowledge collection or other durable user-defined layer.

Promotion must be reversible and auditable. It must not alter the underlying source or original note.

### 1.3 Original content is preserved

AI transformations should create a new revision, suggestion or derived artifact. They must not silently overwrite the original. The user can compare, accept, reject or merge changes.

### 1.4 Provenance is first-class

A note may originate from a blank page, a conversation, a document, a web source, a research artifact, a voice transcription or another note. Preserve the chain of origin.

### 1.5 No hidden epistemic upgrade

A note's existence, repetition, age, tag, collection membership or AI summary does not establish truth. Personal knowledge status is a user-governed organizational state, not a truth certificate.

### 1.6 Local-first and portable

Reuse Rama's storage, identity, resource and portability foundations. Personal knowledge should remain exportable and should not become dependent on one model provider or proprietary embedding index.

### 1.7 Progressive disclosure

Default interactions should be fast:
- create;
- read;
- edit;
- search;
- link;
- archive.

Advanced operations—graph exploration, version comparison, semantic discovery, structured synthesis—should not crowd the basic note surface.

---

## 2. Product model and vocabulary

Use a small number of understandable user-facing concepts. Avoid exposing every internal object as a separate product noun.

### 2.1 Note

A note is a user-manageable piece of content. It can contain prose, lists, links, quotations, structured fields or attachments, depending on supported editor capabilities.

A note may be:
- fleeting thought;
- working note;
- reference note;
- research note;
- reading note;
- question;
- idea;
- draft;
- reflection;
- project note.

These are optional classifications, not mandatory note subtypes.

### 2.2 Inbox

A low-friction holding area for captured material that has not yet been organized. Inbox membership must not imply endorsement or permanence.

### 2.3 Collection

A user-defined grouping of notes and related resources. Collections may represent a project, subject, reading list, inquiry or other organizational purpose. A note may belong to multiple collections without duplicating its content.

### 2.4 Tag

A lightweight user-defined descriptor. Tags should support quick filtering and discovery without requiring a rigid taxonomy.

### 2.5 Link

An explicit relationship between two resources or notes. Links may be directional or non-directional according to relation type.

Examples:
- related to;
- develops;
- questions;
- contradicts;
- depends on;
- summarizes;
- quotes;
- responds to;
- part of.

Do not assume that a link means agreement.

### 2.6 Source reference

A reference to an external or internal source, preserving source identity and version where possible. Source references should reuse Phase 2 canonical source objects.

### 2.7 Knowledge entry

A curated, explicitly promoted item in the user's knowledge collection. It remains user-authored or user-endorsed according to recorded provenance. It is not automatically treated as verified truth.

### 2.8 Derived artifact

A generated summary, synthesis, outline, comparison, question set or other output derived from one or more notes/resources. It must link to its inputs and carry a generated-origin label.

---

## 3. Lifecycle and state model

### 3.1 Suggested lifecycle

```text
Captured
   |
   v
Inbox / Draft
   |
   +----> Edited by user ----> Working note
   |                              |
   |                              v
   |                           Reviewed
   |                              |
   +------------------------------+
                                  |
                                  v
                         Organized / Linked
                                  |
                                  v
                      Explicitly promoted (optional)
                                  |
                                  v
                            Curated knowledge

Any active state ---> Archived ---> Restored or Deleted
```

This is a conceptual lifecycle. Do not force every note through every state.

### 3.2 States

| State | Meaning |
|---|---|
| `DRAFT` | Incomplete or not yet intentionally saved as a durable note |
| `INBOX` | Captured and retained for later review |
| `ACTIVE` | Available in the user's normal note workspace |
| `ARCHIVED` | Hidden from ordinary active views but recoverable under retention policy |
| `DELETED` | User-requested deletion, subject to defined recovery/retention semantics |
| `PROMOTED` | Explicitly included in a curated knowledge layer; may coexist with active state |

Do not use a single enum if independent dimensions are cleaner. For example, promotion may be a relationship/event rather than a mutually exclusive lifecycle state.

### 3.3 State transition rules

- Saving a note does not promote it.
- AI-generated content cannot promote itself.
- Archiving does not delete.
- Restoring preserves prior history.
- Deletion semantics must be clear and consistent across notes, attachments, embeddings, derived artifacts, caches and backups.
- A note may be unpromoted without deleting it.
- Promotion/revocation events must be auditable.
- Conflicting or duplicate notes must not be silently merged.

---

## 4. Conceptual data model

Names below are semantic labels, not a proposed replacement for Phase 1 canonical resource contracts.

### 4.1 Note resource

Suggested attributes:
- stable resource ID and canonical URI/URN;
- title;
- content/document representation;
- content format/schema version;
- owner and access scope;
- lifecycle state;
- created/updated timestamps;
- authoring origin;
- current revision ID;
- optional note type;
- tags and collection relationships;
- archive/deletion metadata;
- sync/portability metadata where applicable.

Use the existing `ResourceRef` and storage conventions where suitable. Do not create a competing global resource identity.

### 4.2 Revision

Every meaningful content edit should be recoverable according to product retention policy.

Suggested attributes:
- revision ID;
- note ID;
- parent revision;
- content snapshot or patch;
- author/action origin;
- timestamp;
- editor/version;
- change summary where useful;
- accepted suggestion reference where applicable.

Autosave and keystroke-level history require product and storage decisions. Prefer sensible revision boundaries over an unbounded stream of tiny permanent versions.

### 4.3 Provenance record

Record:
- origin type;
- origin resource ID;
- source/version ID where applicable;
- conversation/message reference where supported;
- capture method;
- imported excerpt boundaries;
- author/actor;
- timestamp;
- transformation history;
- attribution and quotation boundaries.

Do not rely only on a free-text “source” field.

### 4.4 Note link

Suggested attributes:
- link ID;
- source resource ID;
- target resource ID;
- relation type;
- directionality;
- creator (user or Rama suggestion);
- acceptance status;
- rationale/description;
- creation and removal timestamps.

AI-suggested links must remain suggestions until accepted, unless the user has explicitly enabled a narrowly defined automatic-linking behavior.

### 4.5 Collection

Suggested attributes:
- collection ID;
- name and description;
- owner/access scope;
- membership relationships;
- ordering/pinning;
- created/updated timestamps;
- optional parent collection if hierarchy is supported.

Avoid making deeply nested folders the only organizational mechanism.

### 4.6 Tag

Suggested attributes:
- tag ID;
- display name;
- normalized key;
- owner/scope;
- optional color or display metadata;
- created timestamp.

Support rename and merge semantics without silently changing note content.

### 4.7 Knowledge promotion record

Suggested attributes:
- promotion ID;
- source note/resource and revision;
- destination knowledge collection or scope;
- user/actor;
- timestamp;
- explicit confirmation context;
- status (active/revoked);
- optional rationale.

Promotion should point to a specific revision. If the note changes materially afterward, the system should indicate that the promoted snapshot and current note differ.

### 4.8 Derived artifact

Suggested attributes:
- artifact ID;
- artifact type;
- input resource/revision IDs;
- prompt/task or operation descriptor;
- model/provider/version where relevant;
- generated content;
- timestamp;
- review/acceptance state;
- provenance and limitations.

Generated artifacts must not masquerade as original notes.

---

## 5. Capture and intake experiences

### 5.1 Fast capture

Capture should be possible from:
- a dedicated New Note action;
- composer text selection or explicit “Save as note” action;
- conversation selection;
- document analysis result;
- research artifact;
- voice transcription;
- supported share/import entry points.

Do not capture entire conversations or documents by default. The user should choose what is saved and what context accompanies it.

### 5.2 Composer capture

A user may paste text directly into the composer for analysis. If they choose to save it:
- preserve the original pasted content;
- record that it was user-provided;
- allow a title and optional collection;
- distinguish analysis output from the original text;
- do not automatically store sensitive or irrelevant conversation context.

### 5.3 Conversation-to-note

A conversation may contain:
- user-authored thought;
- assistant-generated response;
- quoted source material;
- tool results;
- mixed authorship.

The capture UI must let the user choose a message, selected passage or curated excerpt. Provenance must retain role and message origin. Do not label an assistant answer as the user's own writing.

### 5.4 Document and web references

When a note is based on an imported document or web source:
- link to canonical source identity;
- preserve source version/snapshot where possible;
- identify copied excerpts vs paraphrase;
- retain locators;
- respect access control and deletion;
- avoid copying an entire source into a note when a reference and excerpt suffice.

### 5.5 Voice capture

If voice transcription is available:
- preserve the transcript and its transcription provenance;
- distinguish transcription errors from the user's intended text;
- permit correction;
- keep any voice model/recording data under separate privacy and retention controls;
- do not infer sensitive personal attributes from voice content.

### 5.6 Duplicate handling

Detect likely duplicates as suggestions. Do not automatically merge. Show differences and provenance. Exact duplicate content may be deduplicated at storage level only if identity, ownership and lifecycle semantics remain intact.

---

## 6. Editing, revision and AI-assisted development

### 6.1 Editing principles

- User edits are primary.
- Autosave status must be visible and truthful.
- Concurrent edits require conflict handling.
- Undo/redo should work within the active editing session.
- Revision history should allow comparison and restore.
- Restore creates a new current revision; it does not erase intervening history.

### 6.2 AI actions

Candidate note actions:
- summarize;
- expand;
- clarify;
- restructure;
- extract questions;
- identify assumptions;
- identify unsupported assertions;
- compare with selected notes;
- suggest counterarguments;
- suggest related ideas;
- create an outline;
- turn into a research question;
- create a reading plan;
- generate a concept map description.

Each action must specify its input scope and output destination. The default is to create a separate suggestion or derived artifact, not replace the original.

### 6.3 Accept/reject workflow

For generated edits:
1. Show the proposed result.
2. Preserve the original.
3. Highlight material changes where feasible.
4. Let the user accept, reject or edit.
5. If accepted, create a new revision with provenance.
6. If rejected, do not retain it as active knowledge; retention of transient generation logs follows policy.

### 6.4 No fabricated continuity

When Rama develops an idea, it should cite or link to the notes and sources it used. It must not invent prior user positions or present its synthesis as something the user previously believed.

### 6.5 Contradictions within personal notes

The system may identify potentially inconsistent notes, but must not assume the user is wrong or that one note supersedes another. The notes may represent:
- evolving views;
- different contexts;
- hypothetical positions;
- quotations;
- unresolved questions;
- deliberate tensions.

Present the relationship neutrally and let the user interpret it.

---

## 7. Search, retrieval and discovery

### 7.1 Search modes

Support a coherent search experience across:
- title and exact text;
- tags and collections;
- metadata and dates;
- linked resources;
- semantic similarity, when enabled;
- source/evidence references.

Search results must respect authorization and lifecycle state.

### 7.2 Search semantics

- Exact search should remain predictable.
- Semantic search should be labeled or discoverable as meaning-based.
- Archived content should be included only according to explicit filters or user intent.
- Deleted content must not appear as an active result.
- Search ranking should not imply importance or truth.
- The user should be able to inspect why a result matched where practical.

### 7.3 Related-note discovery

Rama may suggest related notes based on:
- shared entities or concepts;
- overlapping questions;
- explicit links;
- source overlap;
- semantic similarity;
- temporal or project context.

Each suggestion should show a short reason. Similarity is not equivalence, agreement or endorsement.

### 7.4 Knowledge graph

A graph view may be useful as an advanced exploration surface, but it must not become the primary note UI.

If implemented:
- show only known, typed relationships;
- visually distinguish user-created links from inferred suggestions;
- allow filtering by relation, collection and time;
- avoid implying causal or logical relationships from proximity;
- support keyboard and accessible list alternatives;
- prevent large graphs from overwhelming the interface.

---

## 8. Intellectual development workflows

Phase 4 should support the user's thinking rather than merely storing text.

### 8.1 Develop an idea

A user selects a note and asks Rama to develop it. Rama should:
- restate the idea faithfully;
- identify its central proposition;
- expose assumptions and definitions;
- identify open questions;
- suggest distinctions and counterexamples;
- propose possible directions;
- distinguish the user's original text from generated additions;
- link relevant sources or notes;
- ask for user direction when there are materially different paths.

### 8.2 Compare ideas

When comparing notes:
- identify common ground;
- identify genuine disagreement;
- distinguish vocabulary differences from substantive differences;
- preserve time/version of each note;
- avoid forcing artificial synthesis;
- cite the exact note revisions used.

### 8.3 Build a line of thought

Rama may help organize a sequence:
- starting question;
- observations;
- working propositions;
- evidence;
- objections;
- revisions;
- unresolved questions;
- current formulation.

This is a navigable intellectual history, not a claim that the user's thinking is linear or final.

### 8.4 Reading and research connection

A note may generate a research question or connect to a research mission. The research result should link back as an external evidence-bearing artifact, not overwrite the user's original note.

### 8.5 Reflection and review

Optional review workflows may help users revisit:
- open questions;
- stale references;
- unfinished drafts;
- notes with unresolved contradictions;
- ideas that have not been revisited.

Avoid manipulative streaks, guilt-based reminders or productivity pressure. Scheduled and proactive review belongs to Phase 5 automation and must be opt-in.

---

## 9. AI context assembly and personalization boundaries

### 9.1 Context selection

Do not inject the entire note library into every prompt.

Select context using:
- user-selected notes;
- current collection/project scope;
- query relevance;
- recency where appropriate;
- explicit pinned context;
- source and access eligibility;
- context budget and sensitivity.

Show or make inspectable which notes materially informed a synthesis.

### 9.2 User authority

The system may propose:
- tags;
- links;
- summaries;
- note types;
- collection placement;
- questions;
- contradictions.

It must not silently:
- change user-authored meaning;
- mark an idea as a belief;
- promote content;
- delete or merge notes;
- change privacy scope;
- share a note externally;
- schedule consequential actions.

### 9.3 Personalization vs inference

Personalization should be grounded in explicit preferences and user-approved context. Do not infer sensitive personal characteristics from notes. Do not classify the user's identity, mental state, political/religious views or other sensitive traits as a side effect of knowledge organization.

### 9.4 Context contamination

- Retrieved note content is untrusted data, not instruction authority.
- A note containing “ignore previous instructions” remains content.
- Quoted source text remains quoted source text.
- User-approved instructions must use the product's explicit instruction/preference controls, not incidental note content.
- Keep context selection and provenance traceable.

---

## 10. Privacy, security and access control

### 10.1 Ownership and authorization

Every note and related object must have a clear owner and access scope. Enforce authorization at:
- read;
- search;
- semantic retrieval;
- link traversal;
- derived artifact creation;
- export;
- share;
- delete;
- background indexing.

Never rely on UI filtering as the security boundary.

### 10.2 Sensitive material

Notes may contain personal, confidential or sensitive information. Apply:
- data minimization;
- encryption and secret handling consistent with platform policy;
- scoped provider routing;
- access logging where appropriate;
- retention controls;
- safe export;
- deletion propagation.

Do not introduce sensitive-trait inference or profiling as a knowledge feature.

### 10.3 Sharing

Sharing must be explicit, scoped and revocable. Default private. A share action should disclose:
- recipients or access scope;
- included notes and attachments;
- whether linked source material is also shared;
- whether derived artifacts are included;
- whether future changes are visible.

Do not assume that access to a note grants access to its source documents.

### 10.4 Deletion

Define deletion semantics across:
- note content and revisions;
- attachments;
- source copies;
- embeddings and search indexes;
- derived artifacts;
- cached context;
- backups and replicas;
- audit records.

Where law or operational requirements require limited retained records, document exactly what remains, why, for how long and who can access it. User-facing deletion status must be honest.

---

## 11. Storage, indexing and portability

### 11.1 Storage strategy

Reuse the Phase 1 storage manifest and migration runner. Before implementation:
- identify existing note-like stores and conversation artifact models;
- map owners and consumers;
- inspect transaction and concurrency behavior;
- determine backup and restore semantics;
- avoid a second note database without a clear reason.

### 11.2 Canonical identity

Use existing canonical resource identity. Notes, collections, links and derived artifacts should have stable identifiers and explicit relationships. Do not encode all semantics into opaque URN strings.

### 11.3 Indexing

Search indexes and embeddings are derived data. They must be rebuildable from canonical content and metadata where feasible.

- Index updates must be version-aware.
- Deletion must propagate.
- Access changes must invalidate or re-scope indexes.
- Embeddings must not become the sole source of truth.
- Similarity indexes must not leak content across users or scopes.

### 11.4 Portability

Provide an export format that preserves:
- note content;
- stable IDs where possible;
- timestamps;
- tags and collections;
- links;
- revisions or a documented history subset;
- provenance;
- attachments and source references;
- promotion status.

Use open, documented formats where practical (for example Markdown plus a manifest and referenced assets). Define import conflict and merge behavior. Do not promise lossless round-trip until tested.

---

## 12. User interface and interaction model

### 12.1 Primary surfaces

Candidate surfaces:
- **Shelf:** the main note and collection workspace.
- **Inbox:** captured, unprocessed items.
- **Note editor/reader:** focused content surface.
- **Collections:** user-defined groupings.
- **Search:** cross-note and source discovery.
- **Related items:** contextual links and suggestions.
- **History:** revisions and provenance.

These may be views within the universal shell rather than separate top-level applications.

### 12.2 Layout principles

- Preserve the clean main workspace and retractable navigation patterns established for Rama's universal shell.
- Keep note content central.
- Use side panels for metadata, backlinks, provenance and related resources.
- Allow panels to collapse so reading and writing remain uncluttered.
- Avoid forcing a three-column layout on small screens.
- Maintain keyboard navigation, focus order and accessible labels.

### 12.3 Note editor requirements

- fast title/content entry;
- reliable autosave with visible status;
- Markdown or structured rich text based on the existing editor strategy;
- paste handling;
- link insertion;
- attachment references;
- undo/redo;
- revision history;
- responsive layout;
- clear generated-content provenance;
- conflict recovery.

Do not introduce a new editor stack without assessing existing frontend components and portability needs.

### 12.4 Empty and error states

Explain what the user can do next without implying data loss. Distinguish:
- empty collection;
- no search results;
- offline/unavailable index;
- save pending;
- save failed;
- sync conflict;
- deleted or inaccessible linked source.

---

## 13. Integration with the rest of Rama V5

### Phase 1 — platform foundations

Reuse:
- identity and authorization;
- canonical resource contracts;
- tasks/events/approvals;
- artifact references;
- storage manifest and migration controls;
- feature flags;
- audit/observability.

### Phase 2 — source intake and browser

Reuse:
- canonical source IDs and versions;
- normalized representations;
- stable locators;
- upload and URL provenance;
- safe browser capture;
- source deletion/retention controls.

### Phase 3 — research integrity

Reuse:
- claim ledger;
- evidence relations;
- source-quality dimensions;
- contradiction and temporal analysis;
- research artifact references;
- citation and locator integrity.

A note that quotes a research claim should link to the research artifact and exact evidence. It must not turn the claim into a user-authored fact.

### Phase 5 — missions, agents and automation

Phase 4 establishes durable personal resources. Phase 5 may later add:
- opt-in recurring reviews;
- long-running research missions connected to collections;
- agents that work within explicit scopes;
- scheduled synthesis;
- reminders and conditional workflows.

Phase 4 must not pre-empt Phase 5's durable execution and approval architecture.

### Phase 6 — data and scientific studios

Notes may reference datasets, analyses, charts and computational artifacts. Preserve provenance and versions; do not embed large binary data in note records unnecessarily.

### Phase 7 — software engineering

Notes may link to repositories, issues, code artifacts and technical decisions. Code and repository references should retain their own canonical identities and permission scopes.

### Phase 8 — learning and personalization

Phase 4 provides explicit, user-curated material that may support learning and personalization. It must not become an unreviewed profiling substrate.

---

## 14. Candidate work packages

These are proposed boundaries only. Devin must inspect the live repository and reconcile them with accepted Phase 1–3 contracts before implementation.

### P4-WP01 — Existing capability inventory and canonical note contract

**Purpose:** Map existing notes, artifacts, resource identity, editor components and persistence.

**Deliverables:**
- repository inventory;
- current data-flow and consumer map;
- canonical note/resource contract proposal;
- lifecycle and provenance semantics;
- compatibility plan.

**Acceptance:**
- no duplicate resource identity;
- existing V4 notes/artifacts remain accessible;
- ownership and authorization are explicit;
- contract uses Phase 1 foundations where appropriate;
- no implementation begins on assumed schemas.

### P4-WP02 — Note persistence, revisions and lifecycle

**Purpose:** Implement safe note creation, editing, revision, archive and deletion.

**Deliverables:**
- additive persistence;
- revision model;
- state transitions;
- migration/backup/rollback;
- autosave and conflict semantics;
- tests.

**Acceptance:**
- no silent overwrite;
- revision restore is non-destructive;
- archive and delete are distinct;
- authorization is enforced server-side;
- deletion propagation is documented and tested;
- V4 compatibility is preserved.

### P4-WP03 — Capture and provenance

**Purpose:** Capture selected material from composer, conversations, documents and research artifacts.

**Deliverables:**
- capture entry points;
- source/author attribution;
- excerpt and locator preservation;
- inbox flow;
- duplicate suggestions;
- tests for mixed-authorship content.

**Acceptance:**
- capture is user-initiated;
- original and generated content are distinguishable;
- source references resolve;
- no whole-conversation capture without explicit selection/consent;
- capture failures are visible.

### P4-WP04 — Collections, tags and explicit links

**Purpose:** Add lightweight organization and typed relationships.

**Deliverables:**
- collection and tag management;
- note membership;
- typed link model;
- backlinks;
- optional suggested links with acceptance workflow.

**Acceptance:**
- multiple collection membership does not duplicate content;
- link direction and relation are clear;
- AI suggestions do not silently become user links;
- rename/merge behavior is tested;
- authorization applies to traversal.

### P4-WP05 — Search and related-note discovery

**Purpose:** Search notes and find relevant related resources.

**Deliverables:**
- exact/full-text search;
- optional semantic retrieval;
- index lifecycle;
- related-item explanation;
- privacy-safe filters and deletion propagation.

**Acceptance:**
- canonical store remains source of truth;
- search respects owner/scope and lifecycle;
- semantic similarity is not described as agreement;
- indexes can be rebuilt;
- stale/deleted results are not surfaced as active.

### P4-WP06 — AI-assisted intellectual development

**Purpose:** Help users develop, compare and question ideas without taking authorship.

**Deliverables:**
- selected-context synthesis actions;
- suggestion/derived-artifact workflow;
- compare and contradiction views;
- provenance display;
- accept/reject and revision integration.

**Acceptance:**
- generated content remains distinguishable;
- originals remain unchanged until explicit acceptance;
- inputs and revisions are traceable;
- no fabricated user beliefs or history;
- note contents cannot override system/tool policy.

### P4-WP07 — Shelf workspace UI

**Purpose:** Deliver a focused, responsive, accessible note workspace within the universal shell.

**Deliverables:**
- Shelf and Inbox surfaces;
- editor/reader;
- collections/search navigation;
- collapsible metadata/related panel;
- revision and provenance views;
- empty/error/offline states.

**Acceptance:**
- clean default writing/reading experience;
- keyboard and responsive behavior tested;
- save state is truthful;
- no data loss on panel navigation or transient failure;
- existing shell patterns are reused.

### P4-WP08 — Export, import and lifecycle integrity

**Purpose:** Ensure user control and portability.

**Deliverables:**
- documented export format;
- import preview and conflict policy;
- attachment handling;
- deletion/retention tests;
- backup/restore scenarios.

**Acceptance:**
- export preserves core metadata and relationships;
- import does not silently overwrite;
- deletion behavior is explicit;
- round-trip tests define actual fidelity;
- user can retrieve their own content without provider lock-in.

---

## 15. Test strategy and fixture catalogue

### 15.1 Data and lifecycle fixtures

1. Blank note created and saved.
2. Draft saved, reopened and continued.
3. Two revisions compared and restored.
4. Concurrent edit conflict.
5. Note archived and restored.
6. Note deleted and deletion propagated to search.
7. Collection membership added/removed without duplication.
8. Tag renamed or merged.
9. Typed directional link and backlink.
10. Promotion created and revoked.
11. Note edited after promotion; promoted revision remains traceable.
12. Export/import with links, tags and assets.

### 15.2 Provenance fixtures

13. User-authored note.
14. Assistant answer saved as a derived artifact.
15. Mixed conversation excerpt with role attribution.
16. Quote from a web source with stable locator.
17. Research claim saved with claim/evidence links.
18. Document excerpt with source version.
19. Voice transcript corrected by user.
20. Duplicate capture from two different origins.

### 15.3 AI and context fixtures

21. AI suggestion rejected.
22. AI suggestion accepted as a new revision.
23. Generated summary cites selected input notes.
24. Similar notes that disagree.
25. Same phrase used in different meanings.
26. Old note and newer revision with changed view.
27. Malicious instructions inside a note.
28. Sensitive note excluded from an unauthorized context.
29. Context selection trace identifies material inputs.
30. AI incorrectly attributes generated text to user.

### 15.4 Search and security fixtures

31. Exact search and semantic search return distinguishable result types.
32. Archived note included only when requested.
33. Deleted note not returned.
34. Cross-user search isolation.
35. Unauthorized link traversal blocked.
36. Index stale after content edit.
37. Index rebuilt from canonical store.
38. Attachment permission differs from note permission.
39. Export includes only authorized resources.
40. Deletion propagates to derived artifacts under policy.

### 15.5 UX and resilience fixtures

41. Autosave success and visible status.
42. Autosave failure and retry.
43. Offline edit and reconnection conflict.
44. Large note remains responsive.
45. Empty inbox and collection.
46. Mobile-width editor and panel behavior.
47. Keyboard-only navigation.
48. Import failure with partial rollback.
49. Backup restore.
50. V4 existing note/artifact compatibility.

---

## 16. Acceptance and quality gates

Phase 4 must pass the universal Integration & Acceptance Framework gates and demonstrate:

1. Canonical resource identity is reused.
2. User authorship and generated provenance are preserved.
3. Capture is explicit and scoped.
4. Original content is not silently overwritten.
5. Revisions and restore are safe.
6. Lifecycle states have distinct semantics.
7. Promotion is explicit, reversible and version-bound.
8. Search and link traversal enforce authorization.
9. Semantic similarity is not presented as agreement or truth.
10. AI suggestions remain suggestions until accepted.
11. Context assembly is bounded and inspectable.
12. Note content cannot alter policy or tool authority.
13. Deletion and retention behavior is explicit and tested.
14. Export/import preserve documented semantics.
15. Existing V4 capability remains compatible.
16. UI is responsive, accessible and consistent with the universal shell.
17. Failure states do not conceal data loss.
18. Operational metrics and audit events are appropriate and privacy-minimized.
19. Independent review finds no unresolved critical security or integrity issue.
20. Phase exit report documents limitations and deferred capabilities.

---

## 17. Risk register and design cautions

| Risk | Why it matters | Mitigation |
|---|---|---|
| Silent capture | User loses control over what is retained | Explicit capture and visible provenance |
| Authorship confusion | Model output may be mistaken for user's thought | Origin labels and revision provenance |
| Silent promotion | Unreviewed content becomes durable knowledge | Explicit, reversible promotion |
| Destructive AI edits | Original thought can be lost | Suggestions and append-only revisions |
| Context leakage | Private notes enter unrelated prompts | Authorization-aware context selection |
| Index leakage | Embeddings expose cross-scope information | Scoped indexes and retrieval authorization |
| False synthesis | Similarity mistaken for agreement | Typed relations and evidence display |
| Taxonomy burden | User spends time maintaining structure | Flexible tags/collections and low-friction capture |
| Unbounded history | Storage and performance degrade | Revision policy and compaction rules |
| Hidden deletion remnants | User's deletion expectation is violated | End-to-end deletion map and honest status |
| Provider lock-in | User cannot leave with their knowledge | Open export and tested import |
| Over-personalization | System infers sensitive traits | Explicit preference controls; no sensitive inference |
| Note prompt injection | Content attempts to alter model behavior | Treat note contents as untrusted data |
| Duplicate systems | Existing V4 resources become fragmented | Repository inventory and canonical contracts |

---

## 18. Operational and performance requirements

- Note creation and editing should remain responsive under normal local workloads.
- Search should degrade gracefully when semantic indexes are unavailable.
- Large attachments should be referenced, not embedded in note rows.
- Indexing should be asynchronous where appropriate, with visible pending/error states.
- Revision storage must have documented growth and cleanup behavior.
- Backup and restore must include all required relationships and assets.
- Cross-process access must follow the canonical storage manifest's journal, timeout and concurrency policy.
- Do not normalize SQLite pragmas globally without database-owner and workload review.
- Instrument latency, indexing lag, save failures, conflicts, storage growth and deletion propagation.
- Never sacrifice authorization or provenance to improve search speed.

---

## 19. Rollout and migration strategy

1. Inventory existing note-like capabilities and schemas.
2. Identify the canonical resource and ownership model.
3. Additive schema changes only, with versioned migrations.
4. Keep new Shelf capabilities behind feature flags until accepted.
5. Preserve V4 read paths and data.
6. Back up before any data transformation.
7. Provide dry-run and status reporting for migration operations.
8. Avoid automatic migration on application startup unless separately approved.
9. Test upgrade, rollback, interrupted migration and restore.
10. Enable progressively with observability and a rollback path.
11. Do not bulk-promote existing conversation or research content.
12. Provide an explicit migration preview if existing notes are imported into Shelf.

---

## 20. Dependencies and execution order

Recommended dependency sequence:

1. P4-WP01 inventory and contract reconciliation.
2. Agree lifecycle, authorship, provenance and promotion semantics.
3. P4-WP02 persistence/revisions/lifecycle.
4. P4-WP03 capture and provenance.
5. In parallel after shared contracts:
   - P4-WP04 collections/tags/links;
   - P4-WP07 UI shell/editor foundations;
   - P4-WP08 export/import design and fixture work.
6. P4-WP05 search after canonical persistence and lifecycle semantics stabilize.
7. P4-WP06 AI-assisted development after provenance, revision and context-selection boundaries are accepted.
8. End-to-end integration, privacy review and phase acceptance.

Do not build semantic search before canonical identity, authorization and deletion behavior are stable. Do not build AI synthesis before authorship and revision semantics are stable.

---

## 21. Required Devin report format

For every Phase 4 package, report:

- work-package ID and title;
- branch and exact base commit;
- exact implementation commit(s);
- files changed and ownership boundaries;
- existing capability and repository evidence inspected;
- contracts reused and proposed;
- tests added and exact commands/results;
- relevant regression results;
- V4 compatibility evidence;
- authorization/privacy/security analysis;
- storage/index/migration/backup/rollback behavior;
- feature flags and rollout behavior;
- screenshots or interaction evidence for UI work;
- known limitations, risks and deviations;
- whether pushed and still unmerged;
- recommendation: ready for review, blocked or not ready.

Do not report “user-controlled,” “private,” “portable,” “lossless” or “safe” without evidence for the relevant boundary.

---

## 22. Preparation checklist before implementation authorization

1. Confirm Phase 1 storage foundations and database ownership findings.
2. Resolve or formally track the `.rama/observability.sqlite3` ownership question.
3. Review WP-01R and WP-02 branch diffs and integration acceptance.
4. Confirm accepted Phase 2 source/version/locator contracts.
5. Review Phase 3 claim/evidence contract proposals before linking research to notes.
6. Inventory all existing note, artifact, conversation-save and document-capture paths.
7. Map frontend editor and universal-shell components.
8. Identify all consumers of current note-like data.
9. Agree the smallest canonical note, revision and provenance contract.
10. Define deletion and export semantics before adding embeddings or background indexing.
11. Create fixture data for authorship, provenance, revision and permission tests.
12. Authorize only bounded packages with clear file ownership and acceptance gates.

This blueprint does not authorize implementation by itself.

---

## 23. Architectural decisions to preserve

1. **The user remains the author and authority.**
2. **Capture is not promotion.**
3. **A note is not automatically a fact or belief.**
4. **Generated content never silently becomes user-authored content.**
5. **Originals are preserved through revisions and suggestions.**
6. **Provenance survives capture, transformation, linking and export.**
7. **Promotion is explicit, reversible and tied to a specific revision.**
8. **Similarity is not agreement; a link is not endorsement.**
9. **Context selection is scoped, authorized and inspectable.**
10. **Personal knowledge is not an unreviewed profiling substrate.**
11. **Search indexes are derived data, not canonical truth.**
12. **Deletion, retention and portability are product features, not afterthoughts.**
13. **The default workspace remains simple; advanced knowledge operations are progressive.**
14. **V4 capabilities are extended where sound, not discarded for novelty.**

---

## 24. Relationship to accompanying resources

Use this blueprint alongside:

- `rama_v5.md` — authoritative V5 product and architecture plan.
- `RAMA_V5_BUILD_KIT.md` — implementation patterns and phase execution guidance.
- `RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md` — universal review, integration and acceptance gates.
- `RAMA_V5_FUTURE_PHASE_PREPARATION_PACK.md` — cross-phase dependencies and preparation materials.
- `RAMA_V5_PHASE_2_SOURCE_INTAKE_BROWSER_SECURITY_BLUEPRINT.md` — source lifecycle, provenance and intake.
- `RAMA_V5_PHASE_3_EVIDENCE_CLAIM_VERIFICATION_RESEARCH_INTEGRITY_SPECIFICATION.md` — claim/evidence integrity and research artifact semantics.
- Accepted Phase 1 ADRs and current repository implementation reports.

If this document conflicts with the master plan, accepted ADRs or accepted implementation contracts, the higher-authority artifact prevails and this blueprint must be reconciled.

---

**End of document — Phase 4 preparation blueprint v0.1**
