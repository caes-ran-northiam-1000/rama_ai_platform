"""Per-user GitHub OAuth device flow and repository API integration."""
from __future__ import annotations

import json
import secrets
import time
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..github_oauth import (
    GitHubOAuthError,
    github_repository_request,
    github_user,
    list_user_repositories,
    poll_device_token,
    refresh_device_token,
    request_device_code,
)
from ..provider_vault import InvalidToken, decrypt_provider_key, encrypt_provider_key
from ..security import Principal, rate_limit, session_only

router = APIRouter(prefix="/api/integrations/github", tags=["github-integration"])

# Repository read/write plus Actions workflow updates, read-only organization
# membership information, and rotating refresh tokens. Deliberately excludes
# delete_repo and organization-admin scopes.
GITHUB_SCOPES = "repo workflow read:org offline_access"
POLL_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"


class DevicePollBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: str = Field(min_length=20, max_length=100)


class GitHubRepositoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    path: str = Field(min_length=10, max_length=1800)
    query: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    body: dict[str, Any] | None = None


def _client_id(request: Request) -> str:
    value = str(getattr(request.app.state.settings, "github_client_id", "") or "").strip()
    if not value:
        raise HTTPException(
            status_code=503,
            detail="GitHub integration is not configured. Set RAMA_GITHUB_CLIENT_ID and restart Rama.",
        )
    return value


def _limit_user(request: Request, user_id: str, bucket: str, per_minute: int) -> None:
    if not request.app.state.limiter.check(f"github:{bucket}:{user_id}", per_minute):
        raise HTTPException(429, "GitHub integration rate limit exceeded. Try again shortly.")


def _safe_account(connection: dict | None) -> dict | None:
    if not connection:
        return None
    return {
        "login": connection.get("login"),
        "github_user_id": connection.get("github_user_id"),
        "avatar_url": connection.get("avatar_url"),
        "html_url": connection.get("html_url"),
        "scopes": connection.get("scopes") or [],
        "expires_at": connection.get("expires_at"),
        "refresh_expires_at": connection.get("refresh_expires_at"),
        "updated_at": connection.get("updated_at"),
    }


def _oauth_error(error: GitHubOAuthError) -> HTTPException:
    status = error.status_code if error.status_code in {400, 401, 403, 404, 409, 429} else 502
    return HTTPException(status_code=status, detail=str(error))


def _decrypt_token(secret_key: str, encrypted: str | None, label: str) -> str:
    if not encrypted:
        raise HTTPException(401, f"GitHub {label} is unavailable. Reconnect your GitHub account.")
    try:
        return decrypt_provider_key(secret_key, encrypted)
    except (InvalidToken, ValueError, UnicodeError):
        raise HTTPException(
            401,
            "GitHub credentials could not be decrypted. Check that the Rama secret key has not changed, then reconnect GitHub.",
        ) from None


def _persist_token(request: Request, user_id: str, token_payload: dict[str, Any],
                   profile: dict[str, Any], existing_scopes: list[str] | None = None,
                   existing_refresh_token: str | None = None,
                   existing_refresh_expiry: float | None = None) -> dict:
    access_token = token_payload.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise HTTPException(502, "GitHub did not issue an access token.")
    refresh_token = token_payload.get("refresh_token") or existing_refresh_token
    now = time.time()
    expires_in = token_payload.get("expires_in")
    refresh_expires_in = token_payload.get("refresh_token_expires_in")
    try:
        expires_at = now + max(0, int(expires_in)) if expires_in is not None else None
    except (TypeError, ValueError):
        expires_at = None
    try:
        refresh_expires_at = (
            now + max(0, int(refresh_expires_in))
            if refresh_expires_in is not None else existing_refresh_expiry
        )
    except (TypeError, ValueError):
        refresh_expires_at = existing_refresh_expiry
    raw_scope = token_payload.get("scope")
    if isinstance(raw_scope, str):
        scopes = sorted({part.strip() for part in raw_scope.replace(",", " ").split() if part.strip()})
    elif isinstance(raw_scope, list):
        scopes = sorted({str(part).strip() for part in raw_scope if str(part).strip()})
    else:
        scopes = list(existing_scopes or [])
    result = request.app.state.platform.save_github_connection(
        user_id,
        encrypted_access_token=encrypt_provider_key(request.app.state.settings.secret_key, access_token),
        encrypted_refresh_token=(
            encrypt_provider_key(request.app.state.settings.secret_key, refresh_token)
            if isinstance(refresh_token, str) and refresh_token else None
        ),
        github_user_id=str(profile["id"]),
        login=str(profile["login"]),
        avatar_url=profile.get("avatar_url"),
        html_url=profile.get("html_url"),
        scopes=scopes,
        expires_at=expires_at,
        refresh_expires_at=refresh_expires_at,
    )
    return result


