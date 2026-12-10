"""Sydney durable-job runtime bound to live Rama services.

Replaces the expansion pack's ``NotImplementedError`` handler stubs with real
calls into ``KnowledgeIndex``, ``ModelManager`` embeddings, ``rag.ingest`` and
``AccountStore.export_user_data``. Jobs run on the Sydney ``WorkerPool``
threads; async Rama services are driven with ``asyncio.run`` inside the worker.
"""
from __future__ import annotations

from ..data_paths import store_path
import asyncio
import hashlib
import logging
import time
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from .platform_hardening.sydney_jobs import JobStore
from .platform_hardening.sydney_workers import (
    JobContext,
    JobCancelled,
    WorkerPool,
    current_job,
)
from .sydney_job_handlers import validate_payload

log = logging.getLogger(__name__)

# sydney.connector_sync run limits (per single sync job execution).
CONNECTOR_SYNC_MAX_FILES = 50               # max parse jobs enqueued per run
CONNECTOR_SYNC_MAX_BYTES = 200 * 1024 * 1024  # total bytes enqueued per run
CONNECTOR_SYNC_HTTP_MAX_BYTES = 20 * 1024 * 1024  # remote fetch cap (matches connectors)


def _run_async(coro: Any) -> Any:
    return asyncio.run(coro)


def _ctx(ctx: Any) -> JobContext | None:
    """Explicit handler ctx wins; fall back to the worker thread-local."""
    return ctx if ctx is not None else current_job()



def _v4_handlers(app_state: Any) -> dict:
    """V4 job kinds — services built lazily inside each call so sqlite
    connections always live on the worker thread that uses them."""
    settings = getattr(app_state, "settings", None)
    data_root = getattr(settings, "data_root", None)
    if data_root is None:
        data_root = getattr(app_state, "data_root", None)

    def _dr() -> Any:
        from pathlib import Path
        if data_root:
            return Path(data_root)
        from ..data_paths import canonical_data_root
        return canonical_data_root()

    out: dict = {}

    # automation workflows — engine per call (thread-safe sqlite)
    try:
        from ..v4.automation.engine import make_handlers as _wf
        def _wf_source(_s=app_state, _dr=_dr):
            from ..v4.automation.engine import WorkflowEngine
            return WorkflowEngine(service=store_path(_dr(), "v4", "v4_automation.sqlite3"))
        # make_handlers resolves engine eagerly — wrap so each job call
        # rebuilds it on the worker thread instead.
        _base = _wf(_wf_source())
        def _wrap(fn):
            def _h(payload, ctx=None):
                eng = _wf_source()
                return fn.__wrapped__(eng, payload, ctx) if hasattr(fn, "__wrapped__") else _wf_inner(eng, payload, ctx)
            return _h
        # simpler: rebuild handlers dict per call is wasteful; instead
        # register closures that construct the engine inside the call.
        from ..v4.automation.engine import WorkflowEngine
        def _tick(payload, ctx=None):
            return WorkflowEngine(service=store_path(_dr(), "v4", "v4_automation.sqlite3")).tick(ctx=ctx)
        def _run(payload, ctx=None):
            wid = str((payload or {}).get("workflow_id") or "")
            eng = WorkflowEngine(service=store_path(_dr(), "v4", "v4_automation.sqlite3"))
            return eng.run_workflow(
                wid,
                trigger_type=str((payload or {}).get("trigger_type") or "manual"),
                trigger_ref=str((payload or {}).get("trigger_ref") or "job"),
                payload=(payload or {}).get("payload"),
                tenant_id=(payload or {}).get("tenant_id"),
                ctx=ctx,
                force=bool((payload or {}).get("force", True)),
            )
        out["v4.workflow_tick"] = _tick
        out["v4.workflow_run"] = _run
    except Exception:
        pass

    # studio report generation
    try:
        from ..v4.studio.jobs import make_handler as _studio
        out.update(_studio(app_state))
    except Exception:
        pass

    # graph rebuild — GraphService per call
    try:
        from ..v4.graph.jobs import make_handler as _graph
        from ..v4.graph.service import GraphService
        def _graph_factory():
            return GraphService(store_path(_dr(), "v4", "v4_graph.sqlite3"))
        out["v4.graph_rebuild"] = _graph(
            _graph_factory, data_root=_dr())
    except Exception:
        pass

    # portability export/import
    try:
        from ..v4.portability.jobs import make_handlers as _port
        out.update(_port(app_state))
    except Exception:
        pass

    # retention sweep — service per call
    try:
        from ..v4.governance.retention import RetentionService
        def _ret(payload, ctx=None):
            svc = RetentionService(store_path(_dr(), "v4", "v4_gov.sqlite3"))
            try:
                return svc.handle_job(payload)
            finally:
                svc.close()
        out["v4.retention_sweep"] = _ret
    except Exception:
        pass

    # web monitor tick — service per call
    try:
        from ..v4.owis.monitoring import WebMonitorService, make_tick_handler
        def _mon(payload, ctx=None):
            from ..platform_db import PlatformDB
            svc = WebMonitorService(
                PlatformDB(store_path(_dr(), "platform", "platform.sqlite3")))
            try:
                return make_tick_handler(svc)(payload, ctx)
            finally:
                try:
                    svc.close()
                except Exception:
                    pass
        out["v4.web_monitor_tick"] = _mon
    except Exception:
        pass

    return out


