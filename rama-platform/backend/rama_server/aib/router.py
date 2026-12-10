"""Administrator-only AIB dashboard API and WebSocket stream."""
from __future__ import annotations

import asyncio
import json
import os
import platform
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect

from ..security import Principal, require_admin
from .. import __version__
from .models import AIBState, ComponentState
from .telemetry import BUS, DashboardStore
from ..rag.ragplus import RAGPLUS_CHUNKING

router = APIRouter(prefix="/api/aib", tags=["AIB system dashboard"])


def _mask(value: Any, key: str = "") -> Any:
    lowered = key.casefold()
    if (any(part in lowered for part in ("password", "secret", "api_key", "credential", "cookie", "authorization", "private_key", "bearer"))
            or lowered in {"token", "access_token", "refresh_token", "csrf_token"}):
        return "<redacted>" if value else value
    if isinstance(value, dict):
        return {str(k): _mask(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(item) for item in value[:1000]]
    if isinstance(value, str):
        return value[:2000]
    return value


def _store(request: Request) -> DashboardStore:
    return request.app.state.aib_store


def _safe_sqlite(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"path": str(path), "exists": path.is_file(),
                            "size_bytes": path.stat().st_size if path.is_file() else 0,
                            "tables": [], "counts": {}, "indexes": []}
    if not path.is_file():
        return info
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)) as conn:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            info["tables"] = tables
            info["indexes"] = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            for name in tables:
                safe_name = '"' + name.replace('"', '""') + '"'
                try:
                    info["counts"][name] = int(conn.execute(f"SELECT COUNT(*) FROM {safe_name}").fetchone()[0])
                except sqlite3.Error:
                    info["counts"][name] = None
            info["fts_tables"] = [name for name in tables if "fts" in name.casefold()]
    except Exception as exc:
        info["error"] = type(exc).__name__
    return info


def _project_snapshot(st: Any, now: float) -> dict[str, Any]:
    cached = getattr(st, "aib_project_snapshot", None)
    if cached and now - cached["checked_at"] < 10:
        return cached["value"]
    root = Path(st.settings.project_root)
    result: dict[str, Any] = {"root": str(root), "branch": "unknown", "revision": "unknown",
                              "changed_files": 0, "changed_paths": [], "git_available": False}
    try:
        def git(*args: str) -> str:
            return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True,
                                  timeout=2, check=True).stdout.strip()
        result.update({"branch": git("branch", "--show-current") or "detached",
                       "revision": git("rev-parse", "--short", "HEAD"),
                       "git_available": True})
        status = git("status", "--short", "--untracked-files=all")
        paths = [line[3:].strip() for line in status.splitlines() if len(line) > 3]
        result.update({"changed_files": len(paths), "changed_paths": paths[:200]})
    except Exception as exc:
        result["git_error"] = type(exc).__name__
    st.aib_project_snapshot = {"checked_at": now, "value": result}
    return result


