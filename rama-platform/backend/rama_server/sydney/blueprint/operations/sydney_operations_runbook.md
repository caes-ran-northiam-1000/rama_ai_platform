# Sydney operations runbook

## Daily operations

Check:

```bash
curl http://127.0.0.1:8798/api/sydney/health
curl http://127.0.0.1:8798/api/sydney/metrics
```

Verify:

- Backend healthy.
- Daemon reachable.
- Database reachable.
- Knowledge store reachable.
- Embedding backend reachable.
- Job queue not accumulating failures.
- No unexpected error spike.

## Job operations

Inspect jobs:

```bash
python -m rama_server.sydney.jobs status
```

Expected job states:

- `queued`
- `running`
- `succeeded`
- `failed`

If jobs accumulate in `running` beyond the lease period, inspect worker logs and
restart workers only after confirming that job leases will expire safely.

## Backup

Back up:

- Account database.
- Platform database.
- Knowledge database.
- Embedding shards.
- User data directories.
- Sydney project database.
- Sydney job database.
- Configuration files.
- Secret key only through an encrypted, access-controlled backup process.

Verify restore with:

```bash
python -m rama_server.sydney.backup verify --manifest backup_manifest.json
```

## Retention

Apply retention policies to:

- Job history.
- Activity logs.
- Metrics.
- Temporary uploads.
- Export artifacts.
- Failed-job payloads.

Do not silently delete user projects, chats, documents, or memory.

## Incident response

1. Disable affected Sydney feature flags.
2. Preserve logs and database snapshots.
3. Identify affected users and data.
4. Rotate exposed credentials if applicable.
5. Patch and test.
6. Restore service.
7. Document root cause and prevention.

## Release checklist

- [ ] Tests pass.
- [ ] Authorization matrix passes.
- [ ] Retrieval evaluation passes.
- [ ] Citation integrity passes.
- [ ] Prompt-injection tests pass.
- [ ] Upload safety tests pass.
- [ ] Job durability tests pass.
- [ ] Health checks pass.
- [ ] Metrics exposed.
- [ ] Backup/restore verified.
- [ ] Feature flags documented.
- [ ] Rollback tested.
- [ ] Changelog updated.
