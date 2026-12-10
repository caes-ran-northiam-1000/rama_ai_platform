from __future__ import annotations

import platform as _pf
import sys
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .. import __version__
from ..security import Principal, require_admin

router = APIRouter(tags=["system"])
STARTED = time.time()


@router.get("/api/health")
def health(request: Request) -> dict:
    st = request.app.state.models.status()
    return {"ok": True, "version": __version__, "model_backend": st.get("backend"), "uptime_s": round(time.time() - STARTED)}


@router.get("/api/ready")
async def ready(request: Request) -> JSONResponse:
    """Readiness probe: liveness + critical dependency checks.

    Distinct from ``/api/health`` (cheap liveness/version) — this endpoint
    verifies the platform DB is writable, the Sydney runtime's registered
    health checks pass (knowledge DB, job queue, worker pool, disk), and
    the V5 storage startup-migration gate reported no drift/errors.
    Returns 503 when any critical check fails so orchestrators stop
    routing traffic; the body always carries the per-check detail.
    """
    st = request.app.state
    checks: dict[str, dict] = {}

    # liveness: this handler answering is itself the signal
    checks["liveness"] = {"ok": True}
    model = st.models.status()
    if st.settings.vision_enabled and getattr(st, "vision", None) is not None:
        vision_health = await st.vision.health()
        checks["vision"] = {"ok": bool(vision_health.get("ok")), **vision_health}
    else:
        checks["vision"] = {"ok": not st.settings.vision_enabled,
                            "enabled": st.settings.vision_enabled,
                            "error": "vision provider not initialized" if st.settings.vision_enabled else None}
    checks["model"] = {"ok": model.get("backend") == "daemon"
                        and model.get("readiness") == "ready",
                        "backend": model.get("backend"),
                        "readiness": model.get("readiness"),
                        "error": model.get("last_error")}
    try:
        vector = st.index.file_vector_store
        model_name = vector.active_model()
        vector._load()
        checks["knowledge_store"] = {"ok": bool(model_name), "active_vector_model": model_name,
                                     "vector_count": vector._loaded[2].shape[0]
                                     if vector._loaded is not None else 0}
    except Exception as exc:  # readiness detail is safe diagnostic data
        checks["knowledge_store"] = {"ok": False, "error": str(exc)}

    # platform DB writable: BEGIN IMMEDIATE acquires the write lock, then
    # ROLLBACK — verifies writability without mutating any row.
    try:
        with st.platform.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("ROLLBACK")
        checks["platform_db"] = {"ok": True}
    except Exception as exc:  # noqa: BLE001 - readiness must not 500
        checks["platform_db"] = {"ok": False, "error": type(exc).__name__}

    # Sydney runtime dependencies via its HealthRegistry snapshot
    # (database, daemon, knowledge_store, embeddings, job_queue,
    # job_workers, disk — flag-gated checks report enabled=False when off).
    try:
        snap = st.sydney.health.snapshot()
        checks["sydney"] = {"ok": snap.get("status") == "healthy",
                            "status": snap.get("status"),
                            "checks": snap.get("checks") or {}}
    except Exception as exc:  # noqa: BLE001
        checks["sydney"] = {"ok": False, "error": type(exc).__name__}

    # V5 storage startup migration gate result (None = gate hasn't run,
    # e.g. app built without lifespan — reported, not failed).
    rep = getattr(st, "v5_storage_report", None)
    if rep is None:
        checks["storage_migrations"] = {"ok": True, "state": "not-run"}
    elif rep.get("error"):
        checks["storage_migrations"] = {"ok": False, "error": rep["error"]}
    else:
        checks["storage_migrations"] = {
            "ok": not rep.get("drifted") and not rep.get("errors"),
            "manifest_version": rep.get("manifest_version"),
            "databases": sorted((rep.get("databases") or {}).keys()),
            "drifted": rep.get("drifted") or [],
            "errors": rep.get("errors") or [],
            "busy": rep.get("busy") or [],
        }

    is_ready = all(c.get("ok") for c in checks.values())
    body = {"ready": is_ready,
            "status": "ready" if is_ready else "not_ready",
            "version": __version__,
            "uptime_s": round(time.time() - STARTED),
            "checks": checks}
    return JSONResponse(body, status_code=200 if is_ready else 503)


@router.get("/api/system")
def system(request: Request, p: Principal = Depends(require_admin)) -> dict:
    s = request.app.state.settings
    return {"version": __version__, "python": sys.version.split()[0], "platform": _pf.platform(),
            "data_root": str(s.data_root), "users_root": str(s.users_root), "public_url": s.public_url,
            "https": s.is_https, "allowed_hosts": s.allowed_hosts, "trusted_proxies": s.trusted_proxies,
            "registration_open": s.registration_open, "guest_chat": s.guest_chat,
            "knowledge": request.app.state.index.stats(), "background_tasks": len(request.app.state.tasks),
            "active_generations": len(request.app.state.active_requests)}
