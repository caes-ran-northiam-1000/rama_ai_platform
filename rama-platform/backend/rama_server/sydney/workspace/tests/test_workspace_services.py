import tempfile
from pathlib import Path
from types import SimpleNamespace

from services.projects_service import ProjectService
from services.document_intelligence_service import (
    DocumentIntelligenceService,
    ParsedDocument,
)
from export.chat_export_service import ChatExportService
from speech.speech_service import SpeechService
import pytest
from rama_server.security import Principal
from rama_server.sydney.workspace.routers.workspace import _iso_epoch, project_activity


def test_project_is_user_scoped():
    with tempfile.TemporaryDirectory() as directory:
        service = ProjectService(Path(directory) / "projects.sqlite3")
        project = service.create_project("user1", "Research", "Treaty review")
        assert project.user_id == "user1"

        service.add_chat(project.project_id, "user1", "chat1")
        assert service.list_chats(project.project_id, "user1") == ["chat1"]

        with pytest.raises(KeyError):
            service.list_chats(project.project_id, "user2")
        service.close()


def test_document_type_and_size_validation():
    service = DocumentIntelligenceService()
    with pytest.raises(ValueError):
        service.validate_upload("malware.exe", 10, b"x")
    with pytest.raises(ValueError):
        service.validate_upload("large.pdf", 26 * 1024 * 1024, b"x")
    assert service.validate_upload("notes.md", 10, b"# Notes") == ".md"


def test_chat_markdown_export():
    chat = {
        "title": "Treaty review",
        "messages": [
            {"role": "user", "content": "What are the main obligations?"},
            {
                "role": "assistant",
                "content": "The treaty requires reporting. [doc_1]",
                "sources": [{"id": "doc_1"}],
            },
        ],
    }
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "chat.md"
        ChatExportService().export_chat_markdown(chat, output)
        text = output.read_text(encoding="utf-8")
        assert "# Treaty review" in text
        assert "## User" in text
        assert "`doc_1`" in text


def test_project_zip_export():
    project = {"project_id": "p1", "title": "Research", "description": "Test"}
    chats = [{"title": "Chat", "messages": [{"role": "user", "content": "Hello"}]}]
    documents = [{"document_id": "d1", "filename": "notes.md"}]
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "project.zip"
        ChatExportService().export_project_zip(project, chats, documents, output)
        assert output.exists()


def test_read_aloud_plan():
    service = SpeechService()
    plan = service.plan_read_aloud("First sentence. Second sentence!")
    assert plan.sentences == ["First sentence.", "Second sentence!"]
    with pytest.raises(ValueError):
        service.plan_read_aloud("Text", rate=2.0)


def test_project_overview_and_child_domains_persist():
    with tempfile.TemporaryDirectory() as directory:
        service = ProjectService(Path(directory) / "projects.sqlite3")
        project = service.create_project(
            "user1", "Durable project", "A real workspace",
            objective="Ship the result",
            status="active",
            next_milestone="Beta",
            key_questions=["What remains uncertain?"],
        )
        assert project.objective == "Ship the result"
        assert project.status == "active"
        assert project.next_milestone == "Beta"
        assert project.key_questions == ["What remains uncertain?"]

        updated = service.update_project(
            project.project_id, "user1",
            objective="Launch",
            status="review",
            next_milestone="Production",
            key_questions=["Will it scale?", "Is it secure?"],
        )
        assert updated.objective == "Launch"
        assert updated.status == "review"
        assert updated.key_questions == ["Will it scale?", "Is it secure?"]

        task = service.create_task(project.project_id, "user1", "Prepare release")
        task = service.update_task(project.project_id, "user1", task["task_id"],
                                   status="doing", owner="Kevin")
        assert task["status"] == "doing"
        assert task["owner"] == "Kevin"

        decision = service.create_decision(
            project.project_id, "user1", "Use staged rollout",
            "Reduces release risk.")
        decision = service.update_decision(
            project.project_id, "user1", decision["decision_id"],
            status="decided")
        assert decision["status"] == "decided"

        risk = service.create_risk(
            project.project_id, "user1", "Migration delay",
            likelihood="medium", severity="high",
            mitigation="Add rollback checks")
        risk = service.update_risk(
            project.project_id, "user1", risk["risk_id"],
            status="mitigating")
        assert risk["status"] == "mitigating"

        milestone = service.create_milestone(
            project.project_id, "user1", "Production launch", "2026-12-15")
        milestone = service.update_milestone(
            project.project_id, "user1", milestone["milestone_id"], done=True)
        assert milestone["done"] == 1

        reopened = service.get_project(project.project_id, "user1")
        assert reopened.objective == "Launch"
        assert len(service.list_tasks(project.project_id, "user1")) == 1
        assert len(service.list_decisions(project.project_id, "user1")) == 1
        assert len(service.list_risks(project.project_id, "user1")) == 1
        assert len(service.list_milestones(project.project_id, "user1")) == 1
        assert len(service.list_project_activity(project.project_id, "user1")) >= 6

        with pytest.raises(KeyError):
            service.list_tasks(project.project_id, "user2")
        service.close()


