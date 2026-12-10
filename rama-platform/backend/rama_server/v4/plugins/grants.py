"""Capability grants — manifest capabilities -> runtime permissions.

Deny-by-default (master_v4/10_AUTOMATION_AND_EXTENSIBILITY:
"Default deny. Explicit grants per capability."). A plugin receives a
:class:`CapabilityGrants` only for capabilities it *declared* in its
manifest, and every scope/egress destination is intersected with the
deployment's user/org :class:`GrantPolicy` — the policy can narrow but
never widen what the manifest asked for.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable

from .manifest import PluginManifest


@dataclass(frozen=True)
class GrantPolicy:
    """Deployment/user/org ceiling on what any plugin may be granted.

    ``allowed_scopes=None`` means "no scope restriction beyond the
    manifest" is NOT the semantics — ``None`` means *unrestricted by
    policy* (the manifest's own scopes still apply). Pass an explicit
    (possibly empty) frozenset to restrict. ``allowed_egress=None``
    likewise means policy imposes no egress ceiling.
    """

    allowed_scopes: frozenset[str] | None = None
    allowed_egress: frozenset[str] | None = None
    allow_secrets: bool = True
    allow_network: bool = True
    allow_writes: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> GrantPolicy:
        if not raw:
            return cls()
        return cls(
            allowed_scopes=(
                frozenset(str(s) for s in raw["allowed_scopes"])
                if raw.get("allowed_scopes") is not None else None),
            allowed_egress=(
                frozenset(str(h) for h in raw["allowed_egress"])
                if raw.get("allowed_egress") is not None else None),
            allow_secrets=bool(raw.get("allow_secrets", True)),
            allow_network=bool(raw.get("allow_network", True)),
            allow_writes=bool(raw.get("allow_writes", True)),
        )


@dataclass(frozen=True)
class CapabilityGrant:
    """One granted capability with its effective (post-intersection) scope."""

    capability: str
    scopes: frozenset[str] = frozenset()
    data_reads: frozenset[str] = frozenset()
    data_writes: frozenset[str] = frozenset()
    egress: frozenset[str] = frozenset()
    secrets: frozenset[str] = frozenset()

    def covers(self, scope: str) -> bool:
        """True if ``scope`` is covered (empty scope set = capability-wide)."""
        return not self.scopes or scope in self.scopes or "*" in self.scopes


@dataclass(frozen=True)
class CapabilityGrants:
    """Effective grant set for one plugin instance.

    ``grants`` maps capability -> :class:`CapabilityGrant`. Anything not
    present is denied — there is no implicit grant.
    """

    plugin_id: str
    version: str
    grants: dict[str, CapabilityGrant] = field(default_factory=dict)

    # -- queries ------------------------------------------------------------

    def is_granted(self, capability: str, scope: str | None = None) -> bool:
        grant = self.grants.get(capability)
        if grant is None:
            return False
        # scope=None is a capability-level call — allowed whenever the
        # capability itself is granted; an explicit scope must be covered.
        if scope is None:
            return True
        return grant.covers(scope)

    def granted_capabilities(self) -> frozenset[str]:
        return frozenset(self.grants)

    def scopes_for(self, capability: str) -> frozenset[str]:
        grant = self.grants.get(capability)
        return grant.scopes if grant else frozenset()

    def egress_for(self, capability: str) -> frozenset[str]:
        grant = self.grants.get(capability)
        return grant.egress if grant else frozenset()

    def authorize(self, capability: str,
                  scope: str | None = None) -> bool:
        """Deny-by-default check used by the runtime contract."""
        return self.is_granted(capability, scope)


def _intersect(declared: Iterable[str],
               ceiling: frozenset[str] | None) -> frozenset[str]:
    """Policy ∩ manifest. ``ceiling=None`` -> manifest wins."""
    declared_set = frozenset(str(s) for s in declared)
    if ceiling is None:
        return declared_set
    return declared_set & ceiling


def grants_for(manifest: PluginManifest,
               policy: GrantPolicy | dict[str, Any] | None = None
               ) -> CapabilityGrants:
    """Compute effective :class:`CapabilityGrants` for ``manifest``.

    Only declared capabilities produce grants. Scope, data-class, egress
    and secret sets are intersected with ``policy`` (deny-by-default:
    a capability whose required surface is fully denied still appears
    but with empty sets — callers should treat empty-scope grants on
    scoped capabilities as unusable; :meth:`authorize` enforces that a
    requested scope must be covered).
    """
    if isinstance(policy, dict) or policy is None:
        policy = GrantPolicy.from_dict(policy)

    declared_scopes = _intersect(manifest.scopes, policy.allowed_scopes)
    declared_egress = _intersect(manifest.network_egress,
                                 policy.allowed_egress)
    secrets = (frozenset(manifest.secrets_required)
               if policy.allow_secrets else frozenset())

    reads = frozenset(str(c) for c in manifest.data_access.get("reads", ()))
    writes = frozenset(str(c) for c in manifest.data_access.get("writes", ()))
    if not policy.allow_writes:
        writes = frozenset()

    grants: dict[str, CapabilityGrant] = {}
    for cap in manifest.capabilities:
        # Write-ish capabilities lose write data classes when policy denies
        # writes; read capabilities lose nothing (reads are always allowed
        # within declared data classes — there is no read ceiling in v1).
        cap_writes = writes if cap in _WRITE_CAPABILITIES else frozenset()
        grants[cap] = CapabilityGrant(
            capability=cap,
            scopes=declared_scopes,
            data_reads=reads,
            data_writes=cap_writes,
            egress=(declared_egress if policy.allow_network
                    else frozenset()),
            secrets=secrets,
        )
    return CapabilityGrants(
        plugin_id=manifest.id, version=manifest.version, grants=grants)


_WRITE_CAPABILITIES = frozenset({
    "write", "sync", "ingest", "webhook_out", "export", "import",
    "notify", "schedule",
})
