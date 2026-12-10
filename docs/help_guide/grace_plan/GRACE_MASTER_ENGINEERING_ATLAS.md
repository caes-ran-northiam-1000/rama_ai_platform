# Grace Master Engineering Atlas

**Purpose:** central map of Rama AI as one product, one architecture and one evidence-governed delivery system.  
**Authority:** docs/grace_plan.md defines destination, invariants and roadmap. The active Master Build Prompt alone authorizes implementation.  
**Audience:** product owner, Master Architect and designated implementer.

## 1. North star — Render · Trust · Act

Rama turns user intent into trustworthy understanding, coordinated work and useful outcomes.

- **Render:** answers, sources, plans, execution, data and artifacts in rich, legible, responsive and accessible forms.
- **Trust:** identity, authorization, scope, provenance, evidence, uncertainty, lifecycle truth, privacy and inspectable limitations.
- **Act:** research, organize, delegate, compute, engineer, create, edit and export through real backend capabilities.

~~~text
Intent → identity/scope → authorized context → conversation/research/mission
       → durable execution → events/evidence/artifacts → typed content protocol
       → shared renderer/workspace → user review/action/export → durable result
~~~

A polished component alone is not a capability. The complete path must work.

## 2. Authority hierarchy

| Resource | Authority |
|---|---|
| docs/grace_plan.md | Product destination, architecture, roadmap and acceptance gates |
| Active Master Build Prompt | Sole authority for current implementation scope |
| progress.md | Chronological implementation/evidence ledger |
| help_guide/CURRENT_STATE.md | Current checkpoint, blockers and source anchors |
| This atlas | Whole-system map and resource relationships |
| Codebooks, module blueprints, frames | Engineering reference; never implementation authorization |
| FUTURE_CAPABILITIES | Candidates and future planning only |

If a guide conflicts with the active prompt, current source or Grace Plan, report the mismatch.

## 3. Canonical boundaries

**Frontend:** sole active V5 app is rama-platform/frontend. It owns presentation, navigation, transient interaction state and policy-bound drafts/preferences. It does not own durable domain truth, authorization or job execution.

**Backend:** rama-platform/backend/rama_server owns authentication, authorization, durable records, domain lifecycle, idempotency, mission/job execution, asset/source ownership and authoritative results. Reuse existing services and runtimes.

**Content protocol:** backend rama_server/v5/content/protocol.py; frontend mirror/reducer frontend/src/lib/rich/protocol.ts; renderer path includes Message.tsx → RichBlocks.tsx. Preserve stable block identity, order, schema version, state, payload, provenance and truncation. Extend one protocol; do not create parallel workspace renderers.

**Execution:** missions use v5/execution/mission_service.py, existing coordinator, Sydney adapter and durable job store. Agents use canonical runtime and scoped tool gateway. Handoffs distinguish produced, persisted, delivered and reviewed. No second scheduler, queue, worker pool or agent runtime.

## 4. Capability architecture

1. Experience surface — route/workspace/command.
2. Interaction contract — intent, inputs, validation, confirmation and states.
3. Frontend domain seam — typed methods and error normalization.
4. API contract — observed route, method, schema, auth, scope, flags and lifecycle.
5. Backend domain owner — policy and durable state.
6. Execution/data owner — existing store, runtime, asset or research pipeline.
7. Events/result — truthful status, identity, provenance and authoritative outcome.
8. Rendering/inspection — shared blocks, citations, artifacts and accessible UI.
9. Verification — contract, auth, lifecycle, failure, browser, quality and release evidence.

A missing layer is a readiness gap, not permission to fake it.

## 5. Capability truth

| Dimension | States |
|---|---|
| Product exposure | hidden, preview, generally exposed |
| Contract readiness | unknown, confirmed, partial, flag-gated, absent |
| Authorization | unknown, permitted, forbidden, scope mismatch |
| Runtime | unknown, starting, ready, degraded, offline, failed |
| Interaction mode | create, read/write, read-only, preview-only, unsupported |
| Evidence | untested, reported, source-verified, test-verified, browser-verified, accepted, blocked |

Never collapse these into one enabled boolean. Backend authorization is decisive.

## 6. Delivery dependency map

~~~text
RG-D.2 accepted multimodal/asset baseline
   ↓
RG-I canonical React convergence and domain/API boundaries
   ├─────────────┐
   ↓             ↓
RG-R R1–R8     FE-00 experience foundation
   └──────┬──────┘
          ↓
     FE-01 … FE-09 integrated workspaces
          ↓
     integrated release acceptance

RG-Q runs continuously across RG-I, RG-R and every FE package.
~~~

This is dependency-aware, not a rigid waterfall. Prepare independent design, corpus and contract discovery in parallel when no competing implementation ownership is created.

## 7. Capability atlas

