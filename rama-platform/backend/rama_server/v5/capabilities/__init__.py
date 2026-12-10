"""V5 capability registry — aggregated honest catalog of platform
capabilities (Lane-4 / Part-4). See ``registry`` for the contract."""
from .registry import (CapabilityKind, CapabilityRegistry, CapabilitySpec,
                       CapabilityStatus, ProviderRegistration,
                       SCHEMA_VERSION, build_capability_registry)

__all__ = ["CapabilityKind", "CapabilityRegistry", "CapabilitySpec",
           "CapabilityStatus", "ProviderRegistration", "SCHEMA_VERSION",
           "build_capability_registry"]
