"""Compat shim for ``rama_server.v4.contracts``.

Prefers the real contracts package (pydantic v2 models) when it is importable;
otherwise falls back to local dataclasses mirroring the scaffold at
``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/contracts.py``.

Only ``Actor`` and ``DomainEvent`` are required by the agents runtime; both
real and fallback versions expose ``DomainEvent.create(...)`` with the same
keyword surface used here (``event_type``, ``actor``, ``object_type``,
``object_id``, ``correlation_id``, ``payload``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


try:  # pragma: no cover - depends on the parallel contracts package
    from rama_server.v4.contracts import Actor, DomainEvent  # type: ignore
    try:
        from rama_server.v4.contracts import EvidenceLink  # type: ignore
    except Exception:  # noqa: BLE001
        EvidenceLink = None  # type: ignore[assignment]
except Exception:  # noqa: BLE001 - contracts package not present yet
    @dataclass(frozen=True)
    class Actor:
        actor_id: str
        actor_type: Literal["user", "service", "agent"]
        tenant_id: str
        workspace_id: str | None = None

    @dataclass(frozen=True)
    class DomainEvent:
        event_id: str
        event_type: str
        event_version: int
        occurred_at: datetime
        actor: Actor
        object_type: str
        object_id: str
        correlation_id: str
        payload: dict[str, Any] = field(default_factory=dict)
        idempotency_key: str | None = None

        @classmethod
        def create(cls, *, event_type: str, actor: Actor, object_type: str,
                   object_id: str, correlation_id: str,
                   payload: dict[str, Any] | None = None,
                   idempotency_key: str | None = None) -> "DomainEvent":
            return cls(
                event_id=str(uuid4()), event_type=event_type, event_version=1,
                occurred_at=utcnow(), actor=actor, object_type=object_type,
                object_id=object_id, correlation_id=correlation_id,
                payload=payload or {}, idempotency_key=idempotency_key,
            )

    EvidenceLink = None  # type: ignore[assignment]

__all__ = ["Actor", "DomainEvent", "EvidenceLink", "utcnow"]
