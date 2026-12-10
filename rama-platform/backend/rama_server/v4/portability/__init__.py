"""Workspace portability v1 — export/import/verify for v4 workspaces.

Implements the master_v4 portability requirement
(``docs/v4/packages/master_v4/05_DATA_AND_KNOWLEDGE/PORTABILITY_SYNC_LIFECYCLE.md``):
preserve stable IDs, provenance links, timestamps and version columns across
export/import, with a manifest, per-section checksums and a bundle-level
``content_hash``.

Modules:

- :mod:`bundle`   — ``export_workspace_bundle`` + deterministic JSON io.
- :mod:`verify`   — ``verify_bundle`` integrity/schema report.
- :mod:`jobs`     — ``v4.portability_export`` / ``v4.portability_import``
  job handlers for large workspaces (``make_handlers(app_state)``).

The import entry point lives in ``import.py`` — a keyword-adjacent module
name, so it is imported via :func:`importlib.import_module`::

    import importlib
    imp = importlib.import_module("rama_server.v4.portability.import")
    report = imp.import_bundle(bundle, dbs, conflict="skip")

``import_bundle`` is also re-exported here for convenience.
"""
from __future__ import annotations

import importlib as _importlib

from . import bundle, jobs, verify
from ._common import (
    FORMAT,
    FORMAT_VERSION,
    BundleError,
    PortabilityError,
    Store,
    StoreSet,
    open_stores,
)

_import_mod = _importlib.import_module(
    f"{__name__}.import")
import_bundle = _import_mod.import_bundle
ensure_schemas = _import_mod.ensure_schemas
CONFLICT_POLICIES = _import_mod.CONFLICT_POLICIES

__all__ = [
    "FORMAT",
    "FORMAT_VERSION",
    "BundleError",
    "PortabilityError",
    "Store",
    "StoreSet",
    "open_stores",
    "bundle",
    "verify",
    "jobs",
    "import_bundle",
    "ensure_schemas",
    "CONFLICT_POLICIES",
    "export_workspace_bundle",
    "verify_bundle",
    "export_to_file",
    "read_bundle",
    "write_bundle",
    "bundle_to_json",
    "bundle_from_json",
]

export_workspace_bundle = bundle.export_workspace_bundle
verify_bundle = verify.verify_bundle
export_to_file = bundle.export_to_file
read_bundle = bundle.read_bundle
write_bundle = bundle.write_bundle
bundle_to_json = bundle.bundle_to_json
bundle_from_json = bundle.bundle_from_json
