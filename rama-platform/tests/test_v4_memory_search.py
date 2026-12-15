from __future__ import annotations

import pytest

from rama_server.v4.memory.service import ScopedMemoryService


def test_memory_search_is_ranked_scoped_and_hides_unreviewed_items(tmp_path):
    service = ScopedMemoryService(tmp_path / "memory.sqlite")
    owner = {"user_id": "owner-1", "org_id": "org-1", "project_id": "project-1"}
    other = {"user_id": "owner-2", "org_id": "org-2", "project_id": "project-2"}

    best = service.create(
        owner,
        "Rama AI uses provider adapters, capability-based routing, and automatic fallback.",
    )
    service.create(owner, "Rama memory stores preferences and scoped knowledge safely.")
    pending = service.create(
        owner, "Provider adapters experimental note", source="imported",
        provenance="import:legacy-notes",
    )

    results = service.search(owner, "provider adapters", limit=10)
    assert results
    assert results[0]["memory_id"] == best["memory_id"]
    assert results[0]["search_score"] > 0
    assert all(item["memory_id"] != pending["memory_id"] for item in results)
    assert service.search(other, "provider adapters") == []

    reviewed = service.search(owner, "provider adapters", include_pending=True)
    assert any(item["memory_id"] == pending["memory_id"] for item in reviewed)
    assert service.search(owner, "   ") == []


def test_memory_search_validates_scope_and_limit(tmp_path):
    service = ScopedMemoryService(tmp_path / "memory.sqlite")
    actor = {"user_id": "owner-1"}
    service.create(actor, "Knowledge about provider adapters")
    with pytest.raises(ValueError, match="scope"):
        service.search(actor, "provider", scope="global")
    with pytest.raises(ValueError, match="positive integer"):
        service.search(actor, "provider", limit=0)
