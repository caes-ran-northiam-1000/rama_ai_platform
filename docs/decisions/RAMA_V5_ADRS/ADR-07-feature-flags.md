# ADR-07 — Feature flags and rollout strategy

**Status:** Proposed (validated)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5 ships incrementally behind flags; needs typed metadata, safe defaults,
ownership, dependencies, rollout and kill-switch semantics — without breaking
the existing config-flag pattern.

## 2. Current implementation (verified)
- `config.json` sections: `"sydney"`, `"v4"`, `"owis"`, flat `"features"` —
  merged by `settings.load_settings`; `main_configs/admin/config.json`
  deep-merges OVER root (admin wins).
- `sydney/integration.py` — `DEFAULT_FLAGS` registry + `sydney_flags(settings)`.
- `v4/http.py` — `DEFAULT_FLAGS` + `v4_flags()`/`require_v4` (404 when off).
- `v4_owis.py` — owis flags; `v4_atlas` (reverted) used same pattern.
- Pattern: `flag → 404 semantics`, default OFF in code, enabled via config.

## 3. V5 requirements
Feature-flag strategy for gradual rollout, safe defaults, kill switches,
dependency-aware enablement, no scattered booleans.

## 4. Recommended decision
**Keep config-section pattern; add a `FlagRegistry`** — typed entries
(name, owner, default, phase, depends_on, kill_switch, description).
Registry validates: unknown flags warn, dependencies auto-resolve,
`GET /api/v5/flags` exposes effective state for ops + UI gating.
Sections stay the storage; registry is the contract layer on top.

## 5. Alternatives
- **A. External flag service (LaunchDarkly etc.):** rejected — local-first,
  adds SaaS dependency + network requirement.
- **B. Unmanaged booleans:** rejected — current drift risk already visible
  (atlas flags needed manual config adds; admin overlay shadows root).

## 6. Trade-offs
+ Zero config migration; + typed deps prevent half-enabled features;
+ ops visibility; − registry must stay in sync with config schema (CI check).

## 7. Security/migration/compat
- Flags never grant authz — they gate feature availability only; every
  endpoint still enforces Principal + ownership.
- Kill switch = config flip + restart (or hot-reload if implemented) —
  documented per flag.
- Admin overlay precedence documented; registry surfaces effective value.

## 8. Dependencies & sequence
Depends on: none. Sequence: (1) registry + types → (2) wire sydney/v4/owis
registrations → (3) /api/v5/flags endpoint → (4) CI drift check → (5) docs.

## 9. Acceptance criteria
- CI: every flag in code registered; every config flag known.
- Dependent flag auto-enables prerequisites or fails closed (404).
- `/api/v5/flags` returns effective map; frontend `useV5Flags()` hook.
- Flag-off = byte-identical V4 behavior (regression suite).

## 10. Status
**Proposed — validated.**
