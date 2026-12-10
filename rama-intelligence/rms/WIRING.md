# RMS — Backend Features, Wirings & Connections

RMS is a **GUI client only**. It owns ingestion/indexing workflows and sends
requests to the shared Rama backend (`rama-platform/backend/rama_server`) on
`http://127.0.0.1:8798`. It does not generate or manage vector stores.

## Data stores and ownership

- **Indexed corpus**: the backend's knowledge SQLite database, with FTS5 and
  the authoritative records, chunks and lineage.
- **External vector export**: `data/knowledge_store/{records,chunks,lineage}.jsonl`.
  Rama Vector Store Manager refreshes these files from the live index before
  vector generation.
- **Vector stores**: `data/vector_store/<model>/`, with an explicit active
  model in `active.json`. The separate manager generates, inspects and
  activates these stores.
- **Jobs/auth/platform**: managed by the shared backend under its configured
  data root.

## Connections

| Service | Endpoint | Role |
|---|---|---|
| Rama backend | `http://127.0.0.1:8798` | Auth, knowledge/indexing API, ingestion jobs, chat and admin operations |
| Embedding server | Configured by the operator; local GUI default `http://127.0.0.1:8081` | External model inference used by the vector manager and query embeddings |
| Reranker | `http://127.0.0.1:8800` (`/rerank`) | Optional reranking; enabled by backend retrieval configuration |

RMS does not start or control Qdrant. Existing Qdrant data under the RMS
sidecars directory is left untouched; vector generation and activation are
owned by Rama Vector Store Manager.

## Auth & session

- `POST /api/auth/login` → session token stored in `~/.rms/session.json`
- `POST /api/auth/dev-login` → passwordless login, **loopback/127.0.0.1 only**
- `GET /api/auth/me` validates/renews; the GUI gates on sign-in before the main window
- Server URL editable in Settings (`~/.rms/settings.json` → `server_url`)

## API surface used by the GUI

- `GET /api/knowledge/stats`, `/collections`, `/documents`, `/search`
- `POST /api/knowledge/collections`, document upload/search/delete/preview
- `GET|POST|DELETE /api/knowledge/collections/{id}/members[/{user_id}]` — viewer/editor ACL
- `GET /api/v5/tasks` — live queue stats + cancel
- `GET|POST /api/conversations[/{id}]`, `DELETE` — chat history
- `POST /api/chat/stream` — streaming chat with token/saved/done/callout events
- `GET /api/v5/intake/sources*` — source registry (flag-gated)
- `GET /api/admin/systems` — backend and ingestion-worker health (admin key)
- `POST /api/admin/ingest/pause|resume`, `POST /api/admin/rag/reset` (typed `RESET`)

RMS intentionally has no vector rebuild/re-embed action. Those operations live
in the root-level `vector-me` GUI.

## Data flow

```text
RMS upload/import
  → durable ingestion queue
  → extract and chunk
  → SQLite knowledge index + FTS5

Rama Vector Store Manager
  → export current indexed records/chunks/lineage to JSONL
  → generate vectors using the selected external embedding model
  → activate a complete model-specific vector store

Query
  → ACL-filtered lexical retrieval + active file-backed dense retrieval
  → optional reranking and citation selection
```

Ingestion does not wait for or run embedding inference. To include newly
ingested documents in dense retrieval, sync and regenerate vectors in the
standalone manager, then activate the resulting complete store.