def _v5_app_settings(app_state: Any) -> Any:
    """Settings view for V5 flag checks (proxy exposes ``._runtime``)."""
    rt = getattr(app_state, "_runtime", None)
    return (getattr(rt, "settings", None)
            or getattr(app_state, "settings", None))


def _v5_data_root(app_state: Any, settings: Any) -> Any:
    return (getattr(settings, "data_root", None)
            or getattr(app_state, "data_root", None))


def _v5_handlers(app_state: Any) -> dict:
    """V5 job kinds — currently the ``v5.task`` agent-execution handler.

    Gated on the ``v5.agent_runtime`` V5 flag (default OFF). The agent
    runtime itself is resolved lazily per job through the canonical
    ``v5.agents.composition.get_agent_runtime`` — the same cached
    ``AgentRuntime`` the HTTP routes use, so supervisor/catalog/handoff
    state is shared. SQLite-backed stores are thread-safe (RLock +
    ``check_same_thread=False``), matching the
    ``SQLiteAgentStore``/``SQLiteHandoffStore`` contract.
    """
    out: dict = {}
    try:
        from ..v5.flags import flag_enabled
        settings = _v5_app_settings(app_state)
        data_root = _v5_data_root(app_state, settings)
        if settings is None or data_root is None:
            return out
        if not flag_enabled(settings, "v5.agent_runtime"):
            return out
        from ..v5.execution import task_handler as v5th
        from ..v5.agents import composition as v5comp

        def _resolver() -> Any:
            # Canonical composition root: the SAME lazily-built,
            # app.state-cached AgentRuntime the HTTP routes use — one
            # supervisor, one catalog, one handoff store. Never build a
            # competing runtime here. Only candidates exposing .settings
            # are eligible (get_agent_runtime caches its verdict).
            for cand in (app_state, getattr(app_state, "_runtime", None)):
                if cand is None or getattr(cand, "settings", None) is None:
                    continue
                rt = v5comp.get_agent_runtime(cand)
                if rt is not None:
                    return rt
            sydney_rt = getattr(app_state, "_runtime", None)
            rt = (getattr(sydney_rt, "v5_agent_runtime", None)
                  or getattr(app_state, "v5_agent_runtime", None))
            if rt is not None and not isinstance(rt, str):
                return rt
            raise RuntimeError("v5 agent runtime unavailable")

        out[v5th.V5_TASK_JOB_KIND] = v5th.make_v5_task_handler(_resolver)
    except Exception:  # noqa: BLE001 - flag problems never break boot
        log.debug("v5 task handler registration skipped", exc_info=True)
    return out