def _access_token(request: Request, user_id: str) -> str:
    connection = request.app.state.platform.get_github_connection(user_id)
    if not connection:
        raise HTTPException(404, "GitHub is not connected to this Rama account.")
    secret_key = request.app.state.settings.secret_key
    expires_at = connection.get("expires_at")
    if expires_at is None or float(expires_at) > time.time() + 300:
        return _decrypt_token(secret_key, connection.get("encrypted_access_token"), "access token")
    refresh_expires_at = connection.get("refresh_expires_at")
    if refresh_expires_at is not None and float(refresh_expires_at) <= time.time():
        raise HTTPException(401, "GitHub refresh token expired. Reconnect your GitHub account.")
    refresh_token = _decrypt_token(secret_key, connection.get("encrypted_refresh_token"), "refresh token")
    try:
        refreshed = refresh_device_token(
            _client_id(request), refresh_token,
        )
    except GitHubOAuthError as exc:
        if exc.payload.get("error") in {"invalid_grant", "bad_verification_code"}:
            raise HTTPException(401, "GitHub authorization expired. Reconnect your GitHub account.") from None
        raise _oauth_error(exc) from None
    if refreshed.get("error"):
        if refreshed.get("error") in {"invalid_grant", "bad_verification_code"}:
            raise HTTPException(401, "GitHub authorization expired. Reconnect your GitHub account.")
        raise HTTPException(502, "GitHub could not refresh the authorization. Reconnect your account.")
    access = refreshed.get("access_token")
    if not isinstance(access, str) or not access:
        raise HTTPException(502, "GitHub returned an invalid refresh response.")
    # Refresh can rotate both secrets; validate the current identity again
    # before replacing the encrypted connection record.
    try:
        profile = github_user(access)
    except GitHubOAuthError as exc:
        raise _oauth_error(exc) from None
    _persist_token(
        request, user_id, refreshed, profile,
        existing_scopes=connection.get("scopes") or [],
        existing_refresh_token=refresh_token,
        existing_refresh_expiry=refresh_expires_at,
    )
    return access


@router.get("/status")
def github_status(request: Request, p: Principal = Depends(session_only)) -> dict:
    configured = bool(getattr(request.app.state.settings, "github_client_id", ""))
    connection = request.app.state.platform.get_github_connection(p.user_id)
    return {
        "configured": configured,
        "connected": bool(connection),
        "account": _safe_account(connection),
        "requested_scopes": GITHUB_SCOPES.split(),
        "remote_revoke_url": "https://github.com/settings/applications",
    }


@router.post("/device/start", dependencies=[Depends(rate_limit("github_device_start", "login_rate_per_minute"))])
def github_device_start(request: Request, p: Principal = Depends(session_only)) -> dict:
    client_id = _client_id(request)
    _limit_user(request, p.user_id, "device_start", 5)
    try:
        payload = request_device_code(client_id, GITHUB_SCOPES)
    except GitHubOAuthError as exc:
        raise _oauth_error(exc) from None
    device_code = payload.get("device_code")
    user_code = payload.get("user_code")
    verification_uri = payload.get("verification_uri")
    if not all(isinstance(v, str) and v for v in (device_code, user_code, verification_uri)):
        raise HTTPException(502, "GitHub returned an incomplete device authorization response.")
    parsed = urlsplit(verification_uri)
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.path.rstrip("/") != "/login/device":
        raise HTTPException(502, "GitHub returned an unexpected device verification URL.")
    try:
        expires_in = max(60, min(1800, int(payload.get("expires_in", 900))))
        interval = max(5, min(120, int(payload.get("interval", 5))))
    except (TypeError, ValueError):
        raise HTTPException(502, "GitHub returned invalid device authorization timing.") from None
    attempt_id = secrets.token_urlsafe(32)
    request.app.state.platform.create_github_device_flow(
        attempt_id=attempt_id,
        user_id=p.user_id,
        encrypted_device_code=encrypt_provider_key(request.app.state.settings.secret_key, device_code),
        user_code=user_code,
        verification_uri="https://github.com/login/device",
        expires_at=time.time() + expires_in,
        interval_seconds=interval,
    )
    return {
        "attempt_id": attempt_id,
        "user_code": user_code,
        "verification_uri": "https://github.com/login/device",
        "expires_in": expires_in,
        "interval": interval,
        "scope": GITHUB_SCOPES.split(),
    }


