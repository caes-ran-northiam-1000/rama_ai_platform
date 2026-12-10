"""V5 trust/governance surface — ``GET /api/v5/trust/summary``.

Part-7 governance snapshot: ONE read-only aggregation over existing stores
(claims by status, context items by epistemic label, v4 approvals, agent
quarantine, tool-audit security denials, effective ``v5.*`` flag states) —
admin-or-owner scoped, no new DB. See ``v5/trust.py``.

Gating: ``v5.trust`` flag (404 while off — flags gate availability, never
authz). Auth runs first via ``require_scope("knowledge:read")``:
anonymous callers get 401 even when the flag is off; authenticated callers
with the flag off get a uniform 404. API keys need ``knowledge:read``;
session users are unaffected.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_scope
from ..v5 import trust as v5_trust
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-trust"])

TRUST_FLAG = "v5.trust"

read_dep = require_scope("knowledge:read")


@router.get("/api/v5/trust/summary")
def v5_trust_summary(
    request: Request,
    p: Principal = Depends(read_dep),
) -> dict[str, Any]:
    """Scoped governance snapshot (read-only).

    ``scope`` is ``"admin"`` (global aggregates) or ``"owner"`` (rows owned
    by the caller). Sections with no reachable store degrade to zero/empty
    values — never an error.
    """
    if not flag_enabled(request.app.state.settings, TRUST_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")
    return v5_trust.collect_trust(request, p)
