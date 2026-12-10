"""HTTP surface for the v4 document & publication studio — ``/api/v4/studio/*``.

Thin FastAPI adapter over :mod:`rama_server.v4.studio` services. All state
lives in the shared ``v4.sqlite3`` store (``v4.http.v4_db_path``) with files
under ``<data_root>/v4_studio/reports/``. Gated by the ``v4_core_v1`` flag
via ``v4.http`` helpers — 404 while disabled, same posture as the other
v4 routers.

Mount (one line, owned by the app wiring — NOT added here)::

    from .routers import studio as studio_router
    app.include_router(studio_router.studio_router)
"""
from __future__ import annotations

from ...data_paths import layout_path
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .. import http as v4http
from ...security import Principal
from . import jobs as studio_jobs
from . import templates as report_templates
from .publish import PublishService
from .reports import ReportService

log = logging.getLogger(__name__)

studio_router = APIRouter(tags=["v4-studio"])
# Convention alias so ``include_router(routers.studio.router)`` also works.
router = studio_router

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# service factories
# ---------------------------------------------------------------------------

def _scope(request: Request, p: Principal):
    return v4http.scope_principal(p, v4http.v4_tenant(request))


@contextmanager
def _services(request: Request) -> Iterator[tuple[ReportService, PublishService]]:
    db = v4http.v4_db_path(request)
    data_root = Path(request.app.state.settings.data_root)
    owis = getattr(request.app.state, "owis_state", None) or {}
    reports = ReportService(
        db,
        out_dir=layout_path(data_root, "v4/studio", "v4_studio") / "reports",
        evidence=owis.get("evidence"),
        sources=owis.get("sources"),
        history=owis.get("history"),
    )
    pubs = PublishService(db)
    try:
        yield reports, pubs
    finally:
        reports.close()
        pubs.close()


def _studio_jobs(request: Request) -> Any | None:
    """Sydney job runtime with the ``v4.report_generate`` handler ensured."""
    rt = getattr(request.app.state, "_runtime", None)
    jobs = getattr(rt, "jobs", None) or getattr(request.app.state, "jobs", None)
    if jobs is None or not hasattr(jobs, "enqueue"):
        return None
    if "v4.report_generate" not in getattr(jobs, "handlers", {}):
        try:
            handlers = studio_jobs.make_handler(request.app.state)
            jobs.handlers.update(handlers)
            pool = getattr(jobs, "pool", None)
            if pool is not None and hasattr(pool, "handlers"):
                pool.handlers.update(handlers)
        except Exception:  # noqa: BLE001 - enqueue path is best-effort
            log.warning("could not register v4.report_generate handler",
                        exc_info=True)
            return None
    return jobs


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class ReportGenerateBody(BaseModel):
    mission_id: str | None = Field(default=None, max_length=100)
    research_id: str | None = Field(default=None, max_length=200)
    research: dict[str, Any] | None = None
    template: str | None = Field(default=None, max_length=100)
    formats: list[str] | None = None
    title: str | None = Field(default=None, max_length=500)
    extra: dict[str, Any] | None = None
    enqueue: bool = False


class PublishBody(BaseModel):
    report_id: str = Field(min_length=1, max_length=100)
    visibility: str = Field(default="private", max_length=20)
    changelog: str | None = Field(default=None, max_length=4000)
    org_id: str | None = Field(default=None, max_length=100)
    title: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------------
# templates
# ---------------------------------------------------------------------------

@studio_router.get("/api/v4/studio/templates")
@v4http.v4_api
def studio_templates(request: Request) -> dict:
    v4http.require_v4(request)
    return {"items": report_templates.list_templates(),
            "evidence_standards": report_templates.EVIDENCE_STANDARDS}


# ---------------------------------------------------------------------------
# reports
# ---------------------------------------------------------------------------

@studio_router.post("/api/v4/studio/reports", status_code=201)
@v4http.v4_api
def studio_report_generate(body: ReportGenerateBody, request: Request,
                           p: Principal = Auth) -> dict:
    if body.enqueue:
        jobs = _studio_jobs(request)
        if jobs is None:
            raise HTTPException(status_code=503,
                                detail="job runtime unavailable")
        payload = body.model_dump(exclude_none=True)
        payload.pop("enqueue", None)
        payload["user_id"] = p.user_id
        payload["tenant_id"] = v4http.v4_tenant(request)
        payload["is_admin"] = bool(p.is_admin)
        ws = p.user.get("workspace_id") if isinstance(p.user, dict) else None
        if ws and "workspace_id" not in payload:
            payload["workspace_id"] = str(ws)
        job = jobs.enqueue(studio_jobs.JOB_KIND, payload)
        return {"job": job, "kind": studio_jobs.JOB_KIND}

    with _services(request) as (reports, _pubs):
        return reports.generate_report(
            _scope(request, p),
            mission_id=body.mission_id,
            research_id=body.research_id,
            research=body.research,
            template=body.template,
            formats=body.formats,
            title=body.title,
            extra=body.extra,
        )


