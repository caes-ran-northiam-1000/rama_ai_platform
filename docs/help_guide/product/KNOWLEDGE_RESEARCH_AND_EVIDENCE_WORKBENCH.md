# Knowledge, Research and Evidence Workbench — Product and Engineering Guide

## 1. The connected user model

The user's mental model should be: bring material into Rama, make it searchable, ask a scoped question, run deeper research when needed, inspect evidence and keep the resulting report.

This is a connected journey, not four unrelated backend modules.

## 2. Intake pipeline

Keep the concepts distinct:
1. **Source registration** records a source identity, owner, visibility and origin.
2. **Browse** is a transient reachability probe.
3. **Inspect** is a transient extraction probe.
4. **Capture** creates a versioned snapshot with content hash and provenance.
5. **Import** associates captured content with an explicitly selected authorized collection/document.
6. **Parse** extracts normalized content and structure.
7. **Index** makes content available to retrieval according to the index contract.

A transient probe is not a durable source milestone. A captured snapshot is not a parsed document. A parsed document is not necessarily indexed. A queued job is not completion.

## 3. Existing service owners

- V5 intake: routers/v5_intake.py and v5/intake/service.py, store.py, jobs.py.
- Knowledge upload/index: routers/knowledge.py, rag/parsers.py, rag/ingest.py, rag/index.py, rag/pipeline.py, v5/index_service.py.
- Durable parsing: existing Sydney job runtime and parse job handler.
- Assets: v5/assets.py and routers/v5_assets.py.
- Citations: routers/v5_citations.py.
- Claims/evidence: routers/v5_evidence.py and v5/evidence/*.
- Research missions: routers/v5_research.py and v5/research/*.

Before adding a service, determine whether an existing service already owns the lifecycle. Prompt 08's Library upload uses the existing knowledge multipart contract; that is not the same as the dedicated intake-source upload lifecycle.

## 4. Library experience

A useful Library has:
- personal and authorized shared collection listing;
- collection create/select;
- document list with name, type, size, timestamps and processing status;
- preview/inspection that respects document visibility;
- scoped search with selected collections shown before submit;
- result snippets and citation/document navigation;
- supported format/size information from backend;
- empty, loading, forbidden, feature-off, parsing, indexed, failed and no-result states.

Search must be scoped in the server query, not merely filtered in React. An empty collection selection must have a documented meaning. If broad retrieval is supported, say so explicitly and require an intentional user choice. If private scoped research is the goal, fail closed when the selected scope cannot be resolved.

## 5. Research mission experience

Mission create and mission run are separate operations. The workspace should show:
- question and title;
- selected collection/source scope;
- mission state and step state;
- timestamps and useful failure reason;
- linked durable job projection;
- persisted result;
- citation/source links;
- verification/claim status only when actual records exist.

The V5 research service persists steps and links to Sydney jobs. Use the mission service API. Do not query the jobs table from the browser or expose the admin-only tasks API to members.

## 6. Evidence semantics

Display these as separate facts:
- citation marker exists;
- citation resolves to a source/document/version;
- source passage is available;
- evidence record exists;
- evidence is linked to a claim;
- claim has a service-defined status;
- claim was independently verified under the verification policy.

A source list is not proof. A model's confidence is not verification. A citation count is not claim coverage. If the claim ledger or verifier is unavailable, explain that status and continue to show the report with its limitations.

## 7. Report presentation

Use the canonical V5 content protocol and renderer. A report view should support:
- executive summary;
- structured sections;
- citations and source cards;
- tables/charts only when returned as validated blocks;
- explicit limitations, uncertainty and unresolved questions;
- evidence/claim panel where available;
- links to source, document and mission detail;
- persisted report identity/version.

Do not stringify a result object as the final product. Raw JSON is useful for diagnostics, not the ordinary user report. Do not add a second Markdown or artifact renderer.

## 8. Failure and recovery

Handle:
- unsupported URL or file;
- SSRF/private-host rejection;
- extraction failure;
- upload size/type failure;
- collection permission failure;
- partial import or enqueue failure;
- parse/index retry;
- stale job or missing job link;
- mission flag off;
- mission approval required;
- research provider failure;
- partial research result;
- citation that no longer resolves;
- source/document deletion or version drift.

For every failure, preserve the last known-good record and offer only safe retry actions. Report the current backend state after refresh.

## 9. High-value future improvements

After Prompt 08 is reviewed:
- source version comparison and re-capture history;
- collection-level document management and provenance;
- richer source previews with safe asset rendering;
- query refinement and retrieval diagnostics;
- saved research reports with revision history;
- evidence coverage and contradiction views;
- user-approved conversion of research findings into Shelf Notes/context;
- cross-links between Projects and Research.

These are future candidates, not active authorization.