def make_handlers(app_state: Any) -> dict[str, Callable[[Mapping[str, Any]], Mapping[str, Any]]]:
    """Build job handlers closed over the live app state."""
    index = app_state.index
    models = app_state.models
    accounts = app_state.accounts
    from ..rag.ingest import ingest_path  # rama_server.rag.ingest

    async def _reindex_collection_ids(ids: list[str], model: str,
                                      ctx: JobContext | None = None,
                                      document_id: str | None = None) -> int:
        from ..rag.ingest import embed_texts
        total = 0
        after = 0
        for _ in range(1000):
            if ctx is not None:
                ctx.raise_if_cancelled()
                ctx.set_progress("embedding", None)
            batch = index.chunks_missing_embeddings(ids, model, limit=128, after_rowid=after,
                                                    document_id=document_id)
            if not batch:
                break
            vecs = await embed_texts(
                models, [((b.get("question") + "\n" + b["text"]) if b.get("question") else b["text"]) for b in batch],
                should_cancel=ctx.is_cancelled if ctx is not None else None)
            if not vecs:
                raise RuntimeError("embedding backend failed during reindex")
            index.set_embeddings(
                [(b["rowid"], v) for b, v in zip(batch, vecs, strict=True)], model)
            after = max(int(b["rowid"]) for b in batch)
            total += len(batch)
        if ctx is not None:
            ctx.set_progress("embedded", 1.0)
        return total

    def reindex_collection(payload: Mapping[str, Any],
                          ctx: JobContext | None = None) -> Mapping[str, Any]:
        validate_payload(payload, {"collection_id"})
        ctx = _ctx(ctx)
        cid = str(payload["collection_id"])
        model = str(payload.get("model") or "")
        if not model:
            status = models.status()
            model = str(status.get("embedding_model") or "default")
        if cid == "*":
            with index.connect() as conn:
                ids = [r[0] for r in conn.execute(
                    "SELECT collection_id FROM collections").fetchall()]
        else:
            ids = [cid]
        from ..rag.ingest import IngestCancelled
        try:
            total = _run_async(_reindex_collection_ids(ids, model, ctx))
        except IngestCancelled as exc:
            raise JobCancelled(str(exc)) from exc
        return {"collection_id": cid, "embedded": total, "model": model}

    def embed_collection(payload: Mapping[str, Any],
                        ctx: JobContext | None = None) -> Mapping[str, Any]:
        # alias of reindex — embedding backfill IS reindexing missing vectors
        return reindex_collection(payload, ctx)

    def embed_document(payload: Mapping[str, Any],
                       ctx: JobContext | None = None) -> Mapping[str, Any]:
        validate_payload(payload, {"collection_id", "document_id"})
        ctx = _ctx(ctx)
        collection_id = str(payload["collection_id"])
        document_id = str(payload["document_id"])
        model = str(payload.get("model") or models.status().get("embedding_model") or "default")
        from ..rag.ingest import IngestCancelled
        try:
            embedded = _run_async(_reindex_collection_ids(
                [collection_id], model, ctx, document_id=document_id))
        except IngestCancelled as exc:
            raise JobCancelled(str(exc)) from exc
        return {"collection_id": collection_id, "document_id": document_id,
                "embedded": embedded, "model": model}

    def _run_ingest(payload: Mapping[str, Any],
                    ctx: JobContext | None) -> Mapping[str, Any]:
        """Parse and index searchable text; vector generation is external."""
        from ..rag.ingest import IngestCancelled
        raw_path = payload.get("file_path") or payload.get("source_path")
        path = Path(str(raw_path or ""))
        if not path.is_file():
            raise FileNotFoundError(f"source file missing: {raw_path}")
        filename = str(payload.get("filename") or path.name)
        try:
            result = _run_async(ingest_path(
                index, models, "", str(payload["document_id"]),
                str(payload["collection_id"]), path, filename,
                delete_after=bool(payload.get("delete_after", True)),
                progress=ctx.set_progress if ctx is not None else None,
                should_cancel=ctx.is_cancelled if ctx is not None else None,
                defer_embeddings=True))
            return result
        except IngestCancelled as exc:
            # belt-and-braces: ingest_path normally returns a cancelled dict
            raise JobCancelled(str(exc)) from exc

    def ingest_document(payload: Mapping[str, Any],
                        ctx: JobContext | None = None) -> Mapping[str, Any]:
        validate_payload(payload, {"collection_id", "document_id"})
        if not (payload.get("file_path") or payload.get("source_path")):
            raise ValueError("ingest_document requires file_path or source_path")
        return _run_ingest(payload, _ctx(ctx))

    def _parse_sydney_document(payload: Mapping[str, Any],
                               ctx: JobContext | None) -> Mapping[str, Any]:
        """target="sydney": parse upload bytes-from-disk into parsed.json."""
        ws = _workspace()
        document_id = str(payload.get("document_id") or "")
        user_id = str(payload.get("user_id") or "")
        if not document_id:
            raise ValueError("sydney parse_document requires document_id")
        raw_path = payload.get("file_path") or payload.get("source_path")
        path = Path(str(raw_path or ""))
        if not path.is_file():
            raise FileNotFoundError(f"source file missing: {raw_path}")
        filename = str(payload.get("filename") or path.name)
        try:
            ws.projects.update_document_status(document_id, user_id, "parsing")
        except Exception:  # noqa: BLE001 - status hint is best-effort
            pass
        try:
            result = ws.parse_document_path(
                document_id, filename, path, user_id, ctx=ctx)
        except JobCancelled:
            # cooperative cancel: back to 'uploaded' so a retry is clean —
            # there is no 'cancelled' document status
            try:
                ws.projects.update_document_status(
                    document_id, user_id, "uploaded")
            except Exception:  # noqa: BLE001
                pass
            raise
        except Exception:
            try:
                ws.projects.update_document_status(
                    document_id, user_id, "failed")
            except Exception:  # noqa: BLE001
                pass
            raise
        try:
            ws.projects.update_document_status(document_id, user_id, "ready")
        except Exception:  # noqa: BLE001 - parsed.json is already stored
            log.warning("could not mark sydney document ready", exc_info=True)
        return {**result, "target": "sydney"}

    def parse_document(payload: Mapping[str, Any],
                       ctx: JobContext | None = None) -> Mapping[str, Any]:
        """Durable upload-parse stage (``sydney.parse_document``).

        Payload: ``{document_id OR file_path, filename, collection_id?,
        user_id, target: "knowledge"|"sydney"}``. For ``knowledge`` the whole
        ingest pipeline runs here (parse -> chunk -> embed -> index via
        ``ingest_path``); for ``sydney`` only the parse stage runs and the
        result lands in the workspace ``parsed.json`` store.
        """
        validate_payload(payload, {"filename"})
        if not (payload.get("document_id") or payload.get("file_path")
                or payload.get("source_path")):
            raise ValueError("parse_document requires document_id or file_path")
        ctx = _ctx(ctx)
        target = str(payload.get("target") or "knowledge")
        if ctx is not None:
            ctx.set_progress("parsing", 0.1)
        if target == "sydney":
            return _parse_sydney_document(payload, ctx)
        # knowledge target: full durable ingest on the job worker
        validate_payload(payload, {"collection_id", "document_id"})
        return _run_ingest(payload, ctx)

    def export_user_data(payload: Mapping[str, Any]) -> Mapping[str, Any]:
        validate_payload(payload, {"user_id", "export_path"})
        data = accounts.export_user_data(str(payload["user_id"]))
        out = Path(str(payload["export_path"]))
        out.parent.mkdir(parents=True, exist_ok=True)
        import json
        out.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str),
                       encoding="utf-8")
        return {"user_id": str(payload["user_id"]), "export_path": str(out),
                "bytes": out.stat().st_size}

    def _workspace() -> Any:
        ws = getattr(app_state, "workspace", None)
        if ws is None:
            raise RuntimeError("sydney workspace runtime is disabled")
        return ws

    def _reset_indexing_status(ws: Any, document_id: str, user_id: str) -> None:
        """Return a document stuck in 'parsing' back to 'ready' after a job
        failure/cancel so it can be re-indexed."""
        try:
            row = ws.projects.get_project_document(document_id, user_id)
            if str(row.get("status") or "") == "parsing":
                ws.projects.update_document_status(document_id, user_id, "ready")
        except Exception:  # noqa: BLE001 - status reset is best-effort
            log.debug("could not reset sydney document status", exc_info=True)

    def sydney_index_document(payload: Mapping[str, Any],
                             ctx: JobContext | None = None) -> Mapping[str, Any]:
        validate_payload(payload, {"document_id", "project_id", "user_id"})
        ws = _workspace()
        document_id = str(payload["document_id"])
        user_id = str(payload["user_id"])
        actor_id = str(payload.get("actor_id") or "") or None
        try:
            return ws.index_document_chunks(
                document_id, user_id, str(payload["project_id"]),
                ctx=_ctx(ctx), actor_id=actor_id)
        except Exception:
            _reset_indexing_status(ws, document_id, user_id)
            raise

    def sydney_summarize_document(payload: Mapping[str, Any],
                                 ctx: JobContext | None = None) -> Mapping[str, Any]:
        validate_payload(payload, {"document_id", "user_id"})
        style = str(payload.get("style") or "executive")
        try:
            max_words = int(payload.get("max_words") or 500)
        except (TypeError, ValueError):
            max_words = 500
        return _workspace().summarize(
            str(payload["document_id"]), str(payload["user_id"]),
            style, max_words, ctx=_ctx(ctx),
            actor_id=str(payload.get("actor_id") or "") or None)

    # ---- connector sync -----------------------------------------------------
    # ``sydney.connector_sync {connector_id}`` walks a connector's source
    # (local_folder dir or http_url fetch) and enqueues one
    # ``sydney.parse_document`` (target="knowledge") job per new/changed file.
    # Per-source fingerprints (mtime+size for files, sha256 for remote content)
    # live in the ConnectorStore record's ``sync_state.files`` map, so reruns
    # are idempotent. Deferred/failed files are NOT fingerprinted and retry on
    # the next run. The run is cooperative-cancel safe via ``ctx``.

    def _connector_runtime() -> Any:
        rt = getattr(app_state, "_runtime", None)
        if rt is not None:
            return getattr(rt, "jobs", None)
        return getattr(app_state, "jobs", None)

    def _connector_settings() -> Any:
        rt = getattr(app_state, "_runtime", None)
        return (getattr(rt, "settings", None)
                or getattr(app_state, "settings", None))

    def _connector_document_id(connector_id: str, source_key: str) -> str:
        short = (connector_id[5:] if connector_id.startswith("conn_")
                 else connector_id)
        digest = hashlib.sha256(source_key.encode("utf-8")).hexdigest()[:12]
        return f"conn_{short}_{digest}"

    def _upsert_connector_document(document_id: str, collection_id: str,
                                   name: str, path: Path, user_id: str) -> None:
        """Create (or replace) the knowledge ``documents`` row for a synced
        file so the queued ``sydney.parse_document`` job has a row to fill.

        ``KnowledgeIndex.create_document`` always mints a uuid and dedupes on
        content sha256; connector sync needs a *stable* document_id
        (``conn_<id>_<hash>``) so reruns replace rather than duplicate, hence
        the direct insert mirroring ``create_document``'s columns.
        """
        from ..rag.index import sha256_file
        if index.get_document(document_id) is not None:
            index.delete_document(document_id)
        try:
            kind = path.suffix.lstrip(".").lower() or "file"
            row = {"document_id": document_id, "collection_id": collection_id,
                   "name": name[:255], "kind": kind,
                   "sha256": sha256_file(path), "bytes": int(path.stat().st_size),
                   "status": "processing", "created_at": time.time(),
                   "created_by": user_id or None}
            with index.connect() as c:
                c.execute(
                    "INSERT INTO documents(document_id,collection_id,name,kind,"
                    "sha256,bytes,status,created_at,created_by) VALUES "
                    "(:document_id,:collection_id,:name,:kind,:sha256,:bytes,"
                    ":status,:created_at,:created_by)", row)
        except Exception:
            # a leftover 'processing' row would wedge retries — clean up
            try:
                index.delete_document(document_id)
            except Exception:  # noqa: BLE001
                pass
            raise

    def _enqueue_parse(document_id: str, path: Path, filename: str,
                       doc_name: str, collection_id: str, user_id: str,
                       delete_after: bool, idem_extra: str) -> None:
        jobs = _connector_runtime()
        if jobs is None:
            raise RuntimeError("sydney job runtime unavailable")
        _upsert_connector_document(document_id, collection_id, doc_name,
                                   path, user_id)
        try:
            jobs.enqueue(
                "sydney.parse_document",
                {"target": "knowledge", "collection_id": collection_id,
                 "document_id": document_id, "file_path": str(path),
                 "filename": filename, "user_id": user_id,
                 "delete_after": delete_after},
                idempotency_key=(
                    f"sydney.parse_document:{document_id}:{idem_extra}"))
        except Exception:
            # don't leave a 'processing' document row with no job behind it
            try:
                index.delete_document(document_id)
            except Exception:  # noqa: BLE001
                pass
            raise

    def _sync_summary(at: str, **kw: Any) -> dict[str, Any]:
        return {"at": at, "added": 0, "skipped": 0, "errors": 0,
                "deferred": 0, "cancelled": False, **kw}

    def connector_sync(payload: Mapping[str, Any],
                       ctx: JobContext | None = None) -> Mapping[str, Any]:
        from ..knowledge import connectors as conn_mod
        validate_payload(payload, {"connector_id"})
        ctx = _ctx(ctx)
        settings = _connector_settings()
        data_root = getattr(app_state, "data_root", None)
        if settings is None or data_root is None:
            raise RuntimeError("connector sync requires app settings/data_root")
        # Gating: reachable only when sydney_jobs_v1 is on (the job runtime
        # itself is flag-gated). sydney_connector_sync_v1 is an *additional*
        # opt-in read straight from the sydney config section — it defaults
        # OFF and is not part of integration.DEFAULT_FLAGS.
        rt = getattr(app_state, "_runtime", None)
        flags = getattr(rt, "flags", None) or getattr(app_state, "flags", {}) or {}
        raw = settings.section("sydney") if hasattr(settings, "section") else {}
        enabled = flags.get("sydney_connector_sync_v1")
        if enabled is None:
            enabled = bool(raw.get("sydney_connector_sync_v1", False))
        if not enabled:
            raise RuntimeError(
                "sydney.connector_sync is disabled; set "
                "sydney.sydney_connector_sync_v1=true to enable")

        store = conn_mod.shared_store(data_root)
        conn = store.get(str(payload["connector_id"]))
        if conn is None:
            raise KeyError(f"unknown connector: {payload['connector_id']}")
        if not conn.get("enabled"):
            raise ValueError(f"connector {conn['id']} is disabled")
        config = conn.get("config") or {}
        collection_id = str(config.get("collection_id") or "").strip()
        if not collection_id:
            raise ValueError(
                "connector sync requires config.collection_id "
                "(set it via PATCH /api/v3/knowledge/connectors/{id})")
        if index.get_collection(collection_id) is None:
            raise ValueError(f"collection not found: {collection_id}")
        user_id = str(conn.get("created_by") or "")
        connector_id = str(conn["id"])
        key = str(conn.get("connector_key") or "")
        if key not in {"local_folder", "http_url"}:
            raise ValueError(f"connector type '{key}' does not support sync")
        prev_files = store.sync_files(connector_id)

        if key == "local_folder":
            return _sync_local_folder(conn_mod, store, settings, config,
                                      connector_id, collection_id, user_id,
                                      prev_files, ctx)
        return _sync_http_url(conn_mod, store, config, connector_id,
                              collection_id, user_id, prev_files, ctx,
                              Path(data_root) / "connector_sync_tmp")

    def _sync_local_folder(conn_mod: Any, store: Any, settings: Any,
                           config: dict[str, Any], connector_id: str,
                           collection_id: str, user_id: str,
                           prev_files: dict[str, Any],
                           ctx: JobContext | None) -> Mapping[str, Any]:
        scanned = conn_mod.scan_local_folder(config, settings)
        candidates = scanned["files"]
        new_files: dict[str, Any] = {}
        added = skipped = deferred = 0
        errors = len(scanned.get("errors") or [])
        total_bytes = 0
        cancelled = False
        try:
            for f in candidates:
                if ctx is not None:
                    ctx.raise_if_cancelled()
                fkey = str(f["key"])
                fp = {"mtime_ns": int(f["mtime_ns"]), "size": int(f["size"])}
                if prev_files.get(fkey) == fp:
                    new_files[fkey] = fp
                    skipped += 1
                    continue
                if (added >= CONNECTOR_SYNC_MAX_FILES
                        or total_bytes + int(f["size"]) > CONNECTOR_SYNC_MAX_BYTES):
                    deferred += 1
                    continue  # not fingerprinted -> picked up next run
                document_id = _connector_document_id(connector_id, fkey)
                try:
                    _enqueue_parse(document_id, Path(f["path"]), str(f["name"]),
                                   fkey, collection_id, user_id,
                                   delete_after=False,
                                   idem_extra=f"{fp['mtime_ns']}:{fp['size']}")
                except Exception as exc:  # noqa: BLE001 - per-file isolation
                    errors += 1
                    log.warning("connector sync enqueue failed for %s: %s",
                                fkey, exc)
                    continue  # not fingerprinted -> retried next run
                new_files[fkey] = fp
                added += 1
                total_bytes += int(f["size"])
                if ctx is not None:
                    ctx.set_progress("enqueueing",
                                     round(added / max(1, len(candidates)), 3))
        except JobCancelled:
            cancelled = True
            _record_connector_sync(store, connector_id, new_files,
                                   added, skipped, errors, deferred, cancelled)
            raise
        _record_connector_sync(store, connector_id, new_files,
                               added, skipped, errors, deferred, cancelled)
        return {"connector_id": connector_id, "connector_key": "local_folder",
                "scanned": len(candidates), "added": added, "skipped": skipped,
                "errors": errors, "deferred": deferred, "cancelled": cancelled}

    def _sync_http_url(conn_mod: Any, store: Any, config: dict[str, Any],
                       connector_id: str, collection_id: str, user_id: str,
                       prev_files: dict[str, Any], ctx: JobContext | None,
                       tmp_dir: Path) -> Mapping[str, Any]:
        if ctx is not None:
            ctx.raise_if_cancelled()
        url = str(config.get("url") or "")
        fetched = conn_mod.fetch_url_content(
            url, tmp_dir, max_bytes=CONNECTOR_SYNC_HTTP_MAX_BYTES)
        fkey = f"url:{url}"
        fp = {"sha256": fetched["sha256"], "size": int(fetched["size"])}
        new_files = {fkey: fp}
        if prev_files.get(fkey) == fp:
            Path(fetched["path"]).unlink(missing_ok=True)
            _record_connector_sync(store, connector_id, new_files,
                                   0, 1, 0, 0, False)
            return {"connector_id": connector_id, "connector_key": "http_url",
                    "scanned": 1, "added": 0, "skipped": 1, "errors": 0,
                    "deferred": 0, "cancelled": False}
        if ctx is not None:
            ctx.raise_if_cancelled()
        document_id = _connector_document_id(connector_id, url)
        try:
            _enqueue_parse(document_id, Path(fetched["path"]),
                           fetched["filename"], fetched["filename"],
                           collection_id, user_id, delete_after=True,
                           idem_extra=fetched["sha256"][:16])
        except Exception:
            Path(fetched["path"]).unlink(missing_ok=True)
            raise
        _record_connector_sync(store, connector_id, new_files,
                               1, 0, 0, 0, False)
        return {"connector_id": connector_id, "connector_key": "http_url",
                "scanned": 1, "added": 1, "skipped": 0, "errors": 0,
                "deferred": 0, "cancelled": False}

    def _record_connector_sync(store: Any, connector_id: str,
                               files: dict[str, Any], added: int,
                               skipped: int, errors: int, deferred: int,
                               cancelled: bool) -> None:
        try:
            store.record_sync(
                connector_id, files,
                _sync_summary(
                    datetime.now(UTC).isoformat(),
                    added=added, skipped=skipped, errors=errors,
                    deferred=deferred, cancelled=cancelled))
        except Exception:  # noqa: BLE001 - bookkeeping must not fail the job
            log.warning("failed to record connector sync state", exc_info=True)

    return {
        "sydney.reindex_collection": reindex_collection,
        "sydney.embed_collection": embed_collection,
        "sydney.embed_document": embed_document,
        "sydney.ingest_document": ingest_document,
        "sydney.parse_document": parse_document,
        "sydney.export_user_data": export_user_data,
        "sydney.index_document": sydney_index_document,
        "sydney.summarize_document": sydney_summarize_document,
        "sydney.connector_sync": connector_sync,
        **_v4_handlers(app_state),
        **_v5_handlers(app_state),
    }


