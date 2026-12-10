# Sydney upgrade manifest

| Track | Module | Purpose |
|---|---|---|
| Core RAG | `core_rag/sydney_retrieval.py` | Hybrid lexical/vector candidate fusion |
| Core RAG | `core_rag/sydney_reranker.py` | Deterministic and optional cross-encoder reranking |
| Core RAG | `core_rag/sydney_citations.py` | Claim-to-source citation validation |
| Core RAG | `core_rag/sydney_query.py` | Query normalization, expansion, and rewriting |
| Core RAG | `core_rag/sydney_conflicts.py` | Cross-source conflict detection |
| Core RAG | `core_rag/sydney_eval.py` | Retrieval and answer evaluation harness |
| Platform | `platform_hardening/sydney_jobs.py` | Durable, idempotent job queue |
| Platform | `platform_hardening/sydney_workers.py` | Worker pool and background execution |
| Platform | `platform_hardening/sydney_health.py` | Liveness, readiness, and dependency checks |
| Platform | `platform_hardening/sydney_metrics.py` | Request, retrieval, generation, and job metrics |
| Platform | `platform_hardening/sydney_backup.py` | Backup manifest and restore verification |
| Overlay | `sydney_overlay/backend/routers/sydney.py` | API endpoints for RAG and operations |
| Overlay | `sydney_overlay/frontend/src/components/SourcesPanel.tsx` | Source and citation panel |
| Overlay | `sydney_overlay/frontend/src/components/ConflictNotice.tsx` | Source-conflict review UI |
| Overlay | `sydney_overlay/frontend/src/components/RetrievalDebugPanel.tsx` | Retrieval diagnostics |
| Overlay | `sydney_overlay/config/sydney.default.json` | Safe default configuration |
| Tests | `core_rag/tests/`, `platform_hardening/tests/` | Unit and integration tests |

## Non-goals

Sydney does not:

- Train or fine-tune a model.
- Modify canonical knowledge files in place.
- Automatically trust feedback.
- Send data to external services.
- Replace the existing Rama daemon.
- Claim that heuristic quality scores establish factual correctness.
