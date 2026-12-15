"""CheckpointEnvelope integrity + context binding."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from rama_server.v5.execution import CheckpointEnvelope, request_fingerprint

FP = request_fingerprint("mission:m1", {"task": "t1", "input": "doc"})


def _make(**overrides):
    kwargs = dict(
        mission_id="m1", task_id="t1", run_id="r1",
        input_fingerprint=FP, checkpoint_seq=2,
        state={"cursor": 42}, metadata={"worker": "w1"},
    )
    kwargs.update(overrides)
    return CheckpointEnvelope.create(**kwargs)


def test_create_and_verify_checksum():
    env = _make()
    assert env.schema_version == "v5.checkpoint/1"
    assert env.verify_checksum()
    assert env.checksum.startswith("sha256:")


def test_envelope_is_frozen():
    env = _make()
    with pytest.raises(ValidationError):
        env.task_id = "t2"  # type: ignore[misc]


def test_tampered_state_breaks_checksum():
    env = _make()
    tampered = env.model_copy(update={"state": {"cursor": 999}})
    # model_copy skips validation; verify_checksum exposes the tamper
    assert not tampered.verify_checksum()


def test_construct_with_bad_checksum_rejected():
    env = _make()
    with pytest.raises(ValidationError, match="checksum"):
        CheckpointEnvelope(
            **{**env.model_dump(exclude={"checksum"}),
               "checksum": "sha256:" + "0" * 64})


def test_wrong_schema_version_rejected():
    with pytest.raises(ValidationError, match="schema_version"):
        _make(schema_version="v5.checkpoint/999")


def test_validate_context_accepts_matching():
    env = _make()
    env.validate_context(mission_id="m1", task_id="t1", run_id="r1",
                         input_fingerprint=FP)  # no raise


@pytest.mark.parametrize("field,bad", [
    ("mission_id", "m2"), ("task_id", "t2"), ("run_id", "r2"),
])
def test_validate_context_rejects_mismatch(field, bad):
    env = _make()
    kwargs = dict(mission_id="m1", task_id="t1", run_id="r1",
                  input_fingerprint=FP)
    kwargs[field] = bad
    with pytest.raises(ValueError, match="context mismatch"):
        env.validate_context(**kwargs)


def test_validate_context_rejects_input_fingerprint_change():
    env = _make()
    other = request_fingerprint("mission:m1", {"task": "t1", "input": "NEW"})
    assert other != FP
    with pytest.raises(ValueError, match="input_fingerprint"):
        env.validate_context(mission_id="m1", task_id="t1", run_id="r1",
                             input_fingerprint=other)


def test_to_dict_roundtrips_through_create_fields():
    env = _make()
    d = env.to_dict()
    assert d["checksum"] == env.checksum
    assert CheckpointEnvelope(**d) == env

def test_sqlite_checkpoint_append_allocates_unique_sequences_concurrently(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from rama_server.v5.execution.checkpoints import SQLiteCheckpointStore

    store = SQLiteCheckpointStore(tmp_path / "concurrent-checkpoints.sqlite3")
    try:
        def append_one(index):
            return store.append(
                scope="user:u1", mission_id="m1", task_id="t1", run_id="r1",
                input_fingerprint=FP, state={"cursor": index},
            ).checkpoint_seq

        with ThreadPoolExecutor(max_workers=8) as pool:
            sequences = list(pool.map(append_one, range(40)))
        assert sorted(sequences) == list(range(40))
        latest = store.latest(scope="user:u1", mission_id="m1",
                              task_id="t1", run_id="r1")
        assert latest is not None and latest.checkpoint_seq == 39
    finally:
        store.close()
