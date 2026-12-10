from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import observability, quotas
from ..legacy import accounts as legacy_accounts
from ..security import SESSION_COOKIE, Principal, require_user, require_verified, session_only

router = APIRouter(prefix="/api/account", tags=["account"])


class PasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    password: str = Field(min_length=1, max_length=1024)
    confirm_password: str = Field(min_length=1, max_length=1024)


class DeleteBody(BaseModel):
    password: str = Field(min_length=1, max_length=1024)
    confirmation: str = Field(min_length=1, max_length=64)


class MemoryBody(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


class ApiKeyBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] = Field(default_factory=lambda: ["chat"])
    expires_days: int | None = Field(default=None, ge=1, le=3650)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


@router.get("/profile")
def get_profile(request: Request, p: Principal = Depends(require_user)) -> dict:
    cfg = request.app.state.accounts.load_user_config(p.user_id)
    return {"user": p.user, "profile": cfg.get("profile") or {}}


@router.patch("/profile")
def update_profile(values: dict[str, Any], request: Request, p: Principal = Depends(session_only)) -> dict:
    # Re-authentication required before changing email or phone (OWASP ASVS 2.5)
    store = request.app.state.accounts
    if "email" in values or "phone" in values:
        current = values.pop("current_password", None)
        auth = store.load_user_config(p.user_id).get("auth") or {}
        if not current or not legacy_accounts._verify_password(str(current), str(auth.get("password_hash") or "")):
            raise HTTPException(400, "Current password is required to change email or phone.")
        result = store.update_profile(p.user_id, values)
        request.app.state.accounts.revoke_other_sessions(p.user_id, p.token)
        return result
    try:
        return {"profile": request.app.state.accounts.update_profile(p.user_id, values)}
    except ValueError as exc:
        raise _bad(exc) from None


@router.get("/usage")
def usage(request: Request, p: Principal = Depends(require_user)) -> dict:
    """Caller-scoped token/request usage for the last 30 days.

    Read-only rollup from the observability token ledger, filtered to the
    authenticated principal — no other user's data is exposed. Per-user
    request errors/latency are not tracked (see ``usage_for_user``).
    """
    return observability.usage_for_user(p.user_id)


@router.get("/quota")
def quota_status(request: Request, p: Principal = Depends(require_user)) -> dict:
    """Current daily token-quota status for the caller.

    ``{allowed, used, budget, reset_at}`` — ``budget`` is null when no
    ``server.quotas.daily_token_budget`` is configured (unlimited default).
    Same per-user rules as ``POST /api/chat/stream``; no admin bypass.
    """
    return quotas.quota_check(request.app.state.settings, p.user_id)


@router.get("/preferences")
def get_preferences(request: Request, p: Principal = Depends(require_user)) -> dict:
    return request.app.state.accounts.get_preferences(p.user_id)


_NOTIFICATION_PREF_KEYS = {"job", "canvas_comment", "digest"}


def _clean_notification_prefs(value: Any) -> dict[str, bool]:
    """Validate a ``notification_prefs`` patch payload (partial dict of bools)."""
    if not isinstance(value, dict):
        raise ValueError("notification_prefs must be an object.")
    unknown = set(value) - _NOTIFICATION_PREF_KEYS
    if unknown:
        raise ValueError(f"Unsupported notification preference fields: {sorted(unknown)}.")
    for key, flag in value.items():
        if not isinstance(flag, bool):
            raise ValueError(f"notification_prefs.{key} must be a boolean.")
    return dict(value)


@router.patch("/preferences")
def update_preferences(values: dict[str, Any], request: Request, p: Principal = Depends(session_only)) -> dict:
    store = request.app.state.accounts
    values = dict(values)
    notif_prefs = values.pop("notification_prefs", None)
    try:
        if notif_prefs is not None:
            notif_prefs = _clean_notification_prefs(notif_prefs)
        result = store.update_preferences(p.user_id, values)
    except ValueError as exc:
        raise _bad(exc) from None
    if notif_prefs is not None:
        # ``notification_prefs`` is a nested opt-out map kept inside the same
        # preferences JSON section; the account store's flat allowlist does
        # not know it, so merge + persist it here (additive key, no schema
        # change). Partial patches merge over the stored map.
        prefs = dict(result)
        merged = dict(prefs.get("notification_prefs") or {})
        merged.update(notif_prefs)
        prefs["notification_prefs"] = merged
        store.save_user_config(p.user_id, "preferences", prefs)
        result = store.get_preferences(p.user_id)
    return result


