"""SydneyJobAdapter — JobRuntimePort over a real JobStore (tmp sqlite)."""
from __future__ import annotations

import pytest

from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.v5.execution.coordinator import (
    JobRuntimePort,
    MissionContext,
    TaskSubmission,
)
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.job_adapter import (
    DEFAULT_JOB_KIND,
    IDEMPOTENCY_PREFIX,
    IdempotencyCollisionError,
    SydneyJobAdapter,
)


@pytest.fixture
def store(tmp_path):
    s = JobStore(tmp_path / "jobs.sqlite3")
    yield s
    s.close()


@pytest.fixture
def adapter(store):
    return SydneyJobAdapter(store)


def _submission(task_id="extract", *, scope="tenant:a", mission_id="m1",
                run_id="r1", kind="extract", idempotent=True,
                max_attempts=3, fingerprint=None, payload=None) -> TaskSubmission:
    node = TaskNode(id=task_id, kind=kind, payload=payload or {"q": "x"},
                    dependencies=("ingest",), idempotent=idempotent)
    fp = fingerprint or f"sha256:{task_id}-{scope}-{mission_id}"
    return TaskSubmission(
        node=node, mission_id=mission_id, run_id=run_id, scope=scope,
        fingerprint=fp, idempotent=idempotent, max_attempts=max_attempts)


def _real_submission(scope="tenant:a", mission_id="m1", run_id="r1",
                     task_id="extract") -> TaskSubmission:
    """Fingerprint produced by MissionContext.fingerprint_for (scope-bound)."""
    ctx = MissionContext(mission_id=mission_id, run_id=run_id, scope=scope)
    node = TaskNode(id=task_id, kind="extract", payload={"q": "x"},
                    dependencies=("ingest",))
    return TaskSubmission(
        node=node, mission_id=mission_id, run_id=run_id, scope=scope,
        fingerprint=ctx.fingerprint_for(node), idempotent=True,
        max_attempts=3)


def test_adapter_satisfies_port_protocol(adapter):
    assert isinstance(adapter, JobRuntimePort)


def test_submit_enqueues_queued_job_with_namespaced_key(adapter, store):
    job_id = adapter.submit(_submission())
    job = store.get(job_id)
    assert job is not None and job.status == "queued"
    assert job.kind == DEFAULT_JOB_KIND == "v5.task"
    assert job.max_attempts == 3
    # namespaced + scope-bound idempotency key (audit gap #8)
    assert job.idempotency_key is not None
    assert job.idempotency_key.startswith(IDEMPOTENCY_PREFIX)
    assert "tenant:a" in job.idempotency_key
    assert "sha256:" in job.idempotency_key
    # payload carries everything a worker needs to rehydrate
    p = job.payload
    assert p["schema"] == "v5.job_payload/1"
    assert p["task_id"] == "extract" and p["task_kind"] == "extract"
    assert p["mission_id"] == "m1" and p["run_id"] == "r1"
    assert p["scope"] == "tenant:a"
    assert p["dependencies"] == ["ingest"]
    assert p["task_payload"] == {"q": "x"}


def test_submit_dedup_returns_existing_job(adapter, store):
    sub = _real_submission()
    first = adapter.submit(sub)
    second = adapter.submit(sub)
    assert first == second
    assert len(store.list_jobs()) == 1


def test_same_fingerprint_different_scope_does_not_dedup(adapter, store):
    # identical task payloads under different scopes get different
    # fingerprints -> different jobs, different keys
    a = adapter.submit(_real_submission(scope="tenant:a"))
    b = adapter.submit(_real_submission(scope="tenant:b"))
    assert a != b
    keys = {j.idempotency_key for j in store.list_jobs()}
    assert len(keys) == 2
    assert any("tenant:a" in k for k in keys)
    assert any("tenant:b" in k for k in keys)


def test_different_tasks_same_mission_do_not_dedup(adapter, store):
    a = adapter.submit(_real_submission(task_id="extract"))
    b = adapter.submit(_real_submission(task_id="synthesize"))
    assert a != b and len(store.list_jobs()) == 2


def test_non_idempotent_submission_is_never_deduped(adapter, store):
    sub = _submission(idempotent=False)
    first = adapter.submit(sub)
    second = adapter.submit(sub)
    assert first != second
    assert len(store.list_jobs()) == 2
    # each got its own nonce-suffixed key
    keys = [j.idempotency_key for j in store.list_jobs()]
    assert all(":nonce:" in k for k in keys)


