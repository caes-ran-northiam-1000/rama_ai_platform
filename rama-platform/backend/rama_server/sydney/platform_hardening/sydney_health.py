"""Health checks and readiness reporting for Sydney."""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping

from fastapi import APIRouter

Check = Callable[[], Mapping]


class HealthRegistry:
    def __init__(self, timeout_seconds: float = 3.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._checks: dict[str, Check] = {}

    def register(self, name: str, check: Check) -> None:
        if not name:
            raise ValueError("check name is required")
        self._checks[name] = check

    def snapshot(self) -> dict:
        results = {}
        healthy = True
        for name, check in self._checks.items():
            started = time.perf_counter()
            try:
                result = dict(check() or {})
                ok = bool(result.get("ok", True))
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
                ok = False
            elapsed = time.perf_counter() - started
            results[name] = {
                **result,
                "ok": ok,
                "latency_ms": round(elapsed * 1000, 2),
            }
            healthy = healthy and ok
        return {
            "status": "healthy" if healthy else "degraded",
            "checks": results,
            "checked_at": time.time(),
        }

    def router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/health")
        def health() -> dict:
            return self.snapshot()

        @router.get("/ready")
        def ready() -> dict:
            snapshot = self.snapshot()
            return {
                "ready": snapshot["status"] == "healthy",
                "status": snapshot["status"],
                "checks": snapshot["checks"],
            }

        return router
