"""Agent catalog — profile sources + registered agent instances.

The catalog is the *registry* half of agent orchestration: it knows which
``AgentProfile``s exist (from injected profile sources — the shipped
``default_profiles`` plus any caller-supplied extras) and which concrete
agent instances are registered against them. It answers "who could take
this work" by producing ``routing.AgentCandidate``s; it does NOT decide
routes (``select_agent`` does) and it does NOT track liveness (the
``AgentSupervisor`` does).

Design rules:

- **Profile sources are injected** — iterables of ``AgentProfile`` or
  zero-arg callables returning them. ``refresh()`` re-pulls every source
  so hot-reloadable catalogs stay possible without catalog knowing where
  profiles came from.
- **Availability is a callback** — ``availability(registration) -> bool``
is consulted per registered agent when building candidates, so health/
lease/quarantine state owned by the supervisor can gate routing without
catalog importing supervisor.
- **Forbidden capabilities are rejected at ingest** — any profile
  declaring a capability in ``default_profiles.FORBIDDEN_CAPABILITIES``
  (apply/merge/deploy/shell/fs/network) fails registration loudly; a
  catalog must never offer an agent a capability the platform does not
  expose.
- **Pure-ish** — no I/O, no clock, no service imports; the only
  dependencies are the contract modules in this package.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Mapping

from .default_profiles import FORBIDDEN_CAPABILITIES
from .profiles import AgentProfile
from .routing import AgentCandidate

SCHEMA_VERSION = "v5.agents.catalog/1"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# A profile source is either a concrete iterable of AgentProfile or a
# zero-arg callable returning one (lazy/external registries).
ProfileSource = "Iterable[AgentProfile] | Callable[[], Iterable[AgentProfile]]"

# Availability predicate: given a registered agent, is it dispatchable?
# Returning a falsy value excludes the agent from candidate pools.
AvailabilityFn = Callable[["AgentRegistration"], bool]


class CatalogError(Exception):
    """Base class for catalog failures."""


class UnknownProfileError(CatalogError):
    """Raised when a profile key / agent type cannot be resolved."""


class DuplicateAgentError(CatalogError):
    """Raised when registering an agent_id that is already registered."""


class ForbiddenCapabilityError(CatalogError):
    """Raised when a profile declares a capability the platform forbids."""


class UnknownAgentError(CatalogError):
    """Raised when operating on an unregistered agent_id."""


@dataclass(frozen=True)
class AgentRegistration:
    """One concrete agent instance bound to a catalog profile.

    ``agent_id`` is the runtime identity (distinct from the profile's
    ``agent_type``); ``profile_key`` pins the exact ``agent_type@version``
    binding so a later profile refresh cannot silently re-target a running
    agent.
    """

    agent_id: str
    profile_key: str
    metadata: Mapping[str, object] = field(default_factory=dict)
    registered_at: datetime = field(default_factory=_utcnow)

    def __post_init__(self) -> None:
        for name in ("agent_id", "profile_key"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
            object.__setattr__(self, name, value.strip())
        object.__setattr__(self, "metadata", dict(self.metadata or {}))


def _check_profile(profile: AgentProfile, origin: str) -> None:
    """Validate a profile entering the catalog; raise on violations."""
    if not isinstance(profile, AgentProfile):
        raise CatalogError(
            f"{origin}: profile source yielded {type(profile).__name__}, "
            "expected AgentProfile"
        )
    forbidden = profile.capabilities & FORBIDDEN_CAPABILITIES
    if forbidden:
        raise ForbiddenCapabilityError(
            f"{profile.profile_key}: forbidden capabilities "
            + ", ".join(sorted(forbidden))
        )


def _iter_source(source: ProfileSource) -> Iterable[AgentProfile]:
    if callable(source):
        return source()
    return source


class CatalogService:
    """Registry of agent profiles and agent instances.

    Parameters
    ----------
    profile_sources:
        Iterable of ``AgentProfile``s or zero-arg callables returning
        iterables. Sources are (re)pulled on construction and on
        ``refresh()``; later entries win on duplicate ``profile_key``.
    availability:
        Optional ``AvailabilityFn`` consulted by ``candidates()``. Default
        is "everything registered is available"; inject supervisor health
        here in production wiring.
    """

    def __init__(
        self,
        profile_sources: Iterable[ProfileSource] = (),
        *,
        availability: AvailabilityFn | None = None,
    ) -> None:
        self._sources: list[ProfileSource] = list(profile_sources)
        self._profiles: dict[str, AgentProfile] = {}
        self._agents: dict[str, AgentRegistration] = {}
        self._availability = availability
        self.refresh()

    # ---------------------------------------------------------- profiles

    def refresh(self) -> None:
        """Re-pull all profile sources; returns count of profiles loaded."""
        profiles: dict[str, AgentProfile] = {}
        for source in self._sources:
            origin = getattr(source, "__name__", repr(source))
            for profile in _iter_source(source) or ():
                _check_profile(profile, origin)
                profiles[profile.profile_key] = profile
        self._profiles = profiles
        return len(profiles)

    def add_source(self, source: ProfileSource) -> None:
        """Append a profile source and refresh."""
        self._sources.append(source)
        self.refresh()

    def list_profiles(self) -> tuple[AgentProfile, ...]:
        """All known profiles, sorted by ``profile_key`` (deterministic)."""
        return tuple(
            self._profiles[k] for k in sorted(self._profiles)
        )

    def get_profile(self, profile_key: str) -> AgentProfile:
        """Resolve an exact ``agent_type@version`` key."""
        try:
            return self._profiles[profile_key.strip()]
        except (KeyError, AttributeError) as exc:
            raise UnknownProfileError(
                f"unknown agent profile: {profile_key!r}"
            ) from exc

    def profile_keys_for(self, agent_type: str) -> tuple[str, ...]:
        """All known version keys for an ``agent_type`` (sorted)."""
        prefix = f"{agent_type.strip()}@"
        return tuple(
            k for k in sorted(self._profiles) if k.startswith(prefix)
        )

    def resolve(self, agent_type: str, version: str | None = None) -> AgentProfile:
        """Resolve an agent type to a profile.

        With ``version=None`` returns the profile whose version sorts
        highest *lexically* — callers needing exact bindings should use
        ``get_profile`` instead.
        """
        keys = self.profile_keys_for(agent_type)
        if not keys:
            raise UnknownProfileError(
                f"unknown agent_type: {agent_type!r}"
            )
        if version is not None:
            key = f"{agent_type.strip()}@{version.strip()}"
            return self.get_profile(key)
        return self._profiles[keys[-1]]

    # --------------------------------------------------------- instances

    def register_agent(
        self,
        agent_id: str,
        profile_key: str,
        **metadata: object,
    ) -> AgentRegistration:
        """Bind a concrete ``agent_id`` to an existing profile."""
        profile = self.get_profile(profile_key)  # validates key exists
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        agent_id = agent_id.strip()
        if agent_id in self._agents:
            raise DuplicateAgentError(
                f"agent already registered: {agent_id!r}"
            )
        reg = AgentRegistration(
            agent_id=agent_id,
            profile_key=profile.profile_key,
            metadata=metadata,
        )
        self._agents[agent_id] = reg
        return reg

    def register_agent_type(
        self,
        agent_id: str,
        agent_type: str,
        version: str | None = None,
        **metadata: object,
    ) -> AgentRegistration:
        """Convenience: resolve ``agent_type[@version]`` then register."""
        profile = self.resolve(agent_type, version)
        return self.register_agent(agent_id, profile.profile_key, **metadata)

    def unregister_agent(self, agent_id: str) -> AgentRegistration:
        """Remove an agent registration; returns the removed record."""
        try:
            return self._agents.pop(agent_id.strip())
        except KeyError as exc:
            raise UnknownAgentError(
                f"agent not registered: {agent_id!r}"
            ) from exc

    def get_registration(self, agent_id: str) -> AgentRegistration:
        try:
            return self._agents[agent_id.strip()]
        except KeyError as exc:
            raise UnknownAgentError(
                f"agent not registered: {agent_id!r}"
            ) from exc

    def list_agents(self) -> tuple[AgentRegistration, ...]:
        """All registrations sorted by ``agent_id``."""
        return tuple(self._agents[k] for k in sorted(self._agents))

    def is_available(self, registration: AgentRegistration) -> bool:
        """Consult the injected availability callback (default: True)."""
        if self._availability is None:
            return True
        return bool(self._availability(registration))

    # --------------------------------------------------------- candidates

    def candidates(
        self,
        loads: Mapping[str, int] | None = None,
    ) -> list[AgentCandidate]:
        """Dispatchable ``AgentCandidate``s for ``routing.select_agent``.

        Includes only agents that (a) resolve to a known profile and
        (b) pass the availability callback. ``loads`` maps ``agent_id`` →
        current parallel-task count; unlisted agents default to 0.
        """
        loads = loads or {}
        out: list[AgentCandidate] = []
        for reg in self.list_agents():
            profile = self._profiles.get(reg.profile_key)
            if profile is None:
                continue  # profile source dropped the binding — skip
            if not self.is_available(reg):
                continue
            load = loads.get(reg.agent_id, 0)
            out.append(
                AgentCandidate(
                    agent_id=reg.agent_id,
                    profile=profile,
                    current_load=load,
                )
            )
        return out
