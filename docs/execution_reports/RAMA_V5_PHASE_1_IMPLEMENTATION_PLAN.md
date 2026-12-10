# RAMA V5 — Phase 1 Implementation Plan

**Task 001 deliverable C** · Phase 1: Secure platform foundations + universal product shell
Baseline: `main @ 8cbb039` · ADRs: `RAMA_V5_ADRS/` (all Proposed-validated)

## 1. Phase 1 scope (from master plan Part III)
Workstream A — Identity/runtime trust; Workstream B — Provider gateway;
Workstream C — Universal product shell; Workstream D — Contracts/flags/events.

## 2. Module-by-module design

### M1 — FlagRegistry (`backend/rama_server/v5/flags.py`) — NEW
- Typed `FlagSpec(name, owner, default, phase, depends_on, kill_switch, desc)`
- `register()` at import; `effective_flags(settings)` merges config sections
  over defaults; `GET /api/v5/flags` (auth-required) returns effective map.
- Reuses: config-section storage (ADR-07). Replaces nothing.
- Tests: registry completeness CI check, dep auto-enable, flag-off regression.

### M2 — ProviderGateway contract (`backend/rama_server/v5/gateway/`) — NEW
- `ProviderGateway` protocol: `chat()`, `embed()`, `rerank()`, `fetch()`,
  `transcribe()`; `PolicyEnvelope` (data_class, allowed_providers, fallback,
  budget); `secret_ref` resolution via `v4/secrets.py`.
- Adapters: `llm/manager` (chat/embed), `v4/providers`, `knowledge/connectors`.
- Tests: capability routing, fallback, secret_ref, data-class enforcement.

### M3 — Resource URN + registry (`backend/rama_server/v5/resources.py`) — NEW
- `rama://<type>/<id>` codec; `TYPE_REGISTRY` (type→service, db, authz fn);
  `resolve(urn, principal)` → resource or 404 (never leak existence).
- Adopt in: chat source links, artifact refs, task refs — additive.
- Tests: codec roundtrip, cross-tenant 404, authz separation.

### M4 — Storage manifest + migration runner (`backend/rama_server/v5/storage.py`) — NEW
- `storage_manifest.yaml` (service→db→schema_ver→owner→backup_class);
  CI completeness check; `schema_migrations` table; WAL/busy_timeout audit.
- Tests: manifest check, migration roundtrip on fixture DBs.

### M5 — Task runtime hardening (`sydney/jobs_runtime.py` extend) — ADAPT
- Add `lease_expires_at`, `attempts`, `idem_key`, `checkpoint`, `dlq_state`;
  reaper loop; idempotent enqueue; checkpoint callbacks.
- Tests: kill-9 recovery, dedupe, checkpoint resume, existing 17 kinds green.

### M6 — Universal shell frontend (`frontend/src/shell/` + adapt App.tsx) — NEW+ADAPT
- Left nav (retractable, conversation list), center conversation, right
  adaptive workspace (tabs: sources/files/notes/artifacts/tasks/browser*),
  universal composer (Default/Think modes), shared resource identity via M3.
- Reuse: existing pages/components; `lib/api.ts`, `lib/v4Api.ts`, themes,
  command palette. Scaffold: `RAMA_V5_REUSABLE_SCAFFOLD/frontend/*` patterns
  (tokens.css, panel-contract.ts, composer/types.ts) adapted to repo style.
- Tests: vitest component tests, a11y, responsive, flag-gated routes.

### M7 — Structured renderer foundation (`frontend/src/render/`) — NEW
- Content schema (blocks: text/table/chart/diagram/code/citation/artifact);
  renderer registry; markdown→blocks; citation resolution via M3.
- Tests: schema validation, renderer registry, citation integrity.

### M8 — Identity hardening (`legacy/accounts.py` + `routers/auth.py` extend) — ADAPT
- Phase 1 scope: account-settings completeness, session list/revoke UI wiring,
  `identity_links` table (additive, unused until ADR-01 federated decision),
  `Principal.via` extensibility.
- Tests: existing auth suite green + new session-management tests.

### M9 — Events/contracts (`backend/rama_server/v5/contracts.py`) — NEW
- Task/event/evidence/artifact schemas (from scaffold `contracts/*.ts`
  adapted to Python pydantic); shared by M2/M5/M6.
- Tests: schema roundtrip, version compat.

## 3. Dependency graph
```
M1(flags) ──► everything (gate all V5 surfaces)
M9(contracts) ──► M2, M3, M5, M6, M7
M4(storage) ──► M5, M2(policy persistence)
M3(resources) ──► M6(shell links), M7(renderer citations)
M2(gateway) ──► M6(composer calls), M7(render fetch)
M5(tasks) ──► M6(task surfaces), Phase 5
M8(identity) ──► M6(account UI), Phase 4 sharing
M6(shell) depends on: M1,M3,M7 + existing pages
M7(renderer) depends on: M3,M9
```

## 4. Proposed repo structure (additive)
```
rama-platform/backend/rama_server/v5/
  __init__.py  flags.py  contracts.py  resources.py  storage.py
  gateway/{__init__,base,adapters_llm,adapters_providers,adapters_connectors}.py
  routers/{flags,resources,gateway}.py
rama-platform/frontend/src/
  shell/{AppShellV5,LeftNav,Composer,RightWorkspace}.tsx
  render/{schema.ts,registry.tsx,blocks/*}.tsx
  lib/{v5Flags.ts,v5Api.ts,urn.ts}
rama-platform/tests/test_v5_{flags,contracts,resources,storage,gateway,tasks}.py
rama-platform/frontend/src/**/__tests__/v5-*.test.tsx
```

## 5. Test strategy
- Backend: extend `rama-platform/tests/` — contract tests per module +
  integration (flag-on/off), authz matrix additions, migration runner tests.
- Frontend: vitest for shell/render/urn; Playwright e2e for shell flows
  (extend e2e-v4 project pattern).
- Regression: full 605-test suite must stay green on every WP merge.
- Security: SSRF/authz/secret_ref tests per ADR acceptance criteria.

## 6. Incremental sequence (maps to work packages)
WP-01 flags+contracts → WP-02 storage manifest+runner → WP-03 URN registry →
WP-04 gateway contract+adapters → WP-05 task runtime hardening →
WP-06 identity hardening → WP-07 renderer foundation → WP-08 shell skeleton →
WP-09 shell workspace integration → WP-10 e2e+docs.

## 7. Acceptance criteria (Phase 1 exit)
- All V5 surfaces flag-gated; flag-off = byte-identical V4 behavior.
- Universal shell renders: left nav + conversation + composer (Default/Think)
  + adaptive right workspace; resource links resolve via URN.
- ProviderGateway routes chat/embed through policy envelope; secrets never
  plaintext; token ledger unified.
- Task runtime: lease/reaper/idempotency/checkpoint green; 17 kinds pass.
- 605+ backend tests green; new v5 tests ≥ module count; CI route-inventory
  updated; docs synced.
