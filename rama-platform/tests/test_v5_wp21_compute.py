"""WP-21 tests — V5 computation foundations.

Covers: provenance completeness, allowlist enforcement, malformed-input
safety, input-path policy, hash pinning, and basic op correctness.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from rama_server.v5.compute import (
    ComputeError,
    ComputeOp,
    ComputeService,
    ComputationJob,
    InputRef,
    JobStatus,
    ProvenanceManifest,
    TransformationSpec,
    build_job,
    compute_code_hash,
)
from rama_server.v5.compute import io as cio
from rama_server.v5.compute import ops as cops
from rama_server.v5.compute.executor import SafeTabularExecutor


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def service(tmp_path: Path, data_dir: Path) -> ComputeService:
    return ComputeService(results_dir=tmp_path / "results",
                          allowed_roots=[data_dir])


def write_csv(path: Path, rows: list[list[str]], header: list[str]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


SALES = ["region", "units", "price"]


@pytest.fixture
def sales_csv(data_dir: Path) -> Path:
    return write_csv(data_dir / "sales.csv",
                     [["north", "10", "2.5"], ["north", "20", "2.5"],
                      ["south", "5", "4.0"], ["south", "15", "4.0"]],
                     SALES)


# ------------------------------------------------------------- happy paths

def test_describe_provenance_complete(service, sales_csv):
    job = build_job("j1", [str(sales_csv)], "describe")
    res = service.submit(job)
    assert res.status == JobStatus.SUCCEEDED
    assert res.output["tables"][0]["rows"] == 4
    cols = {c["name"]: c for c in res.output["tables"][0]["columns"]}
    assert cols["units"]["type"] == "integer"
    assert cols["units"]["mean"] == 12.5
    assert cols["region"]["distinct"] == 2

    m = res.manifest
    # provenance completeness: inputs hashed, spec+params+code+env recorded
    assert len(m.inputs) == 1
    inp = m.inputs[0]
    assert inp.sha256 == sha256(sales_csv)
    assert inp.row_count == 4 and inp.format.startswith("csv")
    assert m.code_hash == job.code_hash == compute_code_hash(
        job.transformation_spec, job.params)
    assert m.transformation_spec.op == ComputeOp.DESCRIBE
    assert m.env["executor_version"].startswith("v5.compute")
    assert m.env["python"] and m.reproducibility == "deterministic-given-env"

    # artifact persisted: result + standalone manifest
    rp = service.results_dir / f"{res.result_id}.json"
    mp = service.results_dir / f"{res.result_id}.manifest.json"
    assert rp.is_file() and mp.is_file()
    loaded = ProvenanceManifest.model_validate_json(mp.read_text())
    assert loaded.job_id == "j1" and loaded.inputs[0].sha256 == inp.sha256
    assert service.load_result(res.result_id).result_id == res.result_id


def test_aggregate_groupby(service, sales_csv):
    job = build_job(
        "j2", [str(sales_csv)], "aggregate",
        args={"group_by": ["region"],
              "metrics": {"units": ["sum", "mean", "count"],
                          "price": ["min", "max"]}})
    res = service.submit(job)
    assert res.status == JobStatus.SUCCEEDED
    groups = {g["key"]["region"]: g for g in res.output["groups"]}
    assert groups["north"]["metrics"]["units"]["sum"] == 30.0
    assert groups["north"]["metrics"]["units"]["mean"] == 15.0
    assert groups["south"]["metrics"]["price"]["max"] == 4.0
    assert res.manifest.inputs[0].sha256 == sha256(sales_csv)


def test_correlate_perfect_linear(service, data_dir):
    p = write_csv(data_dir / "lin.csv",
                  [[str(i), str(2 * i + 1)] for i in range(10)],
                  ["x", "y"])
    job = build_job("j3", [str(p)], "correlate",
                    args={"pairs": [["x", "y"]], "method": "pearson"})
    res = service.submit(job)
    assert res.status == JobStatus.SUCCEEDED
    pair = res.output["pairs"][0]
    assert pair["n"] == 10 and pair["correlation"] == pytest.approx(1.0)


def test_correlate_spearman_and_nulls(service, data_dir):
    p = write_csv(data_dir / "nulls.csv",
                  [["1", "10"], ["2", ""], ["3", "30"], ["4", "40"]],
                  ["x", "y"])
    job = build_job("j4", [str(p)], "correlate",
                    args={"method": "spearman"})
    res = service.submit(job)
    assert res.status == JobStatus.SUCCEEDED
    # pairwise-complete: row with empty y dropped → n=3
    assert res.output["pairs"][0]["n"] == 3
    assert res.output["pairs"][0]["correlation"] == pytest.approx(1.0)


def test_multi_input_describe(service, data_dir, sales_csv):
    other = write_csv(data_dir / "other.jsonl", [], [])  # placeholder
    other.unlink()
    with other.open("w") as f:
        f.write(json.dumps({"a": 1, "b": "x"}) + "\n")
        f.write(json.dumps({"a": 2, "b": "y"}) + "\n")
    job = build_job("j5", [str(sales_csv), str(other)], "describe")
    res = service.submit(job)
    assert res.status == JobStatus.SUCCEEDED
    assert len(res.output["tables"]) == 2
    assert res.output["tables"][1]["format"] == "jsonl"
    assert [i.sha256 for i in res.manifest.inputs] == [
        sha256(sales_csv), sha256(other)]


# ------------------------------------------------- allowlist enforcement

def test_op_allowlist_is_closed():
    assert set(cops.OPS) == {"describe", "aggregate", "correlate"}
    with pytest.raises(cops.InputError) as ei:
        cops.get_op("eval")
    assert ei.value.code == "UNSUPPORTED_OP"
    with pytest.raises(cops.InputError):
        cops.get_op("__import__('os')")


def test_contract_rejects_non_allowlisted_op(service, sales_csv):
    with pytest.raises(ValidationError):
        TransformationSpec(op="exec_shell")
    # enum member spoofing impossible: ComputeOp has exactly 3 members
    assert {o.value for o in ComputeOp} == {
        "describe", "aggregate", "correlate"}


def test_aggregate_rejects_bad_args(service, sales_csv):
    job = build_job("j6", [str(sales_csv)], "aggregate",
                    args={"group_by": [], "metrics": {"units": ["sum"]}})
    res = service.submit(job)
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "INVALID_ARGS"
    # failure still carries provenance manifest (auditable rejection)
    assert res.manifest.status == JobStatus.FAILED
    assert res.manifest.inputs[0].sha256 == sha256(sales_csv)


def test_aggregate_rejects_unknown_aggregation(service, sales_csv):
    job = build_job("j7", [str(sales_csv)], "aggregate",
                    args={"group_by": ["region"],
                          "metrics": {"units": ["eval('1+1')"]}})
    res = service.submit(job)
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "INVALID_ARGS"


# ----------------------------------------------------- malformed input safety

def test_malformed_jsonl_fails_clean(service, data_dir):
    bad = data_dir / "bad.jsonl"
    bad.write_text('{"a": 1}\nNOT JSON\n{"a": 2}\n')
    res = service.submit(build_job("j8", [str(bad)], "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "MALFORMED_INPUT"
    assert "bad.jsonl" in res.error["detail"]


def test_empty_and_unsupported_inputs(service, data_dir):
    empty = data_dir / "empty.csv"
    empty.write_text("")
    res = service.submit(build_job("j9", [str(empty)], "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "MALFORMED_INPUT"

    blob = data_dir / "x.bin"
    blob.write_bytes(b"\x00\x01\x02")
    res2 = service.submit(build_job("j10", [str(blob)], "describe"))
    assert res2.status == JobStatus.FAILED
    assert res2.error["code"] == "UNSUPPORTED_FORMAT"


def test_size_limit_enforced(service, data_dir, monkeypatch):
    monkeypatch.setattr(cio, "MAX_FILE_BYTES", 100)
    big = data_dir / "big.csv"
    big.write_text("a,b\n" + "1,2\n" * 100)
    res = service.submit(build_job("j11", [str(big)], "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "LIMIT_EXCEEDED"


def test_missing_input_fails_clean(service, data_dir):
    res = service.submit(build_job("j12", [str(data_dir / "nope.csv")],
                                   "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "INPUT_NOT_FOUND"


# ------------------------------------------------------------- path policy

def test_path_escape_rejected(service, data_dir, tmp_path):
    outside = tmp_path / "outside.csv"
    write_csv(outside, [["1"]], ["a"])
    res = service.submit(build_job("j13", [str(outside)], "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "INPUT_UNSAFE"


def test_remote_and_urn_schemes_rejected(service, sales_csv):
    for uri in ("https://evil.example/x.csv", "rama://dataset/abc",
                "s3://bucket/key.csv", "relative/path.csv"):
        res = service.submit(build_job(f"j-{uri[:8]}", [uri], "describe"))
        assert res.status == JobStatus.FAILED, uri
        assert res.error["code"] in ("INPUT_UNSAFE",)


def test_symlink_escape_rejected(service, data_dir, tmp_path):
    outside = tmp_path / "secret.csv"
    write_csv(outside, [["1"]], ["a"])
    link = data_dir / "link.csv"
    link.symlink_to(outside)
    res = service.submit(build_job("j14", [str(link)], "describe"))
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "INPUT_UNSAFE"


def test_executor_requires_allowed_roots(tmp_path):
    with pytest.raises(ComputeError):
        SafeTabularExecutor([])


# ------------------------------------------------------------ integrity pin

def test_expected_sha256_verified(service, sales_csv):
    good = build_job("j15", [str(sales_csv)], "describe",
                     expected_sha256=[sha256(sales_csv)])
    assert service.submit(good).status == JobStatus.SUCCEEDED

    bad = build_job("j16", [str(sales_csv)], "describe",
                    expected_sha256=["0" * 64])
    res = service.submit(bad)
    assert res.status == JobStatus.FAILED
    assert res.error["code"] == "HASH_MISMATCH"


# --------------------------------------------------------- code-hash guard

def test_code_hash_mismatch_rejected(service, sales_csv):
    job = build_job("j17", [str(sales_csv)], "describe")
    job = job.model_copy(update={"code_hash": "f" * 64})
    with pytest.raises(ComputeError) as ei:
        service.submit(job)
    assert ei.value.code == "CODE_HASH_MISMATCH"


def test_params_affect_code_hash(service, sales_csv):
    a = build_job("p1", [str(sales_csv)], "describe", params={"k": 1})
    b = build_job("p2", [str(sales_csv)], "describe", params={"k": 2})
    assert a.code_hash != b.code_hash


def test_contract_requires_code_hash(service, sales_csv):
    spec = TransformationSpec(op="describe")
    with pytest.raises(ValidationError):
        ComputationJob(job_id="x", input_refs=[InputRef(uri=str(sales_csv))],
                       transformation_spec=spec,
                       code_hash="not-a-hash")
