"""Background worker pool for Sydney jobs."""
from __future__ import annotations

import inspect
import logging
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from collections.abc import Callable, Mapping

from sydney_jobs import JobStore

try:  # package import path; flat test imports may run without rama_server
    from rama_server.observability import emit as _obs_emit
except Exception:  # noqa: BLE001 - observability must never break workers
    _obs_emit = None

logger = logging.getLogger(__name__)

Handler = Callable[[Mapping], Mapping | None]


class JobCancelled(Exception):
    """Raised by a handler (or its JobContext) when cancellation is requested."""


class JobContext:
    """Cooperative handle handed to a running job's handler.

    Handlers accept it as an optional second argument and call
    :meth:`raise_if_cancelled` between work units and :meth:`set_progress` at
    milestones. Both are best-effort: they never raise for store errors other
    than the cancellation itself.
    """

    def __init__(self, store: JobStore, job_id: str) -> None:
        self._store = store
        self.job_id = job_id

    def is_cancelled(self) -> bool:
        try:
            return self._store.is_cancel_requested(self.job_id)
        except Exception:  # noqa: BLE001 - never break work on a poll failure
            logger.debug("cancel poll failed for job %s", self.job_id,
                         exc_info=True)
            return False

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise JobCancelled(f"job {self.job_id} was cancelled")

    def set_progress(self, stage: str | None = None,
                     progress: float | None = None) -> None:
        try:
            self._store.set_progress(self.job_id, stage=stage,
                                     progress=progress)
        except Exception:  # noqa: BLE001 - observability must not fail jobs
            logger.debug("progress update failed for job %s", self.job_id,
                         exc_info=True)


#: thread-local holding the JobContext of the job currently executing on this
#: worker thread (handlers may also receive it as an explicit argument).
_local = threading.local()


def current_job() -> JobContext | None:
    """Return the JobContext for the job running on this thread, if any."""
    return getattr(_local, "ctx", None)


