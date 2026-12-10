# RAMA V5 — Orchestrator Report (Task 001)

**Deliverable E** · Baseline: `main @ 8cbb039` · 2026-11-26

## Executive summary
Phase 0 validated: the repository is far ahead of the V5 document's implied
greenfield. ~70% of V5's "new" capabilities already exist under V4 names —
identity, hybrid retrieval, Sydney core_rag, evidence/citation/conflict
validation, jobs runtime, providers+secrets, flags, observability,
portability, backup/restore. The genuine new build is concentrated in four
areas: **universal product shell, resource URN identity, Shelf Notes,
browser engine** — plus hardening passes (gateway unification, task
durability, storage consistency, flag registry).

## What is already built (reuse — do not rebuild)
- Auth/sessions/CSRF/recovery (`legacy/accounts.py`, `routers/auth.py`)
- Hybrid retrieval + per-collection embedding shards (`rag/*`)
- Sydney core_rag: RRF, rerankers, citation validation, conflicts, eval
- Answer pipeline plan→retrieve→gate→stream→verify (`rag/pipeline.py`)
- 17 durable job kinds (`sydney/jobs_runtime.py`)
- V4: 21 modules (missions, agents, owis, research, graph, collab, evidence,
  temporal, repro, lang, automation, plugins, portability, governance,
  studio, learning, analysis, memory, providers)
- Provider secrets vault (`v4/secrets.py`), observability, connectors,
- Feature flags (config sections + DEFAULT_FLAGS), backup/restore, launchd ops

## What must be connected
- `llm/manager` + `v4/providers` + `knowledge/connectors` → ProviderGateway (ADR-03)
- Per-service sqlite → storage_manifest + migration runner + outbox (ADR-05)
- `SydneyJobRuntime` → leases/reaper/idempotency/checkpoints/DLQ (ADR-06)
- Flag pattern → FlagRegistry + `/api/v5/flags` (ADR-07)
- Existing IDs → `rama://` URN resolution layer (ADR-04)
- Auth accounts → `identity_links` + account-settings completion (ADR-01)

## What must be newly built
- **Universal product shell** — left nav + conversation + adaptive right
  workspace + universal composer (Default/Think) — the Phase 1 centerpiece
- **Structured renderer v2** — block schema + registry + citation resolution
- **Shelf Notes** — personal knowledge surface (Phase 4 scope; contract now)
- **Browser engine** — Playwright/CDP session service (Phase 2; spike in P1)
- **Federated identity** — optional, deferred pending Q-01

## Decisions requiring attention (from user/orchestrator)
1. **Q-01 Federated identity** — recommend DEFER to Phase 4+ (keeps P1 small)
2. **Q-02 Browser engine** — recommend APPROVE Playwright/CDP direction,
   fund spike in WP-04-adjacent work
3. ~~Q-03 webapp role~~ — RESOLVED: webapp_2 deleted, webapp_1 sole surface
4. ~~Q-04 repo~~ — RESOLVED: same repo, `v5/*` branches

## Recommended next execution sequence
1. **WP-01** (FlagRegistry + contracts) — smallest, unblocks everything
2. **WP-02 + WP-03** parallel (storage manifest, URN registry)
3. **WP-04 + WP-05 + WP-06** parallel (gateway, task hardening, identity)
4. **WP-07 → WP-08 → WP-09** (renderer → shell → integration)
5. **WP-10** close-out

Single best next action: **start WP-01 on a `v5/phase1-flags` branch** —
it's pure-additive, unblocks all streams, and produces the flag/contract
substrate every other package depends on.

## Deliverables index
- `RAMA_V5_ARCHITECTURE_VALIDATION.md` — verified repo state + inventory
- `RAMA_V5_ADRS/` — ADR-01..07 + index (all Proposed-validated)
- `RAMA_V5_PHASE_1_IMPLEMENTATION_PLAN.md` — module design + deps + structure
- `RAMA_V5_PHASE_1_WORK_PACKAGES.md` — WP-01..10 with criteria
- `phase_0_implementation_map.txt` — (prior) discovery baseline
- `audits_ammends/RAMA_RETRIEVAL_SYSTEM.md` — retrieval map (prior)

## Blockers
None technical. Only decision-pending: Q-01 federated scope, Q-02 browser
spike approval — both documented, neither blocks WP-01 start.
