# RMS 4.0 (rag_88)

**A local-first RAG desktop client.** RMS is the PySide6 control-plane GUI for
Rama AI. It has **no backend of its own** — every request goes to the single
shared Rama backend (`rama-platform` → `rama_server`, which mounts the
`rag_master` engine in-process) on `http://127.0.0.1:8798`.

See `WIRING.md` for the endpoint map and `../../rama-platform` for the backend
source, configuration and deployment docs. Back up your data directory before
first launch of a new version.

## What the desktop workspace includes

- Dashboard for collection, document, indexed-chunk and job health.
- Knowledge library with collection and document management, upload, previews,
  chunk inspection and inventory export.
- Multi-file and folder ingestion, exclusions, size limits, duplicate
  detection, idempotent queueing and folder watch.
- Source intake for uploaded files and public web URLs, with inspect, capture
  and import flows.
- Retrieval Lab with result inspection, collection scoping, configurable
  result count, candidate pool and diversity controls; JSON/CSV/Markdown export.
- Streaming chat with persistent conversations, selected collection scope,
  configurable answer depth, top-k and diversity, and inspectable source
  citations.
- RAG Evaluation Lab for labeled retrieval benchmarks (metrics are computed
  client-side by `evaluation.py`).
- Governance workspace for accounts, collection collaborator roles and
  administrator audit events.
- Durable job monitor, retry/cancel/recovery operations, database diagnostics,
  verified backups, SQL read-only console, settings and logs.
- Ingestion parses and chunks documents into the shared knowledge index. Vector
  generation, model loading, vector-store inspection and activation are handled
  separately by the root-level `vector-me` GUI.
- Optional passwordless **dev sign-in** (loopback only) via
  `POST /api/auth/dev-login` for local development.

## Quick start

Use Python 3.11 or newer. On macOS, Windows or Linux, open a terminal in this
folder.

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt   # desktop + test requirements only
```

There is exactly **one** Rama backend. Start it from the platform repo:

```bash
cd ../../rama-platform/backend && python -m rama_server --root ../.. serve --port 8798
# or: ./run_backend.sh here, which verifies the shared backend is up
```

Then start the desktop client:

```bash
./run_desktop.sh
# Or: python main.py
```

The default backend URL is `http://127.0.0.1:8798`. Sign-in, sessions,
knowledge, chat, intake, tasks and admin endpoints are all served by
`rama_server`; rag_88 only renders them.

## Data and vector flow

RMS does not generate or re-embed vectors. Uploads and imports are parsed,
chunked and indexed in the backend SQLite/FTS store. Before generating vectors,
open the standalone vector manager and use **Sync indexed chunks** (or leave
the default refresh-before-generation option enabled). It exports the current
indexed corpus to `data/knowledge_store/`, then generates a model-specific
vector store and activates it through Rama.

Run the vector manager from the repository root (or `cd ../..` from this
directory):

```bash
python3 ../../vector-me
```

Changing the active vector model or rebuilding vectors is intentionally not an
RMS operation.

## Retrieval pipeline (server-side, for reference)

```text
Upload ──► durable SQLite queue ──► extract / structure-aware chunk
        ──► metadata + chunks ──► SQLite + FTS5
Vector Manager ──► export indexed chunks ──► external embeddings ──► active vector files
Query ──► ACL-filtered BM25 + active file-backed dense candidates ──► optional query expansion
        ──► reciprocal-rank fusion ──► optional rerank ──► diversification
        ──► evidence + citation selection ──► streaming generation
```

Access control is enforced before retrieval: a user cannot widen a query by
requesting a collection they cannot access. Owners and administrators can
grant `viewer` or `editor` membership; viewers can search/read but cannot
upload or delete documents.

## Evaluation

The Evaluation Lab and CLI use labeled retrieval cases. Each JSONL line is an
independent test case:

```json
{"query":"What is hybrid retrieval?","relevant_document_ids":["doc_abc123"]}
{"query":"Who authored the protocol?","relevant_document_ids":["doc_def456"],"relevance":{"doc_def456":2.0}}
```

Replace the example IDs with actual document IDs from your Library. The report
includes precision@k, recall@k, MRR and nDCG@k, plus per-query rankings. Run it
in the UI or from a terminal against the live backend:

```bash
RAMA_EVAL_USERNAME=admin RAMA_EVAL_PASSWORD='your-password' \
python scripts/evaluate_retrieval.py examples/evaluation_template.jsonl \
  --top-k 10 --candidate-k 100 --output retrieval-report.json
```

Use a real labeled dataset for meaningful metrics; the template intentionally
contains placeholder IDs and is not a valid benchmark until updated.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
python -m py_compile main.py evaluation.py scripts/*.py
```

The remaining tests cover the client-side ranking metrics in `evaluation.py`.
Backend behavior (ingestion, retrieval, auth, migrations) is tested in the
`rama-platform` repository against `rama_server`.

## Data and backup

Local state lives in `~/.rms/` (settings, session, log, audit) and the
backend data root (`data/` by default: the knowledge index, Sydney jobs,
uploads and source snapshots). Use **Maintenance → Backup** for integrity-
checked SQLite backups. The JSONL knowledge export and model-specific vector
files are managed separately by Rama Vector Store Manager and should be backed
up separately. Never copy only the main `.sqlite3` file while a live WAL
database is running.

## Security notes

- Keep the backend bound to a private interface behind TLS in any shared
  deployment; set `RAMA_COOKIE_SECURE=true` and restrict CORS origins.
- Dev sign-in (`/api/auth/dev-login`) is loopback-only and exists for local
  development; do not expose it beyond localhost.
- The admin key (`X-Rama-Admin-Key`) is required for `/api/admin/*` routes;
  enter it in **Settings** if you need the Systems/admin features.
- Secrets belong in `.env` / a secrets manager, never in source or the repo.
