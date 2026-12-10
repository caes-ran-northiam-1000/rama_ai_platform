# Module — Claim–Evidence Inspector (Plan 12)

## Purpose

Let a user inspect what a persisted research claim is linked to, what the
system actually resolved, what assessment was recorded, and what remains
uncertain — inside the existing Research workspace. Traceability, not a
verification badge.

## Owners

- **Backend:** `routers/v5_evidence.py` (`GET /api/v5/claims/{id}/lineage`),
  `v5/evidence/claims.py` (ledger), `v5/evidence/lineage.py`
  (`LineageService`, `build_resolvers`), `v5/index_service.py`,
  `v5/intake/service.py`. No new persistence.
- **Frontend:** `lib/intake/intake.ts` (`researchEvidence`),
  `lib/api/ramaAdapter.ts` + `client.ts` (`api.evidence`),
  `components/research/ResearchPage.tsx` (`ClaimInspector`).

## Data flow

mission → `GET /api/v5/claims?research_artifact_id=` → claim list →
expand → `GET /api/v5/claims/{id}/lineage` → links + resolution +
allowlisted target display.

## Authorization

`_claim_for_actor` (owner/admin; 404 = missing-or-foreign). Resolvers
delegate authz to index/intake/claims owners. Snapshot ids cannot bypass
parent-source authz (resolver checks `intake.get` first).

## Flags

`v5.claim_evidence` (ledger + lineage route), `v5.citations`,
`v5.research_missions` — all pre-existing; none added.

## State model

Inspector is independent of mission/report state: `idle | loading |
ready | empty | unavailable`, plus per-claim `lineage` map
(`loading | ClaimLineage | error`). Stale-request guard on mission
switch. Report renders regardless of inspector failure.

## Dependencies

None new. Reuses `ApiResult`/`callApi`, session+CSRF adapter, existing
CSS classes (`src-item`, `badge`, `notice`, `panel-title-sm`).

## Tests

`tests/test_v5_claim_lineage.py` (6) + regression files; `tsc --noEmit`.

## Deferred

Claim-chain expansion, assessment mutation UI, Playwright J8, audit
findings display (`v5/evidence/audit.py` not yet surfaced).
