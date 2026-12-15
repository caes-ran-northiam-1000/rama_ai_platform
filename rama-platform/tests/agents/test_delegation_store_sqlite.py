from __future__ import annotations

import pytest

from rama_server.v5.agents.delegation_store_sqlite import SqliteDelegationStore


def test_delegation_store_batch_is_atomic_and_survives_reopen(tmp_path):
    path = tmp_path / "delegations.sqlite3"
    store = SqliteDelegationStore(path)

    with pytest.raises(KeyError):
        store.put_many((
            {"task_id": "would-be-partial", "state": "child"},
            {"missing_task_id": "invalid"},
        ))
    assert store.get("would-be-partial") is None

    store.put_many((
        {"task_id": "parent", "children": ["child"]},
        {"task_id": "child", "parent_task_id": "parent"},
    ))
    store.close()

    reopened = SqliteDelegationStore(path)
    assert reopened.get("parent")["children"] == ["child"]
    assert reopened.get("child")["parent_task_id"] == "parent"
    reopened.close()
