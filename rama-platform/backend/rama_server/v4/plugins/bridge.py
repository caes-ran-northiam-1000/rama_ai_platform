"""Bridge: adapt the v3 knowledge connector catalog into v4 manifests.

``rama_server.knowledge.connectors.CATALOG`` describes built-in connector
*types* (local_folder, http_url, webhook_out placeholder). This module
maps each catalog entry into the :class:`PluginManifest` shape so built-in
connectors flow through the same registry/grants/lifecycle machinery as
third-party plugins — one trust surface, one review gate.

Mapping notes:
- ``key``      -> ``id`` (``connector.<key>`` namespace avoids collisions
  with third-party ids).
- catalog ``status``: ``available`` -> ``reviewed`` (first-party, checklist
  fields populated below); ``disabled`` -> ``disabled`` (placeholder).
- per-instance config (folder path, URL, secret_ref) stays in the catalog's
  ``config_schema`` — it is carried through ``extra`` untouched. Network
  egress for ``http_url``/``webhook_out`` is per-config, enforced by the
  connector validation layer, so manifests declare no static egress.
"""
from __future__ import annotations

from typing import Any
from collections.abc import Iterable

from .manifest import PluginManifest, validate_manifest

_FIRST_PARTY = {
    "provider": "Rama Platform",
    "maintainer": "rama-platform",
    "license": "Proprietary",
    "update_policy": "platform_release",
    "uninstall_behavior": "preserve_user_data",
    "retention": {"policy": "platform_default",
                  "note": "follows knowledge data lifecycle"},
    "compatibility": {"rama_api": ">=4.0 <5.0"},
    "testing": {"contract_tests": ["knowledge.connectors catalog "
                                   "validation"],
                "sandbox_tests": []},
}

# catalog key -> (capabilities, scopes, data_access, side_effects,
#                 secrets_required, extra capability hints)
_TYPE_MAP: dict[str, dict[str, Any]] = {
    "local_folder": {
        "capabilities": ["list", "read", "search", "sync", "ingest"],
        "scopes": ["knowledge.read", "knowledge.write", "filesystem.read"],
        "data_access": {"reads": ["document"],
                        "writes": ["knowledge_collection", "document"]},
        "side_effects": ["filesystem_scan", "document_ingest"],
        "secrets_required": [],
        "network_egress": [],
    },
    "http_url": {
        "capabilities": ["fetch", "read", "ingest"],
        "scopes": ["knowledge.read", "knowledge.write", "network.fetch"],
        "data_access": {"reads": ["web"],
                        "writes": ["knowledge_collection", "document"]},
        "side_effects": ["http_fetch", "document_ingest"],
        "secrets_required": [],
        # egress host is the per-instance config.url; connector validation
        # restricts to http/https — no static allowlist at manifest level.
        "network_egress": [],
        "network_note": "egress destination is per-instance config.url "
                        "(http/https only, enforced at config validation)",
    },
    "webhook_out": {
        "capabilities": ["webhook_out", "write", "notify"],
        "scopes": ["knowledge.write", "network.egress"],
        "data_access": {"reads": ["event"], "writes": ["event", "webhook"]},
        "side_effects": ["external_http_post"],
        "secrets_required": ["webhook_secret_ref"],
        "network_egress": [],
        "network_note": "egress destination is per-instance config.url; "
                        "credential via config.secret_ref only",
    },
}

_DEFAULT_TYPE = {
    "capabilities": ["list", "read"],
    "scopes": ["knowledge.read"],
    "data_access": {"reads": ["document"], "writes": []},
    "side_effects": [],
    "secrets_required": [],
    "network_egress": [],
}


def catalog_entry_to_manifest(entry: dict[str, Any]) -> PluginManifest:
    """Convert one ``knowledge.connectors`` catalog entry to a manifest.

    Raises :class:`ManifestError` if the resulting manifest does not
    validate (should not happen for built-ins — surfaces catalog drift).
    """
    key = str(entry.get("key") or "")
    if not key:
        raise ValueError("catalog entry missing 'key'")
    spec = _TYPE_MAP.get(key, _DEFAULT_TYPE)
    status = str(entry.get("status") or "available")
    review_status = "disabled" if status == "disabled" else "reviewed"

    raw: dict[str, Any] = {
        "id": f"connector.{key}",
        "version": "1.0.0",
        "kind": "connector",
        "display_name": str(entry.get("name") or key),
        "description": str(entry.get("description") or ""),
        "capabilities": list(spec["capabilities"]),
        "scopes": list(spec["scopes"]),
        "data_access": dict(spec["data_access"]),
        "network_egress": list(spec["network_egress"]),
        "secrets_required": list(spec["secrets_required"]),
        "side_effects": list(spec["side_effects"]),
        "limits": {"timeout_seconds": 30, "max_page_size": 100},
        "review_status": review_status,
        # carry the catalog's config schema + docs through untouched
        "config_schema": entry.get("config_schema"),
        "catalog_status": status,
        "catalog_type": entry.get("type"),
        "docs": entry.get("docs"),
        **{k: v for k, v in _FIRST_PARTY.items()},
    }
    if spec.get("network_note"):
        raw["network_note"] = spec["network_note"]
    return validate_manifest(raw)


def bridge_catalog(catalog: Iterable[dict[str, Any]] | None = None
                   ) -> list[PluginManifest]:
    """Return manifests for every entry in the connector catalog.

    ``catalog=None`` lazily imports ``knowledge.connectors.CATALOG`` so
    this module stays importable without the v3 service stack.
    """
    if catalog is None:
        from ...knowledge.connectors import CATALOG  # lazy: avoid cycle
        catalog = CATALOG
    return [catalog_entry_to_manifest(e) for e in catalog]


def register_catalog(registry: Any,
                     catalog: Iterable[dict[str, Any]] | None = None
                     ) -> list[PluginManifest]:
    """Validate + register every catalog manifest into ``registry``.

    Re-running is idempotent for ``draft``/``disabled`` rows; first-party
    ``reviewed`` rows cannot be re-registered once present (by design —
    treat catalog updates as new versions).
    """
    manifests = bridge_catalog(catalog)
    for m in manifests:
        state = registry.get_state(m.id)
        if state in ("reviewed", "enabled"):
            # First-party rows past draft are immutable in v1; catalog
            # updates ship as new plugin versions/ids.
            continue
        registry.register(m.to_dict())
    return manifests
