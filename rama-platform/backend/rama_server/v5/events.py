"""Shared V5 domain-event emission — ``v5.*`` rows in ``v4_domain_events``.

Part-5 deep adoption: every V5 surface emits lifecycle events through this
single helper so ``GET /api/v5/activity`` (which aggregates ``v5.*`` rows
across ``platform.sqlite3`` and every ``<data_root>/v5_*.sqlite3``) sees a
uniform feed. The storage pattern is identical to
``v5.research.service.ResearchMissionService._emit`` — delegate to
``rama_server.v4.events.emit`` — but routed through one module so actor /
scope / object-id conventions stay consistent.

Contract:

- Event types are ``v5.<domain>_<verb>`` (e.g. ``v5.intake_source.created``,
  ``v5.context_item.confirmed``, ``v5.eng_patch.applied``,
  ``v5.compute_run.succeeded``, ``v5.citation.resolved``).
- ``actor`` is a dict — ``{"kind": "user", "user_id": ...}`` for user
  actions, ``{"kind": "service", "actor_id": ...}`` for system actors.
  ``tenant_id`` defaults to ``"default"`` (platform is effectively
  single-tenant, same convention as the research service).
- ``scope`` is optional ``{"workspace_id": ..., ...}`` — it lands in the
  ``workspace_id`` / ``scope_json`` columns the activity feed reads for
  workspace visibility. Scope/object ids that are not workspace ids
  (project/session/conversation) belong in ``payload``.
- ``target`` accepts anything ``v4.events.emit`` accepts: a sqlite path
  (auto-commits), an open ``sqlite3.Connection`` (caller commits), or a
  ``PlatformDB``.

Emission is BEST-EFFORT and never raises into the caller's lifecycle
path — a broken event store must not fail a user-visible transition
(same posture as ``ResearchMissionService._emit``).
"""
from __future__ import annotations

import logging
from typing import Any
from collections.abc import Mapping

from ..v4.events import emit as _v4_emit

log = logging.getLogger("rama.v5.events")

DEFAULT_TENANT = "default"


def user_actor(user_id: Any, *, is_admin: bool = False,
               extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Actor dict for a user-initiated V5 action."""
    actor: dict[str, Any] = {
        "kind": "user",
        "user_id": str(user_id or ""),
        "is_admin": bool(is_admin),
        "tenant_id": DEFAULT_TENANT,
    }
    for key, value in (extra or {}).items():
        if value is not None:
            actor[key] = value
    return actor


def service_actor(name: str = "v5") -> dict[str, Any]:
    """Actor dict for system/worker-initiated V5 actions."""
    return {"kind": "service", "actor_id": name,
            "tenant_id": DEFAULT_TENANT}


def emit_event(target: Any, *, event_type: str, object_type: str,
               object_id: Any, actor: Mapping[str, Any],
               payload: Mapping[str, Any] | None = None,
               scope: Mapping[str, Any] | None = None,
               correlation_id: Any = None,
               tenant_id: str = DEFAULT_TENANT) -> str | None:
    """Emit one ``v5.*`` domain event; returns the event_id or ``None``.

    Never raises — emission failure is logged at debug and swallowed so
    observability can never break a lifecycle transition.
    """
    try:
        scope_dict = dict(scope) if scope else None
        if scope_dict is not None:
            scope_dict.setdefault("tenant_id", tenant_id)
        return _v4_emit(
            target,
            tenant_id=tenant_id,
            event_type=event_type,
            object_type=object_type,
            object_id=str(object_id),
            actor=dict(actor or {}),
            payload=dict(payload or {}),
            correlation_id=(str(correlation_id)
                            if correlation_id is not None else None),
            scope=scope_dict,
        )
    except Exception:  # noqa: BLE001 - events must not break the flow
        log.debug("v5 event emit failed: %s %s:%s",
                  event_type, object_type, object_id, exc_info=True)
        return None
