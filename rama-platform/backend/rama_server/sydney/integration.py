"""Sydney ↔ Rama integration layer.

Wires the Sydney overlay modules to the live rama_server services
(``KnowledgeIndex`` lexical/vector search, ``ModelManager`` embeddings,
``AnswerPipeline`` citation ids) behind feature flags. Everything here is
additive: with all flags off, behavior is identical to before Sydney.
"""
from __future__ import annotations

from ..data_paths import store_path
import asyncio
import logging
import shutil
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace as dc_replace
from typing import Any
from collections.abc import Mapping

from .core_rag.sydney_citations import CitationValidator
from .core_rag.sydney_conflicts import ConflictDetector
from .core_rag.sydney_query import SydneyQueryPlanner
from .core_rag.sydney_quality import (
    QualityReranker,
    dedupe_key,
    enrich_record,
    extract_entity_terms,
    record_from_row,
)
from .core_rag.sydney_reranker import SydneyReranker
from .core_rag.sydney_retrieval import SydneyRetriever
from .platform_hardening.sydney_health import HealthRegistry
from .platform_hardening.sydney_jobs import JobStore
from .platform_hardening.sydney_metrics import SydneyMetrics

log = logging.getLogger(__name__)

#: Defaults per the Sydney master spec — everything opt-in except
#: observability, which is safe for local deployments.
DEFAULT_FLAGS: dict[str, bool] = {
    "sydney_rag_v1": False,
    # retrieval quality v1: lexical+metadata rerank + one-hop entity
    # expansion inside shadow_retrieve. Shadow-only; pipeline untouched.
    "sydney_rerank_v1": False,
    # reserved: would make SydneyRetriever results the primary chat sources
    # instead of shadow-only. Held OFF — offline retrieval eval (2026-11,
    # eval/golden_qa corpus, n=30) showed pipeline hit@8 0.967 / MRR 0.911 vs
    # sydney 0.933 / 0.883: near-parity, not a clear win.
    "sydney_live_retrieval_v1": False,
    "sydney_jobs_v1": False,
    "sydney_health_v1": True,
    "sydney_metrics_v1": True,
    "sydney_rate_limit_v1": False,
    "sydney_eval_v1": False,
    "sydney_projects_v1": False,
    "sydney_documents_v1": False,
    "sydney_summaries_v1": False,
    "sydney_treaty_analysis_v1": False,
    "sydney_read_aloud_v1": False,
    "sydney_dictation_v1": False,
    "sydney_export_v1": False,
    "sydney_project_refs_v1": False,
    "sydney_project_instructions_v1": False,
    "sydney_conflict_pins_v1": False,
    "sydney_doc_freshness_v1": False,
    "sydney_canvas_v1": False,
    "sydney_intel_v1": False,
    "sydney_orgs_v1": False,
    "sydney_notifications_v1": False,
    # V4 core: missions/agents/approvals/events/memory API surface.
    "v4_core_v1": False,
    # V4 OWIS: open-web intelligence (search/fetch/sources/claims/monitors).
    "owis_v1": False,
}


def sydney_flags(settings: Any) -> dict[str, bool]:
    """Merge ``settings.section("sydney")`` over the safe defaults."""
    flags = dict(DEFAULT_FLAGS)
    raw = settings.section("sydney") if hasattr(settings, "section") else {}
    for key, value in raw.items():
        if key in flags and isinstance(value, bool):
            flags[key] = value
    return flags


def _to_sydney_record(rec: Mapping[str, Any]) -> dict[str, Any]:
    """Map a Rama retrieval record onto the SydneyRetriever input shape."""
    rid = rec.get("record_id") or rec.get("chunk_id") or rec.get("id")
    score = rec.get("score")
    if score is None:
        score = rec.get("bm25_score") or rec.get("vector_score") or 0.0
    return {
        "id": str(rid),
        "text": str(rec.get("text") or ""),
        "score": float(score or 0.0),
        "collection": rec.get("collection_id") or "",
        "document_id": rec.get("document_id") or "",
        "document_name": rec.get("document_name") or "",
        "page": rec.get("page"),
        "heading": rec.get("heading") or "",
        "metadata": {
            "chunk_id": rec.get("chunk_id"),
            "source_type": rec.get("source_type"),
            "bm25_score": rec.get("bm25_score"),
            "vector_score": rec.get("vector_score"),
        },
    }


