# ADR-05 — Storage ownership and consistency

**Status:** Proposed (validated)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5 needs explicit storage ownership, migration, transaction, outbox/
idempotency and cross-process concurrency rules — without a risky big-bang
consolidation.

## 2. Current implementation (verified)
- Per-service sqlite under `settings.data_root`: `platform.sqlite3`,
  `knowledge.sqlite3`, `sydney_jobs.sqlite3`, `sydney_*.sqlite3`,
  `v4_{analysis,automation,collab,evidence,gov,graph,learning,memory,
  plugins,repro,research,temporal}.sqlite3`, `v4.sqlite3`,
  `v4_memory.sqlite3`, `web_sources.sqlite3`, `data/embeddings/*.sqlite3`.
- `platform_db.py` — shared platform tables; v4 services intentionally own
  dedicated DBs (see v4/http.py docstring).
- Migrations: additive/idempotent `PRAGMA`-guarded `CREATE TABLE IF NOT
  EXISTS`; NO transactional migration runner (audit residual).
- `sydney/jobs_runtime.py` — `JobStore` sqlite + RLock serialization.
- Audit residuals: cross-process SQLite stress test pending.

## 3. V5 requirements
Storage consistency, ownership, migration safety, backup/restore integrity.

## 4. Recommended decision
**Keep service-owned sqlite.** Add: (a) `storage_manifest` registry
(service → db file → schema version → owner → backup class); (b) WAL mode
audit + busy_timeout standardization; (c) transactional migration runner
(`schema_migrations` table per DB, forward-only, tested); (d) outbox pattern
for cross-service events (jobs runtime already the natural carrier).

## 5. Alternatives
- **A. Single consolidated DB:** rejected — violates service boundaries,
  couples failure domains, huge migration risk, loses per-service backup.
- **B. Postgres migration:** deferred — operational weight unjustified for
  single-node local-first product; revisit only if multi-host lands.

## 6. Trade-offs
+ Preserves V4 isolation + per-service backup; + incremental, testable;
− cross-service consistency still needs outbox/inbox discipline;
− more DBs to monitor (manifest mitigates).

## 7. Security/migration/compat
- Manifest is documentation-as-code; CI check: every sqlite file registered.
- Migration runner: versioned, transactional where DDL permits, tested on
  copies of prod DBs; rollback = restore backup (existing scripts).
- No data movement in Phase 1 — rules + runner only.

## 8. Dependencies & sequence
Depends on: ADR-06 (jobs carry outbox). Sequence: (1) manifest + WAL audit →
(2) migration runner → (3) outbox contract → (4) stress tests → (5) docs.

## 9. Acceptance criteria
- CI: manifest completeness check passes; migration runner roundtrip test
  on fixture DBs; WAL/busy_timeout present on all service DBs;
  cross-process stress test green (closes audit residual).

## 10. Status
**Proposed — validated.**
