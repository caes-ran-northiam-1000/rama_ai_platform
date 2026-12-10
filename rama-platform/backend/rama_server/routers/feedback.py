from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, client_ip, optional_principal, require_user

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


@router.post("")
def submit(payload: dict[str, Any], request: Request, p: Principal | None = Depends(optional_principal)) -> dict:
    if p is not None:
        p = require_user(request)  # enforces CSRF for cookie sessions
    elif not request.app.state.settings.guest_chat:
        raise HTTPException(401, "Authentication required.")
    key = p.user_id if p else f"ip:{client_ip(request)}"
    try:
        return request.app.state.feedback.append(payload, key, (p.user or {}).get("username", "") if p else "")
    except ValueError as exc:
        raise HTTPException(429 if "rate limit" in str(exc) else 400, str(exc)) from None
