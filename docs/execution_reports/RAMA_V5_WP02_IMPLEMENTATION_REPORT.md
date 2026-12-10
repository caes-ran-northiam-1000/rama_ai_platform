# RAMA V5 — WP-02 Implementation Report

**Branch:** `v5/phase1-storage` · **Base:** `main @ 5e37b1e` · Date: 2026-11-26

## What was built

### A. Storage manifest — `rama_server/v5/storage_manifest.yaml`
Canonical registry of **26 database entries** covering every SQLite store
found in the repo (verified by full code inventory):
- Core: `platform`, `knowledge`, `embeddings_shards` (pattern), `accounts`
- Sydney: `sydney_jobs`, `sydney_rate_limits`, `sydney_projects`,
  `sydney_orgs`, `sydney_notifications`
- V4: `v4`, `v4_memory`, `v4_research`, `v4_temporal`, `v4_graph`,
  `v4_collab`, `v4_evidence`, `v4_analysis`, `v4_repro`, `v4_automation`,
  `v4_learning`, `v4_plugins`, `v4_gov`
- OWIS: `owis_web_sources`, `owis_evidence`, `owis_remote_approvals`
- Flagged: `observability_legacy` (`.rama/observability.sqlite3` — no
  rama_server owner found; marked VERIFY)

Each entry records: owner module, consumers, schema mechanism, migration
location, WAL/busy_timeout/FK policy, schema-version stamp, backup coverage,
risk notes. **Key findings encoded:** `sydney_jobs`/`sydney_projects`/
`sydney_orgs`/`sydney_notifications`/`sydney_rate_limits`/embedding shards
have NO WAL/busy_timeout (top cross-process risks); `accounts` deliberately
uses DELETE journal; `platform.sqlite3` holds legacy parallel `v4_*` tables.

### B. Loader + completeness check — `rama_server/v5/storage.py`
- `load_manifest()` → `StorageManifest`/`DbEntry` dataclasses; `{data_root}`/
  `{users_root}` path resolution.
- `iter_sqlite_files(root)` — discovers `*.sqlite3` (skips sidecars).
- `check_completeness(manifest, data_root, users_root)` → `{covered,
  uncovered, stale_entries, pattern_entries, discovered_count}` — detects
  unregistered DBs on disk and manifest entries pointing nowhere.
  Pattern entries (e.g. `{collection_id}`) cover whole directories.

### C. Migration runner — `MigrationRunner` (same file)
- `Migration(version, name, apply)` — callable(conn) or SQL string;
  `checksum` (sha256 of source) detects definition drift.
- `schema_migrations` ledger: version PK, name, checksum, applied_at,
  status(applied/failed), error — created inside the migration tx.
- Guarantees (all tested):
  - **Ordered + idempotent** — `plan()` skips applied; re-run is no-op.
  - **Transactional** — `BEGIN IMMEDIATE`; any failure → ROLLBACK;
    SQL-string migrations split into statements (executescript would break
    the tx — documented deviation fix).
  - **Never silent** — failures recorded `status='failed'` + error text;
    `retry_failed()`/`apply_all()` re-attempts (INSERT OR REPLACE ledger).
  - **Concurrency** — BEGIN IMMEDIATE serializes writers; locked DB →
    per-migration `status:"busy"` result, `status()` reports `busy:true`
    instead of crashing; never guesses state.
  - **Dry-run** — `plan()`/`apply_all(dry_run=True)`; `status()`/`_ledger`
    are read-only (no ledger DDL on read path).
  - **Backup** — `backup_db()` via SQLite backup API (mirrors
    `scripts/backup_restore.py`).
- **NOT wired into app startup** — explicit invocation only (ops/scripts),
  per WP-02 constraint.

## Files added
- `rama-platform/backend/rama_server/v5/storage_manifest.yaml` (new)
- `rama-platform/backend/rama_server/v5/storage.py` (new, ~340 lines)
- `rama-platform/tests/test_v5_wp02.py` (new — 14 tests)
- `docs/v5/RAMA_V5_INTEGRATION_ACCEPTANCE_FRAMEWORK.md` (review standard)
- `RAMA_V5_WP02_IMPLEMENTATION_REPORT.md` (this file)

