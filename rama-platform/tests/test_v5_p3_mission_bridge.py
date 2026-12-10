"""Part-3 Wave-2 tests — V5 research mission <-> durable-job bridge.

Covers the narrow bridge added on top of WP-18 (``v5.research_missions``):

- ``ResearchMissionService.cancel`` propagates to the underlying Sydney
  jobs: the ``v5.research_mission_run`` job (idempotency-key lookup) AND
  the ``v4.research_run`` job resolved via ``run_id ->
  v4_research_runs.job_id``.
- ``v5.research_mission_run`` job-kind registration via the lazy
  ``_ensure_job_handler`` pattern (``register_handler`` patches
  ``jobs.handlers`` + live ``WorkerPool`` copies).
- Mission->job linkage is queryable (``job_link`` / ``get().job_link``)
  without any second store or new mission column.
- Mission completion still requires ``evidence_ready`` (TRANSITIONS and
  the 5-step shape are unchanged).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from rama_server.v5.research import (
    InvalidTransition,
    ResearchMissionRunner,
    ResearchMissionService,
    ResearchMissionStore,
    jobs as mjobs,
)
from rama_server.v5.research.service import (
    MISSION_JOB_KIND,
    mission_job_key,
)
from rama_server.v4.missions import _common as v4_common
from rama_server.v4.research.stages import STAGES
from rama_server.v4.research.store import ResearchRunStore


# ---------------------------------------------------------------------------
# fakes — JobStore/Job-shaped, SydneyJobRuntime-shaped
# ---------------------------------------------------------------------------
class _Job:
    def __init__(self, job_id, kind, payload=None, status="queued"):
        self.job_id = job_id
        self.kind = kind
        self.payload = dict(payload or {})
        self.status = status
        self.idempotency_key = None


class _FakeJobStore:
    def __init__(self):
        self.by_idem = {}
        self.jobs = {}
        self._n = 0

    def get_by_idempotency(self, key):
        return self.by_idem.get(key)

    def get(self, job_id):
        return self.jobs.get(job_id)


class _FakePool:
    def __init__(self):
        self.handlers = {}
        self._takes_ctx = {}
        self.started = False

    def start(self):
        self.started = True


class FakeJobs:
    """Minimal SydneyJobRuntime stand-in (enqueue/cancel/handlers/pool)."""

    def __init__(self, *, with_pool=True):
        self.store = _FakeJobStore()
        self.handlers = {}
        self.cancelled = []
        self.enqueued = []
        self.pool = _FakePool() if with_pool else None
        self._started = False

    def enqueue(self, kind, payload, idempotency_key=None, max_attempts=3):
        if idempotency_key and idempotency_key in self.store.by_idem:
            return self.store.by_idem[idempotency_key].__dict__
        self._n = getattr(self, "_n", 0) + 1
        job = _Job(f"job_{kind}_{self._n}", kind, payload)
        job.idempotency_key = idempotency_key
        self.store.jobs[job.job_id] = job
        if idempotency_key:
            self.store.by_idem[idempotency_key] = job
        self.enqueued.append(job)
        return {"job_id": job.job_id, "kind": kind, "status": job.status}

    def cancel(self, job_id):
        self.cancelled.append(str(job_id))
        job = self.store.jobs.get(str(job_id))
        if job is not None:
            job.status = "cancelled"
        return {"job_id": str(job_id), "status": "cancelled"}

    def start(self):
        """Mirror SydneyJobRuntime.start: WorkerPool copies handlers at
        construction and introspects ``(payload, ctx)`` signatures."""
        import inspect as _inspect
        self._started = True
        if self.pool is None:
            self.pool = _FakePool()
        self.pool.handlers.update(self.handlers)
        for kind, fn in self.handlers.items():
            try:
                params = list(
                    _inspect.signature(fn).parameters.values())
                self.pool._takes_ctx[kind] = any(
                    p.name == "ctx" for p in params)
            except (TypeError, ValueError):
                self.pool._takes_ctx[kind] = False
        self.pool.start()


def principal(user="u1", tenant="t1", admin=False, workspaces=()):
    return v4_common.Principal(
        tenant_id=tenant, user_id=user,
        workspace_ids=tuple(workspaces), is_admin=admin)


@pytest.fixture
def store(tmp_path):
    s = ResearchMissionStore(tmp_path / "v5_research.sqlite3")
    yield s
    s.close()


@pytest.fixture
def jobs():
    return FakeJobs()


def _service(store, jobs=None, run_store=None):
    return ResearchMissionService(store, run_store=run_store, jobs=jobs)


def _executor(data=None, *, fail=False):
    async def _exec(request, on_step):
        if fail:
            raise RuntimeError("engine exploded")
        stages = [{"name": n, "status": "completed", "artifacts": {}}
                  for n in STAGES]
        return dict(data or {
            "run_id": "run_test1", "status": "completed", "mode": "quick",
            "query": "q", "answer": "Answer with a claim [S1].",
            "citations": [{"marker": "S1", "title": "T",
                           "url": "https://example.com/x",
                           "provenance": "web"}],
            "stages": stages, "notes": [], "claims_registered": 0,
            "degraded": False, "error": None})
    return _exec


# ---------------------------------------------------------------------------
# cancel propagation
# ---------------------------------------------------------------------------
def test_cancel_propagates_to_mission_run_job(store, jobs):
    svc = _service(store, jobs=jobs)
    p = principal()
    m = svc.create(p, question="cancel me")
    mid = m["id"]

    # Simulate dispatch: the mission-run job exists under its idem key.
    out = mjobs.enqueue_mission(jobs, mid, p)
    assert out["kind"] == MISSION_JOB_KIND
    job = jobs.store.get_by_idempotency(mission_job_key(mid))
    assert job is not None and job.job_id == out["job_id"]

    done = svc.cancel(p, mid, note="user abort")
    assert done["status"] == "cancelled"
    assert jobs.cancelled == [out["job_id"]]
    assert job.status == "cancelled"


def test_cancel_propagates_to_v4_run_job_via_run_id(store, jobs, tmp_path):
    run_store = ResearchRunStore(tmp_path / "v4_research.sqlite3")
    run_store.create_run(mode="quick", query="q", request={},
                         run_id="run_v4_1")
    run_store.set_job_id("run_v4_1", "job_v4_research_1")
    svc = _service(store, jobs=jobs, run_store=run_store)
    p = principal()
    m = svc.create(p, question="linked run")
    # run_id is recorded by record_result in the real flow; set it directly
    # here to exercise the lookup on a still-cancellable (draft) mission.
    store.update_mission(m["id"], run_id="run_v4_1", bump_version=False)

    svc.cancel(p, m["id"])
    assert "job_v4_research_1" in jobs.cancelled
    run_store.close()


def test_cancel_propagates_to_both_jobs(store, jobs, tmp_path):
    run_store = ResearchRunStore(tmp_path / "v4_research.sqlite3")
    run_store.create_run(mode="quick", query="q", request={},
                         run_id="run_v4_2")
    run_store.set_job_id("run_v4_2", "job_v4_research_2")
    svc = _service(store, jobs=jobs, run_store=run_store)
    p = principal()
    m = svc.create(p, question="both links")
    mid = m["id"]
    mjob = mjobs.enqueue_mission(jobs, mid, p)
    store.update_mission(mid, run_id="run_v4_2", bump_version=False)

    svc.cancel(p, mid)
    assert set(jobs.cancelled) == {mjob["job_id"], "job_v4_research_2"}
    run_store.close()


def test_cancel_without_jobs_runtime_is_unchanged(store):
    """No bridge configured -> legacy row-only cancel still works."""
    svc = _service(store)
    p = principal()
    m = svc.create(p, question="plain cancel")
    done = svc.cancel(p, m["id"])
    assert done["status"] == "cancelled"
    assert done["job_link"]["mission_job_id"] is None


def test_cancel_failure_does_not_break_mission_cancel(store, jobs):
    class _ExplodingJobs(FakeJobs):
        def cancel(self, job_id):
            raise RuntimeError("store gone")

    bad = _ExplodingJobs()
    svc = _service(store, jobs=bad)
    p = principal()
    m = svc.create(p, question="resilient")
    mjobs.enqueue_mission(bad, m["id"], p)
    done = svc.cancel(p, m["id"])
    assert done["status"] == "cancelled"


def test_jobs_resolver_callable(store):
    """A zero-arg resolver lets the bridge find a late-built runtime."""
    holder = {"jobs": None}
    svc = _service(store, jobs=lambda: holder["jobs"])
    p = principal()
    m = svc.create(p, question="lazy runtime")
    mid = m["id"]
    # runtime appears after service construction
    holder["jobs"] = FakeJobs()
    mjobs.enqueue_mission(holder["jobs"], mid, p)
    svc.cancel(p, mid)
    assert holder["jobs"].cancelled, "resolver should reach the runtime"


# ---------------------------------------------------------------------------
# job kind registration (lazy _ensure_job_handler pattern)
# ---------------------------------------------------------------------------
def test_register_handler_patches_runtime_and_live_pool():
    jobs = FakeJobs(with_pool=True)
    handler = mjobs.make_handler(service=None, runner=object())
    assert handler.job_kind == MISSION_JOB_KIND
    mjobs.register_handler(jobs, handler)
    assert jobs.handlers[MISSION_JOB_KIND] is handler
    assert jobs.pool.handlers[MISSION_JOB_KIND] is handler
    assert jobs.pool._takes_ctx[MISSION_JOB_KIND] is True


def test_register_handler_starts_pool_when_missing():
    jobs = FakeJobs(with_pool=False)
    assert jobs.pool is None
    handler = mjobs.make_handler(service=None, runner=object())
    mjobs.register_handler(jobs, handler)
    assert jobs._started is True
    assert jobs.pool is not None
    assert jobs.pool.handlers[MISSION_JOB_KIND] is handler


def test_enqueue_mission_is_idempotent_per_mission():
    jobs = FakeJobs()
    p = principal()
    first = mjobs.enqueue_mission(jobs, "rm_abc", p)
    second = mjobs.enqueue_mission(jobs, "rm_abc", p)
    assert first["job_id"] == second["job_id"]
    other = mjobs.enqueue_mission(jobs, "rm_xyz", p)
    assert other["job_id"] != first["job_id"]


def test_handler_runs_runner_and_returns_mission_summary():
    class _Runner:
        async def run(self, principal, mission_id):
            assert mission_id == "rm_run1"
            assert principal.user_id == "u9"
            return {"status": "evidence_ready", "run_id": "run_9",
                    "id": mission_id}

    handler = mjobs.make_handler(service=None, runner=_Runner())
    payload = {"mission_id": "rm_run1",
               "principal": mjobs.principal_payload(principal("u9"))}
    out = handler(payload, ctx=None)
    assert out["job_kind"] == MISSION_JOB_KIND
    assert out["mission_id"] == "rm_run1"
    assert out["status"] == "evidence_ready"
    assert out["run_id"] == "run_9"


def test_handler_requires_mission_id():
    handler = mjobs.make_handler(service=None, runner=object())
    with pytest.raises(ValueError):
        handler({"principal": {}}, ctx=None)


def test_handler_honours_ctx_cancellation():
    class _Ctx:
        def __init__(self):
            self.cancelled = False

        def raise_if_cancelled(self):
            if self.cancelled:
                raise RuntimeError("job cancelled")

    class _Runner:
        async def run(self, principal, mission_id):
            return {"status": "completed"}

    handler = mjobs.make_handler(service=None, runner=_Runner())
    ctx = _Ctx()
    ctx.cancelled = True
    with pytest.raises(RuntimeError, match="cancelled"):
        handler({"mission_id": "rm_x", "principal": {}}, ctx=ctx)


# ---------------------------------------------------------------------------
# linkage query
# ---------------------------------------------------------------------------
def test_job_link_resolves_both_jobs(store, jobs, tmp_path):
    run_store = ResearchRunStore(tmp_path / "v4_research.sqlite3")
    run_store.create_run(mode="quick", query="q", request={},
                         run_id="run_v4_3")
    run_store.set_job_id("run_v4_3", "job_v4_research_3")
    svc = _service(store, jobs=jobs, run_store=run_store)
    p = principal()
    m = svc.create(p, question="linkage")
    mid = m["id"]
    mjob = mjobs.enqueue_mission(jobs, mid, p)
    store.update_mission(mid, run_id="run_v4_3", bump_version=False)

    link = svc.job_link(p, mid)
    assert link["mission_id"] == mid
    assert link["run_id"] == "run_v4_3"
    assert link["mission_job_id"] == mjob["job_id"]
    assert link["mission_job_kind"] == MISSION_JOB_KIND
    assert link["run_job_id"] == "job_v4_research_3"

    # also surfaced on get()
    assert svc.get(p, mid)["job_link"]["mission_job_id"] == mjob["job_id"]
    run_store.close()


def test_job_link_empty_when_unlinked(store):
    svc = _service(store)
    p = principal()
    m = svc.create(p, question="no links")
    link = svc.job_link(p, m["id"])
    assert link["run_id"] is None
    assert link["mission_job_id"] is None
    assert link["run_job_id"] is None


# ---------------------------------------------------------------------------
# mission completion checks (unchanged lifecycle)
# ---------------------------------------------------------------------------
def test_complete_requires_evidence_ready(store):
    svc = _service(store)
    p = principal()
    m = svc.create(p, question="q")
    # draft -> completed is not a legal TRANSITIONS edge (store ValueError;
    # terminal-state calls below raise the service-level InvalidTransition).
    with pytest.raises((InvalidTransition, ValueError)):
        svc.complete(p, m["id"])
    # draft -> planned -> running -> evidence_ready -> completed
    store.transition(m["id"], "planned")
    store.transition(m["id"], "running")
    store.transition(m["id"], "evidence_ready")
    done = svc.complete(p, m["id"])
    assert done["status"] == "completed"
    # terminal: no further transitions
    with pytest.raises(InvalidTransition):
        svc.cancel(p, m["id"])
    with pytest.raises(InvalidTransition):
        svc.complete(p, m["id"])


def test_runner_still_drives_five_steps_to_evidence_ready(store):
    """Regression: the bridge did not disturb the WP-18 runner path."""
    svc = _service(store, jobs=FakeJobs())
    p = principal()
    m = svc.create(p, question="five steps")
    runner = ResearchMissionRunner(svc, executor=_executor())
    done = asyncio.run(runner.run(p, m["id"]))
    assert done["status"] == "evidence_ready"
    assert done["run_id"] == "run_test1"
    assert [s["step"] for s in done["steps"]] == [
        "plan", "retrieve", "extract", "synthesize", "verify"]
    # run_id linkage is recorded and queryable
    assert done["job_link"]["run_id"] == "run_test1"