@studio_router.get("/api/v4/studio/reports")
@v4http.v4_api
def studio_report_list(request: Request,
                       kind: str | None = Query(default=None),
                       mission_id: str | None = Query(default=None),
                       research_id: str | None = Query(default=None),
                       limit: int = Query(default=50, ge=1, le=200),
                       p: Principal = Auth) -> dict:
    with _services(request) as (reports, _pubs):
        return reports.list_reports(
            _scope(request, p), kind=kind, mission_id=mission_id,
            research_id=research_id, limit=limit)


@studio_router.get("/api/v4/studio/reports/{report_id}")
@v4http.v4_api
def studio_report_get(report_id: str, request: Request,
                      p: Principal = Auth) -> dict:
    with _services(request) as (reports, _pubs):
        return reports.get_report(_scope(request, p), report_id)


@studio_router.get("/api/v4/studio/reports/{report_id}/files/{fmt}")
@v4http.v4_api
def studio_report_file(report_id: str, fmt: str, request: Request,
                       p: Principal = Auth):
    with _services(request) as (reports, _pubs):
        path, meta = reports.file_path(_scope(request, p), report_id, fmt)
    return FileResponse(
        path,
        media_type=_media_type(fmt),
        filename=path.name,
        headers={"X-Report-Sha256": meta.get("sha256") or ""},
    )


def _media_type(fmt: str) -> str:
    return {
        "markdown": "text/markdown; charset=utf-8",
        "docx": "application/vnd.openxmlformats-officedocument."
                "wordprocessingml.document",
        "pdf": "application/pdf",
    }.get(str(fmt).lower(), "application/octet-stream")


# ---------------------------------------------------------------------------
# publications
# ---------------------------------------------------------------------------

def _org_check(request: Request, p: Principal):
    """``PublishService`` org_check: platform admin or sydney org member."""
    def check(org_id: str) -> bool:
        if p.is_admin:
            return True
        return v4http.org_role(request, p.user_id, org_id) is not None
    return check


@studio_router.post("/api/v4/studio/publications", status_code=201)
@v4http.v4_api
def studio_publish(body: PublishBody, request: Request,
                   p: Principal = Auth) -> dict:
    with _services(request) as (_reports, pubs):
        return pubs.publish(
            _scope(request, p),
            report_id=body.report_id,
            visibility=body.visibility,
            changelog=body.changelog,
            org_id=body.org_id,
            title=body.title,
            org_check=_org_check(request, p),
        )


@studio_router.get("/api/v4/studio/publications")
@v4http.v4_api
def studio_publication_list(request: Request,
                            visibility: str | None = Query(default=None),
                            object_type: str | None = Query(default=None),
                            limit: int = Query(default=50, ge=1, le=200),
                            p: Principal = Auth) -> dict:
    with _services(request) as (_reports, pubs):
        return pubs.list(_scope(request, p), visibility=visibility,
                         object_type=object_type, limit=limit)


@studio_router.get("/api/v4/studio/publications/{publication_id}")
@v4http.v4_api
def studio_publication_get(publication_id: str, request: Request,
                           version: int | None = Query(default=None, ge=1),
                           p: Principal = Auth) -> dict:
    with _services(request) as (_reports, pubs):
        return pubs.get(_scope(request, p), publication_id, version=version)


@studio_router.get("/api/v4/studio/publications/{publication_id}/changelog")
@v4http.v4_api
def studio_publication_changelog(publication_id: str, request: Request,
                                 p: Principal = Auth) -> dict:
    with _services(request) as (_reports, pubs):
        return pubs.changelog(_scope(request, p), publication_id)


@studio_router.delete("/api/v4/studio/publications/{publication_id}")
@v4http.v4_api
def studio_publication_delete(publication_id: str, request: Request,
                              p: Principal = Auth) -> dict:
    with _services(request) as (_reports, pubs):
        return pubs.unpublish(_scope(request, p), publication_id)


__all__ = ["studio_router", "router"]