def test_project_activity_deduplicates_project_events_and_keeps_child_events():
    with tempfile.TemporaryDirectory() as directory:
        service = ProjectService(Path(directory) / "projects.sqlite3")
        project = service.create_project("user1", "Activity project")
        service.update_project(project.project_id, "user1", title="Updated activity project")
        task = service.create_task(project.project_id, "user1", "Prepare release")
        decision = service.create_decision(project.project_id, "user1", "Use staged rollout")
        risk = service.create_risk(project.project_id, "user1", "Migration delay")
        milestone = service.create_milestone(project.project_id, "user1", "Production launch")
        service.update_task(project.project_id, "user1", task["task_id"], status="doing")
        service.update_decision(project.project_id, "user1", decision["decision_id"],
                                status="decided")
        service.update_risk(project.project_id, "user1", risk["risk_id"],
                            status="mitigating")
        service.update_milestone(project.project_id, "user1", milestone["milestone_id"],
                                 done=True)
        service_events = service.list_project_activity(project.project_id, "user1")

        runtime = SimpleNamespace(
            flags={"sydney_projects_v1": True},
            workspace=SimpleNamespace(projects=service),
        )
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(sydney=runtime, platform=None)))
        result = project_activity(
            project.project_id, request,
            p=Principal(user={"user_id": "user1"}, via="session"))
        events = result["events"]

        assert [event["action"] for event in events].count("project.created") == 1
        assert [event["action"] for event in events].count("project.updated") == 1
        expected_children = {
            (event["action"], event["detail"], event["actor"]): _iso_epoch(event["ts"])
            for event in service_events
            if event["action"] not in ("project.created", "project.updated")
        }
        actual_children = {
            (event["action"], event["detail"], event["actor"]): event["ts"]
            for event in events
            if event["action"].split(".", 1)[0] in {
                "task", "decision", "risk", "milestone"}
        }
        assert actual_children == expected_children
        assert {detail for action, detail, _ in actual_children if action.endswith(".created")} == {
            task["task_id"], decision["decision_id"],
            risk["risk_id"], milestone["milestone_id"]}
        service.close()


