"""Lightweight in-process metrics for Sydney operations."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass


@dataclass
class MetricSnapshot:
    requests: int
    errors: int
    retrievals: int
    generations: int
    jobs_enqueued: int
    jobs_succeeded: int
    jobs_failed: int
    average_latency_ms: float
    p95_latency_ms: float


class SydneyMetrics:
    def __init__(self, retention: int = 10000) -> None:
        if retention < 1:
            raise ValueError("retention must be positive")
        self._lock = threading.Lock()
        self._latencies: deque[float] = deque(maxlen=retention)
        self._counters = defaultdict(int)

    def observe_request(self, latency_ms: float, error: bool = False) -> None:
        with self._lock:
            self._latencies.append(max(0.0, float(latency_ms)))
            self._counters["requests"] += 1
            if error:
                self._counters["errors"] += 1

    def increment(self, name: str, amount: int = 1) -> None:
        if amount < 0:
            raise ValueError("metric amount cannot be negative")
        with self._lock:
            self._counters[name] += amount

    def snapshot(self) -> MetricSnapshot:
        with self._lock:
            values = sorted(self._latencies)
            count = len(values)

            def percentile(value: float) -> float:
                if not values:
                    return 0.0
                index = min(count - 1, max(0, int(round((count - 1) * value))))
                return values[index]

            return MetricSnapshot(
                requests=self._counters["requests"],
                errors=self._counters["errors"],
                retrievals=self._counters["retrievals"],
                generations=self._counters["generations"],
                jobs_enqueued=self._counters["jobs_enqueued"],
                jobs_succeeded=self._counters["jobs_succeeded"],
                jobs_failed=self._counters["jobs_failed"],
                average_latency_ms=sum(values) / count if count else 0.0,
                p95_latency_ms=percentile(0.95),
            )

    def as_dict(self) -> dict:
        snapshot = self.snapshot()
        return {
            "requests": snapshot.requests,
            "errors": snapshot.errors,
            "retrievals": snapshot.retrievals,
            "generations": snapshot.generations,
            "jobs_enqueued": snapshot.jobs_enqueued,
            "jobs_succeeded": snapshot.jobs_succeeded,
            "jobs_failed": snapshot.jobs_failed,
            "average_latency_ms": round(snapshot.average_latency_ms, 2),
            "p95_latency_ms": round(snapshot.p95_latency_ms, 2),
        }
