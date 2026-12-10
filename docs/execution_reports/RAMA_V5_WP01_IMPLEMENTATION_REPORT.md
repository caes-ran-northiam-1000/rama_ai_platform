# RAMA V5 — WP-01 Implementation Report

**Branch:** `v5/phase1-flags` · **Baseline:** `main @ 5e37b1e` · Date: 2026-11-26

## What was built

### A. Typed FlagRegistry — `rama_server/v5/flags.py`
- `FlagSpec` dataclass: `key` (dotted `v5.*`), `owner`, `default`, `phase`,
  `description`, `depends_on`, `kill_switch`, `security_sensitive`.
- `register()`/`get()`/`all_specs()` — duplicate keys rejected.
- `effective_flags(settings)` — merges `FlagSpec.default` ← config section
  value ← kill-switch; warns on unknown config keys; dependency pass forces
  dependents off when a dep is off (`source: "dependency-off"`).
- `flag_enabled(settings, key)` — single check, unknown → False.
- `kill(key)`/`killed_flags()` — process-local kill switches; can only force
  OFF, never ON; only honored on `kill_switch=True` specs.
- **8 V5 flags registered** (all default OFF): `v5.universal_shell`,
  `v5.resource_contracts`, `v5.provider_gateway`, `v5.task_runtime_v2`,
  `v5.structured_renderer`, `v5.identity_links` (security_sensitive),
  `v5.browser_session` (phase 2, security_sensitive), `v5.shelf_notes` (phase 4).
- Config mapping: `v5.universal_shell` → `config.json → "v5" →
  "universal_shell_v1"` (same `_v1` suffix convention as v4/sydney flags).

### B. Shared contracts — `rama_server/v5/contracts.py` (pydantic 2.13)
Adapted from `RAMA_V5_REUSABLE_SCAFFOLD/contracts/*.ts` to Python, matching
repo conventions (pydantic BaseModel, `schema_version` on every envelope):
- **URN/Resource:** `ResourceType` (15 types), `ResourceScope`,
  `ResourceRef.urn()`, `parse_urn()`, `ResourceEnvelope`, `ProvenanceRef`.
- **Task:** `TaskRun` (state machine, progress, budget, checkpoint,
  approval_ids, idem_key, lease_expires_at, attempts, trace_id).
- **Event:** `DomainEvent` + `EventKind` (12 kinds — unified activity log
  contract across services).
- **Evidence:** `EvidenceRecord` + `EvidenceStatus` (supplied/cited/
  validated/conflict/rejected — enum blocks forged statuses).
- **Approval:** `ApprovalRequest` + `ApprovalState` — caller requests,
  `decided_by` separate (no self-approval shape).
- **Artifact:** `ArtifactRecord`/`ArtifactVersion`/`ArtifactKind`.
- **Provider:** `ProviderCapability`, `DataClass` (RESTRICTED),
  `PolicyEnvelope` — ADR-03 boundary contract included per WP-01 scope.

### C. HTTP surface — `rama_server/routers/v5_flags.py`
- `GET /api/v5/flags` — effective map (auth-required via `require_user`).
- `GET /api/v5/flags/{key}` — single flag or 404.
- `GET /api/v5/urn/parse?urn=...` — validate/decompose URN (422 on invalid).
- Mounted in `app.py` after v4 routers (additive, no reordering).

## Files added/modified
- `rama-platform/backend/rama_server/v5/__init__.py` (new)
- `rama-platform/backend/rama_server/v5/flags.py` (new)
- `rama-platform/backend/rama_server/v5/contracts.py` (new)
- `rama-platform/backend/rama_server/routers/v5_flags.py` (new)
- `rama-platform/backend/rama_server/app.py` (import + 1 include_router)
- `rama-platform/tests/test_v5_wp01.py` (new — 21 tests)
- `RAMA_V5_WP01_IMPLEMENTATION_REPORT.md` (this file)

## Tests executed
- `pytest tests/test_v5_wp01.py` → **21 passed** (0.03s)
  - flag defaults/overrides/deps/kill-switch/unknown/security-marker
  - V4/Sydney flag isolation (no `v5.*` leakage into existing registries)
  - URN parse valid/invalid/all-types/roundtrip
  - all contract models: serialization roundtrip, enum constraints,
    idem_key normalization, approval shape, envelope provenance
- `pytest tests/test_v4_contracts.py test_v4_events.py test_v3_contracts.py`
  → **68 passed** (regression subset, 4.70s)
- `python -c "from rama_server.app import create_app"` → **import ok**

## V4 compatibility evidence
- Purely additive: new `v5/` package + new router; zero changes to existing
  modules' behavior. `app.py` diff = 1 import line + 1 `include_router`.
- V4/Sydney `DEFAULT_FLAGS` verified to contain no `v5.*` keys (test).
- All flags default OFF → enabling nothing changes any V4 code path.
- Flags gate availability only — `require_user` auth unchanged; no authz
  logic touched; no DB migrations; no frontend changes.

## Deviations from planned design
1. **Provider capability contract included** — WP-01 boundary said "if it
   belongs"; included as types-only (`PolicyEnvelope`, `ProviderCapability`,
   `DataClass`) since ADR-03 names it a Phase-1 contract and it's zero-cost.
