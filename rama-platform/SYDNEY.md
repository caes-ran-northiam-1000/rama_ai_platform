# Sydney — operations runbook

Sydney is an overlay inside `rama-platform/backend/rama_server/sydney/`.
It is **not** a separate app: same backend, daemon, accounts, corpus, logs.
Quick endpoint/flag reference: `north/sydney.txt`.

State: branch `cathey_500`, HEAD `e8403f5` = tag `v3.0.0-rc1`.
241 backend tests collected under `rama-platform/tests/`.

## Feature flags

Set under `"sydney"` in `config.json` (or `main_configs/admin/config.json`).
Defaults live in `sydney/integration.py` `DEFAULT_FLAGS`; only health +
metrics default ON.

```json
"sydney": {
  "sydney_rag_v1": false,
  "sydney_rerank_v1": false,
  "sydney_live_retrieval_v1": false,
  "sydney_jobs_v1": false,
  "sydney_health_v1": true,
  "sydney_metrics_v1": true,
  "sydney_rate_limit_v1": false,
  "sydney_eval_v1": false,
  "sydney_projects_v1": false,
  "sydney_documents_v1": false,
  "sydney_summaries_v1": false,
  "sydney_treaty_analysis_v1": false,
  "sydney_read_aloud_v1": false,
  "sydney_dictation_v1": false,
  "sydney_export_v1": false,
  "sydney_project_refs_v1": false,
  "sydney_project_instructions_v1": false,
  "sydney_conflict_pins_v1": false,
  "sydney_doc_freshness_v1": false,
  "sydney_canvas_v1": false,
  "sydney_intel_v1": false,
  "sydney_orgs_v1": false,
  "sydney_notifications_v1": false
}
```

`GET /api/sydney/config` returns `{version, flags}` so clients can gate UI.

Extra gate (not in `DEFAULT_FLAGS`, read straight from the raw `sydney`
config section by the job handler): `"sydney_connector_sync_v1": true`
enables the `sydney.connector_sync` job kind. It defaults OFF and does not
appear in the flags map.

Repo `config.json` currently enables every flag above (rerank,
live-retrieval and connector-sync stay OFF).

## Endpoints

- `GET  /api/sydney/health` — db, daemon, knowledge, embeddings, job queue
- `GET  /api/sydney/metrics` — request/retrieval/job counters
- `POST /api/sydney/retrieve` — hybrid retrieval (flag: `sydney_rag_v1`,
  auth); `sydney_rerank_v1` adds the quality pass inside shadow retrieval
- `POST /api/sydney/citations/validate` — validate vs supplied IDs only
- `GET/POST /api/sydney/jobs`, `POST /api/sydney/jobs/{id}/cancel` —
  durable job status/enqueue/cancel (admin, `sydney_jobs_v1`; running jobs
  cancel cooperatively via `JobContext`)
- `/api/sydney/workspace/projects[...]` — projects/chats/documents/index/
  summarize/treaty/ask/export/speech/conflict-pin/instructions;
  `GET /projects?scope=mine|org|all` when `sydney_orgs_v1` is on
  (per-capability flags, `require_user`, 404 on foreign resources)
- `GET /api/sydney/workspace/projects/{id}/activity` — project activity feed
  (`sydney_projects_v1`): sydney workspace events merged with platform
  activity rows referencing the project
- Canvas (`sydney_canvas_v1`, `require_user`, org-aware access):
  - `GET/PUT /api/sydney/workspace/projects/{id}/canvas`
  - `POST   /api/sydney/workspace/projects/{id}/canvas/claims/{claim_id}/evidence`
  - `POST/DELETE .../canvas/items/{item_id}/comments[/{comment_id}]` —
    comments; a comment by a non-owner emits a `canvas.comment`
    notification to the project owner
  - Item types: question/claim/evidence/note/task/deliverable; stored in
    `sydney_project_canvas`; claim↔evidence links via document/chunk ids
