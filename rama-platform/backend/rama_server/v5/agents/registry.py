"""Agent registry — the unified read/write view over catalog + supervisor.

``CatalogService`` knows *which profiles and registrations exist*;
``AgentSupervisor`` knows *which instances are alive, busy, degraded,
quarantined or cancelled*. ``AgentRegistry`` merges those two views into
one discovery surface (``GET /api/v5/agents``) so callers never have to
reconcile the two stores themselves.

Derived per-agent ``state`` (first match wins):

- ``quarantined``  — supervisor health is ``QUARANTINED`` (explicit, sticky)
- ``disabled``     — explicitly disabled via :meth:`set_disabled`, or the
                     supervisor has a pending ``cancel_requested``
- ``unavailable``  — pinned profile no longer resolves, supervisor health
                     is ``UNHEALTHY``, or the availability callback rejects
                     the registration
- ``degraded``     — supervisor health is ``DEGRADED`` (stale heartbeat)
- ``busy``         — healthy and dispatchable but holding active tasks
- ``available``    — supervisor health ``AVAILABLE`` and idle
- ``registered``   — known to catalog/supervisor but never checked in

Registration is *safe*: re-registering the same ``agent_id`` with the
same pinned ``profile_key`` is an idempotent no-op (returns the existing
record), and a supervisor record persisted from a previous boot is adopted
rather than treated as a duplicate. Re-pinning to a *different*
``profile_key`` raises :class:`CatalogError` — profile pins are
versioned bindings, never silently retargeted.

Pure-ish: no I/O, no clock, no service imports; all persistence lives in
the injected ``AgentStateStore``.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any
from collections.abc import Iterable, Mapping

from .catalog import (
    AgentRegistration,
    AvailabilityFn,
    CatalogError,
    CatalogService,
    ProfileSource,
    UnknownAgentError,
)
from .profiles import AgentProfile
from .supervisor import (
    AgentHealth,
    AgentNotRegisteredError,
    AgentRecord,
    AgentSupervisor,
    AgentStateStore,
    SupervisorError,
)

SCHEMA_VERSION = "v5.agents.registry/1"


class RegistryState(str, Enum):
    """Unified discovery state derived from catalog + supervisor views."""

    REGISTERED = "registered"
    AVAILABLE = "available"
    BUSY = "busy"
    DEGRADED = "degraded"
    QUARANTINED = "quarantined"
    DISABLED = "disabled"
    UNAVAILABLE = "unavailable"


class RegistryError(CatalogError):
    """Base class for registry failures."""


class ProfilePinConflictError(RegistryError):
    """Raised when re-registering an agent against a different profile."""


@dataclass(frozen=True)
class AgentView:
    """One agent's unified discovery record (JSON-safe via ``to_dict``)."""

    agent_id: str
    profile_key: str
    state: RegistryState
    load: int
    state_reason: str = ""
    metadata: Mapping[str, Any] | None = None
    registered_at: str = ""
    last_heartbeat_at: str | None = None
    agent_type: str = ""
    profile_version: str = ""
    supervisor_health: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "profile_key": self.profile_key,
            "agent_type": self.agent_type,
            "profile_version": self.profile_version,
            "state": self.state.value,
            "state_reason": self.state_reason,
            "load": self.load,
            "supervisor_health": self.supervisor_health,
            "registered_at": self.registered_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "metadata": dict(self.metadata or {}),
        }


