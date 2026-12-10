# Sydney integration guide

## 1. Copy the overlay

From the repository root:

```bash
python scripts/install_sydney_overlay.py --dry-run
python scripts/install_sydney_overlay.py --apply
```

## 2. Register the router

In the FastAPI application factory, after existing routers are registered:

```python
from rama_server.sydney.routers.sydney import router as sydney_router

app.include_router(sydney_router, prefix="/api/sydney")
```

## 3. Wire retrieval

Use `SydneyRetriever` as an adapter around the existing retrieval service.

```python
from rama_server.sydney.retrieval import SydneyRetriever

retriever = SydneyRetriever(
    lexical_search=existing_bm25_search,
    vector_search=existing_vector_search,
)
results = retriever.retrieve("What is Brahman?", top_k=8)
```

The adapter expects callables with this shape:

```python
lexical_search(query: str, limit: int) -> list[dict]
vector_search(query: str, limit: int) -> list[dict]
```

Each result should contain:

```json
{
  "id": "know_001",
  "text": "Record text",
  "score": 0.82,
  "collection": "default",
  "metadata": {}
}
```

## 4. Enforce citations

Before returning an answer, validate citations:

```python
from rama_server.sydney.citations import CitationValidator

validator = CitationValidator(allowed_ids=[r["id"] for r in results])
report = validator.validate(answer_text)
```

The validator detects bracketed citations such as `[know_001]` and reports
unknown, duplicated, or malformed citations. It does not alter the answer.

## 5. Start background workers

For a single-process local deployment:

```python
from rama_server.sydney.jobs import JobStore
from rama_server.sydney.workers import WorkerPool

store = JobStore("data/sydney_jobs.sqlite3")
pool = WorkerPool(store, workers=2)
pool.start()
```

For production-style isolation, run workers in separate processes and share the
SQLite job database only when the filesystem supports safe concurrent access.
For multi-host deployment, replace `JobStore` with a Redis-, Postgres-, or
cloud-queue-backed implementation implementing the same interface.

## 6. Add health endpoints

```python
from rama_server.sydney.health import HealthRegistry

health = HealthRegistry()
health.register("database", lambda: {"ok": True})
app.include_router(health.router(), prefix="/api/sydney")
```

## 7. Frontend integration

Copy the React components into the Platform 3.0 frontend and render
`SourcesPanel` beneath an assistant message when source records are available.

```tsx
<SourcesPanel sources={message.sources} />
<ConflictNotice conflicts={message.conflicts} />
```

## 8. Run tests

```bash
python -m pytest core_rag/tests platform_hardening/tests -q
```
