# WP02b — SQLite pragma / concurrency safety assessment

Scope: evidence-based review of six SQLite store families under `data/`. No repository files were changed. All `file:line` references are relative to `/Users/northiamran/Desktop/code/rama_main_2026_002` unless noted otherwise.

Important distinction used throughout:

- `PRAGMA journal_mode` is persistent database state. Once a writable connection sets WAL, later connections use WAL even if they do not set the pragma.
- `PRAGMA busy_timeout` is per-connection. It must be set on every connection, including CLI writers and read-only probes.
- `PRAGMA foreign_keys` is also per-connection.
- Python `sqlite3.connect(..., timeout=N)` supplies the underlying busy wait even when code does not execute `PRAGMA busy_timeout`; the inspected services rely on this implicit behavior unless they explicitly set the pragma.

Observed on-disk state in `data/` at assessment time:

| Store | `journal_mode` observed | Notes |
|---|---:|---|
| `sydney_jobs.sqlite3` | `delete` | 6.6 MB, one `sydney_jobs` table |
| `sydney_rate_limits.sqlite3` | `delete` | small counter table |
| `sydney_projects.sqlite3` | `delete` | projects/canvas/export tables |
| `sydney_orgs.sqlite3` | `delete` | orgs/members tables |
| `sydney_notifications.sqlite3` | `delete` | notifications table |
| `data/embeddings/*.sqlite3` | `wal` | 21 shards inspected, all WAL |

`PRAGMA busy_timeout` and `foreign_keys` are connection-local, so the on-disk values are not meaningful; the code quotations below are the authority.

---

## 1. `data/sydney_jobs.sqlite3`

### Owner and lifecycle

Primary owner: `rama-platform/backend/rama_server/sydney/platform_hardening/sydney_jobs.py` (`JobStore`).

Runtime owner: `rama-platform/backend/rama_server/sydney/jobs_runtime.py` (`SydneyJobRuntime`).

`SydneyJobRuntime` constructs the store at `jobs_runtime.py:617-619`:

```python
class SydneyJobRuntime:
    """Owns the JobStore + WorkerPool lifecycle for the app."""

    def __init__(self, app_state: Any, data_root: Any, *, workers: int = 2) -> None:
        self.store = JobStore(Path(data_root) / "sydney_jobs.sqlite3")
```

The runtime is created lazily by `RamaSydneyRuntime.jobs` at `sydney/integration.py:317-325` and started/stopped by the FastAPI lifespan at `app.py:87-95`. `SydneyJobRuntime.start()` creates a `WorkerPool` on the same `JobStore` at `jobs_runtime.py:643-648`; default workers = 2.

### Connection creation sites

| Site | Connection type | Evidence |
|---|---|---|
| `sydney/platform_hardening/sydney_jobs.py:77-82` | Persistent shared connection, `check_same_thread=False`, guarded by per-instance `threading.RLock` | `self._lock = threading.RLock()` then `self._connection = sqlite3.connect(str(self.path), check_same_thread=False)` |
| `sydney/jobs_runtime.py:617-619` | Persistent backend runtime connection | constructs `JobStore(...)`; used by API enqueue/cancel/status and all worker threads |
| `sydney/integration.py:309-314` | **Second persistent `JobStore` connection** | `job_store` property lazily creates `JobStore(self.data_root / "sydney_jobs.sqlite3")` for health checks |
| `sydney/integration.py:357-370` | Per-probe read-only connection | `_job_db_ro()` opens `file:{path}?mode=ro`, `uri=True`, `timeout=1.0` |
| `scripts/v4_tick_enqueue.py:12-33` | Per-run external writer | `sqlite3.connect(JOBS_DB)` with no pragma calls |
| `scripts/corpus_watch_enqueue.py:146-151,303-305` | Per-run external writer | `_connect()` uses `timeout=30`, `PRAGMA busy_timeout=30000`, `PRAGMA foreign_keys=ON`; then `executescript(_JOBS_SCHEMA)` |
| `rama_dpi/store.py:117-122` | Per-operation external GUI writer/reader | `sqlite3.connect(str(path), timeout=30)`, `PRAGMA busy_timeout=30000`, `PRAGMA foreign_keys=ON` |
| `rama_dpi/store.py:145-151,157-165,199-221,349-417` | Per-operation opens/closes | `job_counts`, `list_jobs`, `cancel_job`, `enqueue_files` each call `_connect()` |
| `scripts/backup_restore.py:98-110` | Online backup reader | source opened `mode=ro`, copied through `Connection.backup()` |

Important: `RamaSydneyRuntime.job_store` and `SydneyJobRuntime.store` are **two separate `JobStore` objects and two separate SQLite connections** to the same file. The health check path calls `self.job_store` at `integration.py:482-487`, while API/job work uses `rt.jobs.store`. Each `JobStore` has its own `RLock`; the locks do not coordinate across the two objects or across processes.

### Current pragma behavior