class RamaSydneyRuntime:
    """Holds flag state plus lazily-built Sydney services for one app."""

    def __init__(self, index: Any, models: Any, settings: Any,
                 data_root: Any, project_root: Any, accounts: Any = None) -> None:
        self.flags = sydney_flags(settings)
        self.index = index
        self.models = models
        self.settings = settings
        self.accounts = accounts
        self.data_root = data_root
        self.project_root = project_root
        self.metrics = SydneyMetrics()
        self.health = HealthRegistry()
        self.query_planner = SydneyQueryPlanner(max_expansions=2)
        self.conflict_detector = ConflictDetector()
        self.reranker = SydneyReranker()
        self.quality_reranker = QualityReranker()
        self._retriever: SydneyRetriever | None = None
        self._job_store: JobStore | None = None
        self._job_runtime: Any = None
        self._rate_limiter: Any = None
        self._workspace: Any = None
        self._register_health_checks()

    # -- persistent rate limiting ---------------------------------------------

    @property
    def rate_limiter(self) -> Any:
        """SQLite-backed sliding-window limiter (survives restarts)."""
        if not self.flags.get("sydney_rate_limit_v1"):
            return None
        if self._rate_limiter is None:
            from .ops.sydney_rate_limit import SQLiteRateLimiter
            self._rate_limiter = SQLiteRateLimiter(
                store_path(self.data_root, "sydney", "sydney_rate_limits.sqlite3"))
        return self._rate_limiter

    def rate_limit_allow(self, identity: str, route: str, limit: int) -> bool:
        limiter = self.rate_limiter
        if limiter is None:
            return True
        try:
            ok, _remaining = limiter.allow(identity, route, limit)
            return ok
        except Exception:  # noqa: BLE001 - never break requests on limiter failure
            log.exception("sydney rate limiter failed; allowing request")
            return True

    # -- retrieval (shadow mode: comparison metadata only) -------------------

    def _lexical(self, query: str, limit: int, collection_ids: list[str]) -> list[dict]:
        try:
            return [_to_sydney_record(r) for r in self.index.bm25(query, collection_ids, limit)]
        except Exception:  # noqa: BLE001 - shadow path must never break chat
            log.exception("sydney shadow lexical search failed")
            return []

    async def _vector(self, query: str, limit: int,
                      collection_ids: list[str]) -> list[dict]:
        try:
            embedder = getattr(self.models, "embedder", None)
            if embedder is None:
                return []
            model_name = str(getattr(self.models, "status", lambda: {})().get(
                "embedding_model") or "default")
            vecs = await self.models.embed([query])
            if not vecs:
                return []
            # index.vector is sync sqlite+numpy — keep it off the event loop
            rows = await asyncio.to_thread(
                self.index.vector, vecs[0], collection_ids, model_name, limit)
            return [_to_sydney_record(r) for r in rows]
        except Exception:  # noqa: BLE001
            log.exception("sydney shadow vector search failed")
            return []

    def retriever_for(self, collection_ids: list[str]) -> SydneyRetriever:
        """Build (once per collection set) an RRF-fused Sydney retriever."""
        key = tuple(sorted(collection_ids))
        if self._retriever is None or getattr(self, "_retriever_key", None) != key:
            self._retriever = SydneyRetriever(
                lexical_search=lambda q, n: self._lexical(q, n, collection_ids),
                vector_search=None,  # vector handled async in shadow_retrieve
                final_limit=8,
            )
            self._retriever_key = key
        return self._retriever

    async def shadow_retrieve(self, question: str, collection_ids: list[str],
                              top_k: int = 8) -> dict[str, Any]:
        """Run Sydney hybrid retrieval for comparison metadata.

        Never raises; returns ``{"enabled": False}``-style dicts on failure.
        """
        if not collection_ids:
            return {"records": [], "conflicts": [], "source_ids": [],
                    "elapsed_ms": 0.0}
        t0 = time.perf_counter()
        try:
            # _lexical/_vector/index.vector do sync sqlite+numpy work; run them
            # in worker threads so shadow retrieval never stalls the event loop
            # (and therefore never delays answer streaming).
            lexical = await asyncio.to_thread(
                self._lexical, question, 40, collection_ids)
            vector = await self._vector(question, 40, collection_ids)
            quality_on = bool(self.flags.get("sydney_rerank_v1"))
            # With quality v1 on, fuse a wider candidate pool so the
            # reranker has room to reorder before truncating to top_k.
            candidate_k = (min(50, max(top_k, top_k * 3))
                           if quality_on else top_k)
            retriever = SydneyRetriever(
                lexical_search=lambda q, n: lexical[:n],
                vector_search=lambda q, n: vector[:n],
                final_limit=candidate_k,
            )
            records = await asyncio.to_thread(
                retriever.retrieve, question, candidate_k)
            if quality_on:
                records = await self._quality_pass(
                    question, records, collection_ids, top_k, lexical, vector)
            elif self.reranker is not None and records:
                records = await asyncio.to_thread(
                    self.reranker.rerank, question, records, top_k=top_k)
            conflicts = await asyncio.to_thread(
                self.conflict_detector.detect, records)
            return {
                "query_plan": self.query_planner.plan(question).as_dict(),
                "records": [r.as_dict() for r in records],
                "conflicts": [c.as_dict() for c in conflicts],
                "source_ids": [r.id for r in records],
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
            }
        except Exception:  # noqa: BLE001
            log.exception("sydney shadow retrieval failed")
            return {"records": [], "conflicts": [], "source_ids": [],
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}

    async def _quality_pass(self, question: str, records: list[Any],
                            collection_ids: list[str], top_k: int,
                            first_lexical: list[dict],
                            first_vector: list[dict]) -> list[Any]:
        """sydney_rerank_v1: enrich metadata, one entity-expansion round,
        merge+dedupe by chunk_id, then lexical+metadata rerank + truncate.

        Never raises — any failure degrades to the unexpanded candidate
        list rather than breaking shadow retrieval.
        """
        try:
            lookup: dict[str, dict] = {}
            for row in list(first_lexical) + list(first_vector):
                rid = str(row.get("id") or "")
                if rid and rid not in lookup:
                    lookup[rid] = row
            merged = [enrich_record(r, lookup.get(r.id)) for r in records]

            # -- multi-hop v1: ONE expansion round -------------------------
            entities = extract_entity_terms(merged[:5], query=question)
            if entities:
                expansion = " ".join([question, *entities[:4]])
                extra_lexical = await asyncio.to_thread(
                    self._lexical, expansion, 20, collection_ids)
                extra_vector = await self._vector(expansion, 20, collection_ids)
                seen = {dedupe_key(r) for r in merged}
                cap = min(48, max(24, top_k * 4))
                for row in list(extra_lexical) + list(extra_vector):
                    if len(merged) >= cap:
                        break
                    record = record_from_row(row)
                    if record is None:
                        continue
                    key = dedupe_key(record)
                    if key in seen:
                        continue
                    seen.add(key)
                    meta = dict(record.metadata or {})
                    meta["hop"] = 2
                    merged.append(dc_replace(record, metadata=meta))

            return await asyncio.to_thread(
                self.quality_reranker.rerank, question, merged, top_k=top_k)
        except Exception:  # noqa: BLE001 - shadow path must never break chat
            log.exception("sydney quality pass failed; using base records")
            return await asyncio.to_thread(
                self.quality_reranker.rerank, question, records, top_k=top_k)

    # -- citations ------------------------------------------------------------

    def validate_answer_citations(self, answer: str, allowed_ids: list[str]) -> dict[str, Any]:
        """Validate generated citations against ONLY the supplied source IDs."""
        validator = CitationValidator(allowed_ids=allowed_ids, require_at_least_one=False)
        report = validator.validate(answer or "")
        return report.as_dict()

    # -- jobs -----------------------------------------------------------------

    @property
    def job_store(self) -> JobStore | None:
        if not self.flags.get("sydney_jobs_v1"):
            return None
        if self._job_store is None:
            self._job_store = JobStore(store_path(self.data_root, "sydney", "sydney_jobs.sqlite3"))
        return self._job_store

    @property
    def jobs(self) -> Any:
        """Lazily build the durable-job runtime (flag-gated)."""
        if not self.flags.get("sydney_jobs_v1"):
            return None
        if self._job_runtime is None:
            from .jobs_runtime import SydneyJobRuntime
            self._job_runtime = SydneyJobRuntime(
                _AppStateProxy(self), self.data_root)
        return self._job_runtime

    @property
    def workspace(self) -> Any:
        """Workspace runtime (projects/documents/speech/export), flag-gated."""
        if not any(self.flags.get(k) for k in (
                "sydney_projects_v1", "sydney_documents_v1",
                "sydney_summaries_v1", "sydney_treaty_analysis_v1",
                "sydney_export_v1", "sydney_read_aloud_v1",
                "sydney_dictation_v1", "sydney_project_refs_v1",
                "sydney_project_instructions_v1", "sydney_conflict_pins_v1",
                "sydney_doc_freshness_v1", "sydney_canvas_v1", "sydney_intel_v1")):
            return None
        if self._workspace is None:
            from .workspace_runtime import WorkspaceRuntime
            self._workspace = WorkspaceRuntime(_AppStateProxy(self), self.data_root,
                                               flags=self.flags)
        return self._workspace

    def start_jobs(self) -> None:
        jobs = self.jobs
        if jobs is not None:
            jobs.start()

    def stop_jobs(self) -> None:
        if self._job_runtime is not None:
            self._job_runtime.stop()
            self._job_runtime = None


    # -- health ---------------------------------------------------------------

    def _job_db_ro(self) -> sqlite3.Connection | None:
        """Read-only connection to the sydney jobs sqlite DB (or None).

        Health/metrics probes must never mutate or lock the store, so they
        open a separate ``mode=ro`` connection instead of touching the
        JobStore's shared writer connection.
        """
        path = store_path(self.data_root, "sydney", "sydney_jobs.sqlite3")
        if not path.is_file():
            return None
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1.0)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error:
            log.debug("sydney jobs db unreadable for health probe", exc_info=True)
            return None

    def _job_status_counts(self) -> dict[str, int] | None:
        """``{status: count}`` across all sydney jobs.

        ``None`` means the probe failed (missing/unreadable DB); an empty
        dict means the table exists but has no rows.
        """
        conn = self._job_db_ro()
        if conn is None:
            return None
        try:
            with closing(conn):
                rows = conn.execute(
                    "SELECT status, COUNT(*) AS n FROM sydney_jobs "
                    "GROUP BY status").fetchall()
            return {str(r["status"]): int(r["n"]) for r in rows}
        except sqlite3.Error:
            log.debug("sydney job status counts failed", exc_info=True)
            return None

    def _last_job_error(self) -> dict[str, Any] | None:
        """Most recent job carrying an error (None when none/unknown)."""
        conn = self._job_db_ro()
        if conn is None:
            return None
        try:
            with closing(conn):
                row = conn.execute(
                    "SELECT job_id, kind, status, updated_at, error "
                    "FROM sydney_jobs WHERE error IS NOT NULL "
                    "ORDER BY updated_at DESC LIMIT 1").fetchone()
            if row is None:
                return None
            return {"job_id": row["job_id"], "kind": row["kind"],
                    "status": row["status"], "at": row["updated_at"],
                    "error": str(row["error"])[:200]}
        except sqlite3.Error:
            log.debug("sydney last job error probe failed", exc_info=True)
            return None

    def job_metrics_window(self, hours: int = 24) -> dict[str, Any]:
        """Per-kind succeeded/failed job counters over the trailing window.

        Read-only aggregate over the jobs table; returns an empty ``kinds``
        map when the jobs feature is off or the DB is unavailable.
        """
        window = {"window_hours": int(hours), "kinds": {}}
        if not self.flags.get("sydney_jobs_v1"):
            return window
        conn = self._job_db_ro()
        if conn is None:
            return window
        try:
            since = time.time() - int(hours) * 3600
            with closing(conn):
                rows = conn.execute(
                    "SELECT kind, status, COUNT(*) AS n FROM sydney_jobs "
                    "WHERE status IN ('succeeded', 'failed') AND updated_at >= ? "
                    "GROUP BY kind, status", (since,)).fetchall()
            kinds: dict[str, dict[str, int]] = {}
            for row in rows:
                entry = kinds.setdefault(str(row["kind"]),
                                         {"succeeded": 0, "failed": 0})
                entry[str(row["status"])] = int(row["n"])
            window["kinds"] = kinds
            window["since"] = since
        except sqlite3.Error:
            log.debug("sydney job metrics window failed", exc_info=True)
        return window

    def _register_health_checks(self) -> None:
        index = self.index
        models = self.models
        data_root = self.data_root

        def check_db() -> dict:
            try:
                with index.connect() as c:
                    c.execute("SELECT 1").fetchone()
                return {"ok": True}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}

        def check_daemon() -> dict:
            try:
                status = models.status()
                return {"ok": bool(status), "backend": status.get("backend"),
                        "loaded": status.get("loaded")}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}

        def check_knowledge() -> dict:
            try:
                stats = index.stats()
                return {"ok": True, "documents": stats.get("documents"),
                        "chunks": stats.get("chunks")}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}

        def check_embeddings() -> dict:
            try:
                status = models.status()
                return {"ok": status.get("embedding_model") is not None
                        or status.get("embeddings_available", True),
                        "model": status.get("embedding_model")}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}

        def check_jobs() -> dict:
            store = self.job_store
            if store is None:
                return {"ok": True, "enabled": False}
            try:
                jobs = store.list_jobs(limit=1)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}
            result: dict[str, Any] = {"ok": True, "enabled": True,
                                      "recent": len(jobs)}
            # additive depth/error probes — failures degrade to missing
            # fields rather than failing the whole check
            counts = self._job_status_counts()
            if counts is not None:
                queued = counts.get("queued", 0)
                running = counts.get("running", 0)
                result["status_counts"] = counts
                result["queued"] = queued
                result["running"] = running
                result["queue_depth"] = queued + running
            last_error = self._last_job_error()
            result["last_error_at"] = last_error["at"] if last_error else None
            result["recent_window_hours"] = 24
            recent = self.job_metrics_window(24)
            result["recent_failed"] = sum(v.get("failed", 0)
                                          for v in recent.get("kinds", {}).values())
            result["recent_succeeded"] = sum(v.get("succeeded", 0)
                                             for v in recent.get("kinds", {}).values())
            if last_error is not None:
                result["last_error"] = last_error
                try:
                    age = max(0.0, time.time() - float(last_error["at"]))
                    result["last_error_age_seconds"] = round(age, 1)
                    result["last_error_is_historical"] = age > 24 * 3600
                except (TypeError, ValueError):
                    result["last_error_is_historical"] = None
            return result

        def check_job_workers() -> dict:
            if not self.flags.get("sydney_jobs_v1"):
                return {"ok": True, "enabled": False}
            runtime = self._job_runtime
            pool = getattr(runtime, "pool", None) if runtime is not None else None
            configured = getattr(runtime, "workers", None)
            alive = sum(
                1 for t in threading.enumerate()
                if t.name.startswith("sydney-worker-") and t.is_alive())
            running = pool is not None
            # a started pool with zero live worker threads is degraded, but
            # reported gracefully (ok=False) — never an exception/500
            ok = not (running and alive == 0)
            return {"ok": ok, "enabled": True, "pool_running": running,
                    "configured_workers": configured,
                    "alive_workers": alive,
                    "all_workers_alive": (not running) or alive >= int(configured or 0)}

        def check_disk() -> dict:
            try:
                usage = shutil.disk_usage(str(data_root))
                used_percent = (round(usage.used / usage.total * 100, 2)
                                if usage.total else 0.0)
                return {"ok": used_percent < 95.0, "path": str(data_root),
                        "total_bytes": usage.total, "used_bytes": usage.used,
                        "free_bytes": usage.free,
                        "used_percent": used_percent}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": type(exc).__name__}

        if self.flags.get("sydney_health_v1", True):
            self.health.register("database", check_db)
            self.health.register("daemon", check_daemon)
            self.health.register("knowledge_store", check_knowledge)
            self.health.register("embeddings", check_embeddings)
            self.health.register("job_queue", check_jobs)
            self.health.register("job_workers", check_job_workers)
            self.health.register("disk", check_disk)




class _AppStateProxy:
    """Minimal app-state view for job handlers (index/models/accounts)."""

    def __init__(self, runtime: RamaSydneyRuntime) -> None:
        self.index = runtime.index
        self.models = runtime.models
        self.accounts = runtime.accounts
        self.data_root = runtime.data_root
        self._runtime = runtime

    @property
    def workspace(self) -> Any:
        """Shared flag-gated WorkspaceRuntime (None when workspace flags off)."""
        return self._runtime.workspace

def build_sydney_runtime(app_state: Any, settings: Any) -> RamaSydneyRuntime:
    return RamaSydneyRuntime(
        index=app_state.index,
        models=app_state.models,
        settings=settings,
        data_root=settings.data_root,
        project_root=settings.project_root,
        accounts=app_state.accounts,
    )
