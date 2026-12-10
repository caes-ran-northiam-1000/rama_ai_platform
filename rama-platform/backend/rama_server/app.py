"""FastAPI application factory for the Rama platform."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .feedback import FeedbackStore
from .legacy.accounts import AccountStore
from .llm.manager import ModelManager
from .platform_db import PlatformDB
from .data_paths import knowledge_database_path, store_path
from .rag.index import KnowledgeIndex
from .rag.ingest import import_legacy_corpus, sync_trusted_feedback
from .rag.pipeline import AnswerPipeline
from .v4.studio.routers import studio_router
from .aib.router import router as aib_router
from .routers import (account, admin, auth, chat, eval as eval_router, feedback,
                      knowledge, logs, models, monitor, openai, system, v3, v4,
                      v4_owis, v4_graph, v4_collab, v4_analysis, v4_memory2,
                      v4_repro, v4_learning, v4_evidence, v4_temporal,
                      v4_plugins, v4_auto, v4_governance, v4_portability, v4_research,
                      v5_flags, v5_tasks, v5_missions, v5_shelf_notes, v5_intake, v5_studio,
                      v5_evidence, v5_context, v5_eng, v5_citations,
                      v5_research, v5_compute, v5_capabilities,
                      v5_activity, v5_trust, v5_agents, v5_agent_catalog,
                      v5_observability, v5_assets, v5_documents, v5_delegation,
                      v5_artifact_store)
from .sydney.integration import build_sydney_runtime
from .sydney.orgs.routers.orgs import router as sydney_orgs_router
from .sydney.routers.sydney import router as sydney_router
from .sydney.workspace.routers.workspace import router as sydney_workspace_router
from .sydney.workspace.canvas.routers.canvas import router as sydney_canvas_router
from .sydney.workspace.intel.routers.intel import router as sydney_intel_router
from .sydney.notifications.routers.notifications import router as sydney_notifications_router
from .activity import ActivityMiddleware
from . import observability
from .security import (BodySizeLimitMiddleware, RateLimiter,
                       SecurityHeadersMiddleware, require_rw_scope)
from .settings import Settings, load_settings

log = logging.getLogger("rama")
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings: Settings | None = None, *, load_model: bool = True, import_corpus: bool = False,
               frontend_dist: Path | None = None) -> FastAPI:
    """Build the platform app; large legacy-corpus imports are opt-in via the CLI."""
    s = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from .aib.telemetry import BUS
        from .llm.vision import LocalVisionProvider
        app.state.vision = None
        if s.vision_enabled:
            app.state.vision = LocalVisionProvider(s.vision_url, s.vision_model)
            vision_health = await app.state.vision.health()
            if not vision_health.get("ok"):
                server_bin = shutil.which("llama-server")
                if server_bin and s.vision_model_path and s.vision_model_path.is_file() and s.vision_projector_path and s.vision_projector_path.is_file():
                    log_path = s.data_root / "logs" / "vision-server.log"
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_handle = log_path.open("a", encoding="utf-8")
                    app.state.vision_server_log = log_handle
                    app.state.vision_server = subprocess.Popen([
                        server_bin, "-m", str(s.vision_model_path), "--mmproj", str(s.vision_projector_path),
                        "--image-min-tokens", "64", "--image-max-tokens", "64",
                        "--host", "127.0.0.1", "--port", str(s.vision_port),
                        "--ctx-size", "2048", "--n-predict", "512"],
                        stdout=log_handle, stderr=subprocess.STDOUT)
                if app.state.vision_server is not None:
                    for _ in range(30):
                        if app.state.vision_server.poll() is not None:
                            break
                        vision_health = await app.state.vision.health()
                        if vision_health.get("ok"):
                            break
                        await asyncio.sleep(1)
            if not vision_health.get("ok"):
                log.warning("local vision provider unavailable: %s", vision_health.get("error"))
        st.aib_store.start()
        st.aib_unsubscribe = BUS.subscribe(st.aib_store.enqueue)
        st.aib_store.record_config(s.raw, source="file")
        if load_model:
            # The configured Rama model remains the platform fallback. Saved
            # provider models are warmed below and chosen per chat request.
            await app.state.models.activate_from_config(s.section("model"))
            # Saved backends stay warm in a request pool; they do not replace
            # Rama's configured default used by ordinary chat requests.
            from .provider_vault import InvalidToken, decrypt_provider_key
            for saved_profile in app.state.platform.list_profiles():
                profile_config = dict(saved_profile.get("config") or {})
                owner_id = saved_profile.get("owner_id")
                backend_name = str(saved_profile.get("backend") or "")
                if backend_name in {"openai", "anthropic", "gemini"} and owner_id:
                    credential = app.state.platform.get_provider_credential(owner_id, backend_name)
                    if credential:
                        try:
                            profile_config["api_key"] = decrypt_provider_key(
                                s.secret_key, credential["encrypted_key"])
                            profile_config.setdefault("base_url", credential["base_url"])
                        except (InvalidToken, ValueError, UnicodeError):
                            log.warning("saved model profile %s could not load its provider key",
                                        saved_profile.get("profile_id"))
                            continue
                    elif backend_name in {"anthropic", "gemini"} and not profile_config.get("api_key"):
                        log.info("saved model profile %s has no provider credential yet",
                                 saved_profile.get("profile_id"))
                        continue
                try:
                    await app.state.models.warm_profile(
                        str(saved_profile["profile_id"]), backend_name, profile_config)
                except Exception as exc:  # noqa: BLE001
                    log.warning("saved model profile %s failed to warm: %s",
                                saved_profile.get("profile_id"), exc)
        # durable embedder: config "embedding" section -> set_embedder at boot
        emb_cfg = s.section("embedding") if hasattr(s, "section") else {}
        if isinstance(emb_cfg, dict) and emb_cfg.get("backend"):
            try:
                from .llm.backends import build_backend
                be = await asyncio.to_thread(
                    build_backend, str(emb_cfg["backend"]),
                    emb_cfg.get("config") or {},
                    s.allowed_model_hosts, s.project_root)
                if getattr(be, "supports_embeddings", False):
                    app.state.models.set_embedder(be)
                    log.info("embedder active: %s", emb_cfg["backend"])
            except Exception:
                log.exception("embedder activation failed")
        if import_corpus and s.knowledge_paths:
            try:
                res = await import_legacy_corpus(app.state.index, app.state.models,
                                                 app.state.pipeline._embedding_model_name, s.knowledge_paths)
                if res.get("imported"):
                    log.info("imported %s legacy knowledge files", res["imported"])
            except Exception:
                log.exception("legacy corpus import failed")
        try:
            trusted = app.state.feedback.trusted()
            if trusted:
                sync_trusted_feedback(app.state.index, trusted)
        except Exception:
            log.exception("trusted feedback sync failed")
        try:
            app.state.sydney.start_jobs()
        except Exception:
            log.exception("sydney job workers failed to start")
        try:
            rag_app = getattr(app.state, "rag_app", None)
            rag_state = getattr(rag_app, "state", None)
            rag_db = getattr(rag_state, "db", None)
            if rag_db is not None:
                rag_db.initialize()
            worker = getattr(rag_state, "worker", None)
            if worker is not None:
                worker.start()
        except Exception:
            log.exception("rag-master ingestion worker failed to start")
        # V5 storage startup migration gate (ADR-05): loads the storage
        # manifest and applies registered pending migrations via
        # MigrationRunner — idempotent, drift-checked, and a no-op while no
        # domain owner has registered migrations. Failures are logged and
        # reported on app.state.v5_storage_report (/api/ready) rather than
        # aborting boot, matching every other startup step above.
        try:
            from .v5 import storage as _v5storage
            st.v5_storage_report = _v5storage.run_startup_migrations(
                s.data_root, s.users_root)
        except Exception as exc:
            log.exception("v5 storage startup migration gate failed")
            st.v5_storage_report = {"error": f"migration gate failed: {exc}"}
        yield
        try:
            app.state.sydney.stop_jobs()
        except Exception:
            log.exception("sydney job workers failed to stop")
        try:
            rag_app = getattr(app.state, "rag_app", None)
            worker = getattr(getattr(rag_app, "state", None), "worker", None) if rag_app else None
            if worker is not None:
                worker.stop()
        except Exception:
            log.exception("rag-master ingestion worker failed to stop")
        try:
            _mdrv = getattr(app.state, "v5_mission_driver", None)
            if _mdrv is not None:
                try:
                    _mdrv.stop()
                except Exception:
                    pass
            _msvc = getattr(app.state, "v5_mission_service", None)
            if _msvc is not None:
                try:
                    _msvc.close()
                except Exception:
                    pass
            _agent_rt = getattr(app.state, "v5_agent_runtime", None)
            if _agent_rt is not None and _agent_rt != "unset" \
                    and callable(getattr(_agent_rt, "close", None)):
                _agent_rt.close()
        except Exception:
            log.exception("v5 agent runtime shutdown failed")
        for ev in [c for _, c in list(app.state.active_requests.values())]:
            ev.set()
        for task in list(app.state.tasks):
            task.cancel()
        await asyncio.gather(*app.state.tasks, return_exceptions=True)
        await app.state.models.close()
        if app.state.vision is not None and callable(getattr(app.state.vision, "close", None)):
            await app.state.vision.close()
        vision_server = getattr(app.state, "vision_server", None)
        if vision_server is not None and vision_server.poll() is None:
            vision_server.terminate()
            try:
                vision_server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                vision_server.kill()
                vision_server.wait(timeout=5)
        vision_log = getattr(app.state, "vision_server_log", None)
        if vision_log is not None:
            vision_log.close()
        try:
            st.aib_unsubscribe()
        except Exception:
            pass
        try:
            st.aib_store.stop()
        except Exception:
            log.exception("AIB telemetry writer failed to stop")

    app = FastAPI(title="Rama", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    st = app.state
    st.settings = s
    st.vision = None
    st.vision_server = None
    st.vision_description_cache = {}
    st.aib_started = time.time()
    from .aib.telemetry import DashboardStore
    st.aib_store = DashboardStore(
        store_path(s.data_root, "platform", "aib/dashboard.sqlite3"),
        retention_days=7)
    st.accounts = AccountStore(
        s.users_root,
        registration_limit_per_hour=s.registration_limit_per_hour)
    st.platform = PlatformDB(store_path(s.data_root, "platform", "platform.sqlite3"))
    knowledge_db = knowledge_database_path(s.data_root)
    st.index = KnowledgeIndex(
        knowledge_db,
        embed_dir=store_path(s.data_root, "archive", "embeddings_legacy")
        if (s.data_root / "knowledge_store").is_dir() else s.data_root / "embeddings",
        data_root=s.data_root)
    st.feedback = FeedbackStore(s.feedback_path)
    st.models = ModelManager(s.project_root, s.allowed_model_hosts, s.generation_concurrency)
    # V5 provider gateway (flag-gated, additive — OFF preserves V4 path)
    st.v5_gateway = None
    try:
        from .v5.flags import flag_enabled
        from .v5.gateway import ProviderGateway, ModelManagerGatewayAdapter
        if flag_enabled(s, "v5.provider_gateway"):
            from .v5.contracts import DataClass, PolicyEnvelope, ProviderCapability
            _dc = DataClass((s.raw.get("v5") or {}).get("data_class", "internal"))
            _pol = PolicyEnvelope(capability=ProviderCapability.CHAT,
                                  data_class=_dc)
            st.v5_gateway = ProviderGateway(
                {"local-daemon": ModelManagerGatewayAdapter(st.models)},
                local_registry={"local-daemon"},
                default_policy=_pol)
    except Exception:
        st.v5_gateway = None   # fail-safe: flag problems never break boot
    # V5 agent runtime (MT-4): composed lazily on first /api/v5/agents*
    # request via v5.agents.composition.get_agent_runtime — "unset" until
    # then; None caches an unavailable runtime. Never built at boot.
    st.v5_agent_runtime = "unset"
    st.pipeline = AnswerPipeline(st.index, st.models, s.raw,
                                 gateway=st.v5_gateway)
    # observability: forward estimated token usage from every pipeline `done`
    # event into the ledger (covers /api/chat/stream, /v1, and /api/v3 callers)
    _pipeline_run = st.pipeline.run

    async def _observed_run(req, cancel):
        async for ev in _pipeline_run(req, cancel):
            if ev.get("type") == "done":
                tel = ev.get("telemetry") or {}
                observability.record_tokens(
                    prompt_tokens=tel.get("est_prompt_tokens") or 0,
                    completion_tokens=tel.get("est_output_tokens") or 0,
                    kind="chat", user_id=getattr(req, "user_id", None))
            yield ev

    st.pipeline.run = _observed_run
    # V5 agent implementation provider (P0.3): the researcher profile
    # resolves to a thin adapter over this same pipeline. Consumed lazily
    # by v5.agents.composition.get_agent_runtime via the provider seam —
    # registered here so production needs no manual wiring.
    from .v5.agents import composition as _v5comp
    from .v5.agents.implementations import pipeline_implementations
    st.v5_agent_implementations = pipeline_implementations(
        lambda: st.pipeline,
        runtime_getter=lambda: _v5comp.get_agent_runtime(st))
    st.limiter = RateLimiter()
    st.sydney = build_sydney_runtime(st, s)
    # V5 agent runtime composition (flag-gated, additive — OFF = None).
    # When ``v5.agent_runtime`` is on this builds catalog + supervisor +
    # worker adapter + handoff store under data_root; the ``v5.task``
    # Sydney job handler (registered in sydney.jobs_runtime._v5_handlers)
    # resolves it lazily per job. Mirrored onto the sydney runtime so the
    # worker-side resolver finds it without touching FastAPI state.
    # v5 agent runtime is composed lazily per consumer (composition root for
    # HTTP surfaces, task_handler resolver for v5.task jobs) — never eagerly
    # at boot, so a broken optional dep can't crash startup.
    st.v5_agent_runtime = "unset"
    st.tasks = set()
    st.active_requests = {}
    # populated by the lifespan startup migration gate; None until then
    st.v5_storage_report = None

    # Single-store consolidation: the rag_master engine package is no
    # longer mounted. Corpus, ACL (incl. collection members), retrieval
    # and reindex all run on the canonical KnowledgeIndex at
    # archive/knowledge.sqlite3 remains the metadata/ACL store; vector retrieval
    # switches to the active file-backed vector store after explicit activation.
    st.rag_app = None
    st.pipeline.rag_retriever = None

    # middleware (last added runs first)
    app.add_middleware(ActivityMiddleware, db_getter=lambda: st.platform)
    app.add_middleware(BodySizeLimitMiddleware, max_json=s.max_body_mb * 1024 * 1024,
                       max_upload=s.max_upload_mb * 1024 * 1024 + 1024 * 1024)
    app.add_middleware(SecurityHeadersMiddleware, hsts=s.is_https)
    if s.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                           allow_methods=["GET", "POST", "PATCH", "DELETE"],
                           allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "X-Rama-Admin-Key"])
    if "*" not in s.allowed_hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=s.allowed_hosts)
    # outermost middleware: request timing ring buffer + request_id correlation
    app.add_middleware(observability.RequestMetricsMiddleware)

    app.include_router(v4_memory2.router)  # before v4: owns /memory/decisions*
    for r in (system, auth, account, chat, knowledge, feedback, models, admin, eval_router, openai, logs, monitor, v3, v4):
        app.include_router(r.router)
    app.include_router(aib_router)
    app.include_router(sydney_orgs_router, prefix="/api/sydney")
    app.include_router(sydney_router, prefix="/api/sydney")
    app.include_router(sydney_workspace_router, prefix="/api/sydney/workspace")
    app.include_router(sydney_canvas_router, prefix="/api/sydney/workspace")
    app.include_router(sydney_intel_router, prefix="/api/sydney/workspace")
    app.include_router(sydney_notifications_router, prefix="/api/sydney/notifications")
    app.include_router(v4_owis.owis_router)
    app.include_router(studio_router)
    app.include_router(v4_graph.graph_router)
    app.include_router(v4_collab.collab_router)
    app.include_router(v4_analysis.analysis_router)
    app.include_router(v4_repro.router)
    app.include_router(v4_learning.router)
    app.include_router(v4_evidence.router)
    app.include_router(v4_temporal.router)
    app.include_router(v4_plugins.router)
    app.include_router(v4_auto.automation_router)
    app.include_router(v4_governance.governance_router)
    app.include_router(v4_portability.portability_router)
    app.include_router(v4_research.research_router)
    app.include_router(v5_flags.router)
    app.include_router(v5_tasks.router)
    app.include_router(v5_assets.router)
    app.include_router(v5_artifact_store.router)
    app.include_router(v5_missions.router)
    app.include_router(v5_documents.router)
    app.include_router(v5_shelf_notes.router)
    app.include_router(v5_intake.router)
    app.include_router(v5_studio.router)
    # claims/evidence ledger: API keys need knowledge scopes (reads →
    # knowledge:read, mutations → knowledge:write). Enforced at mount level
    # so the router file stays untouched; session users unaffected.
    app.include_router(
        v5_evidence.router,
        dependencies=[Depends(require_rw_scope("knowledge:read",
                                               "knowledge:write"))])
    app.include_router(v5_citations.router)

    app.include_router(v5_context.router)
    app.include_router(v5_eng.router)
    app.include_router(v5_research.router)
    app.include_router(v5_activity.router)
    app.include_router(v5_trust.router)
    app.include_router(v5_agents.router)
    app.include_router(v5_agent_catalog.router)
    app.include_router(v5_delegation.router)
    app.include_router(v5_observability.router)

    # data compute: API keys need knowledge scopes (reads →
    # knowledge:read, job submission → knowledge:write). Same mount-level
    # pattern as v5_evidence; session users unaffected.
    app.include_router(
        v5_compute.router,
        dependencies=[Depends(require_rw_scope("knowledge:read",
                                               "knowledge:write"))])
    app.include_router(v5_capabilities.router)

    @app.exception_handler(PermissionError)
    async def _perm(_: Request, exc: PermissionError):
        return JSONResponse({"detail": str(exc) or "Forbidden."}, status_code=403)

    dist = frontend_dist or Path(os.environ.get("RAMA_FRONTEND_DIST") or FRONTEND_DIST)
    if dist.is_dir():
        index_html = dist / "index.html"
        dist_root = dist.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa(full_path: str):
            if full_path.startswith(("api/", "v1/")):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            candidate = (dist_root / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_root):
                headers = {"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in f"/{full_path}" \
                    else {"Cache-Control": "no-cache"}
                return FileResponse(candidate, headers=headers)
            return FileResponse(index_html, headers={"Cache-Control": "no-cache"})
    return app
