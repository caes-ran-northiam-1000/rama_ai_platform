"""Job-kind contract for the v4 research engine.

Job kind: ``"v4.research_run"``

Payload::

    {
      "request": "<query string>" | {<ResearchRequest fields>},
      "mode": "quick|deep|exact|historical",   # optional override
      "workspace_id": "...",
      "owner_id": "...",
      "tenant_id": "...",                       # optional, default "default"
      "resume_run_id": "<v4_research_runs.id>", # optional resume
      "idempotency_key": "..."                  # handled by JobStore
    }

Handler signature matches the Sydney runtime convention
``(payload: Mapping, ctx: JobContext|None) -> Mapping`` so it can be merged
into ``SydneyJobRuntime.handlers`` (or any WorkerPool registry)::

    runtime.handlers["v4.research_run"] = make_handler(
        jobs_runtime=runtime, pipeline=pipeline, store=store)

The handler is synchronous: it drives ``ResearchPipeline.run`` via
``asyncio.run`` inside the worker thread (same pattern as
``sydney/jobs_runtime.py``). Cooperative cancellation is honoured between
stages through ``ctx.is_cancelled`` / ``ctx.raise_if_cancelled``.
"""
from __future__ import annotations

from ...data_paths import store_path
from ...data_paths import canonical_data_root
import asyncio
import logging
from pathlib import Path
from typing import Any
from collections.abc import Callable, Mapping

from .pipeline import ResearchPipeline, ResearchRequest, ResearchRunResult
from .store import DEFAULT_DB_NAME, ResearchRunStore

log = logging.getLogger(__name__)

JOB_KIND = "v4.research_run"


def _ctx_cancel_check(ctx: Any) -> Callable[[], bool] | None:
    if ctx is None:
        return None
    is_cancelled = getattr(ctx, "is_cancelled", None)
    if callable(is_cancelled):
        return lambda: bool(is_cancelled())
    return None


def _ctx_raise(ctx: Any) -> None:
    raise_cancelled = getattr(ctx, "raise_if_cancelled", None)
    if callable(raise_cancelled):
        raise_cancelled()


def make_handler(
    jobs_runtime: Any | None = None,
    *,
    pipeline: ResearchPipeline | None = None,
    store: ResearchRunStore | None = None,
    store_path: str | Path | None = None,
    pipeline_factory: Callable[[], ResearchPipeline] | None = None,
) -> Callable[[Mapping[str, Any], Any], Mapping[str, Any]]:
    """Build the ``v4.research_run`` job handler.

    Parameters
    ----------
    jobs_runtime:
        Optional ``SydneyJobRuntime`` (or compatible) — accepted for future
        registration wiring; the handler itself only needs ``pipeline`` /
        ``store``.
    pipeline:
        Pre-built :class:`ResearchPipeline`. If omitted, one is built lazily
        from ``pipeline_factory`` or with defaults (no providers — runs will
        report insufficient evidence unless a factory supplies them).
    store:
        Pre-built :class:`ResearchRunStore`. Defaults to
        ``data/v4_research.sqlite3`` under the repo data dir when
        ``store_path`` is given, else an in-memory-free temp default is
        *not* used — a pipeline without a store simply doesn't persist.
    pipeline_factory:
        ``() -> ResearchPipeline`` for deferred construction (e.g. closing
        over live app state).
    """
    resolved_store = store
    if resolved_store is None and store_path is not None:
        resolved_store = ResearchRunStore(store_path)

    _pipeline: ResearchPipeline | None = pipeline

    def _get_pipeline() -> ResearchPipeline:
        nonlocal _pipeline
        if _pipeline is None:
            if pipeline_factory is not None:
                _pipeline = pipeline_factory()
            else:
                _pipeline = ResearchPipeline(store=resolved_store)
            if resolved_store is not None and _pipeline.store is None:
                _pipeline.store = resolved_store
        return _pipeline

    def handler(payload: Mapping[str, Any],
                ctx: Any = None) -> Mapping[str, Any]:
        _ctx_raise(ctx)
        # Resume path: continue a persisted run from its last checkpoint.
        resume_run_id = payload.get("resume_run_id")
        resume_state = None
        if resume_run_id and resolved_store is not None:
            raw = resolved_store.get_state(str(resume_run_id))
            if raw:
                from .stages import ResearchState
                resume_state = ResearchState.from_dict(raw)
            else:
                log.warning("v4.research_run: resume_run_id %s not found",
                            resume_run_id)

        request = ResearchRequest.from_payload(payload)
        pipe = _get_pipeline()

        def _progress(stage: str, frac: float | None) -> None:
            setter = getattr(ctx, "set_progress", None) if ctx else None
            if callable(setter):
                try:
                    setter(stage, frac if frac is not None else 0.0)
                except Exception:  # noqa: BLE001
                    pass

        result: ResearchRunResult = asyncio.run(pipe.run(
            request,
            resume_state=resume_state,
            job_id=(payload.get("job_id")
                    or (getattr(ctx, "job_id", None) if ctx else None)),
            progress=_progress,
            should_cancel=_ctx_cancel_check(ctx),
        ))
        _ctx_raise(ctx)
        out = result.to_dict()
        out["job_kind"] = JOB_KIND
        return out

    handler.job_kind = JOB_KIND  # type: ignore[attr-defined]
    return handler


def default_store_path(data_root: str | Path | None = None) -> Path:
    """Canonical location: ``<data_root>/v4_research.sqlite3``."""
    root = Path(data_root) if data_root else canonical_data_root()
    return store_path(root, "v4", DEFAULT_DB_NAME)


def make_handlers(
    jobs_runtime: Any | None = None,
    **kwargs: Any,
) -> dict[str, Callable[[Mapping[str, Any], Any], Mapping[str, Any]]]:
    """Registry-shaped helper: ``{"v4.research_run": handler}``."""
    return {JOB_KIND: make_handler(jobs_runtime, **kwargs)}