def test_project_activity_records_actors_separately_from_owner_scope():
    with tempfile.TemporaryDirectory() as directory:
        service = ProjectService(Path(directory) / "projects.sqlite3")
        project = service.create_project("owner", "Shared activity project")
        service.update_project(
            project.project_id, "owner", objective="Owner edit",
            actor_id="owner")
        owner_task = service.create_task(
            project.project_id, "owner", "Owner task", actor_id="owner")

        service.update_project(
            project.project_id, "owner", objective="Admin edit",
            actor_id="admin")
        admin_task = service.create_task(
            project.project_id, "owner", "Admin task", actor_id="admin")
        admin_task = service.update_task(
            project.project_id, "owner", admin_task["task_id"],
            status="doing", actor_id="admin")
        admin_decision = service.create_decision(
            project.project_id, "owner", "Admin decision",
            actor_id="admin")
        admin_decision = service.update_decision(
            project.project_id, "owner", admin_decision["decision_id"],
            status="decided", actor_id="admin")
        admin_risk = service.create_risk(
            project.project_id, "owner", "Admin risk", actor_id="admin")
        admin_risk = service.update_risk(
            project.project_id, "owner", admin_risk["risk_id"],
            status="mitigating", actor_id="admin")
        admin_milestone = service.create_milestone(
            project.project_id, "owner", "Admin milestone", actor_id="admin")
        admin_milestone = service.update_milestone(
            project.project_id, "owner", admin_milestone["milestone_id"],
            done=True, actor_id="admin")

        document_id = service.add_document(
            project.project_id, "owner", "admin-brief.md", "upload",
            12, "digest", actor_id="admin")
        service.update_document_status(
            document_id, "owner", "ready", actor_id="admin")
        service.save_summary(
            document_id, project.project_id, "owner", "summary",
            "Summary created by admin", actor_id="admin")

        stored_task = service.get_task(
            project.project_id, "owner", admin_task["task_id"])
        assert stored_task["user_id"] == "owner"
        assert stored_task["created_by"] == "admin"
        assert stored_task["updated_by"] == "admin"

        runtime = SimpleNamespace(
            flags={"sydney_projects_v1": True},
            workspace=SimpleNamespace(projects=service),
        )
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(sydney=runtime, platform=None)))
        events = project_activity(
            project.project_id, request,
            p=Principal(user={"user_id": "owner"}, via="session"))["events"]

        def actor_for(action: str, detail: str) -> str:
            event = next(event for event in events
                         if event["action"] == action and event["detail"] == detail)
            return event["actor"]

        assert service.get_project(project.project_id, "owner").user_id == "owner"
        assert actor_for("project.created", project.title) == "owner"
        assert actor_for("project.updated", project.title) == "admin"
        assert actor_for("task.created", owner_task["task_id"]) == "owner"
        for action, record, field in (
            ("task.created", admin_task, "task_id"),
            ("task.updated", admin_task, "task_id"),
            ("decision.created", admin_decision, "decision_id"),
            ("decision.updated", admin_decision, "decision_id"),
            ("risk.created", admin_risk, "risk_id"),
            ("risk.updated", admin_risk, "risk_id"),
            ("milestone.created", admin_milestone, "milestone_id"),
            ("milestone.completed", admin_milestone, "milestone_id"),
        ):
            assert actor_for(action, record[field]) == "admin"
        assert actor_for("document.uploaded", "admin-brief.md") == "admin"
        assert actor_for("document.status_changed", "admin-brief.md -> ready") == "admin"
        assert actor_for("summary.created", "summary") == "admin"
        service.close()


def test_delete_project_removes_its_summaries_only():
    with tempfile.TemporaryDirectory() as directory:
        service = ProjectService(Path(directory) / "projects.sqlite3")
        deleted_project = service.create_project("user1", "Deleted project")
        retained_project = service.create_project("user1", "Retained project")
        deleted_summary = service.save_summary(
            "doc-deleted", deleted_project.project_id, "user1",
            "summary", "Project-owned summary")
        retained_summary = service.save_summary(
            "doc-retained", retained_project.project_id, "user1",
            "summary", "Other project's summary")

        result = service.delete_project(deleted_project.project_id, "user1")

        assert result["project_id"] == deleted_project.project_id
        summaries = service.list_summaries("user1")
        assert [summary["summary_id"] for summary in summaries] == [retained_summary]
        assert deleted_summary not in {summary["summary_id"] for summary in summaries}
        service.close()