`JobStore.__init__` contains no `PRAGMA journal_mode`, `PRAGMA busy_timeout`, or `PRAGMA foreign_keys`:

```python
self._lock = threading.RLock()
self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
self._connection.row_factory = sqlite3.Row
self._connection.executescript(_SCHEMA)
```

Effective backend behavior:

- `journal_mode`: no pragma; current file is `delete`.
- `busy_timeout`: implicit through `sqlite3.connect` default `timeout=5.0` → about 5 seconds.
- `foreign_keys`: default OFF; schema has no declared FK constraints.
- Synchronization: every public method uses `self._lock` (examples: `enqueue` at `sydney_jobs.py:111-140`, `claim` at `142-174`, `complete`/`fail`/`cancel` at `190-253`).

External writers differ:

- `scripts/v4_tick_enqueue.py:13` uses plain `sqlite3.connect(JOBS_DB)` → default ~5s busy wait, no FK pragma, no journal pragma.
- `scripts/corpus_watch_enqueue.py:147-150` uses 30s busy timeout and FK ON, no journal pragma.
- `rama_dpi/store.py:118-121` uses 30s busy timeout and FK ON, no journal pragma.

### Writers and concurrency

In-process writers/readers:

- FastAPI request threads call `rt.jobs.enqueue()` / `cancel()` / `status()` through `routers/sydney.py:92-135`.
- `WorkerPool` threads call `store.claim()`, `complete()`, `fail()`, `cancel()`, `set_progress()`, `heartbeat()`-equivalent state transitions through `sydney_workers.py:190-251`.
- Health/metrics probes use `_job_db_ro()` (`integration.py:357-442`) and the separate `job_store` connection.
- V4/OWIS job producers enqueue through the same runtime (`routers/v4_research.py:623-631`, `routers/v4_graph.py:381-386`, `v4/studio/routers.py:141-146`, `v4/owis/monitoring.py:1082-1087`).

External writers:

- `scripts/v4_tick_enqueue.py` runs from launchd every 300 seconds (`rama-platform/deploy/launchd/com.rama.v4ticks.plist:4-10`).
- `scripts/corpus_watch_enqueue.py` runs daily at 04:15 (`rama-platform/deploy/launchd/com.rama.corpuswatch.plist:4-11`).
- `rama_dpi` is a separate GUI process that can enqueue, list, read counts, and cancel jobs directly (`rama_dpi/store.py`, `rama_dpi/pages.py:63-83,710-760`).
- `scripts/backup_restore.py` reads the DB through the online backup API; it is not an ordinary writer but is a concurrent reader.

Locking/retry behavior:

- `JobStore.claim()` performs SELECT then conditional UPDATE inside `with self._lock, self._connection` (`sydney_jobs.py:144-173`). The UPDATE predicate re-checks `status='queued'` or expired lease, so two in-process workers cannot both claim the same row through one `JobStore`.
- There is **no retry loop** for `sqlite3.OperationalError: database is locked`; callers see the exception after the connection busy wait expires.
- External processes do not share the backend `RLock`; correctness relies on SQLite locking plus idempotency keys / conditional updates.

### WAL / busy_timeout assessment

**WAL is appropriate but should be a staged change, not a drive-by pragma edit.**

Why WAL fits:

- Multiple processes write/read the same DB.
- Backend has long-lived connections plus worker threads.
- Health/metrics/API reads can continue while workers update job rows.
- Current DELETE mode makes readers wait behind writers and makes external CLI writers more sensitive to lock timing.

Why it is highest-risk:

- External writers are heterogeneous and do not share the backend connection policy.
- `v4_tick_enqueue.py` has only the default ~5s busy wait.
- `corpus_watch_enqueue.py` and `rama_dpi` already use 30s, creating asymmetric timeout behavior.
- `JobStore` initialization runs schema DDL/migrations, so merely constructing the health-check `job_store` can write to the DB.
- WAL introduces `-wal`/`-shm` sidecars; backups must use SQLite-aware backup/restore rather than raw file copies.

Recommended `busy_timeout`: **30,000 ms for all `sydney_jobs` writers**, matching the strongest existing external writers (`corpus_watch_enqueue.py`, `rama_dpi`) and giving the backend/API/health paths enough headroom during WAL checkpoints and CLI bursts. If API latency becomes a concern, 10,000 ms is the minimum acceptable value, but `v4_tick_enqueue.py` must be updated from its implicit ~5s default.

Foreign keys: leave OFF unless the schema is later changed to declare real FK constraints.

---

## 2. `data/sydney_rate_limits.sqlite3`

### Owner and lifecycle

Owner: `rama-platform/backend/rama_server/sydney/ops/sydney_rate_limit.py` (`SQLiteRateLimiter`).

Lazy singleton creation: `sydney/integration.py:139-148`:

