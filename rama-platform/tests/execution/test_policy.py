"""Retry policy + execution limits."""
from __future__ import annotations

import pytest

from rama_server.v5.execution import (
    ExecutionLimits,
    FailureClass,
    RetryPolicy,
)


def test_backoff_is_bounded_exponential():
    policy = RetryPolicy(max_attempts=5, base_delay_seconds=1.0,
                         max_delay_seconds=10.0)
    assert policy.backoff(1) == 1.0
    assert policy.backoff(2) == 2.0
    assert policy.backoff(3) == 4.0
    assert policy.backoff(4) == 8.0
    assert policy.backoff(5) == 10.0   # capped
    assert policy.backoff(99) == 10.0  # stays capped


def test_backoff_respects_custom_multiplier():
    policy = RetryPolicy(base_delay_seconds=2.0, max_delay_seconds=100.0,
                         backoff_multiplier=3.0)
    assert policy.backoff(1) == 2.0
    assert policy.backoff(2) == 6.0
    assert policy.backoff(3) == 18.0


def test_should_retry_transient_idempotent_within_budget():
    policy = RetryPolicy(max_attempts=3)
    assert policy.should_retry(FailureClass.TRANSIENT, attempts_made=1,
                               idempotent=True)
    assert policy.should_retry("rate_limited", attempts_made=2,
                               idempotent=True)
    assert policy.should_retry("timeout", attempts_made=2,
                               idempotent=True)


def test_should_retry_refuses_non_retryable_classes():
    policy = RetryPolicy(max_attempts=3)
    for cls in (FailureClass.PERMANENT, FailureClass.CANCELLED,
                FailureClass.UNKNOWN):
        assert not policy.should_retry(cls, attempts_made=1, idempotent=True)


def test_should_retry_refuses_non_idempotent_task():
    policy = RetryPolicy(max_attempts=3)
    for cls in (FailureClass.TRANSIENT, FailureClass.RATE_LIMITED,
                FailureClass.TIMEOUT):
        assert not policy.should_retry(cls, attempts_made=1, idempotent=False)


def test_should_retry_refuses_when_attempts_exhausted():
    policy = RetryPolicy(max_attempts=3)
    assert policy.should_retry(FailureClass.TRANSIENT, attempts_made=3,
                               idempotent=True) is False
    assert policy.should_retry(FailureClass.TRANSIENT, attempts_made=99,
                               idempotent=True) is False


def test_should_retry_rejects_unknown_class_string():
    policy = RetryPolicy()
    assert not policy.should_retry("bogus", attempts_made=1, idempotent=True)


def test_retry_policy_validation():
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(base_delay_seconds=-1)
    with pytest.raises(ValueError):
        RetryPolicy(base_delay_seconds=10, max_delay_seconds=1)
    with pytest.raises(ValueError):
        RetryPolicy(backoff_multiplier=0.5)


def test_execution_limits_validation():
    with pytest.raises(ValueError):
        ExecutionLimits(max_tasks=-1)
    with pytest.raises(ValueError):
        ExecutionLimits(max_concurrency=-5)
    with pytest.raises(ValueError):
        ExecutionLimits(max_runtime_seconds=float("inf"))
    ExecutionLimits()  # all defaults fine


def test_effective_max_attempts():
    policy = RetryPolicy(max_attempts=4)
    assert ExecutionLimits().effective_max_attempts(policy) == 4
    assert ExecutionLimits(
        max_attempts_per_task=2).effective_max_attempts(policy) == 2
    assert ExecutionLimits(
        max_attempts_per_task=9).effective_max_attempts(policy) == 4


def test_validate_task_count():
    limits = ExecutionLimits(max_tasks=3)
    limits.validate_task_count(3)
    with pytest.raises(ValueError, match="max_tasks"):
        limits.validate_task_count(4)
    ExecutionLimits().validate_task_count(10_000)  # uncapped