class AgentRegistry:
    """Unified agent discovery: catalog registrations × supervisor health.

    Parameters
    ----------
    catalog:
        ``CatalogService`` holding profiles + registrations. When omitted,
        one is built from ``profile_sources``.
    supervisor:
        ``AgentSupervisor`` holding liveness/task state. When omitted, one
        is built over ``store``.
    store:
        Convenience ``AgentStateStore`` for the default supervisor
        (ignored when ``supervisor`` is supplied).
    profile_sources:
        Forwarded to the default ``CatalogService`` when ``catalog`` is
        omitted.
    availability:
        Forwarded to the default ``CatalogService`` when ``catalog`` is
        omitted; consulted per registration when deriving state.
    """

    def __init__(
        self,
        catalog: CatalogService | None = None,
        supervisor: AgentSupervisor | None = None,
        *,
        store: AgentStateStore | None = None,
        profile_sources: Iterable[ProfileSource] = (),
        availability: AvailabilityFn | None = None,
    ) -> None:
        self._catalog = catalog if catalog is not None else CatalogService(
            profile_sources, availability=availability
        )
        self._supervisor = supervisor if supervisor is not None else (
            AgentSupervisor(store)
        )
        self._disabled: set[str] = set()

    # ------------------------------------------------------------ plumbing

    @property
    def catalog(self) -> CatalogService:
        return self._catalog

    @property
    def supervisor(self) -> AgentSupervisor:
        return self._supervisor

    def refresh(self) -> dict[str, int]:
        """Re-pull profile sources and re-sweep supervisor health."""
        profiles = self._catalog.refresh()
        changes = self._supervisor.sweep()
        return {"profiles": profiles, "health_changes": len(changes)}

    # ---------------------------------------------------------- registration

    def register_agent(
        self,
        agent_id: str,
        profile_key: str | None = None,
        *,
        agent_type: str | None = None,
        version: str | None = None,
        **metadata: Any,
    ) -> AgentRegistration:
        """Register ``agent_id`` pinned to ``agent_type@version``.

        Idempotent: re-registering with the *same* ``profile_key`` returns
        the existing registration (and adopts any persisted supervisor
        record). A different ``profile_key`` for a known ``agent_id``
        raises :class:`ProfilePinConflictError` — pins never move
        silently.
        """
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        agent_id = agent_id.strip()

        # Resolve the pinned profile_key once, up front.
        if profile_key is not None:
            profile = self._catalog.get_profile(profile_key)
            resolved_key = profile.profile_key
        elif agent_type is not None:
            resolved_key = self._catalog.resolve(agent_type, version).profile_key
        else:
            raise ValueError("profile_key or agent_type is required")

        # Durable supervisor pin wins conflict detection BEFORE any catalog
        # mutation — a mismatched persisted record must fail atomically.
        try:
            srec = self._supervisor.get(agent_id)
        except AgentNotRegisteredError:
            srec = None
        if srec is not None and srec.profile_key != resolved_key:
            raise ProfilePinConflictError(
                f"supervisor record for {agent_id!r} is pinned to "
                f"{srec.profile_key!r}; refusing re-pin to {resolved_key!r}"
            )

        try:
            existing = self._catalog.get_registration(agent_id)
        except UnknownAgentError:
            existing = None
        if existing is not None:
            if existing.profile_key != resolved_key:
                raise ProfilePinConflictError(
                    f"agent {agent_id!r} is pinned to "
                    f"{existing.profile_key!r}; refusing re-pin to "
                    f"{resolved_key!r}"
                )
            return existing

        reg = self._catalog.register_agent(agent_id, resolved_key, **metadata)
        if srec is None:
            try:
                self._supervisor.register(
                    agent_id, resolved_key, **dict(metadata))
            except SupervisorError:
                # Concurrent registration raced us — the record now
                # exists; treat as adopted (idempotent-safe).
                pass
        return reg

    # -------------------------------------------------------------- disable

    def set_disabled(self, agent_id: str, disabled: bool = True) -> AgentView:
        """Explicitly disable/enable an agent for discovery purposes.

        Disabled agents remain registered and supervised but report state
        ``disabled`` regardless of health. Process-local (not persisted) —
        durable disablement belongs to the supervisor's cancel/quarantine
        machinery.
        """
        self._catalog.get_registration(agent_id)  # validates existence
        if disabled:
            self._disabled.add(agent_id.strip())
        else:
            self._disabled.discard(agent_id.strip())
        return self.agent_view(agent_id)

    # ---------------------------------------------------------------- state

    def _supervisor_record(self, agent_id: str) -> AgentRecord | None:
        try:
            return self._supervisor.get(agent_id)
        except AgentNotRegisteredError:
            return None

    def _profile_for(self, profile_key: str) -> AgentProfile | None:
        try:
            return self._catalog.get_profile(profile_key)
        except CatalogError:
            return None

    def _derive_state(
        self, reg: AgentRegistration, record: AgentRecord | None
    ) -> tuple[RegistryState, str]:
        """First-match-wins state derivation (see module docstring)."""
        health = record.health if record is not None else AgentHealth.REGISTERED
        active = bool(record.active_tasks()) if record is not None else False

        if health is AgentHealth.QUARANTINED:
            return RegistryState.QUARANTINED, record.last_invalid_reason or "quarantined"
        if reg.agent_id in self._disabled or (
            record is not None and record.cancel_requested
        ):
            reason = (
                record.cancel_reason
                if record is not None and record.cancel_requested
                else "disabled"
            )
            return RegistryState.DISABLED, reason or "disabled"
        profile = self._profile_for(reg.profile_key)
        if profile is None:
            return (
                RegistryState.UNAVAILABLE,
                f"pinned profile {reg.profile_key!r} no longer resolves",
            )
        if health is AgentHealth.UNHEALTHY:
            return RegistryState.UNAVAILABLE, "supervisor health: unhealthy"
        if not self._catalog.is_available(reg):
            return RegistryState.UNAVAILABLE, "availability check failed"
        if health is AgentHealth.DEGRADED:
            return RegistryState.DEGRADED, "heartbeat lease expired"
        if active:
            return RegistryState.BUSY, "active tasks"
        if health is AgentHealth.AVAILABLE:
            return RegistryState.AVAILABLE, ""
        return RegistryState.REGISTERED, "awaiting first heartbeat"

    def agent_view(self, agent_id: str) -> AgentView:
        """Unified discovery record for one agent (404-shaped error on miss)."""
        reg = self._catalog.get_registration(agent_id)  # UnknownAgentError
        record = self._supervisor_record(reg.agent_id)
        state, reason = self._derive_state(reg, record)
        load = len(record.active_tasks()) if record is not None else 0
        profile = self._profile_for(reg.profile_key)
        agent_type, _, version = reg.profile_key.rpartition("@")
        return AgentView(
            agent_id=reg.agent_id,
            profile_key=reg.profile_key,
            state=state,
            load=load,
            state_reason=reason,
            metadata=dict(reg.metadata),
            registered_at=reg.registered_at.isoformat(),
            last_heartbeat_at=(
                record.last_heartbeat_at.isoformat()
                if record is not None and record.last_heartbeat_at
                else None
            ),
            agent_type=agent_type,
            profile_version=version or (profile.version if profile else ""),
            supervisor_health=(
                record.health.value if record is not None else None
            ),
        )

    # ----------------------------------------------------------------- list

    def list_agents(self) -> list[AgentView]:
        """All registered agents, sorted by ``agent_id``."""
        return [self.agent_view(reg.agent_id)
                for reg in self._catalog.list_agents()]
