import argparse
import hashlib
import json
from pathlib import Path

from scripts import backup_restore as backup


def _args(dest, secondary):
    return argparse.Namespace(dest=str(dest), secondary_dir=str(secondary), root=[], include_data_room=False)


def _valid(path: Path, text: str):
    (path / "payload").mkdir(parents=True)
    payload = path / "payload" / "x.txt"
    payload.write_text(text)
    manifest = {"files": [{"backup_path":"payload/x.txt", "sha256":hashlib.sha256(text.encode()).hexdigest()}]}
    (path / "manifest.json").write_text(json.dumps(manifest))


def test_snapshot_verification_checks_manifest_hash(tmp_path):
    path = tmp_path / "snapshot"
    path.mkdir()
    _valid(path, "original")
    backup._verify_snapshot(path)
    (path / "payload/x.txt").write_text("changed")
    try:
        backup._verify_snapshot(path)
    except RuntimeError:
        pass
    else:
        raise AssertionError("tampered snapshot was accepted")


def test_failed_stage_preserves_primary_and_secondary(monkeypatch, tmp_path):
    primary, secondary = tmp_path / "primary", tmp_path / "secondary"
    primary.mkdir(); secondary.mkdir()
    _valid(primary, "prior"); _valid(secondary, "prior")
    monkeypatch.setattr(backup, "_build_backup", lambda *_: 2)
    assert backup.cmd_backup(_args(primary, secondary)) == 2
    assert (primary / "payload/x.txt").read_text() == "prior"
    assert (secondary / "payload/x.txt").read_text() == "prior"


def test_success_promotes_and_verifies_both_copies(monkeypatch, tmp_path):
    primary, secondary = tmp_path / "primary", tmp_path / "secondary"
    def builder(_args, stage):
        _valid(stage, "new")
        backup._fsync_tree(stage)
        return 0
    monkeypatch.setattr(backup, "_build_backup", builder)
    assert backup.cmd_backup(_args(primary, secondary)) == 0
    backup._verify_snapshot(primary); backup._verify_snapshot(secondary)
    assert (primary / "payload/x.txt").read_text() == "new"
    assert not primary.with_name("primary.previous").exists()
    assert not secondary.with_name("secondary.previous").exists()


def test_secondary_copy_failure_rolls_back_both(monkeypatch, tmp_path):
    primary, secondary = tmp_path / "primary", tmp_path / "secondary"
    primary.mkdir(); secondary.mkdir()
    _valid(primary, "prior"); _valid(secondary, "prior")
    monkeypatch.setattr(backup, "_build_backup", lambda _args, stage: (_valid(stage, "new") or 0))
    monkeypatch.setattr(backup, "_verify_snapshot", lambda path: (_ for _ in ()).throw(RuntimeError("verify injected")) if ".staging-" in path.name else None)
    assert backup.cmd_backup(_args(primary, secondary)) == 2
    assert (primary / "payload/x.txt").read_text() == "prior"
    assert (secondary / "payload/x.txt").read_text() == "prior"
