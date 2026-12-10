"""V5 compute API tests — ``/api/v5/compute/*`` HTTP surface.

Covers: flag gating (404 while ``v5.data_compute`` off), op catalog,
synchronous run → ComputeResult + provenance manifest, persisted-artifact
fetch via ``runs/{result_id}``, path-escape confinement, and auth.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rama_server.app import create_app
from rama_server.settings import load_settings

from conftest import register


def _settings(tmp_path: Path, enabled: bool, allowed: list[str] | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"data_compute_v1": enabled,
                  # v5.data_compute depends_on v5.resource_contracts —
                  # enable the dep or the flag resolves off (404).
                  "resource_contracts_v1": enabled,
                  "compute": {"allowed_roots": allowed or []}}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    return load_settings(tmp_path / "config.json", tmp_path)


def _client(tmp_path: Path, enabled: bool = True,
            allowed: list[str] | None = None) -> TestClient:
    app = create_app(_settings(tmp_path, enabled, allowed),
                     frontend_dist=tmp_path / "nodist")
    return TestClient(app)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def sales_csv(data_dir: Path) -> Path:
    p = data_dir / "sales.csv"
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["region", "units", "price"])
        w.writerows([["north", "10", "2.5"], ["north", "20", "2.5"],
                     ["south", "5", "4.0"], ["south", "15", "4.0"]])
    return p


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------- flag gating

def test_flag_off_404(tmp_path):
    with _client(tmp_path, enabled=False) as c:
        u = register(c, "compoff")
        assert u.req("GET", "/api/v5/compute/ops").status_code == 404
        assert u.req("POST", "/api/v5/compute/run",
                     json={"op": "describe",
                           "inputs": [{"uri": "/tmp/x.csv"}]}).status_code == 404
        assert u.req("GET", "/api/v5/compute/runs/cmp_x").status_code == 404


def test_unauthenticated_401(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        assert c.get("/api/v5/compute/ops").status_code == 401
        assert c.post("/api/v5/compute/run",
                      json={"op": "describe",
                            "inputs": [{"uri": "/tmp/x.csv"}]}).status_code == 401
        assert c.get("/api/v5/compute/runs/cmp_x").status_code == 401


# ------------------------------------------------------------------ catalog

def test_ops_catalog(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        u = register(c, "compops")
        r = u.req("GET", "/api/v5/compute/ops")
        assert r.status_code == 200, r.text
        body = r.json()
        names = {op["name"] for op in body["ops"]}
        assert names == {"describe", "aggregate", "correlate"}
        assert body["schema_version"] == "v5.compute/1"


# -------------------------------------------------------------------- run

def test_run_describe_returns_manifest(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "comprun")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe",
                        "inputs": [{"uri": str(sales_csv),
                                    "name": "sales"}]})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "succeeded"
        assert res["output"]["tables"][0]["rows"] == 4
        m = res["manifest"]
        assert m["job_id"] == res["job_id"]
        assert m["inputs"][0]["sha256"] == _sha(sales_csv)
        assert m["inputs"][0]["row_count"] == 4
        assert m["transformation_spec"]["op"] == "describe"
        assert m["code_hash"] == res["manifest"]["code_hash"]
        assert res["result_id"].startswith("cmp_")

        # artifact persisted + retrievable without re-execution
        rid = res["result_id"]
        r2 = u.req("GET", f"/api/v5/compute/runs/{rid}")
        assert r2.status_code == 200, r2.text
        assert r2.json()["result"]["result_id"] == rid

        # standalone manifest file exists on disk
        manifest_file = (tmp_path / "data" / "v5_compute"
                         / f"{rid}.manifest.json")
        assert manifest_file.is_file()


def test_run_aggregate(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "compagg")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "aggregate",
                        "inputs": [{"uri": str(sales_csv)}],
                        "args": {"group_by": ["region"],
                                 "metrics": {"units": ["sum", "mean"]}}})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "succeeded"
        groups = {g["key"]["region"]: g for g in res["output"]["groups"]}
        assert groups["north"]["metrics"]["units"]["sum"] == 30.0


def test_run_unknown_op_422(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "compbadop")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "exec_shell",
                        "inputs": [{"uri": str(sales_csv)}]})
        assert r.status_code == 422


def test_run_missing_input_fails_clean(tmp_path, data_dir):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "compmiss")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe",
                        "inputs": [{"uri": str(data_dir / "nope.csv")}]})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "failed"
        assert res["error"]["code"] == "INPUT_NOT_FOUND"
        # failure still carries an auditable manifest
        assert res["manifest"]["status"] == "failed"


# ------------------------------------------------------------ path policy

def test_path_escape_denied(tmp_path, data_dir):
    """Input outside allowed_roots → FAILED result with INPUT_UNSAFE —
    never a crash, never data."""
    outside = tmp_path / "outside.csv"
    outside.write_text("a,b\n1,2\n")
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "compesc")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe", "inputs": [{"uri": str(outside)}]})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "failed"
        assert res["error"]["code"] == "INPUT_UNSAFE"
        assert "outside" in res["error"]["detail"]


def test_remote_scheme_denied(tmp_path, data_dir):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        u = register(c, "compremote")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe",
                        "inputs": [{"uri": "https://evil.example/x.csv"}]})
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["status"] == "failed"
        assert res["error"]["code"] == "INPUT_UNSAFE"


def test_default_root_is_data_projects(tmp_path, sales_csv):
    """With no configured allowed_roots, only <data_root>/projects is
    readable — a CSV under data/projects works, tmp_path/data does not."""
    proj = tmp_path / "data" / "projects"
    proj.mkdir(parents=True)
    inside = proj / "t.csv"
    inside.write_text("a\n1\n")
    with _client(tmp_path, enabled=True) as c:  # no allowed_roots config
        u = register(c, "comproj")
        r = u.req("POST", "/api/v5/compute/run",
                  json={"op": "describe", "inputs": [{"uri": str(inside)}]})
        assert r.status_code == 200, r.text
        assert r.json()["result"]["status"] == "succeeded"
        # sales_csv lives outside data_root → denied
        r2 = u.req("POST", "/api/v5/compute/run",
                   json={"op": "describe",
                         "inputs": [{"uri": str(sales_csv)}]})
        assert r2.json()["result"]["error"]["code"] == "INPUT_UNSAFE"


def test_runs_unknown_id_404(tmp_path):
    with _client(tmp_path, enabled=True) as c:
        u = register(c, "comp404")
        r = u.req("GET", "/api/v5/compute/runs/cmp_nonexistent")
        assert r.status_code == 404
        # traversal-ish ids are sanitized by load_result → 404 not 500
        r2 = u.req("GET", "/api/v5/compute/runs/..%2Fetc")
        assert r2.status_code in (404, 422)