| Family | Outcomes | Roadmap |
|---|---|---|
| Conversation | ask, stream, branch, edit, regenerate, inspect | RG-I, RG-R, RG-Q |
| Context/memory | scoped context and user-controlled memory | FE-05, RG-Q |
| Sources/assets | capture, upload, parse, index, inspect, retrieve | RG-D.2, FE-03 |
| Research/evidence | retrieve, compare, trace claims/citations | FE-04, RG-Q |
| Missions/tasks | plan, delegate, monitor, cancel, resume, review | FE-01 |
| Agents/tools | discover, authorize, invoke scoped tools | FE-02, RG-Q |
| Knowledge | organize collections, documents and context | FE-05 |
| Compute | bounded calculations and data workflows | FE-06 |
| Engineering | inspect repos, prepare diffs, test, apply authorized changes | FE-06 |
| Studio/artifacts | create, edit, version, preview, export | FE-07 |
| Search/command | find authorized resources, invoke supported actions | FE-08 |
| Trust/operations | status, history, cost, privacy and controls | RG-Q, FE-08 |

Each capability links to user journey, domain owner, contract, state machine, frontend seam, renderer types, tests, flags, roadmap package and acceptance evidence.

## 8. Inspected repository anchors

Refresh paths and SHAs before implementation.

| Concern | Anchor |
|---|---|
| Authenticated API adapter | frontend/src/lib/api/ramaAdapter.ts |
| Shared API result | frontend/src/lib/api/result.ts |
| Conversation seam | frontend/src/lib/chat/conversations.ts |
| Activity/log seam | frontend/src/lib/activity/logs.ts |
| Backend logs | backend/rama_server/routers/logs.py |
| Backend content protocol | backend/rama_server/v5/content/protocol.py |
| Frontend rich reducer | frontend/src/lib/rich/protocol.ts |
| Mission execution | backend/rama_server/v5/execution/mission_service.py |
| Agent implementations | backend/rama_server/v5/agents/implementations.py |

Inspected patterns: ApiResult normalizes transport failures; conversation/activityLog are request seams, not durable owners; Home activity remains a distinct projection; researcher retrieves only explicitly authorized resources through ScopedToolGateway; mission service persists mission/task-job associations while reusing Sydney runtime.

## 9. Pattern lifecycle

- **Verified repository pattern:** source and behavior inspected; revision named.
- **Repository-adapted recipe:** tailored to Rama but not implementation-verified.
- **Reference implementation:** illustrative with assumptions.
- **Contract-dependent:** blocked on named contract/permission/runtime.
- **Experimental:** exploratory, not an adoption recommendation.
- **Rejected/unsafe:** retained to explain why not to copy.

A snippet is not verified because it compiles in isolation. Verification names revision, dependencies, tests, data, scope and limitations.

## 10. Library map

code_library/ contains reusable patterns; modules/ contains domain blueprints; frames/ contains repeatable templates; RG-I/RG-R/FE/RG-Q remain specialist phase guides; FUTURE_CAPABILITIES holds candidates only. The new architecture/ maps, product/ blueprints and engineering_playbook/ full-stack recipes are indexed from their own README files.

builder_codes.md is a source library. Its illustrative paths, endpoints, packages and schemas are not Rama contracts unless independently confirmed.

### Current V5 product and backend maps
- [Live surface/backend map](architecture/WEBAPP_V5_LIVE_SURFACE_BACKEND_MAP.md).
- [Backend capability catalog](architecture/BACKEND_CAPABILITY_CATALOG.md).
- [Domain ownership/lifecycle map](architecture/DOMAIN_OWNERSHIP_AND_LIFECYCLE_MAP.md).
- [Webapp V5 product experience](product/WEBAPP_V5_PRODUCT_EXPERIENCE_BLUEPRINT.md).
- [Product capability dependency map](PRODUCT_CAPABILITY_DEPENDENCY_MAP.md).
- [Full-stack vertical slice playbook](engineering_playbook/FULL_STACK_VERTICAL_SLICE_PLAYBOOK.md).

## 11. Assignment reading method

Read CURRENT_STATE, progress and active prompt; refresh branch/head; inspect exact source; select only relevant codebook/module/frame; confirm owner, contract, auth, lifecycle and dependencies; implement one vertical slice; test the invariant; record evidence and stop for MA review.

## 12. Governance

One designated implementer and one coherent active assignment at a time. MA owns architecture review, sequencing, acceptance and next prompts. Parallel discovery is allowed when independent; competing edits and duplicate ownership are not.

No new router, state manager, runtime, scheduler, queue, worker, store, renderer or permission system without source-grounded justification and required approval. Do not expose private chain-of-thought; expose sources, concise rationale, actions, evidence and uncertainty.

**The Grace library is a map and a set of tools—not a second architecture or authority system.**
