# Sydney prototype agent brief

## Mission

Build a substantial Sydney prototype inside the active Rama platform:

```text
rama-platform/backend/rama_server/
```

The prototype must improve answer quality, source transparency, reliability,
and operational safety without breaking existing Rama behavior.

## Non-negotiable rules

1. Do not modify `webapp/`; it is deleted.
2. Do not modify `web_workbench_v2/backend/`; it is a dead scaffold.
3. Do not modify model weights, corpora, user data, SQLite databases, or secrets.
4. Do not automatically trust feedback.
5. Do not claim a citation proves entailment.
6. Do not send user content to external services.
7. Do not bypass the shared runtime daemon for model inference.
8. Do not run ingestion, embedding, export, or reindexing inside request handlers.
9. Preserve all existing API contracts unless a change is explicitly documented.
10. Add tests for every new behavior.

## Prototype scope

Implement these capabilities behind feature flags:

- `sydney_rag_v1`: hybrid retrieval, reranking, citations, conflict review.
- `sydney_jobs_v1`: durable ingestion/embedding/export jobs.
- `sydney_health_v1`: health and readiness endpoints.
- `sydney_metrics_v1`: request/retrieval/generation/job metrics.
- `sydney_rate_limit_v1`: persistent rate limiting.
- `sydney_eval_v1`: golden evaluation runner.

Default state: all flags off except health and metrics, which may be enabled
for local observability.

## Definition of done

A prototype is complete when:

- Sydney retrieval can be enabled without breaking legacy retrieval.
- Answers include validated source IDs when sources are supplied.
- Unknown citations are rejected or flagged before delivery.
- Conflict notices are surfaced for human review.
- Ingestion jobs survive worker restart and repeated submission.
- Health endpoints report database, daemon, knowledge, and embedding status.
- Metrics expose requests, errors, retrieval count, generation count, and job status.
- Golden evaluation can be run from the command line.
- All new and existing relevant tests pass.
- The agent produces a change map and rollback procedure.
