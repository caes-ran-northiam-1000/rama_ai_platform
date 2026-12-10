# Rama V5 — Current State

> **Reconciled 2026-11-29.** This file was rewritten as the live state
> ledger. The previous `cathy_700`-era snapshot (Prompt 09.x, Plan 14,
> Grace Prompts 1–7, graduation dossier) is preserved below under
> "Historical record" — treat it as history, not current truth.

## Current checkpoint (verified 2026-11-29)

- Repository: `ranukeshrajsah/rama_main_2026_002`
- Branch: `main` (only active branch; `ran_800` is a stale ancestor at `235d064e`)
- HEAD: see `git log` — all work pushed to `rama002/main`
- Canonical V5 frontend: `rama-platform/frontend` (sole active UI)
- Backend: `rama-platform/backend/rama_server` (FastAPI, port 8798)
- Frozen V4 archive: `archive/legacy-rama/_old_web_app_v4` — do not modify
- Non-V5 material: `archive/legacy-rama/` (old apps, eval, experiments, archive)
- Execution guidance + remaining work: `v5.md` (repo root)
- V5 coverage map: `docs/v5/COVERAGE.md`
- ADRs: removed with `docs/plans/` — recoverable from git `235d064e`

## Verified current capabilities

- 17 capability engines (`v5/capability_engines.py`) + 3 chat tools
  (`v5/chat_tools.py`) — image gen/analyze/ocr/transform, audio
  transcribe/tts, artifacts (chart/diagram/docx/pdf/pptx/xlsx/plot/
  graphviz/file), compute.python (approval-gated, seatbelt), capability.list
- Streaming: SSE + pending-slot artifacts, reconnect replay, orphan
  resolution, typed error codes
- Sources/Library: all 18 intake endpoints E2E-verified
- Studio: consolidated IA + durable resource contract
  (`/api/v5/studio/resources`, flag `v5.studio_resources`)
- Storage: user-scoped `rama.v1.user.<id>.*` browser namespaces with
  session-gen isolation (MA report 02)
- Tests: 37/37 frontend vitest green; typecheck + build clean

## Open work (see v5.md "Remaining work" for full detail)

- Monolith Step 2 ~70–80% — SSRF DNS pinning (P0), document versions,
  message-level scope history, unified scope, cross-domain links,
  claim-verification UI, exact-SHA browser journey, negative-authz suite
- Steps 3–5 not started (durable projects/missions/agents, compute/
  engineering/studio depth, unified verification)
- Decision-gated: browser engine (ADR-02), TTS consent/eval (ADR-09),
  schedules (ADR-10), vision/OCR, chem notation, script previews,
  model-driven tool calling, Phase 8 personalization

---

# Historical record (cathy_700 era — superseded, kept for provenance)

## Acceptance and execution state

| Work | MA status | Current disposition |
|---|---|---|
| RG-D.2.8 | ACCEPTED | Accepted for its stated multimodal/asset closure. Provider-backed generation and positive shared access remain deferred pending credentials and a real ACL contract. |
| RG-I.0 + C1 | ACCEPTED | URL-first navigation, deep-link recovery, request-race protection and two-principal conversation isolation. |
| RG-I.1 conversation boundary + C1 | ACCEPTED | Typed conversation boundary and failure reconciliation. |
| RG-I.1.2 Stage A | ACCEPTED | Member-facing activity/log confirmation accurately states own-activity scope. |
| Prompt 06 Stage B | ACCEPTED | Fixture-owned blob deletion, unrelated blob preservation, expected document ID and restoration/hash proof source-reviewed. |
| Prompt 06 Stage C | ACCEPTED WITH EVIDENCE LIMITATION | Fail-closed scope, stream-error propagation and list failure behavior source-reviewed; source-ask E2E remains unreachable while the contextual panel is disabled. |
| Prompt 06 Stage D | CLOSED | Projects 404 in isolated E2E is expected while its feature flag is off; no implementation authorized by that investigation. |
| Prompt 07 — FE-03.1 Sources | ACCEPTED AS BOUNDED SLICE | Real URL registration/list/detail and route/page delivered. Lifecycle actions were not all exercised end-to-end; queued index status was manual-refresh at delivery. This is not a release certificate. |
| Prompt 08 — Knowledge & Research Workbench | ACCEPTED AND CLOSED | MA acceptance is confirmed. Earlier completion-pass test results remain engineer-reported evidence, not independent reruns in this session. |
| Prompt 09 — Durable Projects Workbench | ACCEPTED | MA accepted Prompt 09 on 2026-11-27 after reviewing the pushed source. The reported tests were not independently rerun by MA; full suites, CI and deployment remain unverified. `main` is unchanged. |

