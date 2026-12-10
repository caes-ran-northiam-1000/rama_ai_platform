# Domain Ownership and Lifecycle Map

## 1. Ownership map

| Domain object | Durable owner | UI may own | Do not duplicate |
|---|---|---|---|
| Conversation/thread/message | Conversation/chat backend | Composer draft, selected thread, scroll, transient stream projection | Message persistence, stream runtime, citation registry authority |
| Intake source | V5 intake service/store | Selected source, filters, transient browse/inspect display | Source registry, snapshot history, owner/visibility |
| Knowledge collection/document | Knowledge index and upload/parser services | Selected collection/document, preview tab, search query | Document registry, index, chunks, permissions |
| Asset | V5 AssetStore + document association | Lightbox/open state | Binary store, public asset URL authority |
| Research mission | ResearchMissionService/Store | Selected mission, expanded step, filters | Mission status, steps, run/job linkage, persisted result |
| Claim/evidence | ClaimLedgerService and evidence lineage | Selected claim, evidence panel | Claim state, links, verification/audit record |
| Context item | ContextService | Draft edit form and selected item | Confirmation, revision, supersede/reject/dispute history |
| Shelf note | ShelfNoteService | Editor draft and selected revision | Revision history and ownership |
| Project | Existing Sydney workspace project service | Active project tab and unsaved form | Project ownership/membership and persisted description |
| Task/job | Domain service + Sydney job runtime | Progress display, filter, refresh state | Queue, worker, job payload, retry policy |
| Compute result | ComputeService and job runtime | Chart/table selection and display preferences | Execution, result bytes, provenance, environment record |
| Engineering patch | Eng patch/worktree/approval services | Diff selection and review UI state | Patch state, approval decision, apply/promote transition |
| Activity event | Domain event/activity service | Filters and read cursor | Event provenance and audit trail |

## 2. Lifecycle vocabulary

Use domain-specific states, not generic front-end approximations.

**Intake source:** registered, browsed/inspected (transient), captured, imported, indexing queued/running, indexed/searchable, failed, unsupported or unavailable. Browse/inspect do not create durable lifecycle milestones.

**Knowledge document:** uploaded/accepted, parse queued/running, parsed, indexed, failed, deleted. A 202/queued response is not indexed. A parsed document is not necessarily searchable until the index confirms it.

**Research mission:** draft/planned, queued/running, step-level progress, completed, failed, cancelled or awaiting approval where supported. A job link is operational metadata, not a substitute for mission status.

**Claim:** created, supported/contested/unsupported or other service-defined status transitions. Use the server vocabulary and transition API; do not derive verification from citation count.

**Context:** candidate, confirmed, rejected, disputed, superseded, deleted—only as the backend transition model allows. Confirmation and promotion require explicit user authority.

**Engineering patch:** draft, submitted, reviewed, approval requested/approved/rejected, applied/promoted or withdrawn according to the actual patch service.

## 3. State ownership pattern

- Durable state: backend database/domain store.
- Long-running execution: existing Sydney job runtime, linked from its domain object.
- Transient state: React state for selected IDs, tabs, input drafts, filters, expanded panels and optimistic affordances that can be reconciled.
- Cached state: may improve responsiveness, but must be invalidated/reconciled after mutation, auth change, scope change or stale-version response.
- Derived state: may be computed from durable records, but never promoted into an authoritative lifecycle label unless the backend contract supports that inference.

## 4. The mutation lifecycle

1. Resolve authenticated principal on the server.
2. Load the target domain record and authorize the exact operation.
3. Validate state transition and referenced resources.
4. Apply the mutation through the domain service/store.
5. Persist an event/audit record where the domain requires it.
6. Enqueue durable work using the canonical runtime if necessary.
7. Return a typed domain result with current state and job linkage.
8. UI updates from returned state and reconciles via detail/list refresh.
9. On failure, preserve the last known-good state and show a useful retry/recovery action.

If enqueue can fail after a durable record is written, define compensation or a recoverable "enqueue failed" state. Do not leave records that appear complete but have no execution.

## 5. Relationship invariants

- Source → snapshot → collection import → document → parse/index job is a chain of related identities. Do not use one ID as if it were all of them.
- Mission → steps → research run → Sydney job → result → citations/claims is another chain. Each link must be resolvable and owner-authorized.
- Citation → source/document/version → evidence link → claim status is not a single boolean.
- Asset → document association → collection visibility controls both metadata and bytes.
- Project membership and context scope must be resolved server-side.

## 6. Failure and recovery

Every long-lived domain should specify:
- retryable vs terminal errors;
- idempotency key or duplicate behavior;
- timeout/cancellation behavior;
- partial-success semantics;
- cleanup/compensation;
- stale UI refresh behavior;
- restart/recovery expectations;
- deletion and retention effects;
- audit visibility.

A UI should not expose a retry button unless the backend operation is safe to retry or has a documented conflict path.
