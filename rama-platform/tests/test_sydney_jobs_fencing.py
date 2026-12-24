"""Sydney job fencing — claim tokens, lease heartbeats, stale-worker rejection.

Covers WP-09:
- ``claim`` mints a per-claim fencing token stored on the job row.
- ``heartbeat``/``complete``/``fail``/``mark_cancelled`` reject a mismatched
  token (stale worker whose lease was reclaimed) while ``None`` keeps the
  legacy behaviour for pre-fencing callers/rows.
- ``WorkerPool`` renews the lease every ``lease_seconds / 3`` while a handler
  runs, so jobs longer than ``lease_seconds`` are not reclaimed mid-flight.
"""
from __future__ import annotations

import time

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.sydney.platform_hardening.sydney_workers import WorkerPool


def _wait_status(store: JobStore, job_id: str, want: set[str],
                 timeout: float = 15.0):
    deadline = time.time() + timeout
    job = store.get(job_id)
    while time.time() < deadline:
        job = store.get(job_id)
        if job is not None and job.status in want:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached {want}: {job}")


def _lease_until(store: JobStore, job_id: str) -> float | None:
    with store._lock:  # noqa: SLF001 - test introspection
        row = store._connection.execute(  # noqa: SLF001
            "SELECT lease_until FROM sydney_jobs WHERE job_id=?",
            (job_id,)).fetchone()
    return row["lease_until"] if row else None


def _set_claim_token(store: JobStore, job_id: str, token: str | None) -> None:
    """Force a row into the legacy (pre-fencing) ``claim_token IS NULL``
    state, simulating a job claimed before token deployment."""
    with store._lock:  # noqa: SLF001
        store._connection.execute(  # noqa: SLF001
            "UPDATE sydney_jobs SET claim_token=? WHERE job_id=?",
            (token, job_id))
        store._connection.commit()


# ---- claim tokens / stale-worker fencing ------------------------------------