## Prompt 08 current increment status

### Increment 1 — Library and Research foundations

Engineer-reported delivery:
- Library tab in /sources: collections, personal collection creation, document listing/preview, single-collection scoped search and file upload using the existing authenticated knowledge multipart contract.
- First-class /research route: mission create/list/detail/run, explicit collection selection, status filter and job-link display.
- Typed adapter/client/API seams and route registry integration.
- typecheck/build PASS; sources-page E2E 1/1.
- Research E2E, full suite and backend tests not run; research flag was off in isolated E2E configuration.
- Honest gaps: knowledge upload did not yet create a V5 intake source record; report remained raw result JSON plus citation list; cross-links and accessibility polish remained partial.

### Increment 2 — V5 intake local-file upload

Engineer-reported delivery:
- Added POST /api/v5/intake/sources/upload.
- Uses existing parser format/size rules, rejects empty files, registers a local_doc source and cleans temporary files on pre-registration failure.
- Frontend added api.intake.upload and intakeSources.upload.
- Backend module import, typecheck, build and Sources E2E 1/1 reported passing.
- Not run at that increment: upload browser E2E, backend pytest and full suite.

### Increment 3 — completion pass reported

Engineer-reported changes:
- Sources E2E now uploads a real Markdown fixture through POST /api/v5/intake/sources/upload, expects 201 and confirms the local_doc source appears in the list.
- Sources detail refreshes every 4 seconds while the source remains non-terminal, pauses while the tab is hidden, and stops on terminal state/unmount. No separate job-status endpoint was added because source.status is already updated by the indexing job.
- Research report renders markdown/report/answer string fields through the shared Markdown component, with an honest JSON fallback. Citation list remains basic.
- typecheck/build PASS; Sources spec 1/1 (8.3s); full Playwright 21/21 (32.8s).
- Backend pytest: 710 passed, 1 skipped, 1 failed in Sydney lease-fencing test; isolated file rerun 6/6. Reported as timing-sensitive and outside the changed slice.
- Research flag remains OFF in isolated E2E config. Rich block renderer integration, claim-verification UI and deeper cross-link/accessibility polish remain incomplete.

These are historical engineer-reported results from progress.md, not independent MA reruns. MA subsequently accepted and closed Prompt 08.

## Active implementation assignment

**Superseded 2026-11-28:** the Prompt-08-era assignment below is historical. The active program is now the **Rama V5 Final Graduation Monolith** (`docs/RAMA_V5_FINAL_GRADUATION_MONOLITH.md`) on `cathy_700` at HEAD `75c1477d`. Phase-5 extras have landed: SSRF-hardened intake fetch (`b395105d`), durable checkpoints + scheduler wiring + trace_id (`31603e0a`), TestRunnerGateway (`912e3f27`), compute owner-scoping + dataset registry (`efc13af6`), shelf write API + `/shelf` (`fb76f2c2`), AnswerVerifier wiring (`af10e353`), startup migration gate + `/api/ready` + sydney WAL (`0db2193a`). Compute/engineering frontends exist **uncommitted** in the working tree. Fresh verification: 107 focused + 2113 backend tests (2 failures classified — 1 timing flake, 1 pre-existing hot-path guard), typecheck/vitest 32/build clean; e2e not rerun. Graduation recommendation: **CONDITIONAL** — see `reports/rama_v5_final_graduation_dossier_2026-11-28.md`. MA acceptance outstanding for all Phase-5 slices; `main` unchanged.

<details><summary>Historical Prompt-08 assignment (kept for provenance)</summary>

Prompt 09 is accepted by MA. No new implementation prompt is authorized; Prompt 10 remains unauthorized. Keep `cathy_700` as the working branch and `main` unchanged. The three historical documents are now preserved in the tracked root `archive/` directory; their earlier remote-archive gap is resolved by a separate housekeeping change.

Product/design comparison and future V5 UI expansion proposal: [webapp_v5_changes.md](../webapp_v5_changes.md). The expanded engineering resources are indexed in [help_guide/README.md](README.md) and [RESOURCE_CATALOG.md](RESOURCE_CATALOG.md).

