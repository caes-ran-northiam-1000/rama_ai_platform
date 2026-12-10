"""Domain event emitter: validate envelope, redact payload, persist.

Envelope contract: ``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/
contracts.py`` (``DomainEvent`` + ``Actor``) and the catalog in
``docs/v4/packages/master_v4/06_API_AND_INTEGRATION/EVENT_CATALOG.md``.

The contracts package is being built in parallel under
``rama_server.v4.contracts``; only ``enums.py`` exists so far, so a minimal
local ``Actor``/``DomainEvent`` mirroring the scaffold is defined here and
swapped for the real classes automatically once they land (same field names,
records stay interchangeable).

Two public entry points:

- :func:`emit_event` — rich envelope API (actor/scope/object/payload/
  correlation/causation/idempotency), accepts ``PlatformDB``, ``app.state``,
  sqlite path, raw ``sqlite3.Connection`` or connect callable.
- :func:`emit` — slim signature matching ``v4/missions/_common.py``'s
  delegation contract: ``emit(conn, *, tenant_id, event_type, object_type,
  object_id, actor, payload, correlation_id, causation_id,
  idempotency_key, ...) -> event_id``.

OWIS rule: payloads never carry raw page text, credentials or prompts.
:func:`redact_payload` enforces this in two layers:

1. Secret-shaped keys (password/token/secret/cookie/api_key/…) ->
   ``"<redacted>"`` via ``rama_server.observability``'s redactor when
   importable (same regex as the log/metrics path), local copy as fallback.
2. Content-shaped keys (raw page/document text, HTML, prompts, message
   bodies, transcripts, OCR text, …) -> ``"<omitted>"`` entirely.
"""
from __future__ import annotations

import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .store import EventStore, EventStoreError

# ---- contracts: prefer the real v4 contracts module, fall back locally --------
try:  # pragma: no cover - depends on parallel package landing
    from ..contracts import Actor as _ContractsActor  # type: ignore
    from ..contracts import ActorType as _ContractsActorType  # type: ignore
    from ..contracts import DomainEvent as _ContractsDomainEvent  # type: ignore
    from ..contracts import DomainObject as _ContractsDomainObject  # type: ignore
    from ..contracts import EventScope as _ContractsEventScope  # type: ignore
    _CONTRACTS_AVAILABLE = True
except Exception:  # noqa: BLE001 - contracts package may not exist yet
    _CONTRACTS_AVAILABLE = False


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


if _CONTRACTS_AVAILABLE:
    Actor = _ContractsActor
    DomainEvent = _ContractsDomainEvent
else:  # minimal local protocol mirroring 13_IMPLEMENTATION_SCAFFOLDS/contracts.py
    @dataclass(frozen=True)
    class Actor:  # type: ignore[no-redef]
        actor_id: str
        actor_type: Literal["user", "service", "agent"]
        tenant_id: str
        workspace_id: str | None = None

    @dataclass(frozen=True)
    class DomainEvent:  # type: ignore[no-redef]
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
        causation_id: str | None = None
        scope: dict[str, Any] | None = None

        @classmethod
        def create(cls, *, event_type: str, actor: Actor, object_type: str,
                   object_id: str, correlation_id: str,
                   payload: dict[str, Any] | None = None,
                   idempotency_key: str | None = None,
                   causation_id: str | None = None,
                   scope: dict[str, Any] | None = None) -> "DomainEvent":
            return cls(
                event_id=str(uuid.uuid4()), event_type=event_type, event_version=1,
                occurred_at=utcnow(), actor=actor, object_type=object_type,
                object_id=object_id, correlation_id=correlation_id,
                payload=payload or {}, idempotency_key=idempotency_key,
                causation_id=causation_id, scope=scope,
            )


# ---- payload hygiene (OWIS) ---------------------------------------------------
try:
    from ...observability import _redact as _obs_redact  # type: ignore[attr-defined]
except Exception:  # noqa: BLE001
    _obs_redact = None

_SENSITIVE_RE = re.compile(
    r"(pass(word|wd|phrase)?|secret|token|api[_-]?key|authorization|auth[_-]?"
    r"(header|token)?|cookie|session|csrf|credential|private[_-]?key|bearer)",
    re.IGNORECASE,
)
_REDACTED = "<redacted>"
_OMITTED = "<omitted>"
_MAX_STR = 500

