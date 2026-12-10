# ADR-03 — Unified provider gateway

**Status:** Proposed (validated)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5 needs one Rama-facing provider capability contract covering local models,
remote LLMs, embeddings, rerankers, connectors — unifying policy and
observability without forcing implementation/process unification.

## 2. Current implementation (verified)
- `rama_server/llm/manager.py` + `backends.py` + `base.py` — model backend
  abstraction, runtime-daemon-owned processes (clients never spawn models).
- `rama_server/v4/providers/` — provider module; `v4/secrets.py` — secret
  vault (`secret_ref` → env/settings, never plaintext in DB/logs).
- `knowledge/connectors.py` + `data/connectors.json` — connector framework
  (local_folder, http_url, webhook_out).
- `sydney/` modules call retrieval/LLM through runtime adapters.
- `observability.py` — structured JSON logs, RequestMetricsMiddleware,
  token ledger — already provider-agnostic telemetry sink.

## 3. V5 requirements
Provider/model gateway contracts, secret handling, local/remote data
disclosure boundaries, fallback behavior, unified observability.

## 4. Recommended decision
**Define `ProviderGateway` contract (capabilities: chat, embed, rerank,
fetch, transcribe) with per-capability policy envelopes** (data-classification,
allowed-providers, fallback chain, budget). Adapt `llm/manager`, v4/providers,
connectors behind it via thin adapters — unify *policy + telemetry*, not
processes.

## 5. Alternatives
- **A. Single provider SDK rewrite:** rejected — loses daemon isolation and
  backend-specific features.
- **B. Status quo (3 separate systems):** rejected — no unified policy,
  secrets, fallback, or cost attribution; V5 can't enforce data boundaries.

## 6. Trade-offs
+ One place for secrets/policy/fallback/observability;
− adapter layer adds indirection; − must not regress daemon process model.

## 7. Security/migration/compat
- `secret_ref` pattern extended: gateway resolves refs → env only at call
  time; no plaintext anywhere (already enforced by v4/secrets.py).
- Data-classification labels on requests → gateway enforces local-only for
  sensitive classes.
- Existing `llm/manager` API surface preserved; gateway sits in front.

## 8. Dependencies & sequence
Depends on: ADR-05 (where gateway config/policy persists). Sequence:
(1) contract + types → (2) llm/manager adapter → (3) v4/providers adapter →
(4) connectors adapter → (5) observability unification → (6) tests.

## 9. Acceptance criteria
- Contract tests: capability routing, fallback chain, secret_ref resolution,
  data-classification enforcement (sensitive → local-only).
- Existing generation/chat/eval tests stay green.
- Token ledger shows unified per-provider attribution.

## 10. Status
**Proposed — validated.**