The assignment connects:
1. URL and secure local-file intake with source/document/job lifecycle;
2. authorized collections, documents, preview and scoped search;
3. durable research missions with explicit scope and Sydney job linkage;
4. persisted result/report rendering and citation navigation;
5. claim/evidence inspection where actual ledger records are available.

Build the visible experience early, operate real backend journeys, correct mismatches and then perform proportionate focused verification. Reuse existing parser/index, Sydney runtime, research pipeline, mission store, claim ledger, asset store and renderer. No duplicate runtime, queue, parser, retrieval engine or durable store. The right contextual panel remains disabled. Do not modify V4.

</details>

## Canonical architecture anchors

- Frontend navigation: frontend/src/lib/navigation/routes.ts and surfaces.tsx.
- Frontend API adapter: frontend/src/lib/api/ramaAdapter.ts and client.ts.
- V5 result boundary: frontend/src/lib/api/result.ts and frontend/src/lib/intake/intake.ts.
- Rich-content protocol: frontend/src/lib/rich/protocol.ts and backend/rama_server/v5/content/protocol.py.
- Intake: backend/rama_server/routers/v5_intake.py and backend/rama_server/v5/intake/.
- Knowledge: backend/rama_server/routers/knowledge.py and backend/rama_server/rag/.
- Research: backend/rama_server/routers/v5_research.py and backend/rama_server/v5/research/.
- Jobs: backend/rama_server/sydney/jobs_runtime.py.
- Claims/evidence: backend/rama_server/routers/v5_evidence.py and backend/rama_server/v5/evidence/.
- Assets: backend/rama_server/routers/v5_assets.py and backend/rama_server/v5/assets.py.

## Architecture invariants

- Backend owns durable domain state and authorization.
- Frontend state is transient or a scoped representation of backend truth.
- Reuse the existing chat stream, rich-content protocol, asset pipeline, Sydney job runtime, mission progression and canonical agent runtime.
- No second router/state manager/queue/worker/scheduler/runtime/renderer/asset store/permission system.
- Feature flags control availability, not authorization.
- Admin-only task/job APIs must not be exposed to ordinary members by weakening access checks.
- A queued job is not a completed result; a citation is not a verified claim.
- The right contextual panel remains disabled until contracts and real design are ready.
- _old_web_app_v4 is frozen.

## Evidence vocabulary

**Reported** = engineer reports it. **Source-verified** = code/diff supports it. **Test-verified** = named command passed in stated environment. **Browser-verified** = real journey passed on stated build/backend. **Independently rerun** = MA executed the stated command/journey. **Accepted** = explicit MA decision.

Never convert reported tests into independently verified evidence. Record unrun checks and environment blockers plainly.

## Plan 14 — Agent Delegation Execution Bridge (IMPLEMENTED slice, pending MA review)

- Baseline finding: DelegationEngine was contract-only — no production
  composition, in-memory store, delegate() never dispatched.
- Built the real path: `SqliteDelegationStore` (durable
  v5_delegation_nodes) + composition wiring +
  `MissionExecutionService.add_task()` (shared validated insertion) +
  `delegation_bridge.delegate_child_task()` → existing advance()/JobStore
  dispatch. Snapshot exposes agent_id/delegation/handoff per task;
  MissionsPage renders them.
- Evidence: +6 bridge tests; 106 focused backend tests pass; typecheck
  + build clean. Commits eb9f0bf3, 05b1a9f2.
- Gaps: no public delegation API route yet; no user-facing handoff
  accept/reject; no browser e2e (needs live agent provider).
- Docs: P5 guide + module + recipes 16.

## Plan 13 — Mission–Task Execution Coordination (IMPLEMENTED slice, pending MA review)

- Verified existing architecture is live: `advance()` syncs job states,
  runs P0.9 orchestration eval, dispatches dependency-gated tasks via
  SydneyJobAdapter/JobStore (`v5.task`), marks blocked, aggregates
  mission state; `cancel()` cooperative + truthful.
- Gap closed: `v5_mission_tasks.last_error` (additive migration) —
  job failure detail now persists on the task row, surfaces in the
  mission snapshot and renders in MissionsPage. Failure is visible,
  not just a state badge.
- Evidence: 55 focused backend tests pass (incl. 2 new), typecheck +
  production build clean. No new stores/runtimes/queues introduced.
- Docs: `P4_MISSION_TASK_COORDINATION_EXECUTION_GUIDE.md`,
  `modules/MISSION_TASK_COORDINATION_MODULE.md`,
  `code_library/15_MISSION_TASK_COORDINATION_RECIPES.md`.
