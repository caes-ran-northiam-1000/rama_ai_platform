"""Job contract ``v4.report_generate`` for the v4 studio.

Payload::

    {
      "mission_id": "msn_...",        # exactly one of mission_id /
      "research_id": "...",           # research_id / research
      "research": {...},              # optional inline research subject
      "formats": ["markdown","docx"], # default ["markdown"]
      "template": "mission_report",   # optional
      "title": "...",                 # optional override
      "user_id": "u_...",             # job owner (required for scoping)
      "tenant_id": "default",         # optional, default "default"
      "is_admin": false,              # optional
      "workspace_id": "ws_...",       # optional principal workspace hint
      "publish": {"visibility": "private", "changelog": "..."}  # optional
    }

``make_handler(app_state)`` returns the handler table fragment
``{"v4.report_generate": fn}`` to merge into a worker runtime's
``handlers`` mapping (same convention as ``sydney.jobs_runtime.
make_handlers``). The handler is synchronous and cooperative-cancel safe
via the optional ``ctx`` second argument.
"""
from __future__ import annotations

from ...data_paths import layout_path, store_path
import logging
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from ..missions._common import Principal
from . import _common as st
from .publish import PublishService
from .reports import ReportService

log = logging.getLogger(__name__)

JOB_KIND = "v4.report_generate"


def _principal(payload: Mapping[str, Any]) -> Principal:
    user_id = str(payload.get("user_id") or payload.get("owner_id")
                  or payload.get("actor_id") or "").strip()
    if not user_id:
        raise st.StudioError("v4.report_generate requires payload.user_id")
    ws = payload.get("workspace_id")
    return Principal(
        tenant_id=str(payload.get("tenant_id") or "default"),
        user_id=user_id,
        workspace_ids=(str(ws),) if ws else (),
        is_admin=bool(payload.get("is_admin")),
    )


def _studio_db(app_state: Any) -> Path:
    settings = getattr(app_state, "settings", None)
    data_root = getattr(app_state, "data_root", None)
    if data_root is None and settings is not None:
        data_root = getattr(settings, "data_root", None)
    if data_root is None:
        raise RuntimeError("v4.report_generate requires app data_root")
    return store_path(data_root, "v4", "v4.sqlite3")


def _owis_services(app_state: Any) -> dict[str, Any]:
    """Best-effort OWIS evidence/sources/history from app.state.owis_state."""
    out: dict[str, Any] = {}
    state = getattr(app_state, "owis_state", None)
    if isinstance(state, Mapping):
        for key in ("evidence", "sources", "history"):
            if state.get(key) is not None:
                out[key] = state[key]
    return out


def _job_org_check(app_state: Any, principal: Principal):
    """``PublishService`` org_check for the job path.

    Platform admins pass; otherwise membership is verified against the
    sydney org registry (``<data_root>/sydney_orgs.sqlite3``). The store is
    opened lazily and cached on ``app_state``; lookup failures fail closed.
    """
    def check(org_id: str) -> bool:
        if principal.is_admin:
            return True
        try:
            svc = getattr(app_state, "v4_org_service", None)
            if svc is None:
                from ...sydney.orgs.service import OrgService
                db = _studio_db(app_state)
                data_root = db.parent.parent if db.parent.name == "v4" else db.parent
                svc = OrgService(
                    store_path(data_root, "sydney", "sydney_orgs.sqlite3"))
                app_state.v4_org_service = svc
            return svc._member_role(org_id, principal.user_id) is not None
        except Exception:  # noqa: BLE001 - membership check fails closed
            log.debug("v4 job org membership lookup failed", exc_info=True)
            return False
    return check


def make_handler(
    app_state: Any,
) -> dict[str, Callable[..., Mapping[str, Any]]]:
    """Build ``{"v4.report_generate": handler}`` closed over app state."""

    def report_generate(payload: Mapping[str, Any],
                        ctx: Any = None) -> Mapping[str, Any]:
        if ctx is not None:
            ctx.raise_if_cancelled()
        principal = _principal(payload)
        db = _studio_db(app_state)
        data_root = db.parent.parent if db.parent.name == "v4" else db.parent
        out_dir = layout_path(data_root, "v4/studio", "v4_studio") / "reports"
        svc_kwargs = _owis_services(app_state)

        with ReportService(db, out_dir=out_dir, **svc_kwargs) as reports:
            result = reports.generate_report(
                principal,
                mission_id=payload.get("mission_id"),
                research_id=payload.get("research_id"),
                research=payload.get("research"),
                template=payload.get("template"),
                formats=payload.get("formats"),
                title=payload.get("title"),
                extra=payload.get("extra"),
            )
        if ctx is not None:
            ctx.raise_if_cancelled()

        report_row = result["report"]
        response: dict[str, Any] = {
            "job_kind": JOB_KIND,
            "report_id": report_row["id"],
            "kind": report_row.get("kind"),
            "title": report_row.get("title"),
            "template": report_row.get("template"),
            "files": [
                {"format": f["format"], "path": f["path"],
                 "sha256": f["sha256"], "bytes": f["bytes"]}
                for f in result["files"]
            ],
        }

        publish_cfg = payload.get("publish")
        if publish_cfg:
            if isinstance(publish_cfg, Mapping):
                visibility = publish_cfg.get("visibility", "private")
                changelog = publish_cfg.get("changelog")
            else:
                visibility, changelog = "private", None
            with PublishService(db) as pubs:
                pub = pubs.publish(
                    principal,
                    report_id=report_row["id"],
                    visibility=str(visibility),
                    changelog=changelog,
                    org_id=(payload.get("org_id")
                            if isinstance(payload.get("org_id"), str)
                            else None),
                    org_check=_job_org_check(app_state, principal),
                )
            response["publication"] = {
                "id": pub["id"],
                "permalink": pub.get("permalink"),
                "visibility": pub["visibility"],
                "current_version": pub["current_version"],
            }
        return response

    return {JOB_KIND: report_generate}


__all__ = ["JOB_KIND", "make_handler"]