2. **URN parse endpoint added** (`/api/v5/urn/parse`) — read-only validation
   helper for WP-03 resolver + frontend `urn.ts`; resolution itself is WP-03.
3. **No `v5` config section added to config.json** — flags work with absent
   section (all defaults); section can be added when first flag is enabled.
   Admin-overlay merge behavior unchanged.
4. **Scaffold TS contracts adapted to pydantic** (not copied) — repo backend
   is Python; field names snake_cased per Python convention; TS types remain
   the frontend contract reference for WP-07 renderer.

## Contract → consumer mapping
| Contract | Consumers (current) | Future WP |
|---|---|---|
| FlagSpec/effective_flags | `routers/v5_flags.py`, all V5 routers | WP-02..10 gating |
| ResourceRef/parse_urn | `routers/v5_flags.py` (parse), tests | WP-03 resolver, WP-06/07/08 |
| TaskRun | tests only (no runtime yet) | WP-05 task runtime |
| DomainEvent/EventKind | tests only | WP-05 events, unified log |
| EvidenceRecord | tests only | Phase 2-3 retrieval/evidence |
| ApprovalRequest | tests only | Phase 5 agents/automation |
| ArtifactRecord | tests only | WP-07 renderer, Phase 3 reports |
| PolicyEnvelope | tests only | WP-04 provider gateway |

## Remaining risks
- `settings.section("v5")` — verify `Settings.section()` tolerates missing
  section (returns {}); covered by `_Settings` stub but confirm against real
  `Settings` in integration test (WP-02 adds app-level test).
- Kill switches are process-local (not persisted) — documented; persistent
  kill = config edit (by design).
- `security_sensitive` is metadata only — enforcement is per-endpoint
  (documented in ADR-01; no authz change in WP-01).

## Recommended next work package
**WP-02** — storage manifest + migration runner (Stream A continues;
WP-03 URN resolver can run parallel on Stream B).

---

## WP-01R Remediation Addendum (architect review fixes)

### Contract enforcement boundaries (now explicit)
- **PolicyEnvelope** (`v5/contracts.py`): contract-level validation ONLY.
  `DataClass.RESTRICTED` now *requires* `require_local=True` or an explicit
  local-only `allowed_providers` list; `fallback_chain` entries must be
  within `allowed_providers`; `require_local` rejects non-local provider
  names in the allowlist; `local_only` derived property added. **Runtime
  enforcement is WP-04's job** — a valid envelope is not proof of routing.
- **ApprovalRequest**: `model_validator` enforces invariants — decided
  states require `decided_by`+`decided_at`; PENDING forbids decision
  metadata; `decided_by != requested_by` (separation of duties). `resolve()`
  and `cancel()` helpers are the only sanctioned transitions.
- **URN**: id segment now `[A-Za-z0-9_\-.]+` — `/` rejected (was ambiguous
  nested-path). No percent-encoding; malformed/unsupported ids → ValueError.
- **Flags**: non-bool config values are logged as errors and ignored
  (fall back to default — never coerced); unknown V5-section keys warned,
  never applied; `validate_registry()` runs at import — missing dep refs
  and cycles raise ValueError loudly.

### New tests (`tests/test_v5_wp01r.py` — 21 tests)
Approval invariants (valid+invalid), policy envelope (restricted/fallback/
local), URN robustness (nested/whitespace/roundtrip), flag config
validation, registry cycle+missing-dep detection, **real `load_settings`**
(not stub), **FastAPI integration**: `/api/v5/flags` 401 unauth / 200 auth,
single-flag 404, `/api/v5/urn/parse` 200/422, v4 health unaffected.

### Results
- `pytest tests/test_v5_wp01.py tests/test_v5_wp01r.py` → **42 passed**
- Full suite: see commit message / CI.

---

## WP-01R2 Addendum (final contract remediation)

- **Provider locality (A1):** substring matching replaced by canonical
  `provider_class()` — exact-match `LOCAL_PROVIDERS` registry; unknown names
  classify as remote-equivalent (fail-safe). `RESTRICTED` now *normalizes*
  `require_local=True` — an explicit allowlist can never admit remote/
  unknown providers; remote fallbacks and mixed allowlists rejected.
  Runtime routing remains WP-04's job.
- **Approval transitions (A2):** full transition matrix tested —
  PENDING→APPROVED/REJECTED/CANCELLED, EXPIRED system-driven (no decision
  metadata required), terminal states immutable via helpers. Documented:
  `model_copy(update=...)` bypasses validators — helpers are the only
  sanctioned path.
- **URN contract (A3):** documented — URN encodes `<type>/<id>` only;
  version+scope resolved separately by WP-03 resolver; identifier, never
  authz.
- **Hygiene (A4):** no `-wal`/`-shm`/`.sqlite3` artifacts committed on this
  branch (verified via `git ls-files`); committed finetuner `.log` files
  under `experiments/` are historical training logs — left in place
  (user data, not runtime artifacts).
- **Tests:** `test_v5_wp01.py` + `test_v5_wp01r.py` → **48 passed**;
  includes negative tests for remote allowlists, mixed lists, remote
  fallbacks, unrestricted restricted policies.
