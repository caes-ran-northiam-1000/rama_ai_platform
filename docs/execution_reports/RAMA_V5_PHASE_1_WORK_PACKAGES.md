# RAMA V5 — Phase 1 Work Packages

**Deliverable D** · Each WP = bounded, testable, independently mergeable.
Branch: `v5/phase1-*` off `v4-stable-adelaide` (or main @ 8cbb039).
Rule: flag-off must equal V4 behavior; 605-test suite stays green per merge.

| WP | Title | Depends on | Parallel? | Completion criteria |
|---|---|---|---|---|
| WP-01 | FlagRegistry + contracts schemas | — | yes (A) | `v5/flags.py` + `v5/contracts.py`; `/api/v5/flags`; CI flag-completeness check; contract roundtrip tests |
| WP-02 | Storage manifest + migration runner | — | yes (A) | `storage_manifest.yaml` covers all sqlite; CI completeness check; `schema_migrations` runner; WAL/busy_timeout audit report; fixture roundtrip tests |
| WP-03 | Resource URN + resolver | WP-01 | yes (B) | `rama://` codec + `TYPE_REGISTRY` + `resolve()`; authz tests (cross-tenant 404); adopted in ≥1 existing link path |
| WP-04 | ProviderGateway contract + llm adapter | WP-01, WP-02 | yes (B) | `gateway/base.py` protocol + `PolicyEnvelope`; `llm/manager` adapter live for chat/embed; secret_ref + data-class tests; token ledger attribution |
| WP-05 | Task runtime hardening | WP-02 | yes (B) | lease+reaper, idem_key dedupe, checkpoint, DLQ columns; kill-9 recovery test; all 17 job kinds green |
| WP-06 | Identity hardening (account settings, identity_links table, session UI wiring) | WP-01 | yes (C) | `identity_links` additive migration; session list/revoke wired in UI; existing auth suite green; `Principal.via` extensible |
| WP-07 | Structured renderer foundation | WP-03 | yes (C) | `render/schema.ts` + registry + markdown→blocks; citation resolution via URN; component tests |
| WP-08 | Universal shell skeleton | WP-01, WP-03, WP-07 | no (D) | `shell/` components: LeftNav + Composer (Default/Think) + RightWorkspace tabs; flag-gated route; vitest + a11y tests |
| WP-09 | Shell integration (resources, search, archives) | WP-03, WP-08 | no (D) | URN links work across surfaces; conversation+resource search; archives/deleted UX; e2e smoke |
| WP-10 | E2E + docs + release prep | all | no (E) | Playwright shell flows; docs synced (AGENTS.md, MAPPINGS.md, openapi); route-inventory updated; Phase 1 exit report |

## Parallel workstreams
- **Stream A (backend foundations):** WP-01 → WP-02 → (WP-04, WP-05 parallel)
- **Stream B (identity/resources):** WP-01 → WP-03 → WP-06
- **Stream C (frontend):** WP-03 → WP-07 → WP-08 → WP-09
- **Stream D (integration/release):** WP-10 last

## Suggested order
1. WP-01 first (everything gates on flags+contracts) — small, unblocks all
2. WP-02 + WP-03 parallel (backend foundations)
3. WP-04 + WP-05 + WP-06 parallel (three backend tracks)
4. WP-07 → WP-08 → WP-09 (frontend vertical)
5. WP-10 close-out

## Per-WP required artifacts
code + tests + docstring/README touch + flag registration (WP-01 onward) +
route-inventory update if endpoints added + commit on `v5/*` branch.
