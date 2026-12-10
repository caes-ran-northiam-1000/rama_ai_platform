"""v4 domain event store + emitter.

Implements the envelope contract from
``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/contracts.py``
(``DomainEvent``/``Actor``) and the catalog in
``docs/v4/packages/master_v4/06_API_AND_INTEGRATION/EVENT_CATALOG.md``.

Storage is the ``v4_domain_events`` sqlite table (canonical schema owned by
``rama_server.platform_db``; this package adds nullable ``causation_id`` /
``workspace_id`` / ``scope_json`` columns via additive PRAGMA-guarded ALTERs)
on top of the platform DB connection pattern (``PlatformDB.connect``).

Public API:
- ``EventStore`` — append/query/get/count over the table.
- ``emit_event(...)`` — full envelope emit (actor/scope/object/payload/
  correlation/causation/idempotency) with OWIS payload redaction.
- ``emit(conn, ...)`` — slim signature used by ``v4/missions/_common.py``.
- ``redact_payload`` / ``resolve_db`` — helpers.
- ``Actor`` / ``DomainEvent`` — contracts types (real module when importable,
  local scaffold mirror otherwise).
"""
from .store import EventStore, EventStoreError
from .emitter import (
    Actor,
    DomainEvent,
    emit,
    emit_event,
    redact_payload,
    resolve_db,
)

__all__ = [
    "Actor",
    "DomainEvent",
    "EventStore",
    "EventStoreError",
    "emit",
    "emit_event",
    "redact_payload",
    "resolve_db",
]