def test_idempotency_collision_raises(adapter, store):
    """A foreign job squatting on our key must not be silently returned."""
    sub = _submission()
    key = f"{IDEMPOTENCY_PREFIX}{sub.scope}:{sub.mission_id}:" \
          f"{sub.run_id}:{sub.node.id}:{sub.fingerprint}"
    # Simulate a cross-kind collision: same key, different kind+payload.
    store.enqueue("v4.research_run", {"unrelated": True},
                  idempotency_key=key)
    with pytest.raises(IdempotencyCollisionError):
        adapter.submit(sub)


def test_status_lifecycle_and_normalization(adapter, store):
    job_id = adapter.submit(_submission())

    st = adapter.status(job_id)
    assert st["status"] == "queued" and st["state"] == "queued"
    assert st["terminal"] is False and st["cancelable"] is True
    assert st["task_id"] == "extract" and st["scope"] == "tenant:a"
    assert st["fingerprint"] == _submission().fingerprint

    # claim -> running, then complete -> succeeded
    claimed = store.claim("test-worker", lease_seconds=60)
    assert claimed is not None and claimed.job_id == job_id
    st = adapter.status(job_id)
    assert st["status"] == "running" and st["attempts"] == 1
    assert st["cancelable"] is True and st["terminal"] is False

    store.complete(job_id, result={"answer": 42})
    st = adapter.status(job_id)
    assert st["status"] == "succeeded" and st["state"] == "succeeded"
    assert st["terminal"] is True and st["cancelable"] is False
    assert st["result"] == {"answer": 42}


def test_status_unknown_job_raises_keyerror(adapter):
    with pytest.raises(KeyError):
        adapter.status("no-such-job")
    assert adapter.get("no-such-job") is None


def test_cancel_queued_job(adapter, store):
    job_id = adapter.submit(_submission())
    assert adapter.cancel(job_id) is True
    job = store.get(job_id)
    assert job.status == "cancelled"
    st = adapter.status(job_id)
    assert st["terminal"] is True and st["cancelable"] is False
    # JobStore.cancel is idempotent on 'cancelled' (returns the row, no
    # error) -> still reports accepted; only succeeded/failed raise.
    assert adapter.cancel(job_id) is True


def test_cancel_running_job_is_cooperative(adapter, store):
    job_id = adapter.submit(_submission())
    store.claim("test-worker", lease_seconds=60)
    assert adapter.cancel(job_id) is True
    job = store.get(job_id)
    # still running; flag set for the worker to observe
    assert job.status == "running" and job.cancel_requested is True
    assert store.is_cancel_requested(job_id) is True
    # worker-side transition
    assert store.mark_cancelled(job_id) is True
    assert adapter.status(job_id)["status"] == "cancelled"


def test_cancel_unknown_and_terminal_return_false(adapter, store):
    assert adapter.cancel("missing") is False
    job_id = adapter.submit(_submission())
    store.claim("w", lease_seconds=60)
    store.complete(job_id)
    assert adapter.cancel(job_id) is False  # terminal -> ValueError -> False


def test_list_jobs_filters(adapter, store):
    a = adapter.submit(_submission(task_id="t1"))
    b = adapter.submit(_submission(task_id="t2"))
    store.cancel(a)
    # a second adapter with a different kind writes foreign rows
    other = SydneyJobAdapter(store, job_kind="v5.other")
    other_id = other.submit(_submission(task_id="t3"))

    all_rows = adapter.list_jobs()
    assert {r["job_id"] for r in all_rows} == {a, b, other_id}
    # kind filter isolates the v5.task surface
    v5 = adapter.list_jobs(kind=DEFAULT_JOB_KIND)
    assert {r["job_id"] for r in v5} == {a, b}
    assert all(r["task_id"] in {"t1", "t2"} for r in v5)
    # status filter
    queued = adapter.list_jobs(status="queued", kind=DEFAULT_JOB_KIND)
    assert [r["job_id"] for r in queued] == [b]
    cancelled = adapter.list_jobs(status="cancelled", kind=DEFAULT_JOB_KIND)
    assert [r["job_id"] for r in cancelled] == [a]
    assert cancelled[0]["terminal"] is True


def test_max_attempts_and_priority_flow_through(adapter, store):
    sub = _submission(max_attempts=7)
    job_id = adapter.submit(sub)
    job = store.get(job_id)
    assert job.max_attempts == 7
    # fail() requeues until attempts exhausted
    store.claim("w", lease_seconds=60)
    store.fail(job_id, "boom")
    job = store.get(job_id)
    assert job.status == "queued" and job.attempts == 1
