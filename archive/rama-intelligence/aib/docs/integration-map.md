# Rama Platform integration map

The dashboard reads the live `rama-platform` process through an admin-only
`/api/aib/*` surface. AIB does not wrap LangChain or LlamaIndex and does not
assume Qdrant is active. The active index is `KnowledgeIndex` in
`rama_server.rag.index`, backed by SQLite, FTS5, and model-tagged vector rows.

| AIB signal | Hook point | Why this point |
| --- | --- | --- |
| Request ID and HTTP latency | `rama_server.observability.RequestMetricsMiddleware` | Existing ASGI middleware already assigns correlated request IDs and tracks durations. |
| File load, parse, chunk, embed | `rag/ingest.py:ingest_path` and `embed_texts` | Sees actual parser results and per-batch embedding work without storing document text. |
| Vector, FTS5, fusion | `rag/index.py:vector`, `bm25`, `hybrid` | Measures the actual SQLite searches and RRF operation. |
| Retrieval, prompt, generation | `rag/pipeline.py:AnswerPipeline.run/retrieve` | Captures selection, safe score metadata, prompt size, model, and stage timing. |
| Active config and changes | `Settings.raw` exposed via `/api/aib/config`; refreshed with state polling | Uses Rama's merged config source, records masked snapshots in a separate dashboard DB. |
| Durable telemetry | `rama_server.aib.telemetry.DashboardStore` | Separate SQLite database under `data/aib/dashboard.sqlite3`, seven-day retention. |
| Live dashboard API | `rama_server.aib.router` | Admin-authenticated REST and cookie-authenticated WebSocket state stream. |

Instrumentation emits bounded, content-safe records into a small in-process
bus. The SQLite writer runs on a daemon thread so the RAG call does not wait on
dashboard persistence. Subscriber and logging failures are caught at the bus
boundary.

## Frontend decision

AIB is a React + TypeScript web dashboard. The project contains a full local
copy of Rashell under `rashell/` as requested; its pill tabs, drawers, rounded
panels, and theme-aware visual language inform the React UI. The Rashell copy
is not executed in the web browser.
