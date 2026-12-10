"""Admin monitor API: live backend state for the desktop console.

All routes require an admin session (no admin key — console is a
trusted local admin tool).
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import observability
from ..security import Principal
from .admin import admin_session
from .system import STARTED as _STARTED  # late import avoids cycle

router = APIRouter(prefix="/api/admin/monitor", tags=["monitor"])


@router.get("/snapshot")
def snapshot(request: Request, p: Principal = Depends(admin_session),
             limit: int = 60) -> dict:
    """Single-call poll for the desktop console — one request per tick."""
    st = request.app.state.models.status()
    with request.app.state.accounts._connect() as c:
        users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        rows = c.execute(
            "SELECT s.user_id, s.session_id, s.created_at, s.expires_at, "
            "u.username FROM sessions s LEFT JOIN users u ON u.user_id = s.user_id "
            "WHERE s.expires_at > ? ORDER BY s.created_at DESC",
            (time.time(),)).fetchall()
        names = {r["user_id"]: r["username"] for r in
                 c.execute("SELECT user_id, username FROM users")}
    keys = request.app.state.platform.all_api_keys()
    with request.app.state.platform.connect() as c:
        active_keys = c.execute("SELECT COUNT(*) FROM api_keys WHERE revoked=0").fetchone()[0]
    active = [{"request_id": rid, "user_id": uid}
              for rid, (uid, _c) in request.app.state.active_requests.items()]
    return {
        "overview": {
            "version": request.app.state.settings.raw.get("version", "2.0.0"),
            "uptime_s": round(time.time() - _STARTED),
            "model": {k: st.get(k) for k in
                      ("backend", "model", "loaded", "last_error", "queue", "embeddings")},
            "active_generations": len(request.app.state.active_requests),
            "background_tasks": len(request.app.state.tasks),
            "counts": {"users": users, "active_api_keys": active_keys,
                       "knowledge": request.app.state.index.stats()},
            "metrics": request.app.state.platform.metrics_summary(86400),
        },
        "sessions": [dict(r) for r in rows],
        "keys": [{**k, "username": names.get(k["user_id"])} for k in keys
                 if not k.get("revoked")],
        "requests": request.app.state.platform.recent_metrics(100),
        "active": active,
        "logs": request.app.state.platform.query_activity(admin=True, limit=limit),
    }


@router.get("/observability")
def observability_snapshot(p: Principal = Depends(admin_session)) -> dict:
    """In-process observability snapshot: request ring buffer, totals, tokens.

    Admin-only — the token ledger exposes per-user usage.
    """
    return observability.snapshot()


@router.get("/overview")
def overview(request: Request, p: Principal = Depends(admin_session)) -> dict:
    st = request.app.state.models.status()
    try:
        kstats = request.app.state.index.stats()
    except Exception:
        kstats = {}
    with request.app.state.accounts._connect() as c:
        users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    with request.app.state.platform.connect() as c:
        active_keys = c.execute("SELECT COUNT(*) FROM api_keys WHERE revoked=0").fetchone()[0]
    return {
        "version": request.app.state.settings.raw.get("version", "2.0.0"),
        "uptime_s": round(time.time() - _STARTED),
        "model": {k: st.get(k) for k in
                  ("backend", "model", "loaded", "last_error", "queue", "embeddings")},
        "active_generations": len(request.app.state.active_requests),
        "background_tasks": len(request.app.state.tasks),
        "counts": {"users": users, "active_api_keys": active_keys, "knowledge": kstats},
        "metrics": request.app.state.platform.metrics_summary(86400),
        "tokens": observability.snapshot()["tokens"]["totals"],
    }


@router.get("/requests")
def requests(request: Request, p: Principal = Depends(admin_session),
             limit: int = 100) -> dict:
    return {"requests": request.app.state.platform.recent_metrics(limit)}


@router.get("/active")
def active(request: Request, p: Principal = Depends(admin_session)) -> dict:
    out = [{"request_id": rid, "user_id": uid}
           for rid, (uid, _c) in request.app.state.active_requests.items()]
    return {"active": out}


@router.post("/requests/{request_id}/cancel")
def cancel_request(request_id: str, request: Request,
                   p: Principal = Depends(admin_session)) -> dict:
    entry = request.app.state.active_requests.get(request_id)
    if entry is None:
        raise HTTPException(404, "No such active request.")
    entry[1].set()
    return {"cancelled": request_id}


@router.get("/sessions")
def sessions(request: Request, p: Principal = Depends(admin_session)) -> dict:
    with request.app.state.accounts._connect() as c:
        rows = c.execute(
            "SELECT s.user_id, s.session_id, s.created_at, s.expires_at, "
            "u.username FROM sessions s LEFT JOIN users u ON u.user_id = s.user_id "
            "WHERE s.expires_at > ? ORDER BY s.created_at DESC",
            (time.time(),)).fetchall()
    return {"sessions": [dict(r) for r in rows]}


@router.get("/keys")
def keys(request: Request, p: Principal = Depends(admin_session)) -> dict:
    store = request.app.state.accounts
    with store._connect() as c:
        names = {r["user_id"]: r["username"] for r in
                 c.execute("SELECT user_id, username FROM users")}
    out = request.app.state.platform.all_api_keys()
    for k in out:
        k["username"] = names.get(k["user_id"])
    return {"keys": out}


@router.post("/kick")
def kick(body: dict, request: Request, p: Principal = Depends(admin_session)) -> dict:
    """Force-disconnect a user: revoke all sessions + API keys."""
    uid = str(body.get("user_id") or "")
    if not uid:
        raise HTTPException(400, "user_id required.")
    if uid == p.user_id:
        raise HTTPException(400, "You cannot kick your own session.")
    store = request.app.state.accounts
    with store._connect() as c:
        cur = c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        sessions_removed = cur.rowcount
        c.commit()
    keys_removed = 0
    for k in request.app.state.platform.all_api_keys():
        if k["user_id"] == uid and not k["revoked"]:
            request.app.state.platform.revoke_api_key(uid, k["key_id"])
            keys_removed += 1
    store.record_admin_audit(p.user_id, "monitor_kick", subject_user_id=uid)
    return {"kicked": uid, "sessions_removed": sessions_removed,
            "keys_revoked": keys_removed}


@router.post("/revoke-key")
def revoke_key(body: dict, request: Request,
               p: Principal = Depends(admin_session)) -> dict:
    uid, kid = str(body.get("user_id") or ""), str(body.get("key_id") or "")
    if not uid or not kid:
        raise HTTPException(400, "user_id and key_id required.")
    if not request.app.state.platform.revoke_api_key(uid, kid):
        raise HTTPException(404, "Key not found.")
    request.app.state.accounts.record_admin_audit(
        p.user_id, "monitor_revoke_key", subject_user_id=uid)
    return {"revoked": kid}


@router.get("/activity")
def activity(request: Request, p: Principal = Depends(admin_session),
             limit: int = 100) -> dict:
    return {"logs": request.app.state.platform.query_activity(
        admin=True, limit=limit)}