class WorkerPool:
    def __init__(
        self,
        store: JobStore,
        handlers: Mapping[str, Handler],
        workers: int = 2,
        poll_interval: float = 0.5,
        lease_seconds: int = 300,
        app_state: Any | None = None,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self.store = store
        self.handlers = dict(handlers)
        self.workers = workers
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        # optional app-state view used only for best-effort notification
        # emits (``sydney_notifications_v1`` is still enforced downstream by
        # ``emit_notification``). When omitted, a minimal state is resolved
        # lazily from the job store's data root + config so the wiring works
        # even when the pool is constructed without it.
        self._explicit_app_state = app_state
        self._resolved_app_state: Any = None
        self._app_state_failed = False
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        # handlers declared as ``handler(payload, ctx)`` receive the
        # JobContext; single-argument handlers keep working unchanged.
        self._takes_ctx: dict[str, bool] = {}
        for kind, handler in self.handlers.items():
            try:
                self._takes_ctx[kind] = len(inspect.signature(handler).parameters) >= 2
            except (TypeError, ValueError):
                self._takes_ctx[kind] = False

    def start(self) -> None:
        if self._threads:
            return
        for index in range(self.workers):
            thread = threading.Thread(
                target=self._run,
                name=f"sydney-worker-{index}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=timeout)
        self._threads.clear()

    # -- observability + notifications (all best-effort) ----------------------

    def _obs(self, level: str, event: str, **fields: Any) -> None:
        if _obs_emit is None:
            return
        try:
            _obs_emit(level, event, **fields)
        except Exception:  # noqa: BLE001 - telemetry must not break jobs
            logger.debug("observability emit failed", exc_info=True)

    def _app_state(self) -> Any:
        """App-state view for ``emit_notification`` (needs ``.sydney.flags``
        and ``.settings.data_root``). Explicit constructor arg wins; otherwise
        resolve once from the job store location + nearest config.json."""
        if self._explicit_app_state is not None:
            return self._explicit_app_state
        if self._app_state_failed:
            return None
        if self._resolved_app_state is not None:
            return self._resolved_app_state
        try:
            from rama_server.settings import load_settings
            from rama_server.sydney.integration import sydney_flags

            # store lives at <data_root>/sydney_jobs.sqlite3; the project
            # root is normally its parent when data_root is the default
            # ``<root>/data``. Probe a few well-known config locations —
            # a missing config just yields the safe default flags (the
            # notifications flag stays OFF).
            data_root = Path(self.store.path).parent
            root = data_root.parent
            candidates = [
                root / "config.json",
                root.parent / "config.json",
                root.parent.parent / "config.json",
                root / "main_configs" / "admin" / "config.json",
                root.parent / "main_configs" / "admin" / "config.json",
                root.parent.parent / "main_configs" / "admin" / "config.json",
            ]
            cfg = next((p for p in candidates if p.is_file()), None)
            settings = load_settings(cfg, root)
            self._resolved_app_state = SimpleNamespace(
                sydney=SimpleNamespace(flags=sydney_flags(settings)),
                settings=SimpleNamespace(data_root=data_root))
        except Exception:  # noqa: BLE001 - never break the worker loop
            logger.debug("worker app-state resolution failed", exc_info=True)
            self._app_state_failed = True
            return None
        return self._resolved_app_state

    def _notify_job(self, job: Any, title: str) -> None:
        """Best-effort ``kind=job`` notification to the payload's user_id."""
        try:
            payload = getattr(job, "payload", None) or {}
            user_id = payload.get("user_id")
            if not user_id:
                return
            from rama_server.sydney.notifications.service import (
                emit_notification)
            emit_notification(self._app_state(), str(user_id), "job", title)
        except Exception:  # noqa: BLE001 - notifications must not fail jobs
            logger.debug("job notification emit failed", exc_info=True)

    def _start_heartbeat(self, job: Any,
                         stop: threading.Event) -> threading.Thread | None:
        """Daemon thread renewing ``job``'s lease every ``lease_seconds / 3``.

        Returns ``None`` for legacy claims that carry no fencing token (the
        store then keeps the pre-fencing behaviour). A heartbeat rejected by
        the store means the lease was reclaimed by another worker — the loop
        exits and the stale worker's later complete/fail is fenced out too.
        """
        token = getattr(job, "claim_token", None)
        if not token:
            return None
        interval = max(0.05, self.lease_seconds / 3.0)

        def _beat() -> None:
            while not stop.wait(interval):
                try:
                    renewed = self.store.heartbeat(
                        job.job_id, self.lease_seconds, claim_token=token)
                except Exception:  # noqa: BLE001 - transient store errors
                    logger.debug("heartbeat failed for job %s", job.job_id,
                                 exc_info=True)
                    continue
                if not renewed:
                    logger.warning(
                        "Sydney job %s lease lost (fencing token rejected); "
                        "stopping heartbeats", job.job_id)
                    return

        thread = threading.Thread(
            target=_beat, name=f"sydney-hb-{job.job_id[:8]}", daemon=True)
        thread.start()
        return thread

    def _run(self) -> None:
        while not self._stop.is_set():
            job = None
            ctx: JobContext | None = None
            previous_ctx = getattr(_local, "ctx", None)
            try:
                job = self.store.claim("sydney-worker", self.lease_seconds)
                if job is None:
                    self._stop.wait(self.poll_interval)
                    continue
                self._obs("info", "sydney.job.claimed",
                          job_id=job.job_id, kind=job.kind)
                handler = self.handlers.get(job.kind)
                if handler is None:
                    self.store.fail(job.job_id, f"no handler for kind: {job.kind}",
                                    claim_token=job.claim_token)
                    self._obs("error", "sydney.job.failed",
                              job_id=job.job_id, kind=job.kind,
                              error="no handler")
                    self._notify_job(job, "Job failed")
                    continue
                ctx = JobContext(self.store, job.job_id)
                _local.ctx = ctx
                # renew the lease while the handler runs so jobs longer than
                # lease_seconds are not reclaimed mid-flight; the heartbeat
                # carries the claim's fencing token so a stale worker stops
                # renewing once its lease has been taken over.
                hb_stop = threading.Event()
                hb_thread = self._start_heartbeat(job, hb_stop)
                try:
                    # a reclaimed job may already carry a cancel request
                    ctx.raise_if_cancelled()
                    if self._takes_ctx.get(job.kind):
                        result = handler(job.payload, ctx)
                    else:
                        result = handler(job.payload)
                    if self.store.is_cancel_requested(job.job_id):
                        # handler finished despite a pending cancel: honour it
                        self.store.mark_cancelled(
                            job.job_id, claim_token=job.claim_token)
                        self._obs("info", "sydney.job.cancelled",
                                  job_id=job.job_id, kind=job.kind)
                    else:
                        committed = self.store.complete(
                            job.job_id, result or {},
                            claim_token=job.claim_token)
                        if committed:
                            self._obs("info", "sydney.job.completed",
                                      job_id=job.job_id, kind=job.kind)
                            self._notify_job(job, "Job completed")
                        else:
                            # lease was reclaimed mid-run: this worker is
                            # stale and its result was fenced out
                            self._obs("warning", "sydney.job.fenced",
                                      job_id=job.job_id, kind=job.kind)
                finally:
                    hb_stop.set()
                    if hb_thread is not None:
                        hb_thread.join(timeout=1.0)
            except JobCancelled:
                logger.info("Sydney job %s cancelled cooperatively",
                            job.job_id if job else "?")
                if job is not None:
                    self._obs("info", "sydney.job.cancelled",
                              job_id=job.job_id, kind=job.kind)
                    try:
                        self.store.mark_cancelled(
                            job.job_id, claim_token=job.claim_token)
                    except Exception:
                        logger.exception("Could not record job cancellation")
            except Exception as exc:
                logger.exception("Sydney job failed")
                if job is not None:
                    self._obs("error", "sydney.job.failed",
                              job_id=job.job_id, kind=job.kind,
                              error=type(exc).__name__)
                    try:
                        self.store.fail(job.job_id, str(exc),
                                        claim_token=job.claim_token)
                    except Exception:
                        logger.exception("Could not record job failure")
                    self._notify_job(job, "Job failed")
                self._stop.wait(self.poll_interval)
            finally:
                _local.ctx = previous_ctx