- Commit `3dd949fa`. Plan 11/12 review statuses unchanged.

## Plan 12 — P3 Claim–Evidence Inspector (IMPLEMENTED, pending MA review)

- Claim→evidence inspection inside Research workspace: claims filtered
  by `research_artifact_id` (mission scope, owner-scoped); new read-only
  `GET /api/v5/claims/{id}/lineage` resolves links via existing
  LineageService/build_resolvers with allowlist serialization.
- Honest vocabulary: resolved/unresolved/no_resolver/invalid_urn;
  assessment_method distinguishes recorded vs unassessed; no truth
  claims, no auto status promotion.
- Evidence: `test_v5_claim_lineage.py` + ledger tests 17 pass;
  `research_integrity.spec.ts` J8 passes (persistence + 2-principal
  404 isolation); typecheck clean.
- Caveat: implementation was committed inside `e12d9400` (docs
  message) — flagged for MA; J8 covers API contract + authz, UI
  inspector covered by component presence, not a dedicated browser
  click-through journey.
- Guide: `help_guide/P3_CLAIM_EVIDENCE_INSPECTOR_EXECUTION_GUIDE.md`.

## Plan 11 — RG-00 Universal Content Engine (IN PROGRESS, authorized)

- Authorized via Master Execution Report 11 + Help Guide on `cathy_700`,
  starting commit `d200912f` (post-Prompt-10 acceptance).
- Checkpoint 0 baseline (source-confirmed 2026-11-28):
  - `v5/content/protocol.py` + `frontend/src/lib/rich/protocol.ts`:
    canonical `v5.content/1` blocks/events/reducer — COMPLETE.
  - `v5/content/producer.py` `BlockProducer`: Markdown→typed blocks
    (fences→mermaid/chart/math/ascii/diff/code, GFM tables, honest
    unclosed-fence error) — COMPLETE.
  - `routers/chat.py` `rich_stream` wired end-to-end; `_persist` stores
    `blocks` on the assistant message; adapter maps `m.data.blocks` back
    to `RichBlock[]` on reload — vertical slice PROVEN.
  - `RichBlocks.tsx` registry renders ~20 block types with safe
    fallbacks; `Message.tsx` prefers blocks over flat markdown.
  - E2E `chat.spec.ts` slice C passes: canonical SSE
    (stream.start/meta, sources, block.start/delta/complete, done)
    against real backend.
  - Backend tests: 34/34 content protocol/producer/stream tests pass.
- Slice 1 (`ad07ad2e`..`721b04ec`): canonical `ContentDocumentService`
  (`v5/content/documents.py`) + `/api/v5/documents` CRUD/revisions/
  owner-project authz + md/html/text export; Studio → Documents tab;
  "Save as document" on block-bearing assistant messages; 3 e2e
  journeys + 8 backend tests.
- Continuation (`a4f1d622`..`e8c356aa`):
  - RG-G: `v5/content/extract.py` — NormalizedDocument→ContentBlock
    with full provenance/locators/hashes + honest degraded-status
    warning; `intake.normalized_document()`; `POST
    /api/v5/documents/from-source`.
  - RG-C: `RichBlocks.tsx` now has an explicit renderer for EVERY
    BLOCK_TYPES member (media players/missing states, notation
    previews, GenUI read-only "preview only" chips, artifact card) +
    per-block `BlockErrorBoundary`.
  - RG-F: `v5/content/transform.py` TransformRequest/Result contract
    (revalidate/annotate/to_text/merge), bounded transform_chain
    lineage, `POST /{id}/transform` + `GET /transforms`.
  - RG-H: PDF (fpdf2) / DOCX (python-docx) / XLSX (openpyxl) exports,
    parse-back verified.
  - Journeys: `content_engine.spec.ts` J1/J4/J5/J6/J7 all pass;
    slice-1 `documents.spec.ts` 3/3 preserved.
  - Tests: 12 documents + 5 extract backend tests; typecheck+build
    clean. Guide: `help_guide/RG-00_UNIVERSAL_CONTENT_ENGINE_EXECUTION_GUIDE.md`.
- Remaining honest gaps: GenUI preview-only (no action contract);
  chem/music text previews; PDF not pixel-faithful to web renderer;
  XLSX non-tabular → declared text rows; echo backend may persist
  asset-only blocks (Save-as-document correctly hidden).

