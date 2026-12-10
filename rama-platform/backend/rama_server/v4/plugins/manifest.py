"""Plugin/connector manifest contract for v4.

Provenance: ``docs/v4/packages/master_v4/10_AUTOMATION_AND_EXTENSIBILITY/
PLUGIN_TOOL_SDK_FRAMEWORK.md`` (manifest fields, trust model) and
``docs/v4/packages/additional_resources/08_DEVELOPER_ASSETS/
CONNECTOR_MANIFEST_TEMPLATE.yaml`` (connector field shape) enforced by
``PLUGIN_REVIEW_CHECKLIST.md``.

A manifest is plain data (dict) — it is validated here, never executed.
v1 ships the contract + registry only; no arbitrary plugin code runs
(see ``sandbox_contract.py``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Iterable


# ------------------------------------------------------------------ enums ---

PLUGIN_KINDS: tuple[str, ...] = (
    "connector",
    "agent",
    "tool",
    "workflow_action",
    "data_importer",
    "data_exporter",
    "domain_pack",
    "ui_extension",
)

#: Lifecycle states. Forward-only progression; ``disabled`` may re-enable,
#: ``deprecated`` is terminal.
LIFECYCLE_STATES: tuple[str, ...] = (
    "draft",
    "reviewed",
    "enabled",
    "disabled",
    "deprecated",
)

_LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"reviewed", "disabled", "deprecated"}),
    "reviewed": frozenset({"enabled", "disabled", "deprecated"}),
    "enabled": frozenset({"disabled", "deprecated"}),
    "disabled": frozenset({"enabled", "deprecated"}),
    "deprecated": frozenset(),
}

#: States in which a plugin may be exercised at runtime.
RUNNABLE_STATES = frozenset({"enabled"})

#: Well-known capability verbs (extensible — manifests may declare others,
#: but grants.py only ever grants what is declared).
KNOWN_CAPABILITIES: frozenset[str] = frozenset({
    "list", "read", "search", "write", "sync", "ingest", "fetch",
    "webhook_out", "export", "import", "notify", "schedule",
})


class ManifestError(ValueError):
    """Raised when a manifest fails validation."""

    def __init__(self, issues: Iterable[str]) -> None:
        self.issues = list(issues)
        super().__init__("; ".join(self.issues) or "invalid manifest")


_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,127}$")


def is_valid_semver(version: str) -> bool:
    return bool(_SEMVER_RE.match(version or ""))


def is_valid_plugin_id(plugin_id: str) -> bool:
    return bool(_PLUGIN_ID_RE.match(plugin_id or ""))


def can_transition(current: str, target: str) -> bool:
    """True if ``current -> target`` is an allowed lifecycle transition."""
    if current == target:
        return True
    return target in _LIFECYCLE_TRANSITIONS.get(current, frozenset())


# ---------------------------------------------------------------- manifest --

@dataclass(frozen=True)
class PluginManifest:
    """Validated plugin/connector manifest.

    Field groups mirror the master plan's manifest list: identity,
    permissions, data scopes, network destinations, secrets, resource
    budgets, compatibility, signature/hash, update policy and uninstall
    behavior.
    """

    # identity / provenance
    id: str
    version: str
    kind: str = "connector"
    display_name: str = ""
    provider: str = ""
    maintainer: str = ""
    description: str = ""
    license: str = ""
    update_policy: str = ""
    uninstall_behavior: str = "preserve_user_data"

    # permissions
    capabilities: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()

    # data / network / secrets
    data_access: dict[str, list[str]] = field(default_factory=dict)
    network_egress: tuple[str, ...] = ()
    secrets_required: tuple[str, ...] = ()

    # budgets / policy
    limits: dict[str, Any] = field(default_factory=dict)
    side_effects: tuple[str, ...] = ()
    retention: dict[str, Any] = field(default_factory=dict)

    # compatibility / provenance artifacts
    compatibility: dict[str, Any] = field(default_factory=dict)
    signature: dict[str, Any] | None = None

    # review / lifecycle
    review_status: str = "draft"
    review_notes: str = ""
    dependencies: tuple[str, ...] = ()

    # passthrough for extension fields (sync, auth, testing, config_schema…)
    extra: dict[str, Any] = field(default_factory=dict)

    # -- validation ---------------------------------------------------------

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> PluginManifest:
        """Validate ``raw`` and return a :class:`PluginManifest`.

        Raises :class:`ManifestError` with *all* issues collected.
        Unknown top-level keys are preserved in ``extra``.
        """
        issues: list[str] = []
        if not isinstance(raw, dict):
            raise ManifestError(["manifest must be a mapping"])

        plugin_id = str(raw.get("id") or "")
        if not is_valid_plugin_id(plugin_id):
            issues.append(
                "id must match ^[a-z0-9][a-z0-9._-]{1,127}$ "
                "(lowercase slug, 2-128 chars)")

        version = str(raw.get("version") or "")
        if not is_valid_semver(version):
            issues.append("version must be semver (MAJOR.MINOR.PATCH)")

        kind = str(raw.get("kind") or raw.get("type") or "connector")
        if kind not in PLUGIN_KINDS:
            issues.append(f"kind must be one of {sorted(PLUGIN_KINDS)}")

        capabilities = _str_tuple(raw.get("capabilities"), "capabilities")
        if not capabilities:
            issues.append("capabilities must declare at least one capability")
        unknown = sorted(set(capabilities) - KNOWN_CAPABILITIES)
        if unknown:
            issues.append(
                f"unknown capabilities {unknown}; known: "
                f"{sorted(KNOWN_CAPABILITIES)}")

        review_status = str(raw.get("review_status") or "draft")
        if review_status not in LIFECYCLE_STATES:
            issues.append(
                f"review_status must be one of {list(LIFECYCLE_STATES)}")

        data_access = raw.get("data_access") or {}
        if not isinstance(data_access, dict):
            issues.append("data_access must be a mapping "
                          "({reads: [...], writes: [...]})")
            data_access = {}
        for key in ("reads", "writes"):
            val = data_access.get(key, [])
            if not isinstance(val, (list, tuple)):
                issues.append(f"data_access.{key} must be a list")

        network_egress = raw.get("network_egress") or raw.get("egress_allowlist") or []
        if not isinstance(network_egress, (list, tuple)):
            issues.append("network_egress must be a list of host patterns")
            network_egress = []

        signature = raw.get("signature")
        if signature is not None:
            if not isinstance(signature, dict):
                issues.append("signature must be a mapping "
                              "({algorithm, value, key_id?})")
            elif not signature.get("value"):
                issues.append("signature.value is required when signature "
                              "is present")

        retention = raw.get("retention") or {}
        if not isinstance(retention, dict):
            issues.append("retention must be a mapping")
            retention = {}

        known_keys = {
            "id", "version", "kind", "type", "display_name", "provider",
            "maintainer", "description", "license", "update_policy",
            "uninstall_behavior", "capabilities", "scopes", "permissions",
            "data_access", "network_egress", "egress_allowlist",
            "secrets_required", "limits", "side_effects", "retention",
            "compatibility", "signature", "review_status", "review_notes",
            "dependencies", "publisher", "entry_point",
        }
        extra = {k: v for k, v in raw.items() if k not in known_keys}

        if issues:
            raise ManifestError(issues)

        return cls(
            id=plugin_id,
            version=version,
            kind=kind,
            display_name=str(raw.get("display_name") or ""),
            provider=str(raw.get("provider") or raw.get("publisher") or ""),
            maintainer=str(raw.get("maintainer") or ""),
            description=str(raw.get("description") or ""),
            license=str(raw.get("license") or ""),
            update_policy=str(raw.get("update_policy") or ""),
            uninstall_behavior=str(
                raw.get("uninstall_behavior") or "preserve_user_data"),
            capabilities=capabilities,
            scopes=_str_tuple(raw.get("scopes"), "scopes"),
            permissions=_str_tuple(raw.get("permissions"), "permissions"),
            data_access={k: list(v) for k, v in data_access.items()
                         if isinstance(v, (list, tuple))},
            network_egress=tuple(str(h) for h in network_egress),
            secrets_required=_str_tuple(
                raw.get("secrets_required"), "secrets_required"),
            limits=dict(raw.get("limits") or {}),
            side_effects=_str_tuple(raw.get("side_effects"), "side_effects"),
            retention=dict(retention),
            compatibility=dict(raw.get("compatibility") or {}),
            signature=dict(signature) if isinstance(signature, dict) else None,
            review_status=review_status,
            review_notes=str(raw.get("review_notes") or ""),
            dependencies=_str_tuple(raw.get("dependencies"), "dependencies"),
            extra=extra,
        )

    # -- serialization ------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "version": self.version,
            "kind": self.kind,
            "display_name": self.display_name,
            "provider": self.provider,
            "maintainer": self.maintainer,
            "description": self.description,
            "license": self.license,
            "update_policy": self.update_policy,
            "uninstall_behavior": self.uninstall_behavior,
            "capabilities": list(self.capabilities),
            "scopes": list(self.scopes),
            "permissions": list(self.permissions),
            "data_access": {k: list(v) for k, v in self.data_access.items()},
            "network_egress": list(self.network_egress),
            "secrets_required": list(self.secrets_required),
            "limits": dict(self.limits),
            "side_effects": list(self.side_effects),
            "retention": dict(self.retention),
            "compatibility": dict(self.compatibility),
            "review_status": self.review_status,
            "review_notes": self.review_notes,
            "dependencies": list(self.dependencies),
        }
        if self.signature is not None:
            out["signature"] = dict(self.signature)
        out.update(self.extra)
        return out

    # -- review checklist ---------------------------------------------------

    def review_checklist(self) -> list[str]:
        """Return unmet ``PLUGIN_REVIEW_CHECKLIST.md`` requirements.

        An empty list means the manifest carries every field the checklist
        requires before a plugin may move ``draft -> reviewed``. The mapping
        is conservative: checklist prose is enforced as *presence of the
        manifest field that evidences it*; behavioural items (threat model,
        tenant-isolation tests, rollback drills) are represented by the
        ``testing``/``retention``/``limits``/``security`` blocks.
        """
        missing: list[str] = []
        m = self.to_dict()
        extra = self.extra

        # Identity and provenance
        if not (self.provider or m.get("publisher")):
            missing.append("publisher/maintainer identified")
        if not (self.license or extra.get("license_reviewed")):
            missing.append("license and distribution terms reviewed")
        if not self.update_policy:
            missing.append("update policy documented")

        # Capability and permissions
        if not self.capabilities:
            missing.append("capabilities declared")
        if any("*" in s or s == "all" for s in self.scopes):
            missing.append("scopes are narrow (no wildcards)")

        # Security and privacy
        security = extra.get("security") or {}
        if not isinstance(security, dict):
            security = {}
        testing = extra.get("testing") or {}
        if not isinstance(testing, dict):
            testing = {}
        if not self.retention and not security.get("data_retention"):
            missing.append("data retention and deletion behavior documented")
        if not self.limits and not extra.get("limits"):
            missing.append("resource limits documented")
        if not testing.get("contract_tests") and not testing.get("sandbox_tests"):
            missing.append("contract/sandbox tests declared")

        # Quality and operations
        if self.uninstall_behavior in ("", "unknown"):
            missing.append("disable/uninstall behavior preserves user data")
        return missing


def _str_tuple(value: Any, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    raise ManifestError([f"{field_name} must be a string or list of strings"])


def validate_manifest(raw: dict[str, Any]) -> PluginManifest:
    """Convenience wrapper: validate a raw manifest mapping."""
    return PluginManifest.from_dict(raw)
