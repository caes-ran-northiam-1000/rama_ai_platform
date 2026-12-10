"""Durable V5 execution checkpoints — store + mission-service wiring.

Covers: persist→restore roundtrip, sha256 tamper rejection, schema-version
handling, scope/owner isolation, size + secret caps, restart recovery via
``MissionExecutionService`` (valid checkpoint resumes, invalid ->
``needs_review``), and the ``v5.task`` handler's persist-before-ack
``dispatched``/``completed`` checkpoints.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

import pytest

from rama_server.v5.agents import AgentHandoff, HandoffStatus
from rama_server.v5.agents.catalog import CatalogService
from rama_server.v5.agents.profiles import AgentProfile
from rama_server.v5.agents.supervisor import AgentSupervisor, SQLiteAgentStore
from rama_server.v5.execution.checkpoints import (
    CheckpointEnvelope,
    CheckpointIntegrityError,
    CheckpointStoreError,
    InMemoryCheckpointStore,
    SQLiteCheckpointStore,
)
from rama_server.v5.execution.coordinator import MissionContext
from rama_server.v5.execution.graph import TaskNode
from rama_server.v5.execution.mission_service import MissionExecutionService
from rama_server.v5.execution.task_handler import (
    InMemoryHandoffStore,
    build_v5_agent_runtime,
    make_v5_task_handler,
)

SCOPE = "user:u1"
MISSION = "m1"
RUN = "r1"
TASK = "t1"
FP = "sha256:" + "a" * 64


# ----------------------------------------------------------------- stores


def test_sqlite_roundtrip(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3")
    env = store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                       task_id=TASK, input_fingerprint=FP,
                       state={"phase": "dispatched", "job_id": "j1"},
                       owner="u1")
    assert env.checkpoint_seq == 0
    env2 = store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                        task_id=TASK, input_fingerprint=FP,
                        state={"phase": "completed"}, owner="u1")
    assert env2.checkpoint_seq == 1
    latest = store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                          task_id=TASK, owner="u1")
    assert latest == env2
    assert latest.state["phase"] == "completed"
    assert latest.verify_checksum()
    store.close()


def test_latest_missing_returns_none(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3")
    assert store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                        task_id="nope") is None
    store.close()


def test_in_memory_store_roundtrip():
    store = InMemoryCheckpointStore()
    store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint=FP, state={"n": 1})
    got = store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                       task_id=TASK)
    assert got is not None and got.state == {"n": 1}
    assert got.metadata["scope"] == SCOPE  # scope is checksum-bound


def test_tampered_payload_rejected_on_read(tmp_path):
    path = tmp_path / "cp.sqlite3"
    store = SQLiteCheckpointStore(path)
    store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint=FP,
                 state={"phase": "dispatched"})
    store.close()
    # Rewrite the stored payload in place — checksum must catch it.
    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE v5_checkpoints SET payload = "
        "replace(payload, '\"dispatched\"', '\"tampered\"')")
    conn.commit()
    conn.close()
    store2 = SQLiteCheckpointStore(path)
    with pytest.raises(CheckpointIntegrityError):
        store2.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                      task_id=TASK)
    store2.close()


def test_schema_version_column_mismatch_rejected(tmp_path):
    path = tmp_path / "cp.sqlite3"
    store = SQLiteCheckpointStore(path)
    store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint=FP, state={})
    store.close()
    conn = sqlite3.connect(str(path))
    conn.execute("UPDATE v5_checkpoints SET schema_version='v9.fake/1'")
    conn.commit()
    conn.close()
    store2 = SQLiteCheckpointStore(path)
    with pytest.raises(CheckpointIntegrityError):
        store2.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                      task_id=TASK)
    store2.close()


def test_scope_isolation(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3")
    store.append(scope="user:u1", mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint=FP, state={"x": 1})
    # Same mission/run/task ids under a different scope: invisible.
    assert store.latest(scope="user:u2", mission_id=MISSION, run_id=RUN,
                        task_id=TASK) is None
    assert store.all_for_mission(scope="user:u2",
                                 mission_id=MISSION) == []
    assert len(store.all_for_mission(scope="user:u1",
                                     mission_id=MISSION)) == 1
    store.close()


def test_owner_scoping(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3")
    store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint=FP, state={},
                 owner="u1")
    assert store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                        task_id=TASK, owner="u1") is not None
    # Another owner must not see u1's row; owner=None is the internal
    # unscoped read used by same-process writers.
    assert store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                        task_id=TASK, owner="u2") is None
    assert store.latest(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                        task_id=TASK) is not None
    store.close()


def test_size_cap_enforced(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3",
                                  max_state_bytes=1024)
    with pytest.raises(CheckpointStoreError, match="cap"):
        store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                     task_id=TASK, input_fingerprint=FP,
                     state={"blob": "x" * 4096})
    store.close()


def test_secret_keys_rejected(tmp_path):
    store = SQLiteCheckpointStore(tmp_path / "cp.sqlite3")
    with pytest.raises(CheckpointStoreError, match="secret"):
        store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                     task_id=TASK, input_fingerprint=FP,
                     state={"api_key": "sk-123"})
    with pytest.raises(CheckpointStoreError, match="secret"):
        store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                     task_id=TASK, input_fingerprint=FP,
                     metadata={"nested": {"db_password": "hunter2"}})
    store.close()


# ------------------------------------------------- mission service wiring


class _FakeRuntime:
    """JobRuntimePort fake: every submitted job stays ``running``."""

    def __init__(self, state: str = "running") -> None:
        self._state = state
        self._n = 0
        self.jobs: dict[str, dict] = {}
        self.submissions = []

    def submit(self, sub):
        self._n += 1
        jid = f"job-{self._n}"
        self.jobs[jid] = {"state": self._state}
        self.submissions.append(sub)
        return jid

    def status(self, job_id):
        return dict(self.jobs.get(job_id, {"state": "running"}))

    def cancel(self, job_id):
        return True


def _mission_ctx() -> MissionContext:
    return MissionContext(mission_id=MISSION, run_id=RUN, scope=SCOPE,
                          actor={"user_id": "u1"})


def _node() -> TaskNode:
    return TaskNode(id=TASK, kind="agent.task",
                    payload={"objective": "do work", "agent_id": "agent-a"},
                    idempotent=True)


def _submission_fp(ctx: MissionContext, node: TaskNode) -> str:
    """The fingerprint the job payload (and handler checkpoint) carries —
    computed over the node AFTER ``parent_task_id`` injection, exactly
    like ``MissionExecutionService._submission``."""
    injected = replace(node, payload={**node.payload,
                                      "parent_task_id": MISSION})
    return ctx.fingerprint_for(injected)


def _start_mission(tmp_path, runtime=None, checkpoints=None):
    svc = MissionExecutionService(
        tmp_path / "missions.sqlite3",
        runtime or _FakeRuntime(),
        checkpoint_store=checkpoints)
    svc.start([_node()], _mission_ctx())
    return svc


def test_mission_restart_recovers_valid_checkpoint(tmp_path):
    cp_path = tmp_path / "v5_checkpoints.sqlite3"
    rt1, rt2 = _FakeRuntime(), _FakeRuntime()
    svc1 = _start_mission(tmp_path, rt1,
                          SQLiteCheckpointStore(cp_path))
    # first advance submitted + dispatch-checkpointed; second syncs the
    # job to running and validates the checkpoint on the resume path.
    snap = svc1.advance(MISSION)
    task = snap["tasks"][0]
    assert task["state"] == "running"
    assert task["checkpoint"]["phase"] == "dispatched"
    svc1.close()

    # Simulate the handler's completion checkpoint, then "restart":
    # brand-new service AND store objects over the same sqlite files.
    store2 = SQLiteCheckpointStore(cp_path)
    fp = _submission_fp(_mission_ctx(), _node())
    store2.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                  task_id=TASK, input_fingerprint=fp,
                  state={"phase": "completed",
                         "handoff_id": "h-1",
                         "handoff_status": "succeeded"},
                  owner="u1")
    store2.close()

    svc2 = MissionExecutionService(
        tmp_path / "missions.sqlite3", rt2,
        checkpoint_store=SQLiteCheckpointStore(cp_path))
    snap2 = svc2.advance(MISSION)
    task2 = snap2["tasks"][0]
    assert task2["state"] == "running"  # job still running — resumed,
    # NOT needs_review: the checkpoint survived restart and validated.
    assert task2["checkpoint"]["phase"] == "completed"
    assert task2["checkpoint"]["checkpoint_seq"] == 1
    svc2.close()


def test_tampered_checkpoint_marks_needs_review(tmp_path):
    cp_path = tmp_path / "v5_checkpoints.sqlite3"
    svc = _start_mission(tmp_path, _FakeRuntime(),
                         SQLiteCheckpointStore(cp_path))
    svc.advance(MISSION)  # job -> running, checkpoint validated ok
    snap = svc.advance(MISSION)
    assert snap["tasks"][0]["state"] == "running"
    svc.close()

    # Corrupt the stored payload behind the store's back.
    conn = sqlite3.connect(str(cp_path))
    conn.execute(
        "UPDATE v5_checkpoints SET payload = "
        "replace(payload, '\"dispatched\"', '\"forged\"')")
    conn.commit()
    conn.close()

    svc2 = MissionExecutionService(
        tmp_path / "missions.sqlite3", _FakeRuntime(),
        checkpoint_store=SQLiteCheckpointStore(cp_path))
    snap2 = svc2.advance(MISSION)
    task = snap2["tasks"][0]
    assert task["state"] == "needs_review"
    assert "checkpoint" in (task["last_error"] or "")
    # sticky: a further advance must not silently clear the flag even
    # though the job store still reports a healthy running job.
    snap3 = svc2.advance(MISSION)
    assert snap3["tasks"][0]["state"] == "needs_review"
    svc2.close()


def test_wrong_input_fingerprint_marks_needs_review(tmp_path):
    cp_path = tmp_path / "v5_checkpoints.sqlite3"
    svc = _start_mission(tmp_path, _FakeRuntime(),
                         SQLiteCheckpointStore(cp_path))
    svc.advance(MISSION)
    # A checkpoint bound to DIFFERENT input must not be resumed under.
    store = SQLiteCheckpointStore(cp_path)
    store.append(scope=SCOPE, mission_id=MISSION, run_id=RUN,
                 task_id=TASK, input_fingerprint="sha256:" + "b" * 64,
                 state={"phase": "dispatched"}, owner="u1")
    store.close()
    snap = svc.advance(MISSION)
    task = snap["tasks"][0]
    assert task["state"] == "needs_review"
    assert "context mismatch" in (task["last_error"] or "")
    svc.close()


def test_missing_checkpoint_is_not_an_error(tmp_path):
    """Pre-checkpoint missions (no rows at all) resume unchanged."""
    svc = _start_mission(tmp_path, _FakeRuntime(),
                         SQLiteCheckpointStore(tmp_path / "cp.sqlite3"))
    svc.advance(MISSION)
    # wipe every checkpoint row — simulates a legacy mission
    svc._checkpoint_store._conn.execute("DELETE FROM v5_checkpoints")
    svc._checkpoint_store._conn.commit()
    snap = svc.advance(MISSION)
    assert snap["tasks"][0]["state"] == "running"
    assert "checkpoint" not in snap["tasks"][0]
    svc.close()


def test_service_without_checkpoint_store_unchanged(tmp_path):
    svc = MissionExecutionService(tmp_path / "m.sqlite3", _FakeRuntime())
    svc.start([_node()], _mission_ctx())
    svc.advance(MISSION)
    snap = svc.advance(MISSION)
    assert snap["tasks"][0]["state"] == "running"
    svc.close()


# ------------------------------------------------- handler integration


RESEARCHER = AgentProfile(
    agent_type="researcher", version="1.0.0",
    capabilities=frozenset({"summarize"}),
    tool_ids=frozenset({"search"}),
    domains=frozenset({"legal"}),
    max_delegation_depth=1, max_child_agents=1)


class _WorkerSpy:
    def run(self, agent_id, context, *, to_agent_id=None, cancel=None):
        return AgentHandoff(
            handoff_id=f"h-{context.task_id}",
            from_agent_id=agent_id, to_agent_id=to_agent_id or agent_id,
            task_id=context.task_id, status=HandoffStatus.SUCCEEDED,
            summary="done", artifacts=[], evidence=[],
            acceptance_criteria=[], unresolved_criteria=[],
            parent_task_id=context.parent_task_id)


def _agent_job(**over):
    payload = {
        "schema": "v5.job_payload/1",
        "mission_id": MISSION, "run_id": RUN, "scope": SCOPE,
        "task_id": TASK, "task_kind": "agent.task",
        "fingerprint": FP,
        "task_payload": {"agent_id": "agent-a", "objective": "work"},
        "task_metadata": {},
        "actor": {"user_id": "u1"},
    }
    payload.update(over)
    return payload


def test_handler_persists_dispatched_and_completed(tmp_path):
    catalog = CatalogService([(RESEARCHER,)])
    catalog.register_agent_type("agent-a", "researcher")
    data_root = tmp_path / "rt"
    rt = build_v5_agent_runtime(
        data_root=data_root,
        catalog=catalog,
        supervisor=AgentSupervisor(SQLiteAgentStore(data_root / "sup.db")),
        worker=_WorkerSpy(),
        handoffs=InMemoryHandoffStore())
    handler = make_v5_task_handler(lambda: rt)
    out = handler(_agent_job())
    assert out["executed"] is True

    store = SQLiteCheckpointStore(data_root / "v5_checkpoints.sqlite3")
    rows = store.all_for_mission(scope=SCOPE, mission_id=MISSION)
    assert [e.state["phase"] for e in rows] == ["dispatched",
                                              "completed"]
    assert [e.checkpoint_seq for e in rows] == [0, 1]
    latest = rows[-1]
    latest.validate_context(mission_id=MISSION, task_id=TASK, run_id=RUN,
                            input_fingerprint=FP)
    assert latest.state["handoff_id"] == "h-t1"
    assert latest.metadata["owner"] == "u1"
    store.close()


def test_handler_checkpoint_failure_fails_job(tmp_path):
    """A configured-but-broken checkpoint store must fail the job —
    persist-before-ack means no ack without the durable record."""
    catalog = CatalogService([(RESEARCHER,)])
    catalog.register_agent_type("agent-a", "researcher")
    data_root = tmp_path / "rt"
    rt = build_v5_agent_runtime(
        data_root=data_root, catalog=catalog,
        supervisor=AgentSupervisor(SQLiteAgentStore(data_root / "sup.db")),
        worker=_WorkerSpy(), handoffs=InMemoryHandoffStore())

    class _BrokenStore:
        def append(self, **kwargs):
            raise OSError("disk full")

    rt.checkpoints = _BrokenStore()
    handler = make_v5_task_handler(lambda: rt)
    with pytest.raises(Exception, match="checkpoint persist failed"):
        handler(_agent_job())