def _alerts(state: dict[str, Any], metrics: list[dict[str, Any]], events: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    alerts = []
    current = int(time.time() // 60)
    recent = [m for m in metrics if m.get("minute", 0) >= current - 5]
    calls = sum(int(m.get("count") or 0) for m in recent)
    errors = sum(int(m.get("errors") or 0) for m in recent)
    duration = sum(float(m.get("duration_total") or 0) for m in recent)
    avg = duration / calls if calls else 0
    if calls >= 10 and errors / calls >= .1:
        alerts.append({"rule": "high_error_rate", "severity": "high", "value": round(errors/calls, 3),
                       "message": "More than 10% of recent pipeline stages failed."})
    if calls >= 5 and avg > 5000:
        alerts.append({"rule": "high_latency", "severity": "medium", "value": round(avg, 1),
                       "message": "Recent pipeline stage latency is above 5 seconds."})
    retrievals = [e for e in (events or []) if e.get("topic") == "retrieval.completed"]
    recent_retrievals = [e for e in retrievals if e.get("timestamp", 0) >= time.time() - 300]
    if len(recent_retrievals) >= 10:
        hit_rate = sum(int((e.get("payload") or {}).get("selected_count") or 0) > 0 for e in recent_retrievals) / len(recent_retrievals)
        if hit_rate < .2:
            alerts.append({"rule": "low_retrieval_hit_rate", "severity": "medium", "value": round(hit_rate, 3),
                           "message": "Fewer than 20% of recent retrievals returned selected records."})
    failures = [e for e in (events or []) if e.get("topic") == "ingestion.document_done"
                and e.get("status") == "error" and e.get("timestamp", 0) >= time.time() - 3600]
    if failures:
        alerts.append({"rule": "failed_ingestion", "severity": "high", "value": len(failures),
                       "message": f"{len(failures)} document ingestion job(s) failed in the last hour."})
    for component in state.get("components", []):
        if component.status in {"offline", "degraded"}:
            alerts.append({"rule": f"component_{component.name}", "severity": "high" if component.status == "offline" else "medium",
                           "message": f"{component.name}: {component.detail}"})
    return alerts


def build_state(request: Request) -> AIBState:
    st = request.app.state
    settings = st.settings
    raw = settings.raw or {}
    now = time.time()
    try:
        db = _safe_sqlite(Path(st.index.path))
        stats = st.index.stats()
        knowledge_ok = True
        knowledge_detail = f"{stats.get('documents', 0):,} documents · {stats.get('chunks', 0):,} chunks"
    except Exception as exc:
        db, stats, knowledge_ok = {}, {}, False
        knowledge_detail = type(exc).__name__
    model = st.models.status()
    embedder = {k: model.get(k) for k in ("embedding_backend", "embedding_model", "embedding_dimensions",
                                           "embedding_max_seq_length")}
    embedder["normalization"] = "L2 normalized"
    embedder["batch_size"] = int((raw.get("retrieval") or {}).get("embedding_batch_size") or 32)
    components = [
        ComponentState(name="Rama API", status="healthy", detail="Serving requests", last_updated=now),
        ComponentState(name="SQLite RAG index", status="healthy" if knowledge_ok else "offline",
                       detail=knowledge_detail, last_updated=now),
        ComponentState(name="Generation model", status="healthy" if model.get("loaded") else "degraded",
                       detail=str(model.get("model") or model.get("backend") or "not loaded"), last_updated=now),
        ComponentState(name="Embedding model", status="healthy" if model.get("embeddings") else "degraded",
                       detail=str(embedder.get("embedding_model") or "not loaded"), last_updated=now),
    ]
    retrieval = raw.get("retrieval") or {}
    pipeline = {
        "ingestion": ["document loading", "parsing", "chunking", "embedding", "SQLite indexing"],
        "query": ["query embedding", "vector search", "FTS5 search", "RRF fusion", "reranking", "prompt assembly", "generation"],
        "chunking": {"strategy": "heading → paragraph → sentence → token-boundary",
                     **RAGPLUS_CHUNKING, "config": _mask(raw.get("rag_master") or {})},
        "retrieval": _mask({k: retrieval.get(k) for k in ("candidate_limits", "record_limits", "rrf_k", "max_expansions",
                          "reranker_url", "query_prefix", "document_prefix", "semantic_enabled")}),
        "fusion": {"method": "Reciprocal Rank Fusion (RRF)", "k": retrieval.get("rrf_k", 60),
                   "weights": "equal rank contributions"},
    }
    from ..rag.parsers import SUPPORTED_EXTENSIONS
    pipeline["sources"] = {"supported_extensions": sorted(SUPPORTED_EXTENSIONS),
                           "active_ingestion_events": sum(e.get("topic") == "ingestion.document_done" for e in BUS.recent(1000))}
    pipeline["record_schema"] = {
        "base_fields": ["record_id", "collection", "kind", "title", "text", "tags", "created_at", "updated_at", "extensions"],
        "field_types": {"record_id": "string", "collection": "string", "kind": "string",
                        "title": "string", "text": "string", "tags": "array[string]",
                        "created_at": "timestamp", "updated_at": "timestamp",
                        "extensions": "object | null"},
        "lineage_fields": ["status", "language", "source_system", "original_id", "document_id", "source_uri", "content_sha256", "revision"],
        "constraints": {"kind": "^[a-z][a-z0-9_]{0,39}$", "tags": "lowercase, trimmed, unique; no near-duplicate merging",
                        "language": "BCP-47", "status": ["processing", "ready", "failed", "superseded", "archived"]},
        "authority": "RAG+ records are the source of truth; chunks, vectors, and indexes are rebuildable",
        "vector_model_separation": True,
    }
    store_path = Path(st.index.path)
    storage = {"kind": "SQLite + FTS5 + model-tagged vector blobs", "distance_metric": "cosine similarity",
               "vector_count": stats.get("embedded_chunks", 0), "knowledge": db,
               "embedding_shards": str(getattr(st.index, "embeddings", None).dir)
               if getattr(st.index, "embeddings", None) else None,
               "database_path": str(store_path), "database_size_bytes": store_path.stat().st_size if store_path.exists() else 0}
    try:
        store = _store(request)
        all_events = store.events(1000)
        events = all_events[:100]
        metric_buckets = store.metrics(60)
        config = _mask(raw)
        store.record_config(config, source="file")
    except Exception:
        events = BUS.recent(100)
        all_events = events
        metric_buckets = []
        config = _mask(raw)
    total_requests = st.platform.metrics_summary(86400) if hasattr(st.platform, "metrics_summary") else {}
    from .. import observability
    request_rows = observability.snapshot().get("requests") or []
    stage_durations: dict[str, list[float]] = {}
    for event in events:
        if event.get("duration_ms") is not None:
            stage_durations.setdefault(event.get("topic", "unknown"), []).append(float(event["duration_ms"]))
    def percentiles(values: list[float]) -> dict[str, float | int]:
        if not values:
            return {"count": 0, "p50": 0, "p95": 0, "p99": 0}
        ordered = sorted(values)
        def at(p: float) -> float:
            return round(ordered[min(len(ordered)-1, int((len(ordered)-1)*p))], 2)
        return {"count": len(values), "p50": at(.50), "p95": at(.95), "p99": at(.99)}
    http_latency = percentiles([float(r.get("duration_ms") or 0) for r in request_rows])
    overview = {"version": __version__, "uptime_s": round(now - getattr(request.app.state, "aib_started", now)),
                "environment": {"python": platform.python_version(), "os": platform.platform()},
                "project": _project_snapshot(st, now),
                "requests_24h": total_requests, "documents": stats.get("documents", 0),
                "chunks": stats.get("chunks", 0), "embedding": embedder,
                "active_generations": len(st.active_requests), "background_tasks": len(st.tasks),
                "http_latency_ms": http_latency}
    state_dict = {"components": components}
    return AIBState(generated_at=now, overview=overview, components=components, config=config,
                    pipeline=pipeline, storage=storage,
                    metrics={"request": total_requests, "http_latency_ms": http_latency,
                             "stage_latency_ms": {k: percentiles(v) for k, v in stage_durations.items()},
                             "minute_buckets": metric_buckets, "recent_events": len(events)}, events=events,
                    alerts=_alerts(state_dict, metric_buckets, all_events))


@router.get("/state", response_model=AIBState)
def state(request: Request, p: Principal = Depends(require_admin)) -> AIBState:
    return build_state(request)


@router.get("/history")
def history(request: Request, limit: int = 100, p: Principal = Depends(require_admin)) -> dict:
    return {"events": _store(request).events(limit)}


@router.get("/traces/{request_id}")
def trace(request_id: str, request: Request, p: Principal = Depends(require_admin)) -> dict:
    return {"request_id": request_id, "events": _store(request).events(1000, request_id=request_id)}


@router.get("/config")
def config(request: Request, p: Principal = Depends(require_admin)) -> dict:
    snapshot = _mask(request.app.state.settings.raw)
    _store(request).record_config(snapshot, source="file")
    return {"config": snapshot, "updated_at": time.time()}


@router.get("/config/history")
def config_history(request: Request, limit: int = 50, p: Principal = Depends(require_admin)) -> dict:
    return {"history": _store(request).config_history(limit)}


@router.get("/alerts")
def alerts(request: Request, p: Principal = Depends(require_admin)) -> dict:
    snap = build_state(request)
    return {"alerts": snap.alerts, "updated_at": snap.generated_at}


@router.websocket("/ws")
async def live(websocket: WebSocket) -> None:
    token = websocket.cookies.get("rama_session")
    if not token:
        await websocket.close(code=4401)
        return
    try:
        user, _csrf = websocket.app.state.accounts.current_user(token)
        if not user or not user.get("is_admin") or user.get("verification_required"):
            await websocket.close(code=4403)
            return
    except Exception:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        while True:
            snap = build_state(type("RequestProxy", (), {"app": websocket.app})())
            await websocket.send_json(snap.model_dump())
            await asyncio.sleep(2)
    except (WebSocketDisconnect, RuntimeError):
        return
