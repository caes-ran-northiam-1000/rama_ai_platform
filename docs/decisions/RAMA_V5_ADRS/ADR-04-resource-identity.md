# ADR-04 — Canonical resource identity and URNs

**Status:** Proposed (validated)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5's "one connected system" requires a shared resource identity: opening a
source/note/report/task/artifact from any surface resolves to the same
canonical resource + permission scope.

## 2. Current implementation (verified)
- Per-service sqlite PKs everywhere: `knowledge.sqlite3` chunks/docs,
  `v4_*.sqlite3` missions/approvals/evidence/graph/etc.,
  `sydney_*.sqlite3` projects/canvas/exports/orgs, `platform.sqlite3`,
  `web_sources.sqlite3`.
- No cross-system URN scheme; references are ad-hoc IDs + foreign tables.
- `v4/contracts` module exists — contract patterns to extend.
- `platform_db.py` — shared platform tables (v4_* tables intentionally
  skipped; services own their DBs).

## 3. V5 requirements
Stable typed resource identifier at application boundary; progressive
migration; authorization separate from identity.

## 4. Recommended decision
**Introduce `rama://<type>/<id>` URN at the API/UI boundary.** Type registry
maps URN type → owning service + DB + authz check. Internal PKs unchanged;
URN is a resolution layer, not a storage rewrite. New `resource_registry`
module resolves URN → (service, id, visibility scope).

## 5. Alternatives
- **A. UUIDv7 everywhere + single ID space:** rejected — big-bang migration,
  breaks every existing FK.
- **B. Status quo (per-service IDs):** rejected — can't satisfy "same
  resource from any surface" without ambiguity.

## 6. Trade-offs
+ No data migration; + additive; + enables unified search/links/permissions;
− every surface must route through registry (incremental adoption).

## 7. Security/migration/compat
- URN carries NO authority — authz always server-side via owning service.
- Registry is read-only resolver; writes stay in owning services.
- Backward compat: existing raw IDs keep working; URN is canonical form.

## 8. Dependencies & sequence
Depends on: nothing hard; pairs with ADR-05. Sequence: (1) type registry +
URN codec → (2) resolver service → (3) adopt in chat/source/artifact links →
(4) unified search → (5) tests.

## 9. Acceptance criteria
- URN codec roundtrip tests for all registered types.
- Resolver authz tests: cross-tenant URN → 404/403 (never leak existence).
- Existing ID-based routes unchanged and green.

## 10. Status
**Proposed — validated.**
