# Plan 12 — P3 Claim–Evidence Inspector Execution Guide

**Status:** implemented, reported — pending MA review (not accepted).
**Branch:** `cathy_700` · **Baseline:** `e8c356aa` · **Scope:** P3-WP01/WP03 + FE-04 bounded slice.

## What was built

A read-only claim→evidence inspection journey inside the existing
Research workspace (`ResearchPage.tsx`):

1. `GET /api/v5/claims?research_artifact_id=<mission_id>` (existing route,
   owner-scoped) lists claims persisted for the selected mission.
2. `GET /api/v5/claims/{claim_id}/lineage` (**new**, `routers/v5_evidence.py`)
   resolves each evidence link through the existing `LineageService` +
   `build_resolvers` over `V5IndexService`, `SourceIntakeService` and the
   claim ledger. Read-only; bounded (`LineageLimits` UI budget).
3. Frontend: typed contracts in `lib/intake/intake.ts`
   (`researchEvidence`), adapter methods in `ramaAdapter.ts`, facade
   `api.evidence` in `client.ts`, inspector UI in `ResearchPage.tsx`.

## Verified contract findings

- **Mission→claims:** `v5/research/ledger.py:persist_synthesis_claims`
  stores `research_artifact_id = mission_id`; `list_claims` filters by it
  plus `owner_id`. Direct path confirmed — no new store.
- **Evidence IDs are namespaced** by `evidence_id_for`: `src:<id>`,
  `urn:<rama://…>`, `url:<…>`, `<provenance>:<marker>`. The lineage route
  decodes `src:`/`urn:` (our own contract) before resolution; `url:`/marker
  forms honestly report `no_resolver`/`unresolved`.
- **Resolution vocabulary:** `resolved` / `unresolved` (missing OR
  unauthorized — indistinguishable by contract) / `no_resolver` /
  `invalid_urn`. Citation router adds `version_unavailable`.
- **Nested-claim privacy:** claim-kind targets expose `{kind,id}` only —
  the raw claim record is never serialized (cross-owner boundary).
- **Assessment honesty:** `assessment_method == null` → "no assessment
  recorded"; relations map to descriptive labels, never "verified".

## Security posture

- Root claim: `_claim_for_actor()` — owner/admin, 404 without existence
  leak. Verified by `test_lineage_owner_isolation`.
- Flag `v5.claim_evidence` gates the route (404 while off).
- Response is an explicit allowlist (`_safe_claim`/`_safe_link`/
  `_safe_target`): no raw resolver records, paths, or unbounded content
  (excerpt capped at 600 chars; locator/provenance capped at 4 KB).
- Read-only: verified by `test_lineage_read_only`.

## Tests

`rama-platform/tests/test_v5_claim_lineage.py` — 6 tests, all passing:
flag-off 404, missing claim 404, two-owner isolation, response shape +
unresolved/no_resolver outcomes, URN decoding, read-only guarantee.
Regression: `test_v5_wp16.py`, `test_v5_citations.py`,
`test_v5_p2_research_ledger.py` — 49 passed total.
Frontend: `npx tsc --noEmit` clean.

## Limitations / deferred

- Playwright J8 journey not added (backend+component coverage only).
- `url:`/`prov:marker` evidence forms have no resolver by design — they
  display as unsupported, honestly.
- No claim-chain expansion in this slice (nested claim targets are
  identity-only).
- No assessment UI mutations; inspector is read-only.
- Plan 11 remains reported/pending MA acceptance.
