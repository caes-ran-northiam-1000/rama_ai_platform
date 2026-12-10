"""Activity logging: capture helper + middleware for every API request."""
from __future__ import annotations

import time
from typing import Any

from .platform_db import PlatformDB

_SKIP = {"/api/health", "/api/logs/stream"}


def _category(path: str) -> str:
    for prefix, cat in (("/api/auth", "auth"), ("/api/account", "account"),
                        ("/api/chat", "chat"), ("/api/knowledge", "knowledge"),
                        ("/api/feedback", "feedback"), ("/api/models", "models"),
                        ("/api/admin", "admin"), ("/api/eval", "eval"),
                        ("/api/logs", "logs"), ("/v1", "openai")):
        if path.startswith(prefix):
            return cat
    if path.startswith("/api"):
        return "api"
    return "system"


def record(db: PlatformDB, *, user: Any = None, request: Any = None,
           method: str = "", path: str = "", action: str | None = None,
           detail: str | None = None, status: int | None = None,
           latency_ms: float | None = None, category: str | None = None,
           meta: dict | None = None) -> None:
    """Fire-and-forget activity row. Never raises into request handling."""
    try:
        client = getattr(request, "client", None) if request is not None else None
        db.record_activity(
            ts=time.time(),
            user_id=getattr(user, "user_id", None) if user else None,
            username=getattr(user, "username", None) if user else None,
            via=getattr(user, "via", None) if user else None,
            ip=getattr(client, "host", None) if client else None,
            method=method, path=path,
            category=category or _category(path),
            action=action or (f"{method} {path}" if method else path),
            detail=detail, status=status, latency_ms=latency_ms, meta=meta)
    except Exception:
        pass


class ActivityMiddleware:
    """Pure-ASGI middleware logging every /api and /v1 request."""

    def __init__(self, app, db_getter):
        self.app = app
        self._db_getter = db_getter

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if not (path.startswith("/api") or path.startswith("/v1")) or path in _SKIP:
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status = 500
        method = scope.get("method", "")

        client_name = ""
        for k, v in scope.get("headers") or []:
            if k == b"x-rama-client":
                client_name = v.decode("utf-8", "replace")[:32]
                break

        async def send_wrapper(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            latency = (time.perf_counter() - start) * 1000
            try:
                request = scope.get("state", {}).get("request")
                user = getattr(request, "state", None) and getattr(request.state, "principal", None) if request else None
                db = self._db_getter()
                db.record_activity(
                    ts=time.time(),
                    user_id=getattr(user, "user_id", None),
                    username=getattr(user, "username", None),
                    via=getattr(user, "via", None),
                    ip=(scope.get("client") or (None,))[0],
                    method=method, path=path,
                    category=_category(path),
                    action=f"{method} {path}",
                    status=status, latency_ms=latency,
                    meta={"client": client_name} if client_name else None)
            except Exception:
                pass
