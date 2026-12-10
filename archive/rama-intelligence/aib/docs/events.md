# AIB event schema

All events share `event_id`, `topic`, `timestamp`, optional `request_id`,
`status`, optional `duration_ms`, and a bounded `payload`. Payloads are
redacted before they reach the in-memory bus. Raw query, source text, answer,
prompt, credentials, and cookies are not retained.

| Topic | Safe payload examples |
| --- | --- |
| `ingestion.document_loaded` | filename, extension, byte count, duration |
| `ingestion.parse` | filename, extension, status, duration, error type |
| `chunking.completed` | section/chunk counts, min/max token count, duration |
| `embedding.batch_done` | batch size, vector dimensions, duration, progress |
| `ingestion.document_done` | document ID, extension, bytes, chunk count, status |
| `vectorstore.query_done` | model, row count, cosine metric, duration |
| `fts.query_done` | query category, row count, duration |
| `fusion.completed` | RRF k, rankings and candidate counts, duration |
| `retrieval.completed` | collection count, result IDs/locators/scores, candidate/result counts |
| `reranking.completed` | candidate/result counts, duration |
| `prompt.assembled` | message count, estimated prompt tokens, context chunk count |
| `generation.request_finished` | model, token estimates, answer length, error type, duration |
| `config.updated` | masked config snapshot and source |
| `pipeline.stage_changed` | stage and `running` / `ok` / `error` state |

The bus retains at most 1,000 in-memory events. Persistent events and per-minute
metrics are stored separately from knowledge records for seven days.
