"""Background worker pool for Sydney jobs."""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Mapping

from .sydney_jobs import JobStore

logger = logging.getLogger(__name__)

Handler = Callable[[Mapping], Mapping | None]


class WorkerPool:
    def __init__(
        self,
        store: JobStore,
        handlers: Mapping[str, Handler],
        workers: int = 2,
        poll_interval: float = 0.5,
        lease_seconds: int = 300,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be at least 1")
        self.store = store
        self.handlers = dict(handlers)
        self.workers = workers
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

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

    def _run(self) -> None:
        while not self._stop.is_set():
            job = None
            try:
                job = self.store.claim("sydney-worker", self.lease_seconds)
                if job is None:
                    self._stop.wait(self.poll_interval)
                    continue
                handler = self.handlers.get(job.kind)
                if handler is None:
                    self.store.fail(job.job_id, f"no handler for kind: {job.kind}")
                    continue
                result = handler(job.payload) or {}
                self.store.complete(job.job_id, result)
            except Exception as exc:
                logger.exception("Sydney job failed")
                if job is not None:
                    try:
                        self.store.fail(job.job_id, str(exc))
                    except Exception:
                        logger.exception("Could not record job failure")
                self._stop.wait(self.poll_interval)
