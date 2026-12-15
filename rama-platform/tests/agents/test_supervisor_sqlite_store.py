"""SQLite persistence tests for the V5 agent supervisor store."""
from __future__ import annotations

from datetime import datetime, UTC

import pytest

from rama_server.v5.agents.supervisor import (
    AgentHealth,
    AgentSupervisor,
    SQLiteAgentStore,
    TaskRunState,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def test_sqlite_store_survives_supervisor_restart(tmp_path):
    db = tmp_path / "state" / "agents.sqlite3"
    store = SQLiteAgentStore(db)
    clock = FakeClock()
    supervisor = AgentSupervisor(
        store=store, clock=clock, invalid_output_threshold=3
    )
    supervisor.register("agent-1", "researcher@1.0.0", region="eu")
    supervisor.heartbeat("agent-1")
    supervisor.assign("agent-1", "task-1", run_id="run-1")
    supervisor.start_run("agent-1", "task-1")
    supervisor.record_invalid_output("agent-1", "bad output one")
    supervisor.record_invalid_output("agent-1", "bad output two")
    store.close()

    reopened = SQLiteAgentStore(db)
    recovered = AgentSupervisor(store=reopened, clock=clock)
    record = recovered.get("agent-1")
    assert record.health is AgentHealth.AVAILABLE
    assert record.metadata == {"region": "eu"}
    assert record.invalid_output_count == 2
    assert record.last_invalid_reason == "bad output two"
    assert record.tasks["task-1"].run_id == "run-1"
    assert record.tasks["task-1"].state is TaskRunState.RUNNING

    # Quarantine is also persisted synchronously across the store boundary.
    assert recovered.record_invalid_output("agent-1", "bad output three")
    assert recovered.health("agent-1") is AgentHealth.QUARANTINED
    reopened.close()


def test_sqlite_store_upserts_and_deletes(tmp_path):
    store = SQLiteAgentStore(tmp_path / "agents.sqlite3")
    supervisor = AgentSupervisor(store=store)
    supervisor.register("agent-1", "researcher@1.0.0", version=1)
    supervisor.get("agent-1").metadata["version"] = 2
    store.put(supervisor.snapshot("agent-1"))

    assert store.get("agent-1")["metadata"]["version"] == 2
    supervisor.remove("agent-1")
    assert store.get("agent-1") is None
    store.close()


def test_sqlite_store_rejects_empty_agent_id(tmp_path):
    store = SQLiteAgentStore(tmp_path / "agents.sqlite3")
    with pytest.raises(ValueError, match="agent_id"):
        store.put({"profile_key": "researcher@1.0.0"})
    store.close()


def test_sqlite_store_skips_corrupt_json_rows(tmp_path):
    db = tmp_path / "agents.sqlite3"
    store = SQLiteAgentStore(db)
    store._conn.execute(
        "INSERT INTO v5_agent_supervisor_state(agent_id, payload, updated_at) "
        "VALUES (?, ?, ?)",
        ("broken", "{not-json", "2026-01-01T00:00:00+00:00"),
    )
    store._conn.commit()
    assert list(store.all()) == []
    assert store.get("broken") is None
    store.close()


def test_sqlite_store_file_is_private(tmp_path):
    import os
    import stat

    db = tmp_path / "agents.sqlite3"
    store = SQLiteAgentStore(db)
    mode = stat.S_IMODE(os.stat(db).st_mode)
    assert mode == 0o600
    store.close()


def test_delegation_store_put_many_is_atomic_on_invalid_batch(tmp_path):
    from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore

    store = SqliteDelegationStore(tmp_path / "delegations.sqlite3")
    with pytest.raises(ValueError, match="task_id"):
        store.put_many((
            {"task_id": "child", "parent_task_id": "parent"},
            {"parent_task_id": "missing-task-id"},
        ))
    assert store.get("child") is None
    store.close()


def test_delegation_store_put_many_persists_graph_records_together(tmp_path):
    from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore

    db = tmp_path / "delegations.sqlite3"
    store = SqliteDelegationStore(db)
    store.put_many((
        {"task_id": "child", "parent_task_id": "parent"},
        {"task_id": "parent", "children": ["child"]},
    ))
    store.close()

    reopened = SqliteDelegationStore(db)
    assert reopened.get("child")["parent_task_id"] == "parent"
    assert reopened.get("parent")["children"] == ["child"]
    reopened.close()


def test_delegation_store_appends_edges_without_lost_parent_updates(tmp_path):
    from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore

    store = SqliteDelegationStore(tmp_path / "delegations.sqlite3")
    store.put({"task_id": "parent", "children": []})
    store.put_delegation(
        {"task_id": "child-a", "parent_task_id": "parent"},
        {"task_id": "parent", "children": []},
    )
    # Deliberately pass the same stale parent snapshot as the first call.
    store.put_delegation(
        {"task_id": "child-b", "parent_task_id": "parent"},
        {"task_id": "parent", "children": []},
    )
    assert store.get("parent")["children"] == ["child-a", "child-b"]
    store.close()


def test_delegation_store_rejects_invalid_edge_without_partial_write(tmp_path):
    from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore

    store = SqliteDelegationStore(tmp_path / "delegations.sqlite3")
    store.put({"task_id": "parent", "children": []})
    with pytest.raises(ValueError, match="does not match"):
        store.put_delegation(
            {"task_id": "child", "parent_task_id": "wrong"},
            {"task_id": "parent", "children": []},
        )
    assert store.get("child") is None
    assert store.get("parent")["children"] == []
    store.close()
