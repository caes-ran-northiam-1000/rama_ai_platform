"""Durable-job contract for workspace portability.

Job kinds (registered with ``SydneyJobRuntime`` / any WorkerPool)::

    v4.portability_export   payload -> bundle file (or inline bundle)
    v4.portability_import   payload -> import report

Payloads::

    export: {
      "tenant_id": str, "workspace_id": str,
      "include_events"?: bool, "include_deleted"?: bool,
      "include_all_manifests"?: bool,
      "output_path"?: str,          # default <data_root>/portability/
      "dbs"?: {store: path|...},    # overrides; defaults derived below
    }
    import: {
      "bundle_path"?: str, "bundle"?: <inline bundle dict>,
      "tenant_id"?: str,            # target scope (default: bundle source)
      "workspace_id"?: str,
      "conflict"?: "skip"|"overwrite"|"rename",
      "actor"?: str|dict, "audit"?: bool,
      "dbs"?: {...},
    }

``make_handlers(app_state)`` resolves default store specs from
``app_state.settings.data_root`` (``v4.sqlite3``, ``v4_memory.sqlite3``,
``owis/web_sources.sqlite3``, ``owis/evidence.sqlite3``) plus
``app_state.platform`` for the ``platform`` store.
"""
from __future__ import annotations

from ...data_paths import layout_path, store_path
import logging
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from . import _common as C
from . import bundle as B

try:  # import.py is a keyword-adjacent module name; importlib is required.
    import importlib
    _import_mod = importlib.import_module(
        "rama_server.v4.portability.import")
    import_bundle = _import_mod.import_bundle
except Exception:  # pragma: no cover - import.py always ships together
    import_bundle = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

JOB_EXPORT = "v4.portability_export"
JOB_IMPORT = "v4.portability_import"
JOB_KINDS = (JOB_EXPORT, JOB_IMPORT)


def _ctx(ctx: Any) -> Any:
    if ctx is not None:
        return ctx
    try:
        from ...sydney.platform_hardening.sydney_workers import current_job
        return current_job()
    except Exception:  # noqa: BLE001
        return None


def _default_dbs(app_state: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve store specs: payload overrides > app_state > data_root paths."""
    dbs: dict[str, Any] = {}
    settings = getattr(app_state, "settings", None)
    root = getattr(settings, "data_root", None)
    if root:
        root = Path(root)
        dbs.update({
            "v4": root / "v4.sqlite3",
            "memory": store_path(root, "v4", "v4_memory.sqlite3"),
            "web": layout_path(root, "evaluation/owis", "owis") / "web_sources.sqlite3",
            "evidence": layout_path(root, "evaluation/owis", "owis") / "evidence.sqlite3",
        })
    platform = getattr(app_state, "platform", None)
    if platform is not None:
        dbs["platform"] = platform
    # payload-level overrides win
    for key, val in (payload.get("dbs") or {}).items():
        if val:
            dbs[key] = val
    return dbs


def _default_output(payload: Mapping[str, Any], app_state: Any) -> Path:
    out = payload.get("output_path")
    if out:
        return Path(out)
    settings = getattr(app_state, "settings", None)
    root = getattr(settings, "data_root", None) or Path.cwd()
    return Path(root) / "portability" / "workspace_bundle.json"


def _load_bundle(payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("bundle") is not None:
        b = payload["bundle"]
        return B.bundle_from_json(b) if isinstance(b, str) else dict(b)
    path = payload.get("bundle_path")
    if not path:
        raise C.PortabilityError(
            "v4.portability_import requires bundle_path or bundle")
    return B.read_bundle(path)


def make_handlers(app_state: Any) -> dict[str, Callable[..., Mapping[str, Any]]]:
    """Build ``{kind: handler}`` for the Sydney job runtime."""

    def export(payload: Mapping[str, Any],
               ctx: Any = None) -> Mapping[str, Any]:
        ctx = _ctx(ctx)
        if ctx is not None:
            ctx.raise_if_cancelled()
        tenant_id = str(payload.get("tenant_id") or "")
        workspace_id = str(payload.get("workspace_id") or "")
        if not tenant_id or not workspace_id:
            raise C.PortabilityError(
                "v4.portability_export requires tenant_id + workspace_id")
        dbs = _default_dbs(app_state, payload)
        if ctx is not None:
            ctx.set_progress("exporting", 0.25)
        bundle = B.export_workspace_bundle(
            dbs, tenant_id=tenant_id, workspace_id=workspace_id,
            include_events=bool(payload.get("include_events")),
            include_deleted=bool(payload.get("include_deleted")),
            include_all_manifests=bool(payload.get("include_all_manifests")),
        )
        out = _default_output(payload, app_state)
        B.write_bundle(bundle, out)
        if ctx is not None:
            ctx.set_progress("exported", 1.0)
        counts = {n: s.get("count", 0)
                  for n, s in (bundle.get("manifest", {})
                               .get("sections") or {}).items()}
        return {
            "output_path": str(out),
            "content_hash": bundle.get("content_hash"),
            "format_version": bundle.get("format_version"),
            "sections": counts,
            "row_count": sum(counts.values()),
            "warnings": bundle.get("warnings") or [],
        }

    def import_(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        if import_bundle is None:  # pragma: no cover
            raise C.PortabilityError("portability.import unavailable")
        ctx = _ctx(ctx)
        if ctx is not None:
            ctx.raise_if_cancelled()
        bundle = _load_bundle(payload)
        if ctx is not None:
            ctx.set_progress("verified", 0.2)
        dbs = _default_dbs(app_state, payload)
        report = import_bundle(
            bundle, dbs,
            tenant_id=payload.get("tenant_id"),
            workspace_id=payload.get("workspace_id"),
            conflict=str(payload.get("conflict") or "skip"),
            actor=payload.get("actor"),
            audit=bool(payload.get("audit", True)),
        )
        if ctx is not None:
            ctx.set_progress("imported", 1.0)
        return report

    return {JOB_EXPORT: export, JOB_IMPORT: import_}


def make_handler(kind: str, app_state: Any) -> Callable[..., Mapping[str, Any]]:
    """Single-kind convenience wrapper around :func:`make_handlers`."""
    handlers = make_handlers(app_state)
    if kind not in handlers:
        raise C.PortabilityError(f"unknown portability job kind: {kind}")
    return handlers[kind]
