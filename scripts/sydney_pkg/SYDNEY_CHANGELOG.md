# Sydney changelog

## Version Sydney — initial overlay

### Core RAG
- Added deterministic hybrid retrieval with Reciprocal Rank Fusion.
- Added query planning and bounded expansion.
- Added reranking with query coverage and optional model scorer.
- Added citation validation that rejects source IDs not supplied to the model.
- Added cross-source conflict review signals.
- Added retrieval evaluation metrics: recall@k, precision@k, and MRR.

### Platform hardening
- Added durable SQLite-backed job store with idempotency keys.
- Added worker pool with leases, retries, and failure classification.
- Added health and readiness registry.
- Added request, retrieval, generation, and job metrics.
- Added backup manifest creation and SHA-256 restore verification.

### Full Sydney overlay
- Added FastAPI router endpoints for retrieval, citations, health, and metrics.
- Added React source, conflict, and retrieval-debug components.
- Added safe default configuration.
- Added non-destructive installer and integration guide.