## Tests executed — `pytest tests/test_v5_wp02.py` → **14 passed**
manifest load/coverage/required-fields · completeness (unregistered detection,
shard patterns) · fresh migration · idempotent rerun · sequential upgrade ·
failed-migration rollback+record · failed→fixed retry · concurrent busy→apply ·
dry-run read-only · backup/restore roundtrip · checksum stability ·
duplicate-version rejection.

**V4 regression:** full suite on the sibling branch run —
`pytest tests -x -q` → **626 passed, 1 xpassed** (113s) — WP-02 adds zero
changes to existing modules (new files only).

## V4 compatibility evidence
- Zero modifications to existing backend code — `v5/storage.py` +
  `storage_manifest.yaml` are new files; nothing imports them yet.
- No migrations run against real DBs; runner tested on tmp_path fixtures.
- Manifest documents (does not change) current WAL/busy_timeout reality.

## Security & data-integrity analysis
- Runner never marks incomplete migrations successful (rollback + failed
  ledger row + exception).
- BEGIN IMMEDIATE prevents two processes mid-migration; busy is surfaced,
  not swallowed.
- Ledger checksum enables drift detection (same version, different SQL).
- No secrets in manifest; paths are config-derived.
- Backup uses online backup API — safe on live DBs.

## Deviations
1. Manifest is YAML (not .py) — human/auditor-editable, matches "documentation
   as code" intent; loader uses pyyaml (already a dependency).
2. `observability_legacy` entry flagged VERIFY — no owning module found;
   honest unknown rather than guessed owner.
3. No auto-startup migration hook (per constraint) — runner is invoked by
   future ops scripts/WPs explicitly.

## Remaining risks
- Manifest completeness test covers repo `data/`+`users/` roots; env-overridden
  `RAMA_DATA_ROOT` outside those roots needs `--root` awareness (documented).
- WAL/busy_timeout gaps on 6 sydney stores are DOCUMENTED, not fixed —
  fixing them is a behavior change needing its own WP (recommend WP-02b).
- `.rama/observability.sqlite3` ownership unresolved.
- Migration runner unproven against the 27 real schemas — first real use
  should be a reviewed dry-run (`status()`/`plan()`) per DB.

## Recommended next work package
**WP-03** — Resource URN resolver (`rama://` → service/authz), building on
WP-01 contracts; or **WP-02b** — pragma normalization (WAL/busy_timeout) on
the 6 flagged sydney stores if data-safety is prioritized first.

---

## WP-02R Addendum (correctness hardening)

- **B1 Checksum drift:** `status()` now reports `drifted[]` (applied version
  whose recorded checksum ≠ current definition); `plan()`/`apply_all()`
  BLOCK on drift with `MigrationError` — historical checksum never silently
  replaced. `resolve_drift(version, acknowledge)` = auditable resolution:
  requires non-empty reason, preserves applied_at, records
  `drift-acknowledged:` in ledger error field, does NOT re-run migration.
- **B2 Runner hardening:** new tests — drift block+report, auditable
  resolve, extra scan roots + unscanned reporting, dry-run filesystem
  purity (status() no longer creates DB file/dirs on read path).
- **B3 Manifest honesty:** `check_completeness(..., extra_roots=)` — every
  scanned root reported in `roots_scanned`; missing roots in
  `unscanned_roots`; `unresolved_owner` flags entries like
  `observability_legacy`. No global-completeness claim without examination.
- **Guarantees (explicit):** ordered/idempotent/transactional application,
  busy-surfaced concurrency, failed-state recording, dry-run read-only,
  drift-blocking, auditable drift resolution, online backup helper.
  NOT guaranteed: cross-host locking, automatic startup migration,
  pragma normalization (WP-02b assessment pending).
- **Tests:** `test_v5_wp02.py` → **18 passed** (was 14; +4 WP-02R).
