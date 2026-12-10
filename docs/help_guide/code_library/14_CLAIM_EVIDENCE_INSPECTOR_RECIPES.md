# 14 — Claim–Evidence Inspector Recipes (Plan 12)

Implementation cookbook for the claim→evidence inspection slice.
All snippets reflect the merged code on `cathy_700`.

## Architecture map

```
ResearchPage.tsx
  └─ researchEvidence (lib/intake/intake.ts)
       ├─ claimsForMission → GET /api/v5/claims?research_artifact_id=
       └─ claimLineage    → GET /api/v5/claims/{id}/lineage
            └─ routers/v5_evidence.py::claim_lineage
                 ├─ _claim_for_actor (owner/admin, 404-no-leak)
                 ├─ _lineage_service → LineageService + build_resolvers
                 │    ├─ passage/document → V5IndexService
                 │    ├─ source/source_snapshot → SourceIntakeService
                 │    └─ claim → ClaimLedgerService (domain-bound)
                 └─ _safe_claim/_safe_link/_safe_target serializer
```

## Evidence-ID contract (critical)

`v5/research/ledger.py:evidence_id_for` stores namespaced ids:
`src:<source_id>` · `urn:<rama://type/id>` · `url:<…>` · `<prov>:<marker>`.

The lineage route decodes `src:`/`urn:` before resolution
(`_decode_evidence_id`) — contract decoding, not guessing. `url:`/marker
forms have no resolver → honest `no_resolver`.

## Backend recipe — the route

```python
@router.get("/api/v5/claims/{claim_id}/lineage")
def claim_lineage(claim_id, request, p=Depends(require_user)):
    require_claim_ledger(request)
    claim = _claim_for_actor(request, claim_id, p)   # owner boundary
    lineage = _lineage_service(request, p)           # shared services
    resolved = lineage.resolve_claim(claim_id)       # bounded
    # per-link: decode evidence_id → resolve_evidence_ref → allowlist
```

`_lineage_service` reuses `app.state.v5_index_service` (cached),
`SourceIntakeService.shared(settings)` (try/except → resolvers absent),
and `UI LineageLimits` (100 links/claim, depth 3).

## Serializer rules

- `_safe_claim`: explicit key allowlist.
- `_safe_link`: link fields + bounded locator/provenance (4 KB cap).
- `_safe_target`: `{kind,id,version,content_hash,display{…}}` only;
  `display` pulls title/document_id/citation_id/source ids + excerpt
  capped 600 chars; **claim-kind targets → `{kind,id}` only** (never the
  nested claim record — cross-owner boundary).

## Frontend recipe

```ts
// intake.ts
export const researchEvidence = {
  claimsForMission: (id, limit=100) => callApi(() =>
    api.evidence.listClaims({ research_artifact_id: id, limit })),
  claimLineage: (claimId) => callApi(() =>
    api.evidence.claimLineage(claimId)),
}
```

`ResearchPage` keeps `InspectorState` (`idle|loading|ready|empty|
unavailable`) independent of report state; per-claim lineage lazily
fetched on expand; stale-request guard via `active` flag + mission-id
deps. Labels come from centralized `relationLabel`/`resolutionLabel`/
`claimStatusLabel` — descriptive record language only.

## Common mistakes (from Plan 12 coding set — all avoided)

No second store · no raw `resolve_claim()` return · no `K1`-as-stable-id ·
no status auto-promotion · no client-side authz · no "Verified" badge ·
report independent of inspector failure.

## Tests

`tests/test_v5_claim_lineage.py` — flag-off, missing, owner isolation,
shape+unresolved, URN decode, read-only. Fixtures via `register()` +
`_claim_with_links` helper; `v5.claim_evidence_v1` flag in test config.
