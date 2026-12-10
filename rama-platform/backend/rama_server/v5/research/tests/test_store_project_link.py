from rama_server.v5.research.store import ResearchMissionStore


def test_project_link_can_be_cleared_without_changing_other_fields(tmp_path):
    store = ResearchMissionStore(tmp_path / "research.sqlite3")
    mission_id = store.create_mission(
        tenant_id="default",
        workspace_id="workspace-1",
        owner_id="owner-1",
        project_id="project-1",
        question="A linked mission",
        title="Research",
    )
    before = store.get(mission_id)
    assert before is not None
    store.update_mission(mission_id, project_id=None)
    after = store.get(mission_id)
    assert after is not None
    assert after["project_id"] is None
    assert after["id"] == before["id"]
    assert after["question"] == before["question"]
    assert after["status"] == before["status"]
    assert after["created_at"] == before["created_at"]
    unlinked_id = store.create_mission(
        tenant_id="default",
        workspace_id="workspace-1",
        owner_id="owner-1",
        question="An unlinked mission",
    )
    unlinked = store.get(unlinked_id)
    assert unlinked is not None
    assert unlinked["project_id"] is None
    store.close()
