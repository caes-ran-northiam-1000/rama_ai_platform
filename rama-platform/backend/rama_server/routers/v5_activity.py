"""V5 unified activity/trace surface — ``GET /api/v5/activity``.

Part-7 observability: a single read-only feed aggregating recent V5 domain
events (``v4_domain_events`` rows with ``event_type LIKE 'v5.%'``), Sydney
job lifecycle states, and the in-process token-usage ledger — normalized
to ``{ts, kind, actor, scope, subject, status}`` rows and scoped to the
caller (owner/workspace; admins see all). See ``v5/activity.py``.

Gating: ``v5.activity`` flag (404 while off — flags gate availability,
never authz). Auth runs first via ``require_scope("knowledge:read")``:
anonymous callers get 401 even when the flag is off; authenticated callers
with the flag off get a uniform 404. API keys need ``knowledge:read``;
session users are unaffected. Read-only — no writes, no new storage.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..security import Principal, require_scope
from ..v5 import activity as v5_activity
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-activity"])

ACTIVITY_FLAG = "v5.activity"

read_dep = require_scope("knowledge:read")


@router.get("/api/v5/activity")
def v5_activity_feed(
    request: Request,
    limit: int = Query(default=100, ge=1, le=1000),
    source: str | None = Query(default=None, max_length=32),
    p: Principal = Depends(read_dep),
) -> dict[str, Any]:
    """Recent activity rows (newest first), owner/workspace-scoped.

    ``source`` optionally restricts to one of ``domain_event`` / ``job`` /
    ``token_usage``. Each item: ``{ts, kind, type, actor, scope, subject,
    status, id, meta}`` — ``meta`` carries ids/token counts only, never
    payloads.
    """
    if not flag_enabled(request.app.state.settings, ACTIVITY_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")
    if source is not None and source not in v5_activity.SOURCES:
        raise HTTPException(
            status_code=422,
            detail=f"unknown source '{source}'; expected one of "
                   f"{list(v5_activity.SOURCES)}")
    return v5_activity.collect_activity(request, p, limit=limit,
                                        source=source)
