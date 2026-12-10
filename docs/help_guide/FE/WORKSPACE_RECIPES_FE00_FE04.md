# FE-00 to FE-04 — Experience, Missions, Agents, Library and Research Recipes

**Status:** preparation material only. Each FE package requires its own MA-issued prompt.

## FE-00 — Experience foundation

Build on RG-I and shared RG-R; do not duplicate shell, API, renderer or design primitives.

Recipe:
1. Confirm canonical route/surface and navigation ownership.
2. Identify shared tokens, typography, responsive primitives and component patterns.
3. Define capability-state presentation and error/empty/loading conventions.
4. Connect real API layer and auth/session behavior.
5. Add accessible dialogs/forms/tables/status components.
6. Test direct route, reload, mobile, keyboard, account switch and production serving.
7. Publish component usage and anti-pattern examples.

## FE-01 — Missions

User outcome: create an objective, observe real execution, inspect evidence/results and safely cancel where supported.

Discover before coding:
- existing mission router/service/store and automatic progression;
- creation schema, idempotency, authorization and project scope;
- task/step model and terminal statuses;
- cancel/retry semantics;
- result/artifact links and provenance;
- polling/stream contract and feature flags.

Recipe:
1. Use existing mission creation endpoint/service.
2. Render backend-derived lifecycle, never local fabricated progress.
3. Poll/stream only while nonterminal under documented semantics.
4. Expose cancel only if backend supports it; confirm consequences.
5. On completion, link actual results and artifacts.
6. On failure/interruption, preserve diagnostics and recovery options.
7. Verify two-principal isolation and duplicate submission behavior.

No second scheduler, worker, queue or mission state machine.

## FE-02 — Agents

User outcome: discover what agents can do, whether they are actually available, and inspect authorized delegation/handoff history.

Separate:
- capability catalog;
- configuration/feature availability;
- permission to invoke;
- runtime health/readiness;
- current work and handoff state.

Health requires an authoritative backend signal and freshness timestamp. Do not infer healthy from an agent appearing in a list. Delegation must use the existing runtime and permission model.

Tests: unavailable agent, stale health, forbidden invocation, handoff failure, account/scope isolation, terminal status and retry semantics.

## FE-03 — Sources and Library

User outcome: capture/import/index and manage real source records with lineage.

Trace the real intake pipeline: capture → upload/ingest → processing → indexing → searchable record → inspect → delete/retention. Confirm which steps are separate backend operations and which are automatic.

Display:
- source identity and type;
- owner/scope;
- origin and capture time;
- processing/index status from backend;
- provenance and version where available;
- errors and retry only when safe;
- associated assets via authorized retrieval.

Do not call an upload "indexed" until the backend says so. Do not expose private bytes based on guessed URL construction.

## FE-04 — Research and evidence

User outcome: understand how a conclusion was researched and which sources support it.

Discover:
- research run lifecycle and persistence;
- query/search provenance;
- source passages and versions;
- claim extraction/verification contracts;
- confidence/status semantics;
- citation resolution and authorization.

Recipe:
1. Show the research run and scope.
2. Link each claim to its actual supporting source passage.
3. Distinguish verified, partial, conflicting, unsupported and unavailable only when evidence supports the status.
4. Preserve source version and retrieval timestamp where available.
5. Make citation navigation resolve to the displayed source.
6. Never convert "retrieved" into "verified".
7. Keep unsupported synthesis visibly distinct from source-backed claims.

Tests: broken citation, stale source, conflicting passages, missing permission, source deleted, partial research run and no-source answer.
