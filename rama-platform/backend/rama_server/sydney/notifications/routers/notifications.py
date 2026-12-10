"""Sydney Notifications API — /api/sydney/notifications/*

Flag-gated by ``sydney_notifications_v1`` (default OFF → 404). All routes
require an authenticated principal (``require_user`` enforces CSRF for
session principals on mutations). v1 is in-app only: list + read state.
"""
from __future__ import annotations

from ....data_paths import store_path
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ....security import Principal, require_user
from ..service import DEFAULT_LIMIT, MAX_LIMIT, NotificationService

router = APIRouter()

_FLAG = "sydney_notifications_v1"


def _service(request: Request) -> NotificationService:
    """Flag check + lazily-built NotificationService cached on app.state."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not rt.flags.get(_FLAG):
        raise HTTPException(status_code=404, detail="Sydney feature is disabled.")
    svc = getattr(request.app.state, "notifications_service", None)
    if svc is None:
        svc = NotificationService(
            store_path(request.app.state.settings.data_root, "sydney", "sydney_notifications.sqlite3"))
        request.app.state.notifications_service = svc
    return svc


@router.get("")
def list_notifications(request: Request,
                       unread_only: bool = Query(default=False),
                       limit: int = Query(default=DEFAULT_LIMIT,
                                          ge=1, le=MAX_LIMIT),
                       p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    return {
        "notifications": svc.list(p.user_id, unread_only=unread_only,
                                  limit=limit),
        "unread_count": svc.unread_count(p.user_id),
    }


@router.post("/read-all")
def mark_all_read(request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    return {"marked": svc.mark_all_read(p.user_id),
            "unread_count": svc.unread_count(p.user_id)}


@router.post("/{notification_id}/read")
def mark_read(notification_id: str, request: Request,
              p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        return svc.mark_read(notification_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404,
                            detail="Notification not found.") from None
