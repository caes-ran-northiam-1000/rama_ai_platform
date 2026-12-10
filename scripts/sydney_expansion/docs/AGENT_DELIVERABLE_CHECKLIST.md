# Agent deliverable checklist

At the end of the Sydney prototype iteration, the agent must return:

1. **Change map** — every file added, modified, or deleted.
2. **Integration points** — exact functions and routes where Sydney is wired.
3. **Feature-flag matrix** — default values and rollout stages.
4. **Test report** — commands run, passed/failed/skipped counts, and failures.
5. **Retrieval comparison** — legacy versus Sydney results for at least 10 queries.
6. **Citation audit** — examples of valid, invalid, and missing citations.
7. **Job audit** — idempotency, retry, lease, and failure behavior.
8. **Security review** — confirmation that no secrets, user data, or model files changed.
9. **Rollback procedure** — exact steps to disable Sydney and restore prior behavior.
10. **Remaining limitations** — honest list of what is not production-ready.

## Do not accept vague completion claims

The agent must provide executable evidence:

```bash
python -m pytest core_rag/tests platform_hardening/tests tests -q
python backend/eval/run_sydney_eval.py --cases backend/eval/sydney_golden_qa.template.jsonl --k 5
curl http://127.0.0.1:8798/api/sydney/health
curl http://127.0.0.1:8798/api/sydney/metrics
```

A prototype is not complete because code exists. It is complete when the
integration is tested, observable, reversible, and safe.
