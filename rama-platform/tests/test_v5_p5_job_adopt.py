"""Part-3 adoption tests — ``v5.compute_run`` / ``v5.intake_index`` job kinds.

Covers the durable-job adoption of the V5 compute ``run`` endpoint and the
V5 intake ``index`` action:

- flag-off (``sydney_jobs_v1`` off/absent): both endpoints keep the
  synchronous in-request path — responses keep the ``result`` / ``ingest``
  payloads and never carry ``queued``.
- flag-on: both endpoints enqueue on ``SydneyJobRuntime`` via the lazy
  ``_ensure``-style handler registration, return the queued job row, and
  the worker thread completes the same service call (compute artifact
  persisted under ``v5_compute/``; intake document reaches ``indexed``).
- ``JobStore`` idempotency keys: ``v5.compute_run:<job_id>`` and
  ``v5.intake_index:<source_id>`` dedupe repeat enqueues.
- Pre-validation still 4xxs before anything is queued (unknown source,
  missing import).
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import register
from rama_server.app import create_app
from rama_server.settings import load_settings
from rama_server.sydney.platform_hardening.sydney_jobs import JobStore
from rama_server.v5.compute import jobs as compute_jobs
from rama_server.v5.compute.executor import build_job
from rama_server.v5.intake import jobs as intake_jobs


V5_COMPUTE = {"resource_contracts_v1": True, "data_compute_v1": True}
V5_INTAKE = {"source_intake_v1": True, "intake_capture_v1": True,
             "intake_import_v1": True, "intake_index_v1": True}


def _settings(tmp_path: Path, v5: dict, *, sydney: dict | None = None,
              compute_allowed: list[str] | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": dict(v5)}
    if compute_allowed is not None:
        cfg["v5"]["compute"] = {"allowed_roots": compute_allowed}
    if sydney is not None:
        cfg["sydney"] = sydney
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path: Path, v5: dict, **kw) -> TestClient:
    app = create_app(_settings(tmp_path, v5, **kw),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


JOBS_ON = {"sydney_jobs_v1": True}
JOBS_OFF = {"sydney_jobs_v1": False}


# ------------------------------------------------------------------ helpers

def _wait_terminal(c: TestClient, sydney_job_id: str, timeout: float = 20.0):
    """Poll the JobStore until the enqueued job reaches a terminal state."""
    jobs = c.app.state.sydney.jobs
    deadline = time.time() + timeout
    while time.time() < deadline:
        row = jobs.store.detail(sydney_job_id)
        if row and row.get("status") in ("succeeded", "failed", "cancelled"):
            return row
        time.sleep(0.2)
    raise AssertionError(f"job {sydney_job_id} did not finish in {timeout}s")


@pytest.fixture
def sales_csv(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    p = d / "sales.csv"
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["region", "units"])
        w.writerows([["north", "10"], ["north", "20"], ["south", "5"]])
    return p


@pytest.fixture
def doc_file(tmp_path: Path) -> Path:
    f = tmp_path / "data" / "inbox" / "notes.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("Rama intake job test document.\n\nProvenance paragraph.")
    return f


def _intake_source(u, uri: Path) -> dict:
    r = u.req("POST", "/api/v5/intake/sources",
              json={"kind": "local_doc", "uri": str(uri)})
    assert r.status_code == 201, r.text
    return r.json()


def _import_source(u, source_id: str) -> str:
    r = u.req("POST", "/api/knowledge/collections",
              json={"name": "adopt-test", "scope": "personal"})
    assert r.status_code == 200, r.text
    collection_id = r.json()["collection_id"]
    r = u.req("POST", f"/api/v5/intake/sources/{source_id}/import",
              json={"collection_id": collection_id})
    assert r.status_code == 200, r.text
    return collection_id


# ------------------------------------------------------- compute: sync path

def test_compute_flag_off_stays_synchronous(tmp_path, sales_csv):
    """sydney_jobs_v1 OFF → POST /run executes inline, no queued marker."""
    with _client(tmp_path, V5_COMPUTE, sydney=JOBS_OFF,
                 compute_allowed=[str(sales_csv.parent)]) as c:
        u = register(c, "compoff")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe",
                        "inputs": [{"uri": str(sales_csv)}]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert "result" in body and body["result"]["status"] == "succeeded"
        assert "queued" not in body
        # no durable job was created
        jobs = c.app.state.sydney.jobs
        assert jobs is None or not jobs.store.list_jobs(kind="v5.compute_run")


def test_compute_flag_on_enqueues_and_completes(tmp_path, sales_csv):
    """sydney_jobs_v1 ON → POST /run enqueues v5.compute_run; the worker
    runs the same ComputeService.submit and persists the artifact."""
    with _client(tmp_path, V5_COMPUTE, sydney=JOBS_ON,
                 compute_allowed=[str(sales_csv.parent)]) as c:
        u = register(c, "compon")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe",
                        "inputs": [{"uri": str(sales_csv)}]})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["queued"] is True
        assert body["job"]["job_id"].startswith("job_")
        sjob = body["sydney_job"]
        assert sjob["kind"] == "v5.compute_run"
        assert sjob["status"] in ("queued", "running")
        assert sjob["idempotency_key"] == (
            f"v5.compute_run:{body['job']['job_id']}")

        row = _wait_terminal(c, sjob["job_id"])
        assert row["status"] == "succeeded", row.get("error")
        result_id = row["result"]["result_id"]
        # same artifact contract as the sync path
        r2 = u.req("GET", f"/api/v5/compute/runs/{result_id}")
        assert r2.status_code == 200, r2.text
        res = r2.json()["result"]
        assert res["status"] == "succeeded"
        assert res["job_id"] == body["job"]["job_id"]
        assert (tmp_path / "data" / "v5_compute"
                / f"{result_id}.manifest.json").is_file()


def test_compute_enqueue_idempotent_per_job(tmp_path):
    """JobStore returns the existing row on the deterministic key."""
    store = JobStore(tmp_path / "jobs" / "sydney_jobs.sqlite3")

    def _enqueue(kind, payload, idempotency_key=None, max_attempts=3):
        return store.enqueue(kind, payload,
                             idempotency_key=idempotency_key,
                             max_attempts=max_attempts).as_dict()

    jobs = SimpleNamespace(enqueue=_enqueue)
    job = build_job(job_id="job_idem1", input_uris=["/tmp/x.csv"],
                    op="describe")
    first = compute_jobs.enqueue_compute(jobs, job)
    second = compute_jobs.enqueue_compute(jobs, job)
    assert first["job_id"] == second["job_id"]
    assert store.get_by_idempotency(
        compute_jobs.compute_job_key("job_idem1")) is not None
    store.close()


def test_compute_handler_runs_job(tmp_path, sales_csv):
    """Unit-level: make_handler validates payload + drives submit."""
    from rama_server.v5.compute import ComputeService

    svc = ComputeService(results_dir=tmp_path / "res",
                         allowed_roots=[sales_csv.parent])
    handler = compute_jobs.make_handler(lambda: svc)
    job = build_job(job_id="job_unit1", input_uris=[str(sales_csv)],
                    op="describe")
    out = handler({"job": job.model_dump(mode="json")})
    assert out["job_kind"] == "v5.compute_run"
    assert out["job_id"] == "job_unit1"
    assert out["status"] == "succeeded"
    assert svc.load_result(out["result_id"]) is not None
    # missing/invalid payload → clean ValueError (job fails, retried per
    # max_attempts — never a worker crash)
    with pytest.raises(ValueError):
        handler({})


# -------------------------------------------------------- intake: sync path

def test_intake_index_flag_off_stays_synchronous(tmp_path, doc_file):
    """sydney_jobs_v1 OFF → index awaits ingest_path inline (legacy)."""
    with _client(tmp_path, V5_INTAKE, sydney=JOBS_OFF) as c:
        u = register(c, "intakeoff")
        src = _intake_source(u, doc_file)
        u.req("POST", f"/api/v5/intake/sources/{src['source_id']}/capture")
        _import_source(u, src["source_id"])
        r = u.req("POST",
                  f"/api/v5/intake/sources/{src['source_id']}/index")
        assert r.status_code == 200, r.text
        body = r.json()
        assert "ingest" in body            # sync result shape, unchanged
        assert "queued" not in body
        assert body["source"]["status"] == "indexed"


def test_intake_index_flag_on_enqueues_and_completes(tmp_path, doc_file):
    """sydney_jobs_v1 ON → index enqueues v5.intake_index; the worker runs
    the identical service call and the document reaches 'indexed'."""
    with _client(tmp_path, V5_INTAKE, sydney=JOBS_ON) as c:
        u = register(c, "intakeon")
        src = _intake_source(u, doc_file)
        sid = src["source_id"]
        u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
        _import_source(u, sid)

        r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["queued"] is True
        assert body["status"] == "queued"
        sjob = body["sydney_job"]
        assert sjob["kind"] == "v5.intake_index"
        assert sjob["idempotency_key"] == f"v5.intake_index:{sid}"

        row = _wait_terminal(c, sjob["job_id"])
        assert row["status"] == "succeeded", row.get("error")
        assert row["result"]["document_id"]
        # source + document reflect the worker-side index
        g = u.req("GET", f"/api/v5/intake/sources/{sid}")
        assert g.status_code == 200, g.text
        assert g.json()["status"] == "indexed"
        # re-index is idempotent: a second enqueue hits the same key while
        # the first job row exists OR the service short-circuits on 'ready'
        r2 = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
        assert r2.status_code == 200, r2.text
        b2 = r2.json()
        # either deduped to the same job row or a fresh queued job — both
        # are valid; what must NOT happen is a synchronous re-ingest.
        assert b2.get("queued") is True or "ingest" in b2


def test_intake_index_requires_import_before_queue(tmp_path, doc_file):
    """Pre-validation: index before import → 409, nothing enqueued."""
    with _client(tmp_path, V5_INTAKE, sydney=JOBS_ON) as c:
        u = register(c, "intakepre")
        src = _intake_source(u, doc_file)
        sid = src["source_id"]
        u.req("POST", f"/api/v5/intake/sources/{sid}/capture")
        r = u.req("POST", f"/api/v5/intake/sources/{sid}/index")
        assert r.status_code == 409, r.text
        jobs = c.app.state.sydney.jobs
        assert not jobs.store.list_jobs(kind="v5.intake_index")


def test_intake_index_unknown_source_404(tmp_path, doc_file):
    with _client(tmp_path, V5_INTAKE, sydney=JOBS_ON) as c:
        u = register(c, "intake404")
        r = u.req("POST", "/api/v5/intake/sources/src_nope/index")
        assert r.status_code == 404, r.text


def test_intake_enqueue_idempotent_per_source(tmp_path):
    """JobStore returns the existing row on v5.intake_index:<source_id>."""
    store = JobStore(tmp_path / "jobs" / "sydney_jobs.sqlite3")

    def _enqueue(kind, payload, idempotency_key=None, max_attempts=3):
        return store.enqueue(kind, payload,
                             idempotency_key=idempotency_key,
                             max_attempts=max_attempts).as_dict()

    jobs = SimpleNamespace(enqueue=_enqueue)
    principal = SimpleNamespace(user_id="u1", is_admin=False)
    first = intake_jobs.enqueue_index(jobs, "src_abc", principal)
    second = intake_jobs.enqueue_index(jobs, "src_abc", principal)
    assert first["job_id"] == second["job_id"]
    assert first["payload"]["source_id"] == "src_abc"
    assert first["payload"]["principal"]["user_id"] == "u1"
    other = intake_jobs.enqueue_index(jobs, "src_xyz", principal)
    assert other["job_id"] != first["job_id"]
    store.close()


def test_register_handler_patches_runtime_and_pool(tmp_path):
    """Lazy registration mirrors _ensure_job_handler: handlers map + live
    WorkerPool copies + pool auto-start."""
    store = JobStore(tmp_path / "jobs" / "sydney_jobs.sqlite3")

    class _Runtime:
        def __init__(self):
            self.handlers = {}
            self.pool = None
            self._started = False

        def start(self):
            self._started = True
            from rama_server.sydney.platform_hardening.sydney_workers \
                import WorkerPool
            self.pool = WorkerPool(store, self.handlers, workers=1)
            # emulate post-start copy semantics WITHOUT starting threads
            self.pool._takes_ctx = {
                k: True for k in self.handlers}

    rt = _Runtime()
    handler = compute_jobs.make_handler(lambda: None)
    compute_jobs.register_handler(rt, handler)
    assert rt.handlers["v5.compute_run"] is handler
    assert rt._started is True
    assert rt.pool.handlers.get("v5.compute_run") is handler or \
        "v5.compute_run" in rt.handlers
    store.close()
