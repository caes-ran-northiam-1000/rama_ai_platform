"""MAR registry validator tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "scripts"))
import mar_validate as MV

REPO = Path(__file__).resolve().parent.parent.parent


def test_real_registry_validates():
    assert MV.validate(REPO) == []


def _reg(tmp_path, artifacts):
    d = tmp_path / "docs/v5/registry"; d.mkdir(parents=True, exist_ok=True)
    (d / "MAR.yaml").write_text(yaml.safe_dump(
        {"registry_version": 1, "artifacts": artifacts}))
    return tmp_path


_BASE = {"title": "t", "class": "adr", "status": "active",
         "authority": "normative", "phase": "1", "owner": "x",
         "path": None}


def test_duplicate_ids_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01")
    errs = MV.validate(_reg(tmp_path, [a, dict(a)]))
    assert any("duplicate" in e for e in errs)


def test_missing_required_field(tmp_path):
    a = dict(_BASE, id="ADR-01"); del a["owner"]
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("owner" in e for e in errs)


def test_invalid_class_and_status(tmp_path):
    a = dict(_BASE, id="ADR-01", **{"class": "bogus", "status": "bogus"})
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("class" in e for e in errs) and any("status" in e for e in errs)


def test_dangling_dependency(tmp_path):
    a = dict(_BASE, id="ADR-01", depends_on=["ADR-99"])
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("dangling" in e for e in errs)


def test_hard_cycle_detected(tmp_path):
    a = dict(_BASE, id="ADR-01", depends_on=["ADR-02"])
    b = dict(_BASE, id="ADR-02", depends_on=["ADR-01"])
    errs = MV.validate(_reg(tmp_path, [a, b]))
    assert any("cycle" in e for e in errs)


def test_missing_path_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01", path="does/not/exist.md")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("path does not exist" in e for e in errs)


def test_approved_normative_needs_review(tmp_path):
    a = dict(_BASE, id="ADR-01", status="approved")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("review record" in e for e in errs)


# ------------------------------------------- v1.1 validator guarantees

def test_missing_id_no_crash(tmp_path):
    a = dict(_BASE)  # _BASE has no id — artifact without one
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("id" in e for e in errs)


def test_malformed_yaml(tmp_path):
    d = tmp_path / "docs/v5/registry"; d.mkdir(parents=True, exist_ok=True)
    (d / "MAR.yaml").write_text("artifacts: [unclosed")
    errs = MV.validate(tmp_path)
    assert errs and "malformed" in errs[0].lower()


def test_absolute_and_escape_paths_rejected(tmp_path):
    for bad in ("/etc/passwd", "../outside.md", "a/../../b.md"):
        a = dict(_BASE, id="ADR-01", path=bad)
        errs = MV.validate(_reg(tmp_path, [a]))
        assert any(("escapes repository" in e or "repo-relative" in e) for e in errs), bad


def test_unverifiable_location_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01")  # path None, no external/branch
    a.pop("path", None)
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("unverifiable" in e for e in errs)


def test_superseded_without_successor_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01", status="superseded")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("superseded_by" in e for e in errs)


def test_supersession_cycle_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01", status="superseded", superseded_by="ADR-02")
    b = dict(_BASE, id="ADR-02", status="superseded", superseded_by="ADR-01")
    errs = MV.validate(_reg(tmp_path, [a, b]))
    assert any("cycle" in e for e in errs)


def test_accepted_status_needs_lifecycle(tmp_path):
    a = dict(_BASE, id="ADR-01", status="accepted")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("lifecycle" in e for e in errs)


def test_normative_approved_needs_review(tmp_path):
    a = dict(_BASE, id="ADR-01", status="approved", lifecycle="accepted")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("review" in e for e in errs)


# ------------------------------------------- v1.2b regression tests

def test_symlink_escape_rejected(tmp_path):
    repo = tmp_path
    (repo / "docs/v5/registry").mkdir(parents=True)
    outside = tmp_path.parent / f"outside_{tmp_path.name}"; outside.mkdir()
    (repo / "linkout").symlink_to(outside)
    a = dict(_BASE, id="ADR-01", path="linkout/evil.md")
    (repo / "docs/v5/registry/MAR.yaml").write_text(yaml.safe_dump({"artifacts": [a]}))
    errs = MV.validate(repo)
    assert any("escapes" in e for e in errs)


def test_nonstring_vocab_fields_no_crash(tmp_path):
    for field in ("status", "class", "authority"):
        a = dict(_BASE, id="ADR-01"); a[field] = ["x"]
        errs = MV.validate(_reg(tmp_path, [a]))
        assert any("must be a string" in e or "invalid" in e for e in errs), field


def test_supersession_two_and_three_cycles(tmp_path):
    two = [dict(_BASE, id="ADR-01", status="superseded", superseded_by="ADR-02"),
           dict(_BASE, id="ADR-02", status="superseded", superseded_by="ADR-01")]
    assert any("cycle" in e for e in MV.validate(_reg(tmp_path, two)))
    three = [dict(_BASE, id=f"ADR-0{i}", status="superseded",
                  superseded_by=f"ADR-0{(i % 3) + 1}") for i in (1, 2, 3)]
    assert any("supersession cycle" in e for e in MV.validate(_reg(tmp_path, three)))


def test_not_accepted_impostor_rejected(tmp_path):
    a = dict(_BASE, id="ADR-01", status="accepted",
             lifecycle="not accepted — pending")
    errs = MV.validate(_reg(tmp_path, [a]))
    assert any("lifecycle" in e for e in errs)


def test_dep_prefix_semantics(tmp_path):
    a = dict(_BASE, id="ADR-01", depends_on=["bogus:ADR-02"])
    b = dict(_BASE, id="ADR-02")
    errs = MV.validate(_reg(tmp_path, [a, b]))
    assert any("malformed" in e for e in errs)
    ok = dict(_BASE, id="ADR-03", depends_on=["info:ADR-02"])
    errs2 = MV.validate(_reg(tmp_path, [b, ok]))
    assert not any(("dangling" in e or "malformed" in e) for e in errs2)


def test_malformed_superseded_by_no_crash(tmp_path):
    for bad in (["ADR-02"], {"t": "ADR-02"}, 123):
        a = dict(_BASE, id="ADR-01", status="superseded", superseded_by=bad)
        errs = MV.validate(_reg(tmp_path, [a]))
        assert errs  # readable error, no exception


def test_supersession_valid_chain_and_dangling(tmp_path):
    base = dict(_BASE, authority="supporting", path_external="ext")
    a = dict(base, id="ADR-01", status="superseded", superseded_by="ADR-02")
    b = dict(base, id="ADR-02", status="active")
    assert MV.validate(_reg(tmp_path, [a, b])) == []
    c = dict(base, id="ADR-03", status="superseded", superseded_by="ADR-99")
    errs = MV.validate(_reg(tmp_path, [c]))
    assert any("not found" in e for e in errs)


def test_malformed_string_fields(tmp_path):
    for f in ("path_external", "branch", "review"):
        a = dict(_BASE, id="ADR-01"); a[f] = ["x"]
        errs = MV.validate(_reg(tmp_path, [a]))
        assert any("must be a string" in e for e in errs), f


def test_cli_malformed_superseded_by(tmp_path):
    import subprocess
    repo = tmp_path
    d = repo / "docs/v5/registry"; d.mkdir(parents=True)
    (repo / "scripts").mkdir()
    # copy validator next to a fake repo layout won't work — validator lives
    # at scripts/; invoke it with --repo pointing at tmp registry
    script = Path(MV.__file__).resolve()
    for bad in (["ADR-02"], {"t": "ADR-02"}, 7):
        a = dict(_BASE, id="ADR-01", status="superseded", superseded_by=bad,
                 authority="supporting", path_external="ext")
        (d / "MAR.yaml").write_text(yaml.safe_dump({"artifacts": [a]}))
        r = subprocess.run(
            [sys.executable, str(script), "--repo", str(repo)],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 1, (bad, r.returncode, r.stderr)
        assert "Traceback" not in r.stderr
        assert "superseded_by" in r.stdout or "validation" in r.stdout.lower()