```python
if self._rate_limiter is None:
    from .ops.sydney_rate_limit import SQLiteRateLimiter
    self._rate_limiter = SQLiteRateLimiter(
        self.data_root / "sydney_rate_limits.sqlite3")
```

Used by `_sydney_rate_limit()` in `routers/sydney.py:69-75` and `rate_limit_allow()` in `integration.py:150-159`.

### Connection creation sites

Only one production connection site was found:

- `sydney/ops/sydney_rate_limit.py:18`: persistent shared connection, `check_same_thread=False`.

```python
self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
```

No external CLI/script writer to `sydney_rate_limits.sqlite3` was found. `scripts/sydney_expansion/.../sydney_rate_limit.py` is a duplicated/reference implementation, not the live backend path.

### Current pragma behavior

- `journal_mode`: no pragma; current file is `delete`.
- `busy_timeout`: implicit `sqlite3.connect` default ~5s.
- `foreign_keys`: default OFF; schema has no FK constraints.
- Synchronization: **no `threading.Lock`/`RLock`**.

### Writers and concurrency

`allow()` at `sydney_rate_limit.py:30-66` performs:

1. `SELECT window_start, count ...`
2. decide allow/deny
3. `INSERT ... ON CONFLICT` or `UPDATE count = count + 1`
4. `commit()`

This is a read-modify-write sequence. It is not atomic across threads or processes. The connection is shared with `check_same_thread=False`, and FastAPI can call it from the event loop (`retrieve` is `async def` and calls `_sydney_rate_limit` synchronously at `routers/sydney.py:51-61`) as well as from worker threads for synchronous endpoints.

Failure behavior: `rate_limit_allow()` catches all exceptions and allows the request (`integration.py:154-159`), so lock failures degrade to fail-open rather than 429/500.

### WAL / busy_timeout assessment

**WAL is unnecessary for the current observed topology.** The store is a tiny counter table, normally accessed through one backend process. WAL would not fix the real problem: the non-atomic SELECT→decision→UPDATE sequence can over-admit requests even with WAL.

Recommended changes before any journal-mode discussion:

- Add an in-process lock or, better, make `allow()` atomic with a single UPSERT/UPDATE statement.
- Set explicit `busy_timeout=10000`.
- Keep `journal_mode=DELETE` unless multi-process rate limiting is actually deployed; even then, correctness requires the atomic rewrite first.

Risk: medium for correctness, low for lock failure under current single-process deployment.

---

## 3. `data/sydney_projects.sqlite3`

### Owners and lifecycle

Primary owner: `rama-platform/backend/rama_server/sydney/workspace/services/projects_service.py` (`ProjectService`).

Runtime owner: `sydney/workspace_runtime.py:104-127` constructs `ProjectService` once per `WorkspaceRuntime`.

`WorkspaceRuntime` is created lazily by `RamaSydneyRuntime.workspace` at `integration.py:327-342`.

### Connection creation sites

| Site | Connection type | Evidence |
|---|---|---|
| `projects_service.py:130-140` | Persistent shared connection, `check_same_thread=False`, **no lock** | `sqlite3.connect(str(self.path), check_same_thread=False)` |
| `workspace_runtime.py:113-127` | One `ProjectService` instance per workspace runtime | `self.projects = ProjectService(...)`; `ExportArtifactService(self.projects, ...)` reuses its connection |
| `routers/admin.py:239-246` | Second lazily cached `ProjectService` instance | cached as `app.state.sydney_projects_service` |
| `sydney/orgs/routers/orgs.py:36-44` | Uses the same `sydney_projects_service` cache attribute as admin | may share the admin-created instance |
| `canvas/service.py:72-78` | Separate persistent connection to the same DB | `CanvasService.__init__` opens its own `sqlite3.connect` |
| `workspace/canvas/routers/canvas.py:40-46` | Lazily cached `CanvasService` on workspace runtime | `CanvasService(ws.projects.path, ws.projects)` |
| `workspace/intel/service.py:158-162` | Potential additional `CanvasService` instance | lazily creates `CanvasService(self.ws.projects.path, self.ws.projects)` |
| `workspace/export/artifacts.py:112-127` | **No new DB connection** | uses `getattr(projects, "_connection", projects)` |
| `v4/governance/_common.py:190-227` | Per-operation read-only/RW connections | `open_readonly()` / `open_rw()` via `dbutil.connect` |
| `v4/governance/retention.py:632-687` | Per-sweep RW writer to `sydney_export_artifacts` | `open_rw(path)` then UPDATE/DELETE + `conn.commit()` |
| `v4/analysis/citations.py:104-125` | Per-call read-only analytics connection | `_ro_connect(path)` → `dbutil.connect(..., mode=ro)` + `query_only=ON` |

Because admin/org routes and `WorkspaceRuntime` use different cache attributes, one backend process can hold **at least two `ProjectService` connections** to `sydney_projects.sqlite3`, plus one or more `CanvasService` connections.

### Current pragma behavior

`ProjectService.__init__` (`projects_service.py:130-140`):

