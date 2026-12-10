from __future__ import annotations

import ipaddress

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import observability
from ..legacy.verification_delivery import VerificationDeliveryError, deliver_verification_code
from ..security import (SESSION_COOKIE, Principal, client_ip, cookie_kwargs, optional_principal, rate_limit,
                        require_user)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterBody(BaseModel):
    first_name: str = Field(default="", max_length=100)
    last_name: str = Field(default="", max_length=100)
    username: str = Field(min_length=1, max_length=64)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(default="", max_length=32)
    password: str = Field(min_length=1, max_length=1024)
    confirm_password: str = Field(min_length=1, max_length=1024)


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    remember: bool = False


class CodeBody(BaseModel):
    code: str = Field(min_length=4, max_length=12)
    channel: str = "email"


class RecoveryBody(BaseModel):
    lookup: str = Field(min_length=1, max_length=254)
    message: str = Field(default="", max_length=2000)


class ResetBody(BaseModel):
    token: str = Field(min_length=8, max_length=300)
    password: str = Field(min_length=1, max_length=1024)
    confirm_password: str = Field(min_length=1, max_length=1024)


def _user_count(store) -> int:
    with store._connect() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def _session_response(request: Request, response: Response, user: dict, token: str, csrf: str, duration: int) -> dict:
    response.set_cookie(value=token, **cookie_kwargs(request, duration))
    return {"user": user, "csrf_token": csrf, "expires_in": duration}


@router.get("/config")
def auth_config(request: Request) -> dict:
    s = request.app.state.settings
    return {"registration_open": s.registration_open or _user_count(request.app.state.accounts) == 0,
            "require_email_verification": s.require_email_verification, "guest_chat": s.guest_chat,
            "has_users": _user_count(request.app.state.accounts) > 0, "https": s.is_https}


@router.post("/register", dependencies=[Depends(rate_limit("register", "login_rate_per_minute"))])
def register(body: RegisterBody, request: Request, response: Response) -> dict:
    s, store = request.app.state.settings, request.app.state.accounts
    first_user = _user_count(store) == 0
    if not s.registration_open and not first_user:
        raise HTTPException(403, "Registration is closed. Ask an administrator for an account.")
    if store.register_rate_limited(client_ip(request)):
        raise HTTPException(429, "Too many registrations from this network. Try again later.")
    try:
        user, token, csrf = store.register(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if first_user or not s.require_email_verification:
        # legacy register() always demands e-mail verification; on a network
        # deployment this is an operator decision (server.require_email_verification)
        with store._connect() as c:
            c.execute("UPDATE users SET email_verification_required=0 WHERE user_id=?", (user["user_id"],))
            c.commit()
        store._session_cache.clear()
        user, csrf = store.current_user(token)
    return _session_response(request, response, user, token, csrf, 12 * 3600)


@router.post("/login", dependencies=[Depends(rate_limit("login", "login_rate_per_minute"))])
def login(body: LoginBody, request: Request, response: Response) -> dict:
    try:
        user, token, csrf, duration = request.app.state.accounts.login(
            body.username, body.password, body.remember, ip=client_ip(request))
    except PermissionError as exc:
        observability.emit("warning", "auth.login_failed",
                           username=body.username, reason="forbidden")
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        observability.emit("warning", "auth.login_failed",
                           username=body.username, reason="invalid_credentials")
        raise HTTPException(401, str(exc) or "Invalid username or password.") from None
    # username only — never log the password (observability redaction covers
    # sensitive field names anyway, but we don't pass it at all).
    observability.emit("info", "auth.login", username=body.username)
    return _session_response(request, response, user, token, csrf, duration)


@router.post("/dev-login", dependencies=[Depends(rate_limit("login", "login_rate_per_minute"))])
def dev_login(request: Request, response: Response) -> dict:
    """Passwordless sign-in for local development — loopback clients only.

    Issues a real session for the first active admin (or first active user),
    so every app sharing this account store (webapp, rg88, rcs) is logged in.
    """
    ip = client_ip(request)
    try:
        loopback = ip is None or ipaddress.ip_address(ip).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise HTTPException(403, "Dev login is only available from localhost.")
    try:
        user, token, csrf, duration = request.app.state.accounts.dev_session()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    observability.emit("warning", "auth.dev_login", username=user.get("username"))
    return _session_response(request, response, user, token, csrf, duration)


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        request.app.state.accounts.logout(token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "logged_out"}


@router.get("/me")
def me(p: Principal | None = Depends(optional_principal)) -> dict:
    if p is None:
        return {"user": None, "csrf_token": None}
    return {"user": p.user, "csrf_token": p.csrf, "via": p.via}


@router.post("/verification/request")
def verification_request(request: Request, channel: str = "email", p: Principal = Depends(require_user)) -> dict:
    store = request.app.state.accounts
    try:
        result = store.request_email_verification(p.user_id) if channel == "email" \
            else store.request_phone_verification(p.user_id)
        destination = p.user.get("email") if channel == "email" else p.user.get("phone")
        deliver_verification_code(channel, str(destination or ""), result["code"],
                                  request.app.state.settings.section("account"))
    except VerificationDeliveryError:
        store.discard_verification_code(p.user_id, result["challenge_id"])
        raise HTTPException(502, "Verification delivery failed; ask the administrator to configure email/SMS.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"sent": True, "channel": channel, "expires_at": result["expires_at"]}


@router.post("/verification/confirm")
def verification_confirm(body: CodeBody, request: Request, p: Principal = Depends(require_user)) -> dict:
    store = request.app.state.accounts
    try:
        ok = store.verify_email(p.user_id, body.code) if body.channel == "email" else store.verify_phone(p.user_id, body.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if not ok:
        raise HTTPException(400, "Invalid or expired code.")
    store._session_cache.clear()
    return {"verified": True}


@router.post("/recovery/request", dependencies=[Depends(rate_limit("recovery", "login_rate_per_minute"))])
def recovery_request(body: RecoveryBody, request: Request) -> dict:
    try:
        request.app.state.accounts.request_recovery(body.lookup, body.message)
    except ValueError:
        pass  # generic response prevents account enumeration
    return {"status": "received",
            "message": "If an account matches, an administrator will review the request."}


@router.post("/recovery/reset", dependencies=[Depends(rate_limit("reset", "login_rate_per_minute"))])
def recovery_reset(body: ResetBody, request: Request) -> dict:
    try:
        request.app.state.accounts.reset_with_token(body.token, body.password, body.confirm_password)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"status": "password_reset"}
