"""Authentication context, CSRF, rate limiting, client IP resolution, headers."""
from __future__ import annotations

import ipaddress
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, HTTPException, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse, Response

SESSION_COOKIE = "rama_session"     # same name as the legacy workbench
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Principal:
    user: dict
    via: str                      # "session" | "api_key"
    csrf: str | None = None
    token: str | None = None
    scopes: set[str] = field(default_factory=set)
    key_id: str | None = None

    @property
    def user_id(self) -> str:
        return self.user["user_id"]

    @property
    def is_admin(self) -> bool:
        return bool(self.user.get("is_admin"))

    def has_scope(self, scope: str) -> bool:
        return self.via == "session" or scope in self.scopes


# ---------------------------------------------------------------------------
# client IP (only trust X-Forwarded-For from configured proxies)
# ---------------------------------------------------------------------------

def _in_networks(ip: str, networks: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for net in networks:
        try:
            if addr in ipaddress.ip_network(net, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    trusted = request.app.state.settings.trusted_proxies
    if trusted and _in_networks(peer, trusted):
        xff = request.headers.get("x-forwarded-for", "")
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        # walk right-to-left, skipping our own proxies
        for hop in reversed(hops):
            if not _in_networks(hop, trusted):
                return hop
    return peer


# ---------------------------------------------------------------------------
# rate limiting (sliding window, in-process)
# ---------------------------------------------------------------------------

class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_gc = time.monotonic()

    def check(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        if now - self._last_gc > 300:
            self._last_gc = now
            for k in [k for k, v in self._hits.items() if not v or now - v[-1] > window]:
                self._hits.pop(k, None)
        return True


def rate_limit(bucket: str, per_minute_attr: str):
    async def dependency(request: Request) -> None:
        limit = getattr(request.app.state.settings, per_minute_attr)
        key = f"{bucket}:{client_ip(request)}"
        if not request.app.state.limiter.check(key, limit):
            raise HTTPException(429, "Too many requests. Slow down and try again shortly.")
    return dependency


# ---------------------------------------------------------------------------
# principals
# ---------------------------------------------------------------------------

def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return request.headers.get("x-api-key")


def resolve_principal(request: Request) -> Principal | None:
    cached = getattr(request.state, "principal", "unset")
    if cached != "unset":
        return cached
    principal: Principal | None = None
    store = request.app.state.accounts
    raw = _bearer(request)
    if raw and raw.startswith("rk_"):
        key = request.app.state.platform.resolve_api_key(raw)
        if key:
            user = get_user(store, key["user_id"])
            if user and user.get("account_status") == "active":
                principal = Principal(user=user, via="api_key", scopes=set(key["scopes"]), key_id=key["key_id"])
    else:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            user, csrf = store.current_user(token)
            if user:
                principal = Principal(user=user, via="session", csrf=csrf, token=token)
    request.state.principal = principal
    return principal


def get_user(store, user_id: str) -> dict | None:
    with store._connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
    return store._public_user(row) if row else None


def optional_principal(request: Request) -> Principal | None:
    return resolve_principal(request)


def require_user(request: Request) -> Principal:
    p = resolve_principal(request)
    if p is None:
        raise HTTPException(401, "Authentication required.")
    if p.via == "session" and request.method not in SAFE_METHODS:
        header = request.headers.get(CSRF_HEADER)
        if not p.csrf or not header or not secrets.compare_digest(header, p.csrf):
            raise HTTPException(403, "Invalid or missing CSRF token.")
    path = request.url.path
    upload_exempt = (
        (path.startswith("/api/knowledge/collections/") and path.endswith("/documents"))
        or path == "/api/v5/intake/sources/upload"
    )
    if (not p.is_admin and not upload_exempt
            and not _is_loopback(request.client.host if request.client else "")
            and not request.app.state.limiter.check(
                f"user:{p.user_id}", request.app.state.settings.api_rate_per_minute)):
        raise HTTPException(429, "Rate limit exceeded for this account.")
    return p


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host in {"localhost", "localhost.localdomain"}


def require_verified(p: Principal = Depends(require_user)) -> Principal:
    if p.user.get("verification_required"):
        raise HTTPException(403, "Verify your email address to continue.")
    return p


def require_admin(p: Principal = Depends(require_verified)) -> Principal:
    if not p.is_admin:
        raise HTTPException(403, "Administrator access required.")
    if p.via == "api_key" and "admin" not in p.scopes:
        raise HTTPException(403, "API key lacks the 'admin' scope.")
    return p


def require_scope(scope: str):
    def dependency(p: Principal = Depends(require_verified)) -> Principal:
        if p.via == "api_key" and scope not in p.scopes:
            raise HTTPException(403, f"API key lacks the '{scope}' scope.")
        return p
    return dependency


def require_rw_scope(read_scope: str, write_scope: str):
    """Method-aware ``require_scope`` for whole-router injection
    (``include_router(..., dependencies=[...])``): safe methods need
    ``read_scope``, mutations need ``write_scope``. Session principals are
    unaffected — they satisfy every scope."""
    def dependency(request: Request) -> Principal:
        p = require_verified(require_user(request))
        need = read_scope if request.method in SAFE_METHODS else write_scope
        if p.via == "api_key" and need not in p.scopes:
            raise HTTPException(403, f"API key lacks the '{need}' scope.")
        return p
    return dependency


def session_only(p: Principal = Depends(require_user)) -> Principal:
    """Account-management routes (passwords, keys, deletion) are never API-key accessible."""
    if p.via != "session":
        raise HTTPException(403, "This action requires an interactive session.")
    return p


def cookie_kwargs(request: Request, max_age: int) -> dict[str, Any]:
    s = request.app.state.settings
    return {"key": SESSION_COOKIE, "httponly": True, "samesite": "lax" if s.cors_origins else "strict",
            "secure": s.cookie_secure, "max_age": max(60, int(max_age)), "path": "/"}


# ---------------------------------------------------------------------------
# middleware
# ---------------------------------------------------------------------------

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, hsts: bool):
        super().__init__(app)
        self.hsts = hsts

    async def dispatch(self, request, call_next):
        response: Response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.url.path.startswith(("/api", "/v1")):
            h.setdefault("Cache-Control", "no-store")
        h.setdefault("Content-Security-Policy",
                     "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                     "img-src 'self' data: blob:; connect-src 'self'; font-src 'self' data:; "
                     "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'; "
                     "manifest-src 'self'; worker-src 'self'")
        if self.hsts:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_json: int, max_upload: int):
        super().__init__(app)
        self.max_json = max_json
        self.max_upload = max_upload

    async def dispatch(self, request, call_next):
        length = request.headers.get("content-length")
        ctype = request.headers.get("content-type", "")
        limit = self.max_upload if ctype.startswith("multipart/") else self.max_json
        if length and length.isdigit() and int(length) > limit:
            return JSONResponse({"detail": f"Request body exceeds {limit // (1024 * 1024)} MB."}, status_code=413)
        if request.method in {"POST", "PUT", "PATCH"} and not length and not ctype.startswith("multipart/") \
                and request.headers.get("transfer-encoding", "").lower() == "chunked":
            return JSONResponse({"detail": "Chunked request bodies are not accepted."}, status_code=411)
        return await call_next(request)