@router.post("/device/poll", dependencies=[Depends(rate_limit("github_device_poll", "api_rate_per_minute"))])
def github_device_poll(body: DevicePollBody, request: Request,
                       p: Principal = Depends(session_only)) -> dict:
    _limit_user(request, p.user_id, "device_poll", 90)
    flow = request.app.state.platform.reserve_github_device_poll(body.attempt_id, p.user_id)
    if not flow:
        raise HTTPException(404, "This GitHub device authorization is no longer available.")
    if flow.get("expired"):
        raise HTTPException(410, "The GitHub device code expired. Start a new connection.")
    if flow.get("too_early"):
        return {"status": "pending", "poll_after": flow["wait_seconds"]}
    device_code = _decrypt_token(
        request.app.state.settings.secret_key, flow.get("encrypted_device_code"), "device code",
    )
    try:
        payload = poll_device_token(_client_id(request), device_code)
    except GitHubOAuthError as exc:
        raise _oauth_error(exc) from None
    error = payload.get("error")
    if error == "authorization_pending":
        return {"status": "pending", "poll_after": flow["interval_seconds"]}
    if error == "slow_down":
        interval = request.app.state.platform.slow_down_github_device_flow(body.attempt_id)
        if interval is None:
            raise HTTPException(410, "The GitHub device authorization expired.")
        return {"status": "pending", "poll_after": interval}
    if error in {"expired_token", "incorrect_device_code"}:
        request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
        raise HTTPException(410, "The GitHub device code expired. Start a new connection.")
    if error == "access_denied":
        request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
        raise HTTPException(403, "GitHub authorization was denied.")
    if error == "device_flow_disabled":
        request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
        raise HTTPException(
            424,
            "GitHub Device Flow is disabled for this OAuth App. Enable 'Device Flow' in the app's settings, then try again.",
        )
    if error:
        request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
        raise HTTPException(502, "GitHub could not complete device authorization. Start a new connection.")
    if not isinstance(payload.get("access_token"), str) or not payload.get("access_token"):
        raise HTTPException(502, "GitHub returned an incomplete token response.")
    try:
        profile = github_user(payload["access_token"])
    except GitHubOAuthError as exc:
        request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
        raise _oauth_error(exc) from None
    saved = _persist_token(request, p.user_id, payload, profile)
    request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
    return {"status": "connected", "account": saved}


@router.post("/device/cancel")
def github_device_cancel(body: DevicePollBody, request: Request,
                         p: Principal = Depends(session_only)) -> dict:
    request.app.state.platform.delete_github_device_flow(body.attempt_id, p.user_id)
    return {"status": "cancelled"}


@router.get("/repositories", dependencies=[Depends(rate_limit("github_repositories", "api_rate_per_minute"))])
def github_repositories(
    request: Request,
    page: int = Query(default=1, ge=1, le=100),
    p: Principal = Depends(session_only),
) -> dict:
    """List one bounded page and preserve GitHub's per-repository access data."""
    token = _access_token(request, p.user_id)
    try:
        items, has_more = list_user_repositories(token, page=page)
    except GitHubOAuthError as exc:
        raise _oauth_error(exc) from None
    safe_items = []
    for item in items:
        raw_permissions = item.get("permissions")
        permissions = (
            {key: bool(raw_permissions.get(key)) for key in ("admin", "maintain", "push", "triage", "pull")}
            if isinstance(raw_permissions, dict) else None
        )
        safe_items.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "full_name": item.get("full_name"),
            "private": bool(item.get("private")),
            "description": item.get("description"),
            "html_url": item.get("html_url"),
            "default_branch": item.get("default_branch"),
            "updated_at": item.get("updated_at"),
            "pushed_at": item.get("pushed_at"),
            "permissions": permissions,
        })
    return {"repositories": safe_items, "count": len(safe_items), "has_more": has_more, "page": page}


@router.post("/request", dependencies=[Depends(rate_limit("github_api", "api_rate_per_minute"))])
def github_repository_api(body: GitHubRepositoryRequest, request: Request,
                          p: Principal = Depends(session_only)) -> dict:
    if body.body is not None and len(json.dumps(body.body, separators=(",", ":")).encode("utf-8")) > 512 * 1024:
        raise HTTPException(413, "GitHub API request body exceeds 512 KB.")
    token = _access_token(request, p.user_id)
    try:
        payload, status_code, headers = github_repository_request(
            token, body.method, body.path, body.query, body.body,
        )
    except GitHubOAuthError as exc:
        raise _oauth_error(exc) from None
    return {
        "status_code": status_code,
        "data": payload,
        "has_more": 'rel="next"' in headers.get("Link", ""),
    }


@router.delete("/connection")
def github_disconnect(request: Request, p: Principal = Depends(session_only)) -> dict:
    request.app.state.platform.delete_github_connection(p.user_id)
    return {
        "disconnected": True,
        "remote_revoke_url": "https://github.com/settings/applications",
    }