class SydneyJobRuntime:
    """Owns the JobStore + WorkerPool lifecycle for the app."""

    def __init__(self, app_state: Any, data_root: Any, *, workers: int = 2) -> None:
        self.store = JobStore(store_path(data_root, "sydney", "sydney_jobs.sqlite3"))
        self.handlers = make_handlers(app_state)
        self.app_state = app_state
        self.pool: WorkerPool | None = None
        self.workers = workers

    def enqueue(self, kind: str, payload: Mapping[str, Any],
                idempotency_key: str | None = None,
                max_attempts: int = 3) -> dict[str, Any]:
        if kind not in self.handlers:
            raise ValueError(f"unknown sydney job kind: {kind}")
        job = self.store.enqueue(kind, dict(payload),
                                 idempotency_key=idempotency_key,
                                 max_attempts=max_attempts)
        return job.as_dict()

    def cancel(self, job_id: str) -> dict[str, Any]:
        """Cancel a job.

        Queued jobs are cancelled outright; running jobs get a cooperative
        ``cancel_requested`` flag that handlers observe between work units.
        """
        job = self.store.cancel(job_id)
        return job.as_dict()

    def start(self) -> None:
        if self.pool is not None:
            return
        self.pool = WorkerPool(self.store, self.handlers, workers=self.workers,
                               app_state=self.app_state)
        self.pool.start()
        log.info("sydney job workers started (%d)", self.workers)

    def stop(self, timeout: float = 10.0) -> None:
        if self.pool is not None:
            self.pool.stop(timeout)
            self.pool = None
        self.store.close()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "workers": self.workers,
            "running": self.pool is not None,
            "jobs": [j.as_dict() for j in self.store.list_jobs(limit=20)],
        }
