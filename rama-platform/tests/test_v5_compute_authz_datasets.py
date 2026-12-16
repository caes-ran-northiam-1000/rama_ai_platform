"""V5 compute authz + dataset registry tests (Extra Prompt 04).

Covers:
- result owner-scoping: ``runs/{result_id}`` is 404 for non-owners,
  200 for the owner (and admin bypass), legacy null-owner artifacts
  keep capability-token behavior;
- dataset registry: upload + local-path registration, owner-scoped
  list/describe (404 for foreign ids), ``rama://dataset/<id>`` use in
  ``/run`` (foreign use → FAILED ``DATASET_NOT_FOUND``);
- hash pinning: ``expected_sha256`` verified for dataset inputs;
- caps: ``io.MAX_*`` loader limits enforced at registration (byte cap
  via oversized upload path simulated by monkeypatched constants, row
  cap via ``MAX_ROWS``);
- flag gating: dataset endpoints 404 while ``v5.data_compute`` is off.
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
from rama_server.v5.compute import io as cio

from conftest import register


def _settings(tmp_path: Path, enabled: bool = True,
              allowed: list[str] | None = None):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"data_compute_v1": enabled,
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


def _run_describe(u, uri: str, **extra):
    body = {"op": "describe", "inputs": [{"uri": uri, **extra}]}
    return u.req("POST", "/api/v5/compute/run", json=body)


# ------------------------------------------------------- result authz

def test_result_fetch_is_owner_scoped(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compalice")
        bob = register(c, "compbob")

        r = _run_describe(alice, str(sales_csv))
        assert r.status_code == 200, r.text
        rid = r.json()["result"]["result_id"]

        # owner fetches; foreign principal gets 404 (no existence leak)
        assert alice.req("GET", f"/api/v5/compute/runs/{rid}") \
            .status_code == 200
        assert bob.req("GET", f"/api/v5/compute/runs/{rid}") \
            .status_code == 404
        # unknown id still 404 for everyone
        assert bob.req("GET", "/api/v5/compute/runs/cmp_nope") \
            .status_code == 404


def test_result_owner_id_stamped_on_artifact(tmp_path, data_dir,
                                             sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compstamp")
        r = _run_describe(alice, str(sales_csv))
        res = r.json()["result"]
        assert res["owner_id"] == alice.data["user_id"]
        # durable artifact on disk carries the same owner stamp
        artifact = (tmp_path / "data" / "v5_compute"
                    / f"{res['result_id']}.json")
        assert artifact.is_file()
        assert json.loads(artifact.read_text())["owner_id"] \
            == alice.data["user_id"]


def test_legacy_null_owner_artifact_still_fetchable(tmp_path, data_dir):
    """Artifacts persisted before owner stamping (owner_id null) keep the
    legacy capability-token posture — documented, not a regression."""
    from rama_server.v5.compute.executor import ComputeService
    from rama_server.v5.compute import build_job

    results = tmp_path / "data" / "v5_compute"
    svc = ComputeService(results_dir=results, allowed_roots=[data_dir])
    src = data_dir / "t.csv"
    src.write_text("a\n1\n")
    res = svc.submit(build_job("jlegacy", [str(src)], "describe",
                               owner_id=None))
    assert res.owner_id is None

    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        bob = register(c, "complegacy")
        # service wrote into the same results_dir the app uses
        r = bob.req("GET", f"/api/v5/compute/runs/{res.result_id}")
        assert r.status_code == 200, r.text


# ------------------------------------------------------ dataset registry

def _upload(u, path: Path, name: str | None = None):
    return u.req("POST", "/api/v5/compute/datasets",
                 files={"file": (path.name, path.read_bytes(),
                                 "text/csv")},
                 data={"name": name} if name else {})


def test_dataset_register_use_describe(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compds")

        # register via multipart upload
        r = _upload(alice, sales_csv, name="sales")
        assert r.status_code == 201, r.text
        ds = r.json()["dataset"]
        assert ds["dataset_id"].startswith("ds_")
        assert ds["owner_id"] == alice.data["user_id"]
        assert ds["sha256"] == _sha(sales_csv)
        assert ds["version"] == _sha(sales_csv)   # version == content hash
        assert ds["row_count"] == 4
        assert ds["name"] == "sales"

        # describe (owner)
        r2 = alice.req("GET", f"/api/v5/compute/datasets/{ds['dataset_id']}")
        assert r2.status_code == 200
        assert r2.json()["dataset"]["sha256"] == _sha(sales_csv)

        # list contains it
        r3 = alice.req("GET", "/api/v5/compute/datasets")
        assert [d["dataset_id"] for d in r3.json()["datasets"]] \
            == [ds["dataset_id"]]

        # use as compute input via rama:// URN
        urn = f"rama://dataset/{ds['dataset_id']}"
        r4 = _run_describe(alice, urn)
        assert r4.status_code == 200, r4.text
        res = r4.json()["result"]
        assert res["status"] == "succeeded", res.get("error")
        inp = res["manifest"]["inputs"][0]
        assert inp["uri"] == urn
        assert inp["sha256"] == _sha(sales_csv)
        assert inp["dataset_id"] == ds["dataset_id"]
        assert inp["row_count"] == 4


def test_dataset_preview_is_bounded_owner_scoped_and_validates_columns(
        tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True, allowed=[str(data_dir)]) as c:
        alice = register(c, "comppreview")
        bob = register(c, "comppreviewforeign")
        record = _upload(alice, sales_csv, name="sales").json()["dataset"]
        dataset_id = record["dataset_id"]

        response = alice.req(
            "GET", f"/api/v5/compute/datasets/{dataset_id}/preview?limit=2")

        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview["row_count"] == 4
        assert preview["sample_limit"] == 2
        assert preview["truncated"] is True
        assert preview["columns"] == [
            {"name": "region", "type": "text", "non_empty": 4, "empty": 0},
            {"name": "units", "type": "number", "non_empty": 4, "empty": 0},
            {"name": "price", "type": "number", "non_empty": 4, "empty": 0},
        ]
        assert len(preview["rows"]) == 2
        assert bob.req(
            "GET", f"/api/v5/compute/datasets/{dataset_id}/preview").status_code == 404
        assert alice.req(
            "GET", f"/api/v5/compute/datasets/{dataset_id}/preview?limit=0").status_code == 422


def test_dataset_register_local_path(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "complocal")
        r = alice.req("POST", "/api/v5/compute/datasets/local",
                      json={"name": "local-sales", "path": str(sales_csv)})
        assert r.status_code == 201, r.text
        ds = r.json()["dataset"]
        assert ds["sha256"] == _sha(sales_csv)

        # path outside allowed_roots → 400
        outside = tmp_path / "outside.csv"
        outside.write_text("a\n1\n")
        r2 = alice.req("POST", "/api/v5/compute/datasets/local",
                       json={"path": str(outside)})
        assert r2.status_code == 400


def test_dataset_two_principal_isolation(tmp_path, data_dir, sales_csv):
    # NOTE: the first registered user is admin (accounts.register grants
    # is_admin to user #1) — admin bypass on result fetch is intended;
    # a third non-admin principal proves the 404 path.
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compdsa")   # admin (first user)
        bob = register(c, "compdsb")     # regular user
        carol = register(c, "compdsc")   # regular user

        r = _upload(alice, sales_csv)
        ds_id = r.json()["dataset"]["dataset_id"]

        # describe/list: foreign id invisible
        assert bob.req("GET",
                       f"/api/v5/compute/datasets/{ds_id}").status_code == 404
        assert bob.req("GET", "/api/v5/compute/datasets").json()[
            "datasets"] == []

        # compute use: foreign dataset id → FAILED DATASET_NOT_FOUND
        r2 = _run_describe(bob, f"rama://dataset/{ds_id}")
        assert r2.status_code == 200, r2.text
        res = r2.json()["result"]
        assert res["status"] == "failed"
        assert res["error"]["code"] == "DATASET_NOT_FOUND"

        # result of that failed run is still owner-scoped to bob;
        # carol (non-owner, non-admin) → 404; alice is admin → bypass
        rid = res["result_id"]
        assert bob.req("GET", f"/api/v5/compute/runs/{rid}").status_code == 200
        assert carol.req("GET",
                         f"/api/v5/compute/runs/{rid}").status_code == 404
        assert alice.req("GET",
                         f"/api/v5/compute/runs/{rid}").status_code == 200


def test_dataset_content_addressed_idempotent(tmp_path, data_dir,
                                              sales_csv):
    """Same bytes → same dataset_id/version (hash pinning at registry
    level); different bytes → different id."""
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compidem")
        r1 = _upload(alice, sales_csv, name="first")
        r2 = _upload(alice, sales_csv, name="second")
        d1, d2 = r1.json()["dataset"], r2.json()["dataset"]
        assert d1["dataset_id"] == d2["dataset_id"]
        assert d1["sha256"] == d2["sha256"]

        other = data_dir / "other.csv"
        other.write_text("x,y\n1,2\n")
        r3 = _upload(alice, other)
        assert r3.json()["dataset"]["dataset_id"] != d1["dataset_id"]


def test_dataset_hash_pinning_on_run(tmp_path, data_dir, sales_csv):
    """``expected_sha256`` pins dataset bytes at execution: correct hash
    succeeds, wrong hash fails closed with HASH_MISMATCH."""
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "comphpin")
        ds_id = _upload(alice, sales_csv).json()["dataset"]["dataset_id"]
        urn = f"rama://dataset/{ds_id}"

        good = alice.req("POST", "/api/v5/compute/run",
                         json={"op": "describe",
                               "inputs": [{"uri": urn,
                                           "expected_sha256": _sha(sales_csv)}]})
        assert good.json()["result"]["status"] == "succeeded"

        bad = alice.req("POST", "/api/v5/compute/run",
                        json={"op": "describe",
                              "inputs": [{"uri": urn,
                                          "expected_sha256": "0" * 64}]})
        res = bad.json()["result"]
        assert res["status"] == "failed"
        assert res["error"]["code"] == "HASH_MISMATCH"


def test_dataset_caps_enforced(tmp_path, data_dir, sales_csv,
                               monkeypatch):
    """Registration routes through ``io.load_table`` — row/byte caps are
    the same ``io.MAX_*`` limits as compute inputs."""
    with _client(tmp_path, enabled=True,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compcaps")

        # row cap: shrink MAX_ROWS so the 4-row fixture exceeds it
        with monkeypatch.context() as m:
            m.setattr(cio, "MAX_ROWS", 2)
            r = _upload(alice, sales_csv)
            assert r.status_code == 400
            assert r.json()["detail"]["code"] == "LIMIT_EXCEEDED"

        # byte cap: shrink MAX_FILE_BYTES below fixture size — the
        # router's streaming guard 413s before registration
        with monkeypatch.context() as m:
            m.setattr(cio, "MAX_FILE_BYTES", 8)
            r2 = _upload(alice, sales_csv)
            assert r2.status_code in (400, 413)

        # unsupported extension rejected by the loader (.json arrays
        # are not JSONL)
        bad = data_dir / "data.json"
        bad.write_text('[{"a": 1}]')
        r3 = _upload(alice, bad)
        assert r3.status_code == 400

        # nothing was registered
        assert alice.req("GET", "/api/v5/compute/datasets").json()[
            "datasets"] == []


def test_dataset_flag_off_404(tmp_path, data_dir, sales_csv):
    with _client(tmp_path, enabled=False,
                 allowed=[str(data_dir)]) as c:
        alice = register(c, "compdsoff")
        assert alice.req("GET", "/api/v5/compute/datasets") \
            .status_code == 404
        assert _upload(alice, sales_csv).status_code == 404
        r = alice.req("POST", "/api/v5/compute/datasets/local",
                      json={"path": str(sales_csv)})
        assert r.status_code == 404
        assert alice.req("GET", "/api/v5/compute/datasets/ds_x") \
            .status_code == 404
