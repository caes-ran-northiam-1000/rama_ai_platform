# Rama V5 Completion Monolith — Step 2

## Complete the understand, research, and knowledge journeys

**Depends on:** Step 1 accepted.  
**Product authority:** [`../../RAMA_V5_COMPLETED_PROPOSAL.md`](../../RAMA_V5_COMPLETED_PROPOSAL.md), §§2.2–2.8, 3.1–3.8, 4.5–4.10, 5.2–5.4, 6 and 8.  
**Step 1 contract:** [`step_1.md`](step_1.md).

## Mission

Make Rama reliably turn questions and information into source-grounded understanding and user-controlled knowledge. Complete the connected journey across Chat, Sources, Library, Research, citations/evidence, and Shelf. A user must be able to see what context was used, where claims came from, what remains uncertain, and what was actually saved.

## Work packages

### 1. Chat as the universal thinking surface

- Complete conversation list/open/deep-link/refresh, streaming, stop/cancel, retry, edit/regenerate, attachment, persistence, and failure-reconciliation behavior.
- Support explicit selection of authorized personal, project, collection, source, and mission context. Show the effective scope and let the user remove or change it.
- Use the single canonical rich-content protocol for Markdown, code, tables, math, charts, diagrams, citations, previews, and typed blocks. Partial streams and failures must be distinguishable from completed answers.
- Keep suggestions, source-grounded statements, persisted decisions, saved knowledge, and executed actions visibly distinct. Do not turn a conversation into trusted memory automatically.
- Verify that provider fallback preserves policy and user-visible attribution; no saved-answer fallback may masquerade as newly generated, verified, or source-supported output.

### 2. Secure Sources and Library lifecycle

- Complete URL, local-file, and approved media intake with type/size validation, safe parsing, provenance, source identity, snapshots/versions, indexing state, retries, reprocessing, deletion, and clear partial/unsupported-format states.
- Audit every network acquisition call site. Enforce DNS/address validation, redirect revalidation and peer binding, response/byte/time limits, content-type checks, and safe failure behavior consistently. A bounded HTTP fetcher must not be presented as a browser engine.
- Make Library collections and documents searchable and filterable under query-time authorization. Provide preview, metadata, source identity, processing history, version/snapshot details, export/delete, and links back to source, project, report, and evidence.
- Close the upload-to-source-to-index-to-search path. Do not maintain two competing ingestion or indexing lifecycles; adapt the canonical backend/index/jobs.
- Prove that cross-user and cross-project search cannot leak results, citations, previews, snippets, document metadata, or cached responses.

### 3. Defensible Research

- Complete research question, purpose, scope, period/geography, allowed sources/collections, exclusions, requested depth, and deliverable format before execution. Persist the approved scope and make it editable through an auditable revision.
- Run research as a durable mission with plan, progress, discovered sources, actually-used sources, passages, citations, claims, contradictions, failed steps, limitations, and follow-up.
- Connect each material claim to evidence with explicit support/contradiction/insufficient relationships. Distinguish link resolution, passage existence, relevance, support, independence, and corroboration.
- Keep AnswerVerifier advisory. It may flag missing/weak/contradictory support; it cannot silently rewrite, certify, accept, or promote claims. Preserve model disagreement and unresolved evidence.
- Produce readable standalone reports with report lineage, citations, source links, rerun/follow-up controls, and an honest incomplete/uncertain state.

### 4. Governed Shelf and personal context

- Complete note/knowledge create, read, edit, revisions, tags/collections, search, provenance, links, review, dispute/reject, supersede, explicit promotion, export, correction, and deletion.
- Make optimistic concurrency and stale-write recovery understandable. Preserve an auditable history without exposing private content through operational logs.
- Keep provisional generated content separate from accepted personal knowledge. Provide controls to inspect, pause, correct, export, and delete personal context; enforce user/project boundaries at retrieval time.
- Make a saved item explain its source and origin. Do not use feedback marked as rejected or otherwise ineligible as answer evidence.

### 5. Connect knowledge to work

- Add coherent cross-links between answers, sources, documents, collections, claims, research reports, notes, projects, and artifacts using Step 1 resource contracts.
- Provide query-time retrieval filters for user, tenant, project, collection, and explicit session scope. Display enough provenance to explain why an item influenced an answer.
- Ensure search, citations, previews, exports, and saved notes obey the same authorization and deletion policy.

## Step 2 completion gate

- A user can ask a question, select authorized context, receive a streamed answer, inspect evidence, open the cited source/passage, save a provisional note, review/promote it explicitly, and return to it later.
- A user can register a source, follow parsing/indexing to a terminal state, find it in Library, run a scoped research mission, inspect claim-level support and uncertainty, and reopen the report.
- Stop, retry, timeout, partial parse, empty results, unsupported media, stale writes, revoked access, and cross-principal attempts all produce honest outcomes with safe recovery behavior.
- Focused/integration/browser journeys prove the UI → API → authorization → persistence → execution → rendered result path on one exact SHA. Include negative authorization tests, injection/adversarial fixtures, and citation/evidence integrity checks.
- Update each affected matrix row and name the still-gated modalities/connectors separately. Do not describe a report, verifier, or saved note as more certain or durable than the evidence supports.

## Required handoff

Deliver the source lifecycle map, research journey/evidence bundle, knowledge promotion rules, authorization-negative results, browser evidence for the end-to-end journeys, updated matrix rows, and exact SHA. Step 3 may use these canonical resources but must not introduce shadow source, research, citation, or memory stores.

## Coverage contract (added 2026-11-29)

This step owns: Proposal §§2.2–2.8 (Home/Chat/Projects/Sources/Library/Research/Shelf), 3.1–3.8, 4.5–4.10 (content protocol, intake, retrieval, claims/evidence, research runtime, personal knowledge), 5.2–5.4.

§12 domains owned here: Home, Chat, Projects (knowledge side), Sources, Library, Research, Shelf.

ADRs consumed: ADR-04 (resource links), ADR-05 (provenance stores), ADR-07 (intake flags). No new ADR authority.
