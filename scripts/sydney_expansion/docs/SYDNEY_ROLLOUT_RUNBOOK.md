# Sydney prototype rollout runbook

## Stage 0 — Safety baseline

Before enabling Sydney:

```bash
python -m pytest core_rag/tests platform_hardening/tests tests -q
```

Verify that:

- No secrets, databases, models, or user data are committed.
- The daemon health check succeeds.
- Existing chat generation works with Sydney disabled.
- Existing authorization tests remain green.

## Stage 1 — Observability only

Enable:

```json
{
  "sydney_health_v1": true,
  "sydney_metrics_v1": true
}
```

Verify:

```bash
curl http://127.0.0.1:8798/api/sydney/health
curl http://127.0.0.1:8798/api/sydney/metrics
```

## Stage 2 — Retrieval shadow mode

Enable `sydney_rag_v1` for one internal test account only.

Run the same question through legacy retrieval and Sydney retrieval. Compare:

- Retrieved source IDs
- Source ordering
- Conflicts
- Citation validity
- Latency
- User-visible answer quality

Do not enable Sydney for all users until the comparison is reviewed.

## Stage 3 — Citation enforcement

Enable citation validation in shadow mode first.

If an answer contains an unknown citation:

- Do not silently invent a replacement citation.
- Either remove the invalid citation and mark the response for review, or
  return a controlled error/retry state.
- Log the event without recording private conversation content.

## Stage 4 — Background jobs

Migrate one safe job type first:

```text
sydney.reindex_collection
```

Verify:

- Duplicate submission with the same idempotency key creates one job.
- Worker restart does not lose a leased job permanently.
- Failed jobs retry up to the configured limit.
- Completed jobs store a result and cannot be re-executed accidentally.

## Stage 5 — Full prototype

Enable Sydney retrieval, jobs, metrics, and rate limiting for selected users.

Maintain a rollback switch:

```json
{
  "sydney_rag_v1": false,
  "sydney_jobs_v1": false,
  "sydney_rate_limit_v1": false
}
```

## Acceptance checklist

- [ ] Sydney tests pass.
- [ ] Existing platform tests pass.
- [ ] Daemon health check passes.
- [ ] Retrieval adapter uses real Rama services.
- [ ] Citations are validated against supplied IDs only.
- [ ] Unknown citations do not reach the user as valid evidence.
- [ ] Conflicts are advisory and reviewable.
- [ ] Ingestion jobs are idempotent and retryable.
- [ ] Rate limits survive process restart.
- [ ] Metrics and health endpoints work.
- [ ] Golden evaluation runs successfully.
- [ ] Rollback procedure is documented and tested.