def test_claim_mints_unique_fencing_tokens(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = store.enqueue("k", {})
    first = store.claim("w1", lease_seconds=300)
    assert first is not None and first.job_id == job.job_id
    assert first.claim_token
    # lease still valid -> no second claim
    assert store.claim("w2", lease_seconds=300) is None
    # expire the lease, reclaim -> a NEW token replaces the old one
    with store._lock:  # noqa: SLF001
        store._connection.execute(  # noqa: SLF001
            "UPDATE sydney_jobs SET lease_until=? WHERE job_id=?",
            (time.time() - 1, job.job_id))
        store._connection.commit()
    second = store.claim("w2", lease_seconds=300)
    assert second is not None
    assert second.claim_token and second.claim_token != first.claim_token
    store.close()


def test_stale_worker_complete_and_fail_rejected_after_reclaim(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = store.enqueue("k", {})
    stale = store.claim("w-stale", lease_seconds=0)  # lease expires at once
    assert stale is not None and stale.claim_token
    time.sleep(0.01)
    fresh = store.claim("w-fresh", lease_seconds=300)
    assert fresh is not None and fresh.claim_token != stale.claim_token

    # the stale worker's token no longer matches -> every mutation is fenced
    assert store.heartbeat(job.job_id, 300,
                           claim_token=stale.claim_token) is False
    assert store.complete(job.job_id, {"stale": True},
                          claim_token=stale.claim_token) is False
    assert store.fail(job.job_id, "stale boom",
                      claim_token=stale.claim_token) is False
    assert store.mark_cancelled(job.job_id,
                                claim_token=stale.claim_token) is False
    # job is still running under the fresh claim, untouched by the stale one
    current = store.get(job.job_id)
    assert current.status == "running"
    assert current.attempts == 2

    # the rightful owner can still finish it
    assert store.complete(job.job_id, {"ok": True},
                          claim_token=fresh.claim_token) is True
    done = store.get(job.job_id)
    assert done.status == "succeeded"
    assert done.claim_token is None  # token cleared on terminal transition
    store.close()


def test_heartbeat_renews_lease_and_wrong_token_rejected(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = store.enqueue("k", {})
    claimed = store.claim("w", lease_seconds=60)
    assert claimed is not None
    before = _lease_until(store, job.job_id)
    assert before is not None

    time.sleep(0.02)
    # wrong token: rejected, lease untouched
    assert store.heartbeat(job.job_id, 120, claim_token="bogus") is False
    assert _lease_until(store, job.job_id) == before
    # matching token: lease extended
    assert store.heartbeat(job.job_id, 120,
                           claim_token=claimed.claim_token) is True
    after = _lease_until(store, job.job_id)
    assert after is not None and after > before
    store.close()


def test_legacy_null_claim_token_keeps_old_behaviour(tmp_path):
    """Rows claimed before fencing deployment (claim_token NULL) and callers
    that pass no token keep the pre-fencing semantics."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    job = store.enqueue("k", {})
    claimed = store.claim("w", lease_seconds=300)
    assert claimed is not None
    _set_claim_token(store, job.job_id, None)  # simulate pre-deploy claim

    # token-less callers still work on legacy rows
    assert store.heartbeat(job.job_id) is True
    assert store.complete(job.job_id, {"legacy": True}) is True
    assert store.get(job.job_id).status == "succeeded"

    # ...and token-less callers also still work on NEW rows (opt-in fence):
    # fencing only binds callers that actually present a token.
    job2 = store.enqueue("k2", {})
    claimed2 = store.claim("w", lease_seconds=300)
    assert claimed2 is not None and claimed2.claim_token
    assert store.complete(job2.job_id, {}) is True
    store.close()


# ---- WorkerPool heartbeat -----------------------------------------------------

def test_worker_pool_heartbeats_long_job_not_reclaimed(tmp_path):
    """A handler running longer than lease_seconds keeps its lease via the
    pool's heartbeat thread: with 2 workers polling, the job is never
    reclaimed mid-run (attempts stays 1, handler runs exactly once)."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    executions: list[int] = []

    def slow(payload):
        time.sleep(2.0)  # >> lease_seconds=1 -> would be reclaimed unfenced
        executions.append(1)
        return {"ran": True}

    pool = WorkerPool(store, {"slow": slow}, workers=2,
                      poll_interval=0.05, lease_seconds=1)
    pool.start()
    try:
        job = store.enqueue("slow", {})
        final = _wait_status(store, job.job_id, {"succeeded", "failed",
                                                 "cancelled"}, timeout=20)
        assert final.status == "succeeded", final
        assert final.attempts == 1, final  # never reclaimed/re-run
        assert len(executions) == 1
    finally:
        pool.stop()
        store.close()


def test_worker_pool_passes_fencing_token_to_terminal_writes(tmp_path):
    """Pool-driven complete/fail carry the claim token: simulate a stolen
    lease mid-run and verify the pool's own complete is fenced out."""
    store = JobStore(tmp_path / "jobs.sqlite3")
    gate = __import__("threading").Event()

    def hang(payload):
        gate.wait(10)
        return {}

    pool = WorkerPool(store, {"hang": hang}, workers=1,
                      poll_interval=0.05, lease_seconds=300)
    pool.start()
    try:
        job = store.enqueue("hang", {})
        running = _wait_status(store, job.job_id, {"running"})
        assert running.claim_token
        # steal the lease: expire + reclaim as another worker would
        with store._lock:  # noqa: SLF001
            store._connection.execute(  # noqa: SLF001
                "UPDATE sydney_jobs SET lease_until=? WHERE job_id=?",
                (time.time() - 1, job.job_id))
            store._connection.commit()
        thief = store.claim("thief", lease_seconds=300)
        assert thief is not None and thief.claim_token
        assert thief.claim_token != running.claim_token
        assert store.get(job.job_id).claim_token == thief.claim_token
        # release the handler; the pool's complete() must be rejected as stale
        gate.set()
        time.sleep(0.3)
        current = store.get(job.job_id)
        assert current.status == "running"  # NOT succeeded by stale worker
        assert current.claim_token == thief.claim_token
        # cleanup: finish as the rightful owner
        assert store.complete(job.job_id, {},
                              claim_token=thief.claim_token) is True
    finally:
        gate.set()
        pool.stop()
        store.close()


def test_tokened_terminal_write_rejects_legacy_null_claim_token_row(tmp_path):
    store = JobStore(tmp_path / "jobs.sqlite3")
    try:
        queued = store.enqueue("task", {})
        claim = store.claim("worker", lease_seconds=300)
        assert claim is not None and claim.claim_token

        # Simulate a legacy/tokenless row while the original worker still has
        # a non-null claim token. A token-aware write must fail closed.
        with store._lock:
            store._connection.execute(
                "UPDATE sydney_jobs SET claim_token=NULL WHERE job_id=?",
                (queued.job_id,),
            )
            store._connection.commit()

        assert store.complete(
            queued.job_id, {"stale": True}, claim_token=claim.claim_token,
        ) is False
        assert store.get(queued.job_id).status == "running"

        # A caller explicitly using the legacy no-token API remains compatible.
        assert store.complete(queued.job_id, {"legacy": True}) is True
        assert store.get(queued.job_id).status == "succeeded"
    finally:
        store.close()