```python
self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
self._connection.row_factory = sqlite3.Row
self._connection.executescript(_SCHEMA)
self._connection.commit()
```

- `journal_mode`: no pragma; current file is `delete`.
- `busy_timeout`: implicit ~5s.
- `foreign_keys`: default OFF; inspected schema has no `REFERENCES` clauses.
- Synchronization: **no lock**.

`CanvasService.__init__` (`canvas/service.py:72-78`) has the same pattern: persistent connection, `check_same_thread=False`, schema DDL, no pragma/lock.

`ExportArtifactService` inherits whatever policy the injected `ProjectService` connection has (`artifacts.py:120-123`).

Governance readers/writers use `dbutil.connect`, which explicitly sets `PRAGMA busy_timeout=10000` (`dbutil.py:63`) but does not enable WAL by default (`wal=False` in `connect`; `open_rw` does not pass `wal=True`).

### Writers and concurrency

Writers include:

- Project/document/summary CRUD from workspace API threads (`projects_service.py` methods throughout lines 261-705).
- Canvas PUT/comment/evidence mutations (`canvas/service.py:224-232,306-329,331-376,378-441`).
- Export artifact register/download/delete/expire (`export/artifacts.py:143-165,190-194,205-254,283-341,343-387`).
- Job workers updating document indexing state (`workspace_runtime.py` calls `mark_document_indexed`, `update_document_status`, etc.).
- V4 retention sweeps deleting/updating `sydney_export_artifacts` through a separate RW connection (`retention.py:632-687`).
- Admin/org project listing paths can create/use the second `ProjectService`.

Readers include canvas/project APIs, V4 analysis citation analytics, governance audits, and backup.

Locking/retry:

- No service-level lock on `ProjectService`, `CanvasService`, or `ExportArtifactService`.
- Several methods are check-then-write sequences (`get_project()` then UPDATE/INSERT). Concurrent requests can interleave.
- Canvas `_save_doc()` is a full-document UPDATE after load/normalize (`canvas/service.py:224-232,306-329`); concurrent canvas writes can lose updates even though SQLite serializes the final write.
- No explicit SQLite retry loop.

### WAL / busy_timeout assessment

**WAL is appropriate after connection-policy fixes.** This is a read-heavy store with multiple persistent connections and separate analytics/retention readers. WAL would let V4 analysis/governance reads continue during project/canvas/export writes.

However, WAL does not fix the more important issue: multiple unsynchronized service connections and read-modify-write logic can lose updates or hit transaction-state errors. Recommended order:

1. Add per-service `RLock` or move shared services to per-operation connections.
2. Set explicit `busy_timeout=10000` on every connection, including governance `open_rw/open_readonly` paths (already 10s via `dbutil`, but verify).
3. Enable WAL only after the above and after backup/restore validation.

Foreign keys: leave OFF; the schema does not declare FK constraints.

Risk: medium-high. Not as externally exposed as jobs, but has more in-process connection duplication and unsynchronized read-modify-write paths.

---

## 4. `data/sydney_orgs.sqlite3`

### Owner and lifecycle

Owner: `rama-platform/backend/rama_server/sydney/orgs/service.py` (`OrgService`).

### Connection creation sites

| Site | Connection type | Evidence |
|---|---|---|
| `orgs/service.py:64-70` | Persistent shared connection, `check_same_thread=False`, **no lock** | `sqlite3.connect(str(self.path), check_same_thread=False)` |
| `sydney/orgs/routers/orgs.py:24-33` | Lazily cached `OrgService` on `app.state.orgs_service` | org CRUD/member routes |
| `routers/admin.py:230-236` | Uses same `app.state.orgs_service` cache attribute | admin org inspection shares the Sydney singleton |
| `v4/http.py:374-383` | Lazily cached **second** `OrgService` on `app.state.v4_org_service` | v4 org membership lookup |
| `v4/studio/jobs.py:83-97` | Uses same `v4_org_service` cache attribute | v4 job publish org check shares the v4 instance |
| `projects_service.py:172-191` | Additional raw persistent connection to the same org DB | `ProjectService._orgs_connection()` opens `sqlite3.connect(str(path), check_same_thread=False)` lazily for membership reads |

Thus one backend process can have at least:

- one `OrgService` for Sydney/admin (`orgs_service`),
- one `OrgService` for v4 (`v4_org_service`),
- one or more raw org-read connections from each `ProjectService` instance.

### Current pragma behavior

`OrgService.__init__` (`orgs/service.py:64-70`):

```python
self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
self._connection.row_factory = sqlite3.Row
self._connection.executescript(_SCHEMA)
self._connection.commit()
```

- `journal_mode`: no pragma; current file is `delete`.
- `busy_timeout`: implicit ~5s.
- `foreign_keys`: default OFF; schema has no declared FK constraints.
- Synchronization: **no lock**.

