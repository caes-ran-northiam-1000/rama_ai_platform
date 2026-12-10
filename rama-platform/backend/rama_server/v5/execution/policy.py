"""Retry policy + execution limits for V5 task execution — pure, no I/O.

:class:`RetryPolicy` decides whether a failed task attempt may be retried.
The safety rule is strict: only ``transient`` / ``rate_limited`` / ``timeout``
failures are retryable, and only when the task is marked idempotent —
re-running a non-idempotent task after an ambiguous failure can duplicate
side effects. Backoff is bounded exponential (deterministic; callers may add
their own jitter at the scheduling layer).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any

SCHEMA_VERSION = "v5.policy/1"

RETRYABLE_CLASSES: frozenset["FailureClass"] = frozenset({
    "transient", "rate_limited", "timeout"})


class FailureClass(str, Enum):
    """Normalized failure taxonomy for task execution."""
    TRANSIENT = "transient"          # retryable: connection reset, 5xx, etc.
    RATE_LIMITED = "rate_limited"    # retryable: provider throttling
    TIMEOUT = "timeout"              # retryable: attempt timed out
    PERMANENT = "permanent"          # not retryable: bad input, 4xx
    CANCELLED = "cancelled"          # not retryable: operator/system cancel
    UNKNOWN = "unknown"              # not retryable: unclassified failure


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded exponential backoff retry policy.

    ``max_attempts`` counts TOTAL attempts including the first (so
    ``max_attempts=3`` allows 2 retries). ``base_delay_seconds`` is the delay
    before retry 1; each subsequent retry doubles it up to
    ``max_delay_seconds``.
    """
    max_attempts: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 60.0
    backoff_multiplier: float = 2.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be >= base_delay_seconds")
        if self.backoff_multiplier < 1.0:
            raise ValueError("backoff_multiplier must be >= 1.0")

    @property
    def max_retries(self) -> int:
        return self.max_attempts - 1

    def backoff(self, attempt: int) -> float:
        """Delay before the retry following ``attempt`` (1-based failed attempt).

        ``backoff(1) == base_delay_seconds``; each later attempt doubles the
        delay, capped at ``max_delay_seconds``. ``attempt < 1`` returns the
        base delay.
        """
        if attempt < 1:
            attempt = 1
        delay = self.base_delay_seconds * (self.backoff_multiplier ** (attempt - 1))
        return float(min(self.max_delay_seconds, delay))

    def should_retry(self, failure_class: FailureClass | str,
                     attempts_made: int, *, idempotent: bool) -> bool:
        """True iff another attempt is allowed.

        Requires ALL of: failure class is retryable (transient /
        rate_limited / timeout), the task is idempotent, and
        ``attempts_made < max_attempts``.
        """
        try:
            cls = FailureClass(failure_class)
        except ValueError:
            return False
        if cls not in RETRYABLE_CLASSES:
            return False
        if not idempotent:
            return False
        return attempts_made < self.max_attempts

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "max_attempts": self.max_attempts,
            "base_delay_seconds": self.base_delay_seconds,
            "max_delay_seconds": self.max_delay_seconds,
            "backoff_multiplier": self.backoff_multiplier,
        }


@dataclass(frozen=True)
class ExecutionLimits:
    """Hard caps a dispatcher/runner must enforce for one mission.

    All fields are upper bounds; ``0`` disables the corresponding limit.
    """
    max_tasks: int = 0
    max_concurrency: int = 0
    max_runtime_seconds: float = 0.0
    max_attempts_per_task: int = 0
    max_payload_bytes: int = 0

    def __post_init__(self) -> None:
        for name in ("max_tasks", "max_concurrency",
                     "max_runtime_seconds", "max_attempts_per_task",
                     "max_payload_bytes"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be >= 0")
        if not math.isfinite(self.max_runtime_seconds):
            raise ValueError("max_runtime_seconds must be finite")

    def effective_max_attempts(self, policy: RetryPolicy) -> int:
        """``min`` of the mission cap and the per-task policy cap."""
        if self.max_attempts_per_task <= 0:
            return policy.max_attempts
        return min(policy.max_attempts, self.max_attempts_per_task)

    def validate_task_count(self, count: int) -> None:
        if self.max_tasks > 0 and count > self.max_tasks:
            raise ValueError(
                f"task count {count} exceeds max_tasks {self.max_tasks}")
