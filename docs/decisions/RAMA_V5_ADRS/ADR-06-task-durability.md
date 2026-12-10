# ADR-06 — Durable task execution and recovery

**Status:** Proposed (validated)
**Date:** 2026-11-26 · **Baseline:** main @ 8cbb039

## 1. Context
V5 needs durable task/agent execution: restart recovery, leases, idempotency,
checkpoints, cancellation, concurrency — for missions, agents, automation,
OWIS runs, exports, graph rebuilds.

## 2. Current implementation (verified)
- `sydney/jobs_runtime.py` — `SydneyJobRuntime`: enqueue/cancel/worker pool,
  `JobStore` (sqlite `sydney_jobs.sqlite3`, RLock-serialized), cooperative
  `JobContext` cancel, `make_handlers` registry.
- Registered kinds (all live): `sydney.reindex_collection`,
  `sydney.embed_collection`, `sydney.ingest_document`, `sydney.parse_document`,
  `sydney.export_user_data`, `sydney.index_document`,
  `sydney.summarize_document`, `sydney.connector_sync`,
  `v4.workflow_tick`, `v4.workflow_run`, `v4.report_generate`,
  `v4.portability_export`, `v4.portability_import`, `v4.graph_rebuild`,
  `v4.retention_sweep`, `v4.web_monitor_tick`, `v4.research_run` —
  lazy imports, try/except-isolated (`_v4_handlers`).
- `platform_hardening/sydney_jobs.py` — `Job`, `JobContext`.
- Audit residual: in-process (not OS-level) agent isolation; cross-process
  SQLite stress test pending.

## 3. V5 requirements
Durable orchestration, approvals, notifications, resumable long-running work.

## 4. Recommended decision
**Extend `SydneyJobRuntime` into the canonical task substrate.** Add: lease
expiry + reaper for orphaned jobs, idempotency keys on enqueue, checkpoint
callbacks for long jobs, attempt counters + dead-letter state, per-tenant
concurrency limits. Rename surface to `task runtime` only if needed — the
machinery stays.

## 5. Alternatives
- **A. New queue product (Celery/RQ/Dramatiq):** rejected prematurely — adds
  broker + worker infra; current sqlite+RLock may suffice for single-node;
  revisit only if multi-host or throughput demands prove it.
- **B. Status quo:** rejected — no lease/reaper/idempotency = V5 missions
  can't guarantee recovery semantics.

## 6. Trade-offs
+ Reuses proven runtime + all 17 registered kinds; + sqlite durability
  matches ADR-05; − single-node ceiling; − must engineer lease/reaper
  carefully (split-brain on crash).

## 7. Security/migration/compat
- Idempotency key = (kind, payload_hash, tenant) — dedupe at enqueue.
- Job payloads: no secrets (secret_ref only); untrusted outputs quarantined.
- Migration: additive columns (`lease_expires_at`, `attempts`, `idem_key`,
  `checkpoint`) via PRAGMA-guarded ALTER; existing jobs unaffected.
- Agent isolation upgrade (OS-level) tracked separately — Phase 5 concern.

## 8. Dependencies & sequence
Depends on: ADR-05 (sqlite rules). Sequence: (1) lease+reaper → (2) idempotency
→ (3) checkpoints → (4) DLQ + metrics → (5) stress test → (6) docs.

## 9. Acceptance criteria
- Kill -9 mid-job → reaper recovers or marks failed within lease window.
- Duplicate enqueue with same idem_key → single execution.
- Checkpoint resume test for a long job kind.
- Cross-process stress test green (shared with ADR-05).
- All 17 existing kinds still pass their tests.

## 10. Status
**Proposed — validated.**