`ProjectService._orgs_connection()` (`projects_service.py:185-186`) also has no pragma/lock and opens a read-write connection even though it is used for membership reads.

### Writers and concurrency

Writers:

- Org create/rename/delete and member add/remove through `/api/sydney/orgs*` (`orgs/service.py:115-219`).
- Possible concurrent project-service reads of `sydney_org_members` through `_org_role()` / `_member_org_ids()` (`projects_service.py:193-218`).

Readers:

- Org detail/member lists, project ACL checks, v4 membership checks, admin org inspection.

Locking/retry:

- `create_org`, `add_member`, `remove_member`, `rename_org`, `delete_org` use `with self._connection` transactions but no application lock.
- `add_member()` performs check-then-insert (`orgs/service.py:154-167`); concurrent adds can race and surface as `IntegrityError` rather than the intended `ValueError`.
- No retry loop.

### WAL / busy_timeout assessment

**WAL is appropriate and relatively low-risk.** Membership reads are frequent (project access, v4 checks) while org writes are rare. WAL lets readers proceed during occasional writes and reduces cross-connection blocking.

Recommended `busy_timeout`: 10,000 ms on all `OrgService` and `ProjectService._orgs_connection()` connections.

Foreign keys: leave OFF unless FK constraints are added to the schema.

Risk: medium-low. Correctness is mostly protected by primary keys/transactions, but the multiple unsynchronized connections and check-then-insert paths should be hardened.

---

## 5. `data/sydney_notifications.sqlite3`

### Owner and lifecycle

Owner: `rama-platform/backend/rama_server/sydney/notifications/service.py` (`NotificationService`).

### Connection creation sites

| Site | Connection type | Evidence |
|---|---|---|
| `notifications/service.py:56-63` | Persistent shared connection, `check_same_thread=False`, guarded by `threading.RLock` | `self._lock = threading.RLock()` then `sqlite3.connect(...)` |
| `notifications/service.py:176-189` | Lazily cached `NotificationService` on `app_state.notifications_service` | used by `emit_notification()` |
| `notifications/routers/notifications.py:19-29` | Same `notifications_service` cache attribute | API list/read endpoints share the singleton |

### Current pragma behavior

`NotificationService.__init__` (`notifications/service.py:56-63`):

```python
self._lock = threading.RLock()
self._connection = sqlite3.connect(str(self.path), check_same_thread=False)
self._connection.row_factory = sqlite3.Row
self._connection.executescript(_SCHEMA)
self._connection.commit()
```

- `journal_mode`: no pragma; current file is `delete`.
- `busy_timeout`: implicit ~5s.
- `foreign_keys`: default OFF; no FK constraints.
- Synchronization: all public methods use `self._lock` (`service.py:87-168`).

### Writers and concurrency

Writers:

- API read-state changes: `mark_read`, `mark_all_read` (`service.py:145-168`).
- `emit_notification()` → `svc.notify()` from worker threads and canvas comment path (`service.py:217-235`, `sydney_workers.py:177-188`, `canvas/routers/canvas.py:145-148`).

Readers:

- API list/unread/get endpoints and frontend polling.

Locking/retry:

- In-process access through the cached service is serialized by `RLock`.
- Lazy initialization is not locked; concurrent first calls could theoretically create two `NotificationService` instances before either caches, though the window is small.
- No external writers found.
- No retry loop.

### WAL / busy_timeout assessment

**WAL is acceptable but not urgent.** The store is read-heavy (polling) and written by worker/API threads, but the intended singleton + `RLock` already serializes in-process access. WAL would help if multiple service instances/processes appear or if polling reads ever move to separate connections.

Recommended `busy_timeout`: 10,000 ms.

Foreign keys: leave OFF.

Risk: low. This is one of the safer stores; WAL can be adopted opportunistically rather than as an emergency fix.

---

## 6. `data/embeddings/*.sqlite3` shards

### Owner and lifecycle

Owner: `rama-platform/backend/rama_server/rag/embeddings.py` (`EmbeddingStore`).

`KnowledgeIndex` owns one `EmbeddingStore` when `embed_dir` is supplied (`rag/index.py:126-131`); the app constructs it at `app.py:109` with `embed_dir=s.data_root / "embeddings"`.

### Connection creation sites

`EmbeddingStore` does **not** keep a persistent connection. Each public operation opens/closes a connection:

| Method | Site | Behavior |
|---|---|---|
| `connect()` | `embeddings.py:28-36` | `sqlite3.connect(self.path(collection_id), timeout=15)` then `PRAGMA journal_mode=WAL`, then schema DDL |
| `set()` | `embeddings.py:38-45` | per-operation write connection |
| `vectors()` | `embeddings.py:47-53` | per-operation read connection |
| `present()` | `embeddings.py:55-65` | per-operation read connection |
| `counts_by_document()` | `embeddings.py:67-73` | per-operation read connection |
| `delete_rowids()` | `embeddings.py:88-96` | per-operation write connection |
| `total()` | `embeddings.py:75-86` | **bypasses `connect()`**; raw `sqlite3.connect(p)` per shard |
| `delete_collection()` | `embeddings.py:98-100` | deletes `.sqlite3`, `-wal`, `-shm` files |

