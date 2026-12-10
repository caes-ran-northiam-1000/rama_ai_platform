# 11 — Deep Recipe: FastAPI Router, Domain Service and Authorization

**Status:** reference implementation. Names/imports must be adapted to actual service and security helpers.

## 1. Contract before code

Establish route, method, request/response, principal, resource scope, status/error mapping, feature flag, idempotency, persistence and read-after-write behavior. Use the Backend Contract Frame.

## 2. Thin router

~~~py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/example", tags=["example"])

class CreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=160)

@router.post("", status_code=201)
def create_example(
    body: CreateRequest,
    principal: Principal = Depends(require_user),
):
    try:
        record = example_service.create(
            title=body.title,
            principal=principal,
        )
    except DomainForbidden:
        raise HTTPException(status_code=404, detail="Not found")
    except DomainConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return ExampleResponse.from_domain(record)
~~~

Do not copy the error policy blindly. Some endpoints intentionally return 403; others hide existence with 404.

## 3. Domain service owns invariants

~~~py
class ExampleService:
    def __init__(self, repository, clock):
        self._repository = repository
        self._clock = clock

    def create(self, *, title: str, principal: Principal):
        if not principal.user_id:
            raise DomainForbidden()
        normalized = title.strip()
        if not normalized:
            raise DomainValidation("Title is required")
        return self._repository.create_owned(
            owner_id=principal.user_id,
            title=normalized,
            created_at=self._clock.now(),
        )
~~~

A real service receives canonical dependencies, not its own database or worker.

## 4. Read ownership before mutation

~~~py
def delete_owned(self, *, record_id: str, principal: Principal):
    with self._repository.transaction() as tx:
        record = self._repository.get_for_update(tx, record_id)
        if record is None:
            raise DomainNotFound()
        if not self._policy.can_delete(principal, record):
            raise DomainNotFound()  # only if this domain uses concealment
        return self._repository.delete(tx, record)
~~~

Service-level checks matter when non-HTTP callers can invoke the service.

## 5. Idempotency for consequential operations

~~~py
def create_once(self, *, principal_id: str, key: str, payload: CreateRequest):
    with self._repository.transaction() as tx:
        existing = self._repository.find_idempotent(tx, principal_id, key)
        if existing:
            return existing.result
        result = self._create_in_transaction(tx, principal_id, payload)
        self._repository.record_idempotency(tx, principal_id, key, result.id)
        return result
~~~

Use the existing Rama idempotency/fingerprint mechanism where available; do not add a second table to match this example.

## 6. Service test

~~~py
def test_member_cannot_delete_other_users_record(service, principal_a, principal_b):
    record = service.create(title="A", principal=principal_a)
    with pytest.raises(DomainNotFound):
        service.delete_owned(record_id=record.id, principal=principal_b)
    assert service.get(record_id=record.id, principal=principal_a) is not None
~~~

Also test router auth, CSRF where required, status mapping, flags, rollback, concurrent mutation, idempotent retry and durable read-after-write.

## 7. Migration discipline

Follow the repository migration approach. Test existing database → migration → read/write. Keep migrations additive/restart-safe where possible. Record rollback/forward-fix. Never use ad-hoc SQL splitting as a migration parser.

## 8. Stop conditions

Do not implement until durable owner, principal/scope, destructive semantics and lifecycle are known. If an operation is absent, record the missing contract and request a bounded backend contract assignment.
