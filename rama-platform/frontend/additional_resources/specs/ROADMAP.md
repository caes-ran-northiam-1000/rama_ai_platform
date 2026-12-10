# Implementation backlog

P0 = release-blocking foundations. P1 = research/productivity. P2 = backend-dependent differentiation.
Each item requires acceptance tests, real states, accessible interactions, and truthful demo/live status.

## P0 foundations
F01 Preserve original working routes and user data; inventory original features before merging.
F02 Retractable and resizable left/right panes; persisted widths, keyboard resizing, mobile drawers.
F03 Legacy white/graphite themes; system theme and persisted explicit override.
F04 Floating adaptive composer; multiline input, draft persistence, attachment chips, functional dictation with unsupported-browser fallback.
F05 Safe Markdown/code/table rendering and stable streaming; reader-controlled auto-follow.
F06 Default-collapsed disagreements, citations, knowledge sources and stats. Keep shadow retrieval collapsible. Always-visible compact response action row.
F07 Copy/edit all user messages, branch semantics, regenerate, feedback and read aloud outside composer.
F08 Real share controls with revocation/expiry; local Markdown/text export; PDF via print or a real export service.
F09 Scroll-to-latest button and new-content indicator without forced scrolling.
F10 Command palette and keyboard navigation; focus mode; explicit loading/error/empty states.
F11 Local persistence with versioned migrations and recovery; no silent data loss.

## P1 research and productivity
R01 Sources/Files/Notes/Artifacts/Tasks/History tabs; explicit context and source preview mini composer.
R02 Claim-to-passage citations, provenance, source highlighting and access status.
R03 Source notes, semantic highlights, collections and deduplication.
R04 Evidence-backed disagreement view, assumptions and gaps; no arbitrary truth score.
R05 Upload lifecycle, document Q&A, cross-document synthesis, page-level locators and extraction errors.
R06 Projects grouping chats/files/notes; tasks, decisions and checklists with CRUD.
R07 Editable/versioned artifacts: briefs, documents, tables, charts and timelines with source-linked data.
R08 Keep existing nine home cards; add real recent activity, drafts, reading queue, saved insights and pending work. Desktop suggestions use three columns.
R09 Logs use real structured events: search, level/category/status/date filters, cursor pagination, detail drawer and CSV/JSON export.
R10 Search, pins, archive/restore, message bookmarks, branches, outline and conversation restoration.

## P2 differentiation
D01 Authentication, shared workspaces, invites, role permissions, mentions and realtime comments.
D02 Background research jobs with observable steps, cancellation, retry and approval checkpoints.
D03 Knowledge collections, source snapshots, refresh/change monitoring and scheduled digests.
D04 Opt-in inspectable/editable/deletable memory, scoped project context and retention controls.
D05 Provider integrations through server OAuth, narrow scopes, disconnect and audit history.
D06 Account/data export, share audit, deletion lifecycle and security verification.

Do not expose unsupported P2 features as completed. Disable with an honest explanation or hide until connected.