Important detail: `connect()` executes `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` on **every** call, including read paths (`vectors`, `present`, `counts_by_document`). That is usually harmless after first creation but means read operations still go through the writer-capable connection path and can take schema locks.

### Current pragma behavior

Normal shard connections (`embeddings.py:29-35`):

```python
conn = sqlite3.connect(self.path(collection_id), timeout=15)
conn.execute("PRAGMA journal_mode=WAL")
conn.execute(
    "CREATE TABLE IF NOT EXISTS vecs("
    "rowid INTEGER PRIMARY KEY, document_id TEXT NOT NULL, "
    "model TEXT NOT NULL, embedding BLOB NOT NULL)")
conn.execute("CREATE INDEX IF NOT EXISTS vecs_doc_idx ON vecs(document_id)")
```

- `journal_mode`: explicit WAL; all inspected shards are already `wal`.
- `busy_timeout`: implicit through `timeout=15` → about 15s; no explicit `PRAGMA busy_timeout`.
- `foreign_keys`: default OFF; no FK constraints.

`total()` (`embeddings.py:75-86`) uses `sqlite3.connect(p)` with default `timeout=5` → about 5s busy wait, no explicit WAL pragma. Because the shard files are persistently WAL, reads still use WAL, but the timeout policy is inconsistent with `connect()`.

### Writers and concurrency

Backend writers/readers:

- `KnowledgeIndex.set_embeddings()` → `embeddings.set()` (`rag/index.py:271-287`).
- `KnowledgeIndex.delete_document()` → `embeddings.delete_rowids()` (`rag/index.py:234-247`).
- `KnowledgeIndex.delete_collection()` → `embeddings.delete_collection()` (`rag/index.py:173-180`).
- Retrieval paths call `vectors()`, `present()`, `counts_by_document()`, `total()` (`rag/index.py:249-269,325-365,380-388`).
- Sydney job handlers call `index.set_embeddings()` during reindex/embed jobs (`sydney/jobs_runtime.py:172-178`).
- Knowledge router reindex calls `index.set_embeddings()` (`routers/knowledge.py:320-326`).

External process:

- `rama_embedding_gui/gui.py` is a separate GUI process. It creates `KnowledgeIndex(DB, embed_dir=EMB_DIR)` at `gui.py:123` and calls `idx.set_embeddings(...)` at `gui.py:165`, writing the same shards while the backend may also write/read them. Its stats path also opens shard files directly at `gui.py:405-410`.

Other readers:

- `eval/retrieval_recall.py:162-170` constructs `KnowledgeIndex` for evaluation.
- Backup reads shards through the online backup API.

Locking/retry:

- Per-operation connections avoid shared-connection thread issues.
- `INSERT OR REPLACE` in `set()` is atomic per row batch transaction via connection context manager.
- No retry loop; callers see `sqlite3.OperationalError` after timeout.
- `delete_collection()` removes WAL sidecars explicitly (`embeddings.py:98-100`), which is correct only when no other process has the shard open; concurrent readers/writers during deletion can still race at the filesystem level.

### WAL / busy_timeout assessment

**Keep WAL. It is already correct for this topology.** Embedding shards are read-heavy (vector scans) and written by multiple processes (backend workers/API, embedding GUI, eval scripts). WAL is the main reason this store family is healthier than the scalar Sydney stores.

Recommended fixes:

- Make `total()` use `self.connect(collection_id)` or at least `timeout=15` / explicit `PRAGMA busy_timeout=15000`.
- Consider splitting schema DDL out of read-only paths or using a read-only connection mode for `vectors()`/`present()`/`counts_by_document()`.
- Keep `foreign_keys` OFF.

Risk: low-medium. WAL is appropriate; the remaining issues are inconsistent timeout in `total()` and unnecessary DDL on read paths.

---

## Cross-store connection-topology matrix

| Store | Persistent backend connections | Per-operation / read-only connections | External processes | In-process synchronization | Current journal | Current busy timeout | Current FK |
|---|---|---|---|---|---|---|---|
| `sydney_jobs` | 2 possible `JobStore` conns (runtime + health `job_store`) | health `mode=ro` probe per call | `v4_tick_enqueue`, `corpus_watch_enqueue`, `rama_dpi`, backup | per-`JobStore` RLock only; not shared across instances/processes | DELETE | ~5s backend/v4tick; 30s corpus/dpi; 1s health RO | OFF |
| `sydney_rate_limits` | 1 lazy `SQLiteRateLimiter` conn | none found | none found | none | DELETE | ~5s implicit | OFF |
| `sydney_projects` | ≥2 `ProjectService` + ≥1 `CanvasService` | governance RO/RW per sweep/audit; V4 analysis RO per call; export uses ProjectService conn | backup; possible GUI only through backend | none | DELETE | ~5s services; 10s governance dbutil | OFF |
| `sydney_orgs` | ≥2 `OrgService` + raw `ProjectService._orgs_connection` per ProjectService | same persistent conns used for reads | backup | none | DELETE | ~5s implicit | OFF |
| `sydney_notifications` | 1 intended cached `NotificationService` conn | same conn for API/worker emits | backup | RLock | DELETE | ~5s implicit | OFF |
| `embeddings/*.sqlite3` | none persistent | per-operation shard conns; `total()` raw per-shard conns | embedding GUI, eval scripts, backup | per-operation connections | WAL | ~15s normal; ~5s `total()` | OFF |

