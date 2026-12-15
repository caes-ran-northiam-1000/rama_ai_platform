# Wave 1 — Core intelligence acceptance

**Status:** implementation substantially present; final acceptance remains gated on CI.

This document records the Wave 1 foundation across provider orchestration, agent execution, memory, knowledge, integration, and browser regression. It is an engineering acceptance checklist, not a claim that every production deployment or provider combination has been certified.

## 1. Provider registry and orchestration

Implemented on the expansion branch:

- A normalized provider/adapter contract with capability declarations and route constraints.
- Capability-aware routing for text and supported multimodal inputs, including context-window and output-token bounds.
- Provider health state, circuit-breaker behavior, latency tracking, usage counters, and estimated-cost accounting.
- Retry/failover for retryable failures before the first streamed output/event; no provider switch after output has begun.
- Provider initialization and shutdown hooks, including async lifecycle methods and deduplication for aliases that share one backend.
- Default model fallback and request-scoped profile routing.

Acceptance still requires provider-matrix certification for each supported vendor/model, especially audio, video, document, tool-call, structured-output, and embedding combinations. Usage/cost counters are operational telemetry, not a durable billing ledger.

## 2. Agent execution and recovery

Implemented:

- Durable task outcome checkpoints integrated with mission orchestration.
- Resume validation against mission/task/run/input fingerprints.
- Restoration of completed successful tasks only when their dependency outcomes are also restored.
- Bounded task concurrency with deterministic single-worker behavior as the default.
- Thread-safe outcome recording and preservation of existing retry, budget, and lifecycle controls.

Further certification should cover process restart during a partially completed mission, side-effect idempotency, dependency invalidation, checkpoint-store outages, and concurrent failure/retry races.

## 3. Memory and context intelligence

Implemented:

- Scoped context retrieval with owner/scope authorization, consent gating, epistemic labels, lifecycle status, and prompt budgets.
- Optional semantic ranking with lexical fallback when embeddings or the ranker fail.
- Async embedding-based retrieval integrated into the chat context path.
- Conservative duplicate consolidation that supersedes records rather than deleting their provenance, with audit events.
- A deterministic insertion-order tie-break for equal-ranked duplicate records, preventing same-second writes from choosing a different survivor across SQLite query plans.

Semantic retrieval remains an enhancement: embedding failures must continue to degrade to lexical retrieval without weakening consent or scope checks. Semantic quality and latency need measurement against a representative corpus before tuning defaults.

## 4. Knowledge ingestion and provenance

Implemented:

- V5 intake lifecycle for URL and file sources: registration/upload, capture, import, and indexing.
- Library collection/document workflows and hybrid knowledge retrieval.
- Document upload provenance metadata including source type, filename, MIME type, uploader, and SHA-256.
- Citation/provenance foundations and document preview/search/reindex paths.

Acceptance should include format-specific fixtures, malformed/oversized uploads, interrupted indexing, duplicate uploads, and citation traceability from retrieved chunks to original source metadata.

## 5. Cross-system integration

Integrated seams include:

- Chat model routing through the provider registry and request-scoped model profiles.
- Chat memory retrieval through the consent-aware context orchestrator.
- Mission execution through durable checkpoints and bounded concurrency.
- Knowledge intake and Library workflows through the shared V5 intake pipeline.
- Activity/event telemetry across jobs, context, and model usage.

The next integration pass should verify lifecycle behavior under application startup/shutdown, concurrent requests, and partial subsystem failure—not only isolated unit behavior.

## 6. Browser regression

The required Playwright journey suite exercises real FastAPI plus the production frontend build, with route interception reserved for deliberate failure injection. Current suite coverage includes chat/conversation boundaries, mission lifecycle, navigation/deep links, activity, and Library/knowledge flows.

The browser gate has previously exposed contract drift and selector/fixture assumptions. It must be green on the final Wave 1 commit; a passing backend and frontend unit/build pipeline alone is insufficient.

## 7. Reliability and security guardrails

- Failover is limited to retryable failures before any user-visible streamed output.
- Memory remains disabled unless explicit consent is passed and is scoped to the authenticated actor and active scope bindings.
- Duplicate consolidation preserves superseded records and audit history.
- Knowledge uploads retain source provenance metadata.
- Mission resume validates fingerprints before restoring prior outcomes.
- The main branch is intentionally excluded from this work; all Wave 1 changes belong on the expansion branch.

## 8. Final acceptance gates

Wave 1 is accepted only when all of the following are true on the same branch head:

1. Backend suite passes, including provider, mission recovery, memory, and knowledge tests.
2. Frontend typecheck, production build, lint, dependency audit, and unit tests pass.
3. Required Playwright browser journeys pass (with any skips explicitly justified).
4. The final commit's CI run is completed and green.
5. Branch isolation is verified: the expansion branch changed; main did not.

A CI failure is treated as an actionable defect or an explicitly documented environment limitation, never silently waived.
