# AIB — AI Information Workbench

A live administrator dashboard for the full Rama platform. It exposes health,
ingestion, chunking, embeddings, SQLite vector/FTS storage, retrieval, model
generation, prompt/context metrics, request traces, configuration history,
activity, source formats, the Universal Base Schema, API performance, and live
project checkout changes.

The frontend is React + TypeScript + Vite. Backend hooks and authenticated
dashboard APIs are integrated directly into the native `rama-platform` RAG
pipeline. `rashell/` is a complete bundled copy of the Rashell package; its pill
tabs, drawers, rounded panels, and theme system are the visual reference for
this web UI.

## Run

Install Rama Platform dependencies in the Python environment used to run Rama,
then build the AIB frontend:

```bash
cd archive/rama-intelligence/aib/frontend
npm install
npm run build
```

Start the platform with AIB as its served frontend (from the repository root):

```bash
PYTHONPATH=rama-platform/backend python -m uvicorn backend.main:app --app-dir archive/rama-intelligence/aib --host 127.0.0.1 --port 8799
```

Open `http://127.0.0.1:8799` and sign in using a Rama administrator account.
This AIB process reads the existing Rama data without re-importing its corpus.
For live frontend development, keep Rama on port `8798`, then run
`npm run dev` in `frontend/`; Vite serves AIB on port `5174` and proxies the
authenticated API and WebSocket to AIB on port `8799`.

The backend wrapper loads the existing Rama config from the repository root;
it does not copy or hardcode a second model configuration. Dashboard data is
stored in `data/aib/dashboard.sqlite3`, independently of the RAG index.

## Workspaces

Overview · Components · Pipelines · Ingestion · Chunking · Embeddings · Vector
Store · Retrieval · Record Schema · Data Sources · Generation · Prompt & Context ·
Request Traces · API Traffic · Activity · Alerts · Configuration · Project Runtime ·
Security & Privacy · Architecture.

The top pill rail and left drawer stay synchronized. The right inspector shows
selected event details and current live activity. The project runtime page shows
the current Git branch, revision, and changed file names, refreshed every ten
seconds. Live system metrics and pipeline activity refresh through the WebSocket
stream every two seconds. Light and dark themes are available.

## Telemetry and privacy

Only administrators can access `/api/aib/*`. REST endpoints include `/state`,
`/history`, `/traces/{request_id}`, `/config`, `/config/history`, and `/alerts`;
`/ws` pushes refreshed snapshots. The WebSocket requires the same Rama session
cookie as the REST APIs. API keys and other secrets are masked. Raw user
queries, retrieved text, full prompts, and generated answers are not stored.
Request IDs, chunk/record IDs, scores, row counts, model labels, timings, and
estimated token counts are retained for seven days in the separate AIB store.

No interactive screenshots are checked into this initial implementation.

## Integration reference

See [docs/integration-map.md](docs/integration-map.md) and
[docs/events.md](docs/events.md) for actual hook points and payload contracts.
