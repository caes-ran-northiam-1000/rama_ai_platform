import sqlite3
from pathlib import Path
from types import SimpleNamespace

from services.projects_service import ProjectService
from rama_server.security import Principal
from rama_server.sydney.orgs.service import OrgService
from rama_server.sydney.workspace.routers.workspace import project_activity


def _create_pre_prompt09_database(path: Path, org_id: str) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE sydney_projects (
            project_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0,
            visibility TEXT NOT NULL DEFAULT 'private',
            org_id TEXT,
            notes TEXT DEFAULT '',
            instructions TEXT DEFAULT '',
            conflict_pin TEXT
        );
        CREATE TABLE sydney_project_chats (
            project_id TEXT NOT NULL,
            chat_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            added_at TEXT NOT NULL,
            PRIMARY KEY (project_id, chat_id)
        );
        CREATE TABLE sydney_project_documents (
            document_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            filename TEXT NOT NULL,
            media_type TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            page_count INTEGER,
            language TEXT,
            created_at TEXT NOT NULL,
            metadata TEXT DEFAULT '{}'
        );
        CREATE TABLE sydney_project_collections (
            project_id TEXT NOT NULL,
            collection_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            added_at TEXT NOT NULL,
            PRIMARY KEY (project_id, collection_id)
        );
        CREATE TABLE sydney_summaries (
            summary_id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            style TEXT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.executemany(
        """
        INSERT INTO sydney_projects
        (project_id, user_id, title, description, created_at, updated_at,
         archived, visibility, org_id, notes, instructions, conflict_pin)
        VALUES (?, ?, ?, ?, ?, ?, 0, 'org', ?, ?, ?, ?)
        """,
        [
            ("project-existing", "owner-1", "Existing shared project",
             "Preserve me", "2026-10-01T00:00:00+00:00",
             "2026-10-02T00:00:00+00:00", org_id, "legacy notes",
             "legacy instructions", None),
        ],
    )
    conn.execute(
        "INSERT INTO sydney_project_chats VALUES (?, ?, ?, ?)",
        ("project-existing", "chat-existing", "owner-1", "2026-10-01T01:00:00+00:00"),
    )
    conn.execute(
        """
        INSERT INTO sydney_project_documents
        (document_id, project_id, user_id, filename, media_type, size_bytes,
         sha256, status, page_count, language, created_at, metadata)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("doc-existing", "project-existing", "owner-1", "brief.md",
         "text/markdown", 18, "abc123", "ready", 1, "en",
         "2026-10-01T02:00:00+00:00", "{}"),
    )
    conn.execute(
        "INSERT INTO sydney_project_collections VALUES (?, ?, ?, ?)",
        ("project-existing", "collection-existing", "owner-1",
         "2026-10-01T03:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO sydney_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("summary-existing", "doc-existing", "project-existing", "owner-1",
         "executive", "executive", "Existing summary",
         "2026-10-01T04:00:00+00:00"),
    )
    conn.commit()
    conn.close()


def test_prompt09_migration_preserves_populated_preexisting_database(tmp_path):
    orgs = OrgService(tmp_path / "sydney_orgs.sqlite3")
    org = orgs.create_org("owner-1", "Existing organization")
    org_id = org["org_id"]
    orgs.add_member(org_id, "owner-1", "admin-1", "admin")
    projects_path = tmp_path / "sydney_projects.sqlite3"
    _create_pre_prompt09_database(projects_path, org_id)

    service = ProjectService(projects_path)
    project = service.get_project("project-existing", "owner-1")
    assert project.title == "Existing shared project"
    assert project.description == "Preserve me"
    assert project.objective == ""
    assert project.status == "planning"
    assert project.next_milestone == ""
    assert project.key_questions == []
    assert project.org_id == org_id
    assert project.visibility == "org"
    assert service.get_notes("project-existing", "owner-1") == "legacy notes"
    assert project.instructions == "legacy instructions"
    assert service.project_access("project-existing", "admin-1")["role"] == "admin"
    assert service.list_chats("project-existing", "owner-1") == ["chat-existing"]
    documents = service.list_documents("project-existing", "owner-1")
    assert len(documents) == 1
    assert documents[0]["document_id"] == "doc-existing"
    assert documents[0]["filename"] == "brief.md"
    assert service.list_collection_refs("project-existing", "owner-1") == [
        "collection-existing"]
    assert service.list_summaries("owner-1")[0]["summary_id"] == "summary-existing"
    assert service.list_tasks("project-existing", "owner-1") == []
    assert service.list_decisions("project-existing", "owner-1") == []
    assert service.list_risks("project-existing", "owner-1") == []
    assert service.list_milestones("project-existing", "owner-1") == []
    service.close()

    repeated = ProjectService(projects_path)
    assert repeated.get_project("project-existing", "owner-1").key_questions == []
    assert repeated.list_chats("project-existing", "owner-1") == ["chat-existing"]
    task = repeated.create_task("project-existing", "owner-1", "Migration remains usable")
    assert task["title"] == "Migration remains usable"
    with repeated._connection:
        counts = {
            table: repeated._connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE project_id=?",
                ("project-existing",),
            ).fetchone()[0]
            for table in (
                "sydney_project_tasks",
                "sydney_project_decisions",
                "sydney_project_risks",
                "sydney_project_milestones",
            )
        }
    assert counts == {
        "sydney_project_tasks": 1,
        "sydney_project_decisions": 0,
        "sydney_project_risks": 0,
        "sydney_project_milestones": 0,
    }
    assert repeated.list_summaries("owner-1")[0]["summary_id"] == "summary-existing"
    repeated.close()


def test_actor_migration_keeps_legacy_activity_readable(tmp_path):
    database_path = tmp_path / "sydney_projects.sqlite3"
    service = ProjectService(database_path)
    project = service.create_project("owner-1", "Legacy actor project")
    service.update_project(
        project.project_id, "owner-1", objective="Updated by admin",
        actor_id="admin-1")
    task = service.create_task(
        project.project_id, "owner-1", "Legacy task", actor_id="admin-1")
    service.update_task(
        project.project_id, "owner-1", task["task_id"],
        status="doing", actor_id="admin-1")
    decision = service.create_decision(
        project.project_id, "owner-1", "Legacy decision",
        actor_id="admin-1")
    service.update_decision(
        project.project_id, "owner-1", decision["decision_id"],
        status="decided", actor_id="admin-1")
    risk = service.create_risk(
        project.project_id, "owner-1", "Legacy risk", actor_id="admin-1")
    service.update_risk(
        project.project_id, "owner-1", risk["risk_id"],
        status="mitigating", actor_id="admin-1")
    milestone = service.create_milestone(
        project.project_id, "owner-1", "Legacy milestone",
        actor_id="admin-1")
    service.update_milestone(
        project.project_id, "owner-1", milestone["milestone_id"],
        done=True, actor_id="admin-1")
    document_id = service.add_document(
        project.project_id, "owner-1", "legacy.md", "upload",
        12, "digest", actor_id="admin-1")
    service.update_document_status(
        document_id, "owner-1", "ready", actor_id="admin-1")
    service.save_summary(
        document_id, project.project_id, "owner-1", "summary",
        "Legacy summary", actor_id="admin-1")
    service.close()

    legacy_actor_columns = {
        "sydney_projects": ("updated_by",),
        "sydney_project_documents": ("created_by", "updated_by"),
        "sydney_project_tasks": ("created_by", "updated_by"),
        "sydney_project_decisions": ("created_by", "updated_by"),
        "sydney_project_risks": ("created_by", "updated_by"),
        "sydney_project_milestones": ("created_by", "updated_by"),
        "sydney_summaries": ("created_by",),
    }
    conn = sqlite3.connect(database_path)
    for table, columns in legacy_actor_columns.items():
        for column in columns:
            conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.commit()
    conn.close()

    migrated = ProjectService(database_path)
    for table, columns in legacy_actor_columns.items():
        present = {
            row[1] for row in migrated._connection.execute(
                f"PRAGMA table_info({table})")
        }
        assert set(columns) <= present

    runtime = SimpleNamespace(
        flags={"sydney_projects_v1": True},
        workspace=SimpleNamespace(projects=migrated),
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(sydney=runtime, platform=None)))
    events = project_activity(
        project.project_id, request,
        p=Principal(user={"user_id": "owner-1"}, via="session"))["events"]

    def actor_for(action: str, detail: str) -> str:
        event = next(event for event in events
                     if event["action"] == action and event["detail"] == detail)
        return event["actor"]

    assert [event["action"] for event in events].count("project.created") == 1
    assert [event["action"] for event in events].count("project.updated") == 1
    assert actor_for("project.created", project.title) == "owner-1"
    assert actor_for("project.updated", project.title) == "owner-1"
    for action, detail in (
        ("task.created", task["task_id"]),
        ("task.updated", task["task_id"]),
        ("decision.created", decision["decision_id"]),
        ("decision.updated", decision["decision_id"]),
        ("risk.created", risk["risk_id"]),
        ("risk.updated", risk["risk_id"]),
        ("milestone.created", milestone["milestone_id"]),
        ("milestone.completed", milestone["milestone_id"]),
    ):
        assert actor_for(action, detail) == "owner-1"
    assert actor_for("document.uploaded", "legacy.md") == "owner-1"
    assert actor_for("document.status_changed", "legacy.md -> ready") == "owner-1"
    assert actor_for("summary.created", "summary") == "owner-1"
    migrated.close()