- Intel (`sydney_intel_v1`, `require_user`, org-aware read access;
  `compare` additionally requires `sydney_summaries_v1` for the LLM path):
  - `POST /api/sydney/workspace/projects/{id}/compare` — LLM doc comparison
  - `POST /api/sydney/workspace/projects/{id}/timeline` — dated-event heuristic
  - `POST /api/sydney/workspace/projects/{id}/contradictions` — candidate
    disagreement pairs (review aids, not proof)
  - `GET  /api/sydney/workspace/projects/{id}/findings` — claims + evidence
    + staleness + contradictions aggregate
- Exports (`sydney_export_v1`):
  - `POST /workspace/chats/{id}/export`, `POST /workspace/projects/{id}/export`
  - `GET  /workspace/exports`, `GET /workspace/exports/{name}` — artifact
    lifecycle: 7-day TTL, 404 missing/foreign, **410 expired**, audit trail
- Notifications (`sydney_notifications_v1`, `require_user`, per-user scoped):
  - `GET  /api/sydney/notifications?unread_only=&limit=` →
    `{notifications, unread_count}`
  - `POST /api/sydney/notifications/read-all`
  - `POST /api/sydney/notifications/{id}/read` (404 on foreign id)
  - Store: `data_root/sydney_notifications.sqlite3`. Emit sites today:
    job completed/failed (`kind="job"`, from `sydney_workers`) and canvas
    comments (`kind="canvas.comment"`). In-app only — no email/push.
    Webapp_1 `NotificationBell` polls every 30 s, hidden when flag off.