---

## Risk-ranked WAL and `busy_timeout` recommendations

### P0 — `sydney_jobs.sqlite3`

- Do **not** change journal mode until all writers have explicit busy timeouts and the duplicate `JobStore` health path is understood.
- Set `busy_timeout=30000` on backend `JobStore` and all external job writers (`v4_tick_enqueue.py`, `corpus_watch_enqueue.py`, `rama_dpi`).
- Then enable WAL during a maintenance window or via a controlled writable connection.
- Verify `mode=ro` health probes still work with WAL sidecars present.
- Validate backup/restore with `scripts/backup_restore.py` before and after.

### P1 — `sydney_projects.sqlite3`

- First fix connection ownership/locking: shared `ProjectService`/`CanvasService` connections need `RLock` or per-operation connections.
- Set `busy_timeout=10000` everywhere, including `ProjectService._orgs_connection()` if it remains.
- Then enable WAL for read-heavy analytics/governance overlap.
- Do not enable `foreign_keys` until schema declares FK constraints.

### P2 — `sydney_orgs.sqlite3`

- Consolidate or explicitly accept multiple `OrgService` instances.
- Set `busy_timeout=10000`.
- WAL is appropriate and low-risk after busy timeout is standardized.

### P3 — `sydney_notifications.sqlite3`

- Set `busy_timeout=10000`.
- WAL optional; current RLock-serialized singleton makes DELETE acceptable.
- If adopted, WAL is safe because reads can proceed during rare writes.

### P4 — `sydney_rate_limits.sqlite3`

- Do **not** rely on WAL.
- Rewrite `allow()` to be atomic and add `busy_timeout=10000`.
- Keep DELETE journal unless multi-process rate limiting becomes real; even then WAL is secondary to the atomicity fix.

### Already correct — `data/embeddings/*.sqlite3`

- Keep WAL.
- Align `total()` timeout with `connect()` (`timeout=15` / `busy_timeout=15000`).
- Consider avoiding schema DDL on read paths.

---

## Proposed connection-initialization policy

Use `rama_server/dbutil.py` as the canonical policy where possible:

- `dbutil.connect(..., busy_timeout_ms=BUSY_TIMEOUT_MS)` already applies `PRAGMA busy_timeout=10000` (`dbutil.py:63`).
- `wal=True` only for stores approved for WAL.
- `foreign_keys=True` only for stores whose schema actually declares FK constraints; currently none of the six inspected schemas do.
- `check_same_thread=False` only for deliberately shared persistent connections, and only when paired with an `RLock`/`Lock`.
- Per-operation connections for shard-style stores and read-only probes.
- Read-only probes should use URI `mode=ro`, small timeout, and `PRAGMA query_only=ON` where supported.

Per-store proposed policy:

| Store | Persistent/shared? | Proposed journal | Proposed busy_timeout | FK | Required synchronization |
|---|---|---|---|---|---|
| `sydney_jobs` | yes, but consolidate duplicate `JobStore` health instance | WAL after migration window | 30000 | OFF | existing RLock + external writers rely on SQLite |
| `sydney_rate_limits` | yes | DELETE for now | 10000 | OFF | add lock or atomic SQL |
| `sydney_projects` | yes, multiple service conns | WAL after lock fix | 10000 | OFF | add RLock or per-op conns |
| `sydney_orgs` | yes, multiple service conns | WAL | 10000 | OFF | optional RLock; rely on PK/transactions |
| `sydney_notifications` | yes | DELETE or WAL | 10000 | OFF | existing RLock sufficient |
| `embeddings` | no, per-op | WAL (already) | 15000 | OFF | per-op conns; fix `total()` |

---

## Rollback / recovery plan

Before any pragma or connection-policy change:

1. Run `scripts/backup_restore.py backup` for the affected data root.
2. Record current state for each DB:
   - `PRAGMA journal_mode`
   - `PRAGMA integrity_check` / `quick_check`
   - table list and representative row counts
   - presence/size of `-wal` and `-shm` sidecars
3. Prefer a maintenance window for `sydney_jobs` because external launchd writers can run at any time.

Rollback:

- Code rollback: revert constructors to previous `sqlite3.connect` calls. WAL mode can remain safely if rollback happens after migration; SQLite supports WAL regardless of client pragma.
- Journal rollback: if WAL causes operational issues, checkpoint then set `PRAGMA journal_mode=DELETE` from a writable connection during a quiet window:
  - `PRAGMA wal_checkpoint(TRUNCATE);`
  - `PRAGMA journal_mode=DELETE;`
  - verify `PRAGMA integrity_check` and reopen all services.
- Data rollback: restore from the pre-change backup using `scripts/backup_restore.py restore` / verify flow. Do not copy only the `.sqlite3` file while WAL sidecars exist unless the DB has been checkpointed and all writers are stopped.

Recovery validation:

- `PRAGMA integrity_check` on every affected DB.
- Reopen backend and confirm `/api/sydney/health` and `/api/sydney/metrics` still work.
- Run a job enqueue→claim→complete cycle.
- Run backup→verify→restore drill on a copy.

---

## Tests required before any change

### Pragma verification

- Assert actual `PRAGMA journal_mode`, `PRAGMA busy_timeout`, and `PRAGMA foreign_keys` on every connection type:
  - `JobStore` runtime connection
  - health `job_store` connection
  - health `mode=ro` probe
  - `SQLiteRateLimiter`
  - `ProjectService`, `CanvasService`, `ExportArtifactService` path
  - `OrgService` (`orgs_service`, `v4_org_service`, `ProjectService._orgs_connection`)
  - `NotificationService`
  - `EmbeddingStore.connect()` and `EmbeddingStore.total()`
  - external script helpers (`v4_tick_enqueue`, `corpus_watch_enqueue`, `rama_dpi._connect`)

### Concurrency tests

- In-process threads:
  - jobs: two `WorkerPool` workers claim distinct jobs; no duplicate claims.
  - rate limiter: concurrent `allow()` calls must not exceed limit after atomic rewrite.
  - projects/canvas: concurrent PUT/comment/evidence operations must not lose updates.
  - orgs: concurrent add/remove/member reads across multiple `OrgService` instances.
  - notifications: worker emits + API reads/marks under concurrent load.
- Multi-process:
  - backend + `scripts/v4_tick_enqueue.py`
  - backend + `scripts/corpus_watch_enqueue.py`
  - backend + `rama_dpi` enqueue/cancel path
  - backend + embedding GUI or a simulated second `KnowledgeIndex` writer for shards
- Lock contention:
  - hold a write transaction in one process and verify others wait up to `busy_timeout` then fail cleanly.
  - verify health probes do not mutate schema or fail permanently under WAL.

### Functional regression tests

- Jobs: enqueue idempotency, claim, heartbeat, progress, complete, fail/retry, cooperative cancel, lease expiry/reclaim.
- Projects/canvas/export: CRUD, org-visible listing, canvas full PUT, claim evidence, comments, export register/download/expire/delete, retention sweep.
- Orgs: create/list/get/rename/delete, member add/remove role rules, project ACL reads.
- Notifications: emit, list, unread count, mark read/all, cross-user isolation.
- Embeddings: concurrent `set`/`vectors`/`present`/`delete_rowids`/`total`, collection delete with `-wal`/`-shm`, GUI-style second-process write.

### Integrity / recovery tests

- `PRAGMA integrity_check` and `quick_check` after migration and after simulated interruption.
- Backup/restore using `scripts/backup_restore.py` while backend is live.
- Restore onto a scratch data root and run service smoke tests.
- Verify WAL checkpoint behavior (`wal_checkpoint(TRUNCATE)`) before any file-level copy.

### Existing suite

Run the platform backend suite before and after changes:

```bash
cd rama-platform && /opt/anaconda3/bin/python3 -m pytest tests -x -q
```

Relevant focused tests include `test_sydney_jobs_v3.py`, `test_sydney_org_canvas.py`, `test_sydney_notifications.py`, `test_sydney_exports.py`, `test_sydney_canvas.py`, and `test_sydney_unified.py`.

---

## Stores that should remain unchanged

| Store | Recommendation | Why |
|---|---|---|
| `accounts.sqlite3` | **Do not change journal mode.** User explicitly stated DELETE is deliberate. | Out of scope but must not be swept into a global WAL policy. |
| `sydney_rate_limits.sqlite3` journal | Keep DELETE for now | Single-process tiny counter table; WAL does not fix the non-atomic read-modify-write bug. Fix atomicity + busy timeout first. |
| `sydney_notifications.sqlite3` journal | DELETE is acceptable; WAL optional | RLock-serialized singleton and low write volume mean WAL is not required. |
| `data/embeddings/*.sqlite3` journal | Keep WAL | Already WAL, per-operation connections, multi-process readers/writers; changing away from WAL would be a regression. |

No source files, database files, launchd plists, or configs were modified. The only file written is this assessment at `/tmp/wp02b_assessment.md`.
