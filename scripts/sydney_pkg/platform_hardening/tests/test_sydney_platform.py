import tempfile
import time
from pathlib import Path

from sydney_jobs import JobStore
from sydney_workers import WorkerPool
from sydney_health import HealthRegistry
from sydney_metrics import SydneyMetrics
from sydney_backup import create_manifest, verify_backup


def test_job_idempotency_and_completion():
    with tempfile.TemporaryDirectory() as directory:
        store = JobStore(Path(directory) / "jobs.sqlite3")
        first = store.enqueue("reindex", {"collection": "default"}, idempotency_key="reindex-default")
        second = store.enqueue("reindex", {"collection": "default"}, idempotency_key="reindex-default")
        assert first.job_id == second.job_id

        job = store.claim("worker")
        assert job is not None
        assert store.heartbeat(job.job_id)
        assert store.complete(job.job_id, {"chunks": 10})
        assert store.get(job.job_id).status == "succeeded"
        store.close()


def test_job_retry_then_failure():
    with tempfile.TemporaryDirectory() as directory:
        store = JobStore(Path(directory) / "jobs.sqlite3")
        job = store.enqueue("export", {"path": "x"}, max_attempts=2)
        claimed = store.claim("worker")
        assert store.fail(claimed.job_id, "temporary error")
        assert store.get(job.job_id).status == "queued"
        claimed = store.claim("worker")
        assert store.fail(claimed.job_id, "permanent error")
        assert store.get(job.job_id).status == "failed"
        store.close()


def test_worker_pool_executes_job():
    with tempfile.TemporaryDirectory() as directory:
        store = JobStore(Path(directory) / "jobs.sqlite3")
        store.enqueue("double", {"value": 4})
        pool = WorkerPool(store, {"double": lambda payload: {"result": payload["value"] * 2}}, workers=1)
        pool.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            jobs = store.list_jobs()
            if jobs and jobs[0].status == "succeeded":
                break
            time.sleep(0.05)
        pool.stop()
        assert store.list_jobs()[0].status == "succeeded"
        store.close()


def test_health_registry():
    registry = HealthRegistry()
    registry.register("database", lambda: {"ok": True})
    registry.register("daemon", lambda: (_ for _ in ()).throw(RuntimeError("offline")))
    snapshot = registry.snapshot()
    assert snapshot["status"] == "degraded"
    assert snapshot["checks"]["database"]["ok"] is True
    assert snapshot["checks"]["daemon"]["ok"] is False


def test_metrics_and_backup():
    metrics = SydneyMetrics()
    metrics.observe_request(100)
    metrics.observe_request(200)
    metrics.increment("retrievals", 2)
    snapshot = metrics.as_dict()
    assert snapshot["requests"] == 2
    assert snapshot["retrievals"] == 2

    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "data.txt"
        source.write_text("hello", encoding="utf-8")
        manifest = create_manifest([source], Path(directory) / "manifest.json")
        assert manifest["files"][0]["sha256"]
        report = verify_backup(Path(directory) / "manifest.json", directory)
        assert report["ok"] is True