- Orgs (`sydney_orgs_v1`, `require_user`; mounted at `/api/sydney/orgs*`):
  - `POST/GET /api/sydney/orgs`, `GET/PATCH/DELETE /api/sydney/orgs/{id}`
  - `GET  /api/sydney/orgs/{id}/projects` — org-visible projects
  - `POST/DELETE /api/sydney/orgs/{id}/members[/{user_id}]` — roles
    owner/admin/member; only owners grant `owner`; no self-removal or
    ownership transfer in v1 (self-removal blocked so orgs can't orphan)
  - Store: `data_root/sydney_orgs.sqlite3`. Webapp_1 `/orgs` page
    (`Orgs.tsx`) is flag-gated.
- Connectors are NOT under `/api/sydney` — they live on the v3 surface:
  `/api/v3/knowledge/connectors[...]` (see below).

## Org-shared projects — access matrix

`ProjectService` gained `visibility` (`private`|`org`, default `private`)
and `org_id` columns on `sydney_projects` (additive, idempotent
migrations), plus a partial index on `(org_id, visibility)`.
`_project_access` in `sydney/workspace/routers/workspace.py` resolves
access for every project-scoped route (canvas and intel reuse it).

| Caller | private project | org project — org owner/admin | org project — org member | non-member |
|---|---|---|---|---|
| read | owner | read | read | 404 |
| write | owner | write | **403 read-only** | 404 |

- `POST /projects` accepts `org_id`/`visibility`; `visibility='org'`
  requires `sydney_orgs_v1` + caller membership in that org.
- `GET /projects?scope=org|all` merges org-visible projects across the
  caller's orgs; non-`mine` scopes require `sydney_orgs_v1`.
- For shared access, all project-scoped service calls run under the
  **owner's** id (`scope_user_id`) so documents/chats/canvas child rows
  stay in one consistent scope — members never see per-user artifacts.
- `list_org_projects(org_id)` backs `GET /orgs/{id}/projects`.

## Knowledge connectors (v3 surface)

`/api/v3/knowledge/connectors` — real registry replacing the old stub;
persisted in `data_root/connectors.json`
(`rama_server/knowledge/connectors.py`).

- `GET` list+catalog — `require_verified` (public `sync_state` view shows
  counts only, never the fingerprint map)
- `POST`/`PATCH`/`DELETE` — `require_admin` (shared knowledge infra)
- `POST /{id}/test` — connectivity probe — `require_verified`
- Catalog v1: `local_folder`, `http_url` (both syncable), `webhook_out`
  (registered, disabled placeholder — sync rejects it).

### Connector sync (`sydney.connector_sync` job)

Enqueue via `POST /api/sydney/jobs` with payload `{"connector_id": "conn_…"}`
(admin, `sydney_jobs_v1`). **Double gate**: the job runtime must be up
(`sydney_jobs_v1`) AND `sydney_connector_sync_v1` must be true in the raw
`sydney` config section — the flag is deliberately absent from
`DEFAULT_FLAGS`, so it is opt-in per deployment and invisible to
`/api/sydney/config`.

Requirements: connector `enabled`, `config.collection_id` set via PATCH
and existing in the knowledge index, type `local_folder` or `http_url`.

Semantics:
- Per-source fingerprints live in the connector record's
  `sync_state.files`: `{mtime_ns, size}` for local files, `{sha256, size}`
  for remote content.
- Unchanged fingerprint → skipped; changed/new → one
  `sydney.parse_document` (`target="knowledge"`) job per file under a
  stable document id `conn_<connector>_<sha256(key)[:12]>` — reruns
  replace the knowledge `documents` row instead of duplicating.
- Deferred (over per-run caps) and failed enqueues are NOT fingerprinted,
  so they retry on the next run.
- Caps per run: 50 files / 200 MB enqueued, 20 MB per http fetch.
- Cooperative-cancel safe (`ctx.raise_if_cancelled()` between files).
- Run summary (`added/skipped/errors/deferred/cancelled`) stored via
  `store.record_sync`, which atomically replaces the fingerprint map —
  sources that disappeared drop their fingerprints, but their already
  ingested documents are NOT deleted (no deletion propagation in v1).
- No scheduler: sync runs only when the job is enqueued manually.

## Jobs

Durable SQLite queue at `data/sydney_jobs.sqlite3`; workers started in the
app lifespan when `sydney_jobs_v1` is on. `JobStore` is fully RLock-
serialized (sqlite thread-safety fix landed).

Kinds (live registry: `sydney/jobs_runtime.py make_handlers`):
`sydney.reindex_collection`, `sydney.embed_collection`,
`sydney.ingest_document` (legacy), `sydney.export_user_data`,
`sydney.index_document`, `sydney.summarize_document`,
`sydney.parse_document` (`target: "knowledge"` = full ingest;
`target: "sydney"` = parse → workspace `parsed.json`),
`sydney.connector_sync`. All idempotency-keyed.
(`sydney/sydney_job_handlers.py` holds older stub handlers raising
`NotImplementedError` — not the live path.)

Durable paths (jobs on → enqueue + progress milestones; off → inline
fallback preserved):
- Collection document upload (`/api/knowledge/...` **and** `/api/v3/knowledge/...`)
  → `sydney.parse_document` target=knowledge
- Sydney workspace document upload → `sydney.parse_document`
  target=sydney (response `status:"queued"`, `job_id`)
- Project document `index`, `batch-index`, `batch-summarize` →
  `sydney.index_document` / `sydney.summarize_document`
- `GET .../documents/{id}/status` reports live job stage/progress
  (`parsing`/`indexing`) even before the document row updates; the
  knowledge `GET /documents/{id}` surfaces `job`/`ingestion` from either
  the `sydney.parse_document:` or legacy `sydney.ingest_document:`
  idempotency key.
- Job completion/failure emits a `kind="job"` notification to the job's
  `user_id` when `sydney_notifications_v1` is on (best-effort).

## Export artifact lifecycle

`sydney/workspace/export/artifacts.py` + `sydney_export_artifacts` table:
register on export → `ready` → `expired` at `expires_at` (TTL 7d default)
→ `cleanup_expired()` deletes row+file; `delete_artifact` → `deleted`.
Ownership checks are per-user (cross-user = 404). Audit entries written per
transition. Note: no scheduled cleanup caller is wired yet — run
`cleanup_expired()` via tooling/admin.

## Observability

`rama_server/observability.py` (stdlib only): structured JSON logs
(`rama.observability` logger, sensitive fields redacted),
`RequestMetricsMiddleware` (wired in `app.py`), token ledger fed from
pipeline `done` telemetry, in-memory `snapshot()`.
HTTP exposure: `GET /api/admin/monitor/observability`
(`admin_session`) returns the snapshot; `/api/admin/monitor/snapshot`
embeds token totals. Existing bespoke telemetry (`/api/logs/*`,
`/api/admin/monitor/*`, activity middleware → `platform.sqlite3`) is
unchanged; `/api/logs/stream` requires auth (`require_user`) and accepts
`?duration=` for bounded SSE snapshots.

Eval surface: `/api/eval/metrics|runs|runs/{id}|retrieval|answers`
(`routers/eval.py`, `require_admin`, flag `sydney_eval_v1` in repo
config) + webapp_1 `Eval.tsx` page.

Ops scripts (repo root): `scripts/backup_restore.py` (backup/verify/
restore CLI, sqlite online-safe API, SHA-256 manifest — runbook
`docs/runbooks/backup_restore.md`) and `scripts/perf_smoke.py`
(runbook `docs/runbooks/perf_smoke.md`).

## Rollback

1. Set every `sydney_*` flag to `false` (or remove the `sydney` config block).
2. Restart the backend. `/api/sydney/*` returns 404/503; chat is untouched.
   Connectors under `/api/v3/knowledge/connectors` are independent of Sydney
   flags — remove `connectors.json` / use the DELETE route to clean up.
   Connector sync additionally needs `sydney_connector_sync_v1` removed.
3. Optional data cleanup: delete `data/sydney_jobs.sqlite3`,
   `data/sydney_projects.sqlite3`, `data/sydney_orgs.sqlite3`,
   `data/sydney_notifications.sqlite3`, `data/sydney_documents/`,
   `data/sydney_exports/`, `data/sydney_rate_limits.sqlite3`,
   `data/sydney_uploads/`, `data/connector_sync_tmp/`,
   `data/connectors.json`.
   Project document *chunks* live in the shared knowledge index under
   `project:<id>` collections — delete those collections to fully remove.
   Connector-synced documents live in the connector's
   `config.collection_id` collection.

## Known limitations

- Retrieval runs in **shadow mode**: comparison metadata only; the live
  chat retrieval path is unchanged until `sydney_live_retrieval_v1` is
  validated by eval (near-parity: pipeline hit@8 0.967 vs sydney 0.933).
- `sydney_rerank_v1` reranks inside the shadow path only; quality pass is
  lexical+metadata (phrase/heading/recency/authority boosts) + one
  entity-expansion hop — deterministic, no model dependency.
- PDF/DOCX chat export implemented via declared `fpdf2`/`python-docx` deps;
  project export is zip. Renderer callables still not configured.
- Speech is plan-only (browser SpeechSynthesis/SpeechRecognition is client-side).
- Orgs v1: membership registry + org-shared projects only; no ownership
  transfer, no leave-org (self-removal blocked), member role is read-only
  on shared projects.
- Notifications v1: in-app store + bell only; emit sites are job
  lifecycle and canvas comments — no digest/email/push, no org or
  document-event emitters yet.
- Connector sync v1: manual enqueue only (no scheduler), no deletion
  propagation for removed sources, `webhook_out` unsupported, per-run
  caps (50 files / 200 MB / 20 MB per fetch), gated by the extra
  `sydney_connector_sync_v1` raw-settings flag.
- Canvas is per-project JSON document (≤500 items); comments added;
  no realtime collab.
- Export TTL cleanup has no scheduled caller (`cleanup_expired()` manual).
- Intel endpoints are heuristic v1 (regex dates, lexical contradiction
  candidates); `compare` is the only LLM-backed one.
