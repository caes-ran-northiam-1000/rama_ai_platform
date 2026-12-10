"""Activity log API: query, facets, summary, export, purge, live tail, events."""
from __future__ import annotations

import csv
import io
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..security import Principal, optional_principal, require_user

router = APIRouter(prefix="/api/logs", tags=["logs"])


def _scope(request: Request, p: Principal) -> tuple[bool, str | None]:
    """(is_admin, effective user_id). Members see own rows; admins see all."""
    return p.is_admin, (None if p.is_admin else p.user_id)


@router.get("")
def list_logs(request: Request, p: Principal = Depends(require_user),
              q: str = "", category: str = "", status: str = "",
              user_id: str = "", before: float | None = None,
              limit: int = Query(100, le=500)) -> dict:
    admin, uid = _scope(request, p)
    if admin and user_id:
        uid = user_id
    rows = request.app.state.platform.query_activity(
        admin=admin, user_id=uid, q=q, category=category, status=status,
        before=before, limit=limit)
    return {"logs": rows, "next_before": rows[-1]["ts"] if len(rows) == limit else None,
            "admin": admin}


@router.get("/facets")
def facets(request: Request, p: Principal = Depends(require_user),
           window: float = Query(86400, alias="window")) -> dict:
    admin, uid = _scope(request, p)
    return request.app.state.platform.activity_facets(
        admin=admin, user_id=uid, since=time.time() - window)


@router.get("/summary")
def summary(request: Request, p: Principal = Depends(require_user),
            window: float = Query(86400, alias="window")) -> dict:
    admin, uid = _scope(request, p)
    return request.app.state.platform.activity_summary(
        admin=admin, user_id=uid, window_seconds=window)


@router.get("/export")
def export(request: Request, p: Principal = Depends(require_user),
           format: str = "csv", q: str = "", category: str = "",
           limit: int = Query(5000, le=20000)) -> Any:
    admin, uid = _scope(request, p)
    rows = request.app.state.platform.query_activity(
        admin=admin, user_id=uid, q=q, category=category, limit=limit)
    if format == "json":
        return JSONResponse({"logs": rows})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ts", "user", "via", "ip", "method", "path", "category",
                "action", "detail", "status", "latency_ms"])
    for r in rows:
        w.writerow([r.get("ts"), r.get("username") or r.get("user_id"),
                    r.get("via"), r.get("ip"), r.get("method"), r.get("path"),
                    r.get("category"), r.get("action"), r.get("detail"),
                    r.get("status"), r.get("latency_ms")])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition":
                                      'attachment; filename="rama-activity.csv"'})


@router.delete("")
def purge(request: Request, p: Principal = Depends(require_user),
          older_than_hours: float | None = None,
          scope: str = "all") -> dict:
    """Purge activity rows. Admins clear everything (or a user via ``user_id``);
    members can clear their own rows with ``scope=own``."""
    admin, uid = _scope(request, p)
    cutoff = time.time() - older_than_hours * 3600 if older_than_hours else None
    if scope == "own":
        # scope=own means *this principal's* rows only — even for admins,
        # who otherwise get uid=None (all rows) from _scope.
        if not p.user_id:
            raise HTTPException(403, "Cannot determine user scope.")
        removed = request.app.state.platform.purge_activity(
            admin=False, user_id=p.user_id, older_than=cutoff)
    else:
        if not admin:
            raise HTTPException(403, "Only administrators can purge the full activity log.")
        removed = request.app.state.platform.purge_activity(
            admin=True, user_id=uid, older_than=cutoff)
    return {"removed": removed}


@router.get("/stream")
async def stream(request: Request, p: Principal = Depends(require_user),
                 duration: float | None = Query(default=None, ge=0, le=300),
                 after_id: int = Query(default=0, ge=0)):
    """SSE tail of the activity log (polls SQLite every second).

    ``duration`` optionally bounds the stream's lifetime in seconds — useful
    for clients that want a finite snapshot and for tests. ``after_id`` resumes
    after the last row already seen by a reconnecting client."""
    admin, uid = _scope(request, p)
    last_id = after_id
    deadline = time.monotonic() + duration if duration is not None else None
    platform = request.app.state.platform

    async def events():
        nonlocal last_id
        yield "retry: 2000\n\n"
        while deadline is None or time.monotonic() < deadline:
            if await request.is_disconnected():
                break
            try:
                rows = platform.activity_since(admin=admin, user_id=uid,
                                               after_id=last_id, limit=200)
                for r in rows:
                    last_id = max(last_id, r["id"])
                    yield f"data: {json.dumps(r, default=str)}\n\n"
            except Exception:
                pass
            await __import__("asyncio").sleep(1)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


class ClientEvent(BaseModel):
    category: str = Field(default="ui", max_length=40)
    action: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=2000)
    path: str = Field(default="", max_length=300)


@router.post("/event")
def client_event(body: ClientEvent, request: Request,
                 p: Principal | None = Depends(optional_principal)) -> dict:
    """Frontend telemetry ingest — works pre-login for auth-page events."""
    platform = request.app.state.platform
    platform.record_activity(
        ts=time.time(),
        user_id=getattr(p, "user_id", None) if p else None,
        username=(p.user or {}).get("username") if p else None,
        via="browser" if p is None else getattr(p, "via", None),
        ip=(request.client.host if request.client else None),
        method="EVENT", path=body.path or "/ui",
        category=body.category, action=body.action, detail=body.detail,
        status=None)
    return {"ok": True}
