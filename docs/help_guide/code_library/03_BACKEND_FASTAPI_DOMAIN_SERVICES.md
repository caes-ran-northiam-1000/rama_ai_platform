# 03 — Backend FastAPI and Domain Services

Add real capabilities through existing Rama domain architecture.

## 1. Layering
~~~text
FastAPI router → auth + request validation → existing domain service
 → existing durable owner/execution port → domain result → response
~~~
Router: authenticate, validate transport input, enforce route policy, call service and translate known errors. Domain service: invariants, authorization for non-HTTP callers, transactions, idempotency, canonical runtime calls and explicit outcomes.

## 2. Principal-scoped access
~~~py
@router.get("/resources/{resource_id}")
def get_resource(resource_id: str, principal: Principal = Depends(require_user)):
    result = resource_service.get(resource_id=resource_id, principal=principal)
    if result is None:
        raise HTTPException(status_code=404, detail="Not found")
    return result
~~~
Generic illustration. Copy exact dependency/service pattern from real router. Resource ID is not authorization. Use 404 vs 403 per anti-enumeration contract.

## 3. Reuse durable owners
Search existing records, jobs, assets, source stores, services, projections, idempotency and fingerprints before adding tables/services. MissionExecutionService stores mission context and task-to-job associations while dispatching through existing Sydney adapter/JobStore; it does not create another worker queue.

## 4. Transaction sketch
~~~py
def update_record(record_id, principal, patch):
    with existing_transaction() as db:
        record = repository.get_for_update(db, record_id)
        if record is None: raise NotFound()
        authorize_mutation(principal, record)
        validate_transition(record, patch)
        updated = repository.apply_patch(db, record, patch)
    return updated
~~~
Use actual transaction/concurrency strategy. Keep authorization and mutation in a safe boundary; avoid network calls inside DB transactions; define rollback/partial failure.

## 5. Idempotency and long-running work
Scope idempotency to principal and operation; persist key/result atomically where possible. Reuse existing job fingerprints. HTTP 202 means accepted/queued, not completed. Use existing job/mission runtime, not a new background-task manager.

## 6. Migrations
Follow existing migration mechanism. Make migrations additive/restart-safe where feasible. Test old DB → migration → service. Document rollback/forward fix. Never split arbitrary SQL on semicolons. Never recursively delete paths without proven ownership guards.

## 7. Errors and observability
Preserve missing/inaccessible, forbidden, validation, conflict, rate limit, dependency unavailable and internal failure. Log operation/correlation ID, safe principal reference, category, status, duration and outcome. Never log prompts, document bodies, tokens or secrets.

## 8. Tests
Service invariants; router/auth tests; cross-principal denial; wrong-scope tests; transaction rollback/concurrency; idempotency/retry; migration; real job/runtime integration. A router returning 200 is not proof of a domain capability.
