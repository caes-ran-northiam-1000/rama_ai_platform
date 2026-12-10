"""V4 plugin/connector ecosystem — manifests, grants, registry, contract.

Provenance: ``docs/v4/packages/master_v4/10_AUTOMATION_AND_EXTENSIBILITY/
PLUGIN_TOOL_SDK_FRAMEWORK.md`` +
``docs/v4/packages/additional_resources/08_DEVELOPER_ASSETS/
(PLUGIN_REVIEW_CHECKLIST.md, CONNECTOR_MANIFEST_TEMPLATE.yaml)``.

v1 ships the *contract*: manifest validation, deny-by-default capability
grants, a sqlite-backed registry with lifecycle
(draft -> reviewed -> enabled -> disabled -> deprecated) and review
checklist enforcement, plus a runtime dispatch contract
(:class:`SandboxedPluginRuntime`) that only exercises declared
capabilities of enabled plugins. No arbitrary third-party code executes —
plugins are adapters; see ``sandbox_contract.py``.
"""
from __future__ import annotations

from .bridge import (
    bridge_catalog,
    catalog_entry_to_manifest,
    register_catalog,
)
from .grants import (
    CapabilityGrant,
    CapabilityGrants,
    GrantPolicy,
    grants_for,
)
from .manifest import (
    KNOWN_CAPABILITIES,
    LIFECYCLE_STATES,
    PLUGIN_KINDS,
    RUNNABLE_STATES,
    ManifestError,
    PluginManifest,
    can_transition,
    is_valid_plugin_id,
    is_valid_semver,
    validate_manifest,
)
from .registry import (
    DEFAULT_DB_NAME,
    PluginRegistry,
    PluginStateError,
)
from .sandbox_contract import (
    PluginAdapter,
    PluginRequest,
    PluginResult,
    PluginRuntime,
    SandboxedPluginRuntime,
)

__all__ = [
    "bridge_catalog",
    "catalog_entry_to_manifest",
    "can_transition",
    "CapabilityGrant",
    "CapabilityGrants",
    "DEFAULT_DB_NAME",
    "GrantPolicy",
    "grants_for",
    "is_valid_plugin_id",
    "is_valid_semver",
    "KNOWN_CAPABILITIES",
    "LIFECYCLE_STATES",
    "ManifestError",
    "PLUGIN_KINDS",
    "PluginAdapter",
    "PluginManifest",
    "PluginRegistry",
    "PluginRequest",
    "PluginResult",
    "PluginRuntime",
    "PluginStateError",
    "register_catalog",
    "RUNNABLE_STATES",
    "SandboxedPluginRuntime",
    "validate_manifest",
]