# Keys that must never appear in a domain event payload at all (OWIS): raw
# page/document text, HTML, prompts, message bodies, transcripts, OCR text.
# Values are replaced by "<omitted>" (shape preserved, content dropped).
_CONTENT_KEY_RE = re.compile(
    r"(^|[_\-.])(page|document|raw)[_\-.]?(text|body|content|html|markdown)"
    r"|prompt|completion|messages?$|chat_history|transcript|ocr_text"
    r"|file_content|attachment_(text|content)|inner_text|outer_html",
    re.IGNORECASE,
)


def _safe_scalar(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + "…"
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    try:
        import json
        return json.loads(json.dumps(value, default=str))
    except Exception:  # noqa: BLE001
        return repr(value)[:_MAX_STR]


def _redact_fallback(fields: dict[str, Any]) -> dict[str, Any]:
    def walk(key: Any, value: Any) -> Any:
        if _SENSITIVE_RE.search(str(key)):
            return _REDACTED
        if isinstance(value, dict):
            return {str(k): walk(k, v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [walk("", item) for item in value]
        return _safe_scalar(value)
    return {str(k): walk(k, v) for k, v in fields.items()}


def redact_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Return a sanitized copy of ``payload`` safe for durable storage.

    - Secret-shaped keys -> ``"<redacted>"`` (recursive).
    - Content-shaped keys (raw text/prompts/HTML) -> ``"<omitted>"``
      (recursive) per the OWIS no-raw-content rule.
    - Values are JSON-safe scalars/containers; long strings are truncated.
    """
    if not payload:
        return {}
    if not isinstance(payload, dict):
        raise EventStoreError("event payload must be a dict")

    # observability._redact handles secrets + safe scalars; run it first,
    # then apply the OWIS content-key denylist on top.
    if _obs_redact is not None:
        try:
            base = _obs_redact(dict(payload))
        except Exception:  # noqa: BLE001
            base = _redact_fallback(dict(payload))
    else:
        base = _redact_fallback(dict(payload))

    def apply_content_denylist(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(k): (_OMITTED if _CONTENT_KEY_RE.search(str(k))
                             else apply_content_denylist(v))
                    for k, v in value.items()}
        if isinstance(value, list):
            return [apply_content_denylist(v) for v in value]
        return value

    return apply_content_denylist(base)


# ---- target resolution ---------------------------------------------------------
def resolve_db(target: Any) -> Any:
    """Accept PlatformDB / app.state / sqlite path / Connection / callable."""
    if target is None:
        raise EventStoreError("emit requires a db, app.state, connection, or path")
    if isinstance(target, sqlite3.Connection):
        return target
    platform = getattr(target, "platform", None)
    if platform is not None and hasattr(platform, "connect"):
        return platform
    if hasattr(target, "connect"):
        return target
    if isinstance(target, (str, Path)):
        return target
    if callable(target):
        return target
    raise EventStoreError(
        f"cannot resolve event store target of type {type(target).__name__}")


def _store_for(target: Any) -> tuple[EventStore, Any]:
    """Return (EventStore, raw_db_for_activity_bridge)."""
    resolved = resolve_db(target)
    if isinstance(resolved, EventStore):
        return resolved, None
    if isinstance(resolved, sqlite3.Connection):
        return EventStore.for_connection(resolved), None
    if isinstance(resolved, (str, Path)):
        return EventStore.for_path(resolved), None
    if callable(resolved) and not hasattr(resolved, "connect"):
        return EventStore(resolved), None
    return EventStore.for_platform_db(resolved), resolved


# ---- actor / scope / object normalization --------------------------------------
_ACTOR_TYPE_ALIASES = {"user": "user", "human": "user", "service": "service",
                       "system": "service", "agent": "agent", "bot": "agent"}


def _normalize_actor(actor: Any, scope: Any,
                     tenant_id: str | None = None) -> dict[str, Any]:
    """Return an actor dict with guaranteed actor_id/actor_type/tenant_id.

    Preserves caller-supplied extra keys (e.g. missions' ``kind``,
    ``user_id``, ``is_admin``) so ``actor_json`` stays informative.
    """
    if actor is None:
        actor = {}
    if isinstance(actor, str):
        actor = {"actor_id": actor}
    if not isinstance(actor, dict):
        dump = getattr(actor, "model_dump", None)
        if callable(dump):
            try:
                actor = dump(mode="json")
            except TypeError:
                actor = dump()
        elif hasattr(actor, "__dataclass_fields__"):
            import dataclasses
            actor = dataclasses.asdict(actor)
        elif hasattr(actor, "_asdict"):
            actor = dict(actor._asdict())
        elif hasattr(actor, "actor_id") or hasattr(actor, "actor_type"):
            actor = {k: getattr(actor, k) for k in
                     ("actor_id", "actor_type", "tenant_id", "workspace_id",
                      "user_id", "kind", "id") if hasattr(actor, k)}
        else:
            raise EventStoreError("actor must be an Actor, dict, or actor_id str")
    if not isinstance(actor, dict):
        raise EventStoreError("actor must be an Actor, dict, or actor_id str")

    scope_dict = scope if isinstance(scope, dict) else (
        {"tenant_id": scope} if isinstance(scope, str) else {})
    merged = dict(actor)

    explicit_type = merged.get("actor_type")
    if hasattr(explicit_type, "value"):  # str-Enum (contracts.ActorType)
        explicit_type = explicit_type.value
    raw_type = str(explicit_type or merged.get("kind")
                   or merged.get("type") or "service").strip().lower()
    mapped = _ACTOR_TYPE_ALIASES.get(raw_type)
    if mapped is None:
        if explicit_type is not None:
            raise EventStoreError(
                f"actor.actor_type must be user|service|agent, got {explicit_type!r}")
        mapped = "service"
    merged["actor_type"] = mapped

    actor_id = str(merged.get("actor_id") or merged.get("id")
                   or merged.get("user_id") or merged.get("sub") or "").strip()
    if not actor_id:
        actor_id = str(merged.get("agent_id") or "").strip()
    if not actor_id:
        raise EventStoreError("actor.actor_id (or user_id/id) is required")
    merged["actor_id"] = actor_id

    tid = str(tenant_id or merged.get("tenant_id")
              or scope_dict.get("tenant_id") or "").strip()
    if not tid:
        raise EventStoreError("tenant_id is required (actor/scope/tenant_id arg)")
    merged["tenant_id"] = tid

    ws = merged.get("workspace_id") or merged.get("workspaceId") \
        or scope_dict.get("workspace_id") or scope_dict.get("workspaceId")
    if ws:
        merged["workspace_id"] = str(ws)
    return merged


def _normalize_object(obj: Any, object_type: str | None,
                      object_id: str | None = None) -> tuple[str, str]:
    if object_id is not None and object_type is not None:
        otype, oid = object_type, object_id
    elif isinstance(obj, str):
        otype, oid = object_type or "", obj
    elif isinstance(obj, dict):
        otype = str(obj.get("type") or obj.get("object_type") or object_type or "")
        oid = str(obj.get("id") or obj.get("object_id") or object_id or "")
    elif isinstance(obj, (tuple, list)) and len(obj) == 2:
        otype, oid = str(obj[0]), str(obj[1])
    else:
        otype, oid = object_type or "", ""
    otype, oid = otype.strip(), oid.strip()
    if not otype or not oid:
        raise EventStoreError("object must provide object_type and object_id")
    return otype, oid


def _bridge_activity(db: Any, *, event_type: str, actor: dict[str, Any],
                     object_type: str, object_id: str,
                     record: dict[str, Any]) -> None:
    """Best-effort mirror into the platform activity_log (never raises)."""
    try:
        record_activity = getattr(db, "record_activity", None)
        if record_activity is None:
            return
        record_activity(
            ts=time.time(),
            user_id=actor.get("actor_id") if actor.get("actor_type") == "user" else None,
            username=actor.get("username"),
            via="v4.events",
            method=None, path=None,
            category="domain_event",
            action=event_type[:120],
            detail=f"{object_type}:{object_id}"[:300],
            status=None, latency_ms=None,
            meta={"event_id": record.get("event_id"),
                  "correlation_id": record.get("correlation_id"),
                  "causation_id": record.get("causation_id"),
                  "tenant_id": actor.get("tenant_id"),
                  "workspace_id": actor.get("workspace_id")})
    except Exception:  # noqa: BLE001 - activity bridge is best-effort
        pass


def _default_correlation_id() -> str:
    try:
        from ... import observability
        rid = observability.current_request_id()
        if rid:
            return str(rid)
    except Exception:  # noqa: BLE001
        pass
    return uuid.uuid4().hex


def _event_record(*, event_type: str, actor: dict[str, Any],
                  object_type: str, object_id: str, payload: dict[str, Any],
                  correlation_id: str, causation_id: str | None,
                  idempotency_key: str | None, event_version: int,
                  occurred_at: datetime | None,
                  scope: dict[str, Any] | None) -> dict[str, Any]:
    """Build the dict envelope consumed by ``EventStore.append``."""
    return {
        "event_id": uuid.uuid4().hex,
        "event_type": event_type,
        "event_version": int(event_version),
        "occurred_at": occurred_at or utcnow(),
        "actor": actor,
        "object_type": object_type,
        "object_id": object_id,
        "correlation_id": correlation_id,
        "causation_id": str(causation_id)[:200] if causation_id else None,
        "scope": scope,
        "payload": payload,
        "idempotency_key": str(idempotency_key)[:200] if idempotency_key else None,
    }


def _validate_against_contracts(envelope: dict[str, Any]) -> None:
    """Validate the envelope against the real v4 contracts when importable.

    No-op when ``rama_server.v4.contracts`` is absent. Raises
    ``EventStoreError`` wrapping pydantic ``ValidationError``/``ValueError``.
    """
    if not _CONTRACTS_AVAILABLE:
        return
    try:
        actor = envelope["actor"]
        contracts_actor = _ContractsActor(  # type: ignore[misc]
            actor_id=actor["actor_id"],
            actor_type=_ContractsActorType(actor["actor_type"]),  # type: ignore[misc]
            tenant_id=actor["tenant_id"],
            workspace_id=actor.get("workspace_id"))
        scope = envelope.get("scope") or {}
        event_scope = _ContractsEventScope(  # type: ignore[misc]
            tenant_id=str(scope.get("tenant_id") or actor["tenant_id"]),
            workspace_id=scope.get("workspace_id") or actor.get("workspace_id"))
        domain_object = _ContractsDomainObject(  # type: ignore[misc]
            object_type=envelope["object_type"], object_id=envelope["object_id"])
        _ContractsDomainEvent.create(  # type: ignore[misc,attr-defined]
            event_type=envelope["event_type"],
            actor=contracts_actor,
            object=domain_object,
            scope=event_scope,
            correlation_id=envelope["correlation_id"],
            causation_id=envelope.get("causation_id"),
            idempotency_key=envelope.get("idempotency_key"),
            payload=envelope.get("payload") or {},
            event_version=int(envelope.get("event_version") or 1))
    except EventStoreError:
        raise
    except Exception as exc:  # noqa: BLE001 - validation boundary
        raise EventStoreError(f"event envelope failed v4 contract validation: {exc}") from exc


# ---- public API ------------------------------------------------------------------
def emit_event(target: Any, event_type: str, actor: Any = None,
               scope: Any = None, obj: Any = None, payload: dict[str, Any] | None = None,
               correlation_id: str | None = None, causation_id: str | None = None,
               *, idempotency_key: str | None = None, event_version: int = 1,
               occurred_at: datetime | None = None, object_type: str | None = None,
               object_id: str | None = None,
               mirror_activity: bool = True) -> dict[str, Any]:
    """Validate, redact and persist one domain event.

    Parameters
    ----------
    target:
        ``PlatformDB`` instance, FastAPI ``app.state`` (uses ``.platform``),
        sqlite file path, raw ``sqlite3.Connection``, or connect callable.
    event_type:
        Dotted catalog name, e.g. ``"document.ingestion.completed"``.
    actor:
        Actor-like dict / dataclass / actor-id string. Extra keys
        (``kind``, ``user_id``, ``is_admin``…) are preserved in
        ``actor_json``. ``tenant_id`` may also come from ``scope``.
    scope:
        ``{"tenant_id": ..., "workspace_id": ...}`` dict or tenant-id str.
    obj:
        ``(object_type, object_id)`` tuple, ``{"type","id"}`` dict, bare
        object-id string (with ``object_type=`` kwarg), or ``None`` when
        ``object_type=``/``object_id=`` kwargs are given.
    payload:
        JSON-safe dict; sanitized by :func:`redact_payload` (OWIS).
    correlation_id:
        Defaults to the current observability request id, else a new uuid.
    causation_id:
        Optional id of the event/request that caused this one.
    idempotency_key:
        Dedup key — ``(tenant_id, key)`` unique; duplicates return the
        original row with ``deduplicated=True``.
    mirror_activity:
        When the resolved db is a ``PlatformDB`` also write an
        ``activity_log`` row (category ``domain_event``). Best-effort.

    Returns the stored event dict (envelope fields + decoded actor/payload/
    scope + ``deduplicated`` flag).
    """
    if not isinstance(event_type, str) or not event_type.strip():
        raise EventStoreError("event_type is required")
    event_type = event_type.strip()
    if len(event_type) > 120 or not re.match(r"^[a-zA-Z][\w.\-]*$", event_type):
        raise EventStoreError(f"invalid event_type: {event_type!r}")

    scope_dict: dict[str, Any] | None = None
    if isinstance(scope, dict):
        scope_dict = dict(scope)
    elif isinstance(scope, str):
        scope_dict = {"tenant_id": scope}
    tenant_hint = scope_dict.get("tenant_id") if scope_dict else None
    norm_actor = _normalize_actor(actor, scope_dict, tenant_id=tenant_hint)

    otype, oid = _normalize_object(obj, object_type, object_id)
    clean_payload = redact_payload(payload)
    corr = str(correlation_id)[:200] if correlation_id else _default_correlation_id()

    if scope_dict is not None:
        scope_dict.setdefault("tenant_id", norm_actor["tenant_id"])
        if norm_actor.get("workspace_id"):
            scope_dict.setdefault("workspace_id", norm_actor["workspace_id"])

    envelope = _event_record(
        event_type=event_type, actor=norm_actor, object_type=otype,
        object_id=oid, payload=clean_payload, correlation_id=corr,
        causation_id=causation_id, idempotency_key=idempotency_key,
        event_version=event_version, occurred_at=occurred_at, scope=scope_dict)
    _validate_against_contracts(envelope)

    store, db_for_activity = _store_for(target)
    record = store.append(envelope)

    if mirror_activity and not record.get("deduplicated"):
        _bridge_activity(db_for_activity, event_type=event_type,
                         actor=norm_actor, object_type=otype, object_id=oid,
                         record=record)
    return record


def emit(conn: Any, *, tenant_id: str, event_type: str, object_type: str,
         object_id: str, actor: dict[str, Any],
         payload: dict[str, Any] | None = None,
         correlation_id: str | None = None,
         causation_id: str | None = None,
         idempotency_key: str | None = None,
         event_version: int = 1,
         occurred_at: datetime | None = None,
         scope: dict[str, Any] | None = None,
         mirror_activity: bool = False) -> str:
    """Slim emitter matching ``v4/missions/_common.py``'s delegation contract.

    ``conn`` may be a raw ``sqlite3.Connection`` (caller commits — the store
    does not) or any target accepted by :func:`emit_event`. Returns the
    ``event_id`` of the stored (or deduplicated) event.
    """
    record = emit_event(
        conn, event_type,
        actor={**(actor or {}), "tenant_id": tenant_id},
        scope=scope if scope is not None else {"tenant_id": tenant_id},
        obj=(object_type, object_id),
        payload=payload, correlation_id=correlation_id,
        causation_id=causation_id, idempotency_key=idempotency_key,
        event_version=event_version, occurred_at=occurred_at,
        mirror_activity=mirror_activity)
    return str(record["event_id"])