@router.post("/password")
def change_password(body: PasswordBody, request: Request, response: Response,
                    p: Principal = Depends(session_only)) -> dict:
    store = request.app.state.accounts
    if not request.app.state.limiter.check(f"pwchange:{p.user_id}", 5, 900):
        raise HTTPException(429, "Too many password attempts; wait 15 minutes.")
    auth = store.load_user_config(p.user_id).get("auth") or {}
    if not legacy_accounts._verify_password(body.current_password, str(auth.get("password_hash") or "")):
        raise HTTPException(400, "Current password is incorrect.")
    try:
        store.set_password(p.user_id, body.password, body.confirm_password)
    except ValueError as exc:
        raise _bad(exc) from None
    request.app.state.platform.revoke_all_for_user(p.user_id)  # a password change also kills API keys
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "password_updated", "reauthenticate": True}


@router.get("/sessions")
def sessions(request: Request, p: Principal = Depends(session_only)) -> list[dict]:
    return request.app.state.accounts.list_active_sessions(p.user_id, p.token)


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, p: Principal = Depends(session_only)) -> dict:
    n = request.app.state.accounts.revoke_other_sessions(p.user_id, p.token)
    return {"revoked": n}


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, request: Request, p: Principal = Depends(session_only)) -> dict:
    try:
        request.app.state.accounts.revoke_session(p.user_id, session_id)
    except (ValueError, KeyError) as exc:
        raise _bad(exc) from None
    return {"revoked": session_id}


@router.get("/export")
def export(request: Request, p: Principal = Depends(session_only)) -> dict:
    data = request.app.state.accounts.export_user_data(p.user_id)
    data["api_keys"] = request.app.state.platform.list_api_keys(p.user_id)
    data["knowledge_collections"] = request.app.state.index.visible_collections(p.user_id, include_global=False)
    return data


@router.post("/delete")
def delete(body: DeleteBody, request: Request, response: Response, p: Principal = Depends(session_only)) -> dict:
    try:
        request.app.state.accounts.delete_account(p.user_id, body.password, body.confirmation)
    except (ValueError, PermissionError) as exc:
        raise _bad(exc) from None
    request.app.state.platform.revoke_all_for_user(p.user_id)
    request.app.state.index.delete_user_data(p.user_id)
    rag_state = getattr(getattr(request.app.state, "rag_app", None), "state", None)
    rag_db = getattr(rag_state, "db", None)
    if rag_db is not None:
        try:
            with rag_db.knowledge(write=True) as conn:
                conn.execute("DELETE FROM conversations WHERE user_id=?", (p.user_id,))
                conn.execute("DELETE FROM collection_members WHERE user_id=?", (p.user_id,))
                conn.execute("DELETE FROM collections WHERE owner_id=?", (p.user_id,))
                conn.execute("DELETE FROM users WHERE user_id=?", (p.user_id,))
        except Exception:
            pass
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "deleted"}


# ---- personal memory -------------------------------------------------------
@router.get("/memory")
def list_memory(request: Request, p: Principal = Depends(require_verified)) -> dict:
    store = request.app.state.accounts
    return {"enabled": bool(store.get_preferences(p.user_id).get("memory_enabled")),
            "entries": store.list_memory(p.user_id)}


@router.post("/memory")
def add_memory(body: MemoryBody, request: Request, p: Principal = Depends(session_only)) -> dict:
    try:
        return request.app.state.accounts.add_memory(p.user_id, body.content)
    except ValueError as exc:
        raise _bad(exc) from None


@router.delete("/memory/{memory_id}")
def delete_memory(memory_id: str, request: Request, p: Principal = Depends(session_only)) -> dict:
    try:
        request.app.state.accounts.delete_memory(p.user_id, memory_id)
    except (ValueError, KeyError) as exc:
        raise _bad(exc) from None
    return {"deleted": memory_id}


# ---- API keys ----------------------------------------------------------------
@router.get("/api-keys")
def list_keys(request: Request, p: Principal = Depends(session_only)) -> list[dict]:
    return request.app.state.platform.list_api_keys(p.user_id)


@router.post("/api-keys")
def create_key(body: ApiKeyBody, request: Request, p: Principal = Depends(session_only)) -> dict:
    if p.user.get("verification_required"):
        raise HTTPException(403, "Verify your account before creating API keys.")
    if "admin" in body.scopes and not p.is_admin:
        raise HTTPException(403, "Only administrators can create admin-scoped keys.")
    try:
        row, raw = request.app.state.platform.create_api_key(p.user_id, body.name, body.scopes, body.expires_days)
    except ValueError as exc:
        raise _bad(exc) from None
    return {**row, "key": raw, "notice": "Copy this key now. It is stored only as a hash and cannot be shown again."}


@router.delete("/api-keys/{key_id}")
def revoke_key(key_id: str, request: Request, p: Principal = Depends(session_only)) -> dict:
    if not request.app.state.platform.revoke_api_key(p.user_id, key_id):
        raise HTTPException(404, "API key not found.")
    return {"revoked": key_id}
