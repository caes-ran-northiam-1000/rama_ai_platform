"""Sydney Workspace API — /api/sydney/workspace/*

User-scoped projects, documents, summaries, treaty analysis, project Q&A,
export, and speech planning. All routes require authentication; every entity
is checked against the caller's user_id. Feature-flag gated per capability.
"""
from __future__ import annotations

from ....data_paths import layout_path
import hashlib
import logging
import secrets
import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from ....legacy.accounts import ConversationConflict
from ....security import Principal, require_user
from ...integration import RamaSydneyRuntime

router = APIRouter()
log = logging.getLogger(__name__)


def _runtime(request: Request) -> tuple[RamaSydneyRuntime, Any]:
    rt = getattr(request.app.state, "sydney", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="Sydney overlay is not enabled.")
    ws = rt.workspace
    if ws is None:
        raise HTTPException(status_code=404, detail="Sydney workspace is disabled.")
    return rt, ws


def _flag(rt: RamaSydneyRuntime, name: str) -> None:
    if not rt.flags.get(name):
        raise HTTPException(status_code=404, detail="Sydney feature is disabled.")


class CreateProjectRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    org_id: str | None = Field(default=None, max_length=100)
    visibility: str | None = Field(default=None, pattern="^(private|org)$")
    objective: str = Field(default="", max_length=5000)
    status: str = Field(default="planning", pattern="^(planning|active|review|done)$")
    next_milestone: str = Field(default="", max_length=500)
    key_questions: list[str] = Field(default_factory=list, max_length=100)


class AddChatRequest(BaseModel):
    chat_id: str = Field(min_length=1, max_length=100)


class SummarizeRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=100)
    style: str = Field(default="executive",
                       pattern="^(executive|detailed|sectioned|critical)$")
    max_words: int = Field(default=500, ge=50, le=5000)


class TreatyRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=100)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] = Field(default_factory=list, max_length=50)
    conversation_context: str = Field(default="", max_length=16000)


class ExportRequest(BaseModel):
    format: str = Field(pattern="^(md|pdf|docx)$")


class ReadAloudRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200000)
    rate: float = Field(default=1.0)


class BatchDocumentsRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=50)


class BatchSummarizeRequest(BaseModel):
    document_ids: list[str] = Field(min_length=1, max_length=50)
    style: str = Field(default="executive",
                       pattern="^(executive|detailed|sectioned|critical)$")
    max_words: int = Field(default=500, ge=50, le=5000)


class ForkChatRequest(BaseModel):
    upto_message_id: str = Field(min_length=1, max_length=64)


class ProjectCollectionsRequest(BaseModel):
    collection_ids: list[str] = Field(default_factory=list, max_length=50)


class ConflictPinRequest(BaseModel):
    document_id: str | None = Field(default=None, max_length=100)


# ---- projects ---------------------------------------------------------------

def _project_access(request: Request, ws: Any, rt: RamaSydneyRuntime,
                    project_id: str, user_id: str,
                    write: bool = False) -> tuple[Any, str]:
    """Resolve project access for org-shared projects (sydney_orgs_v1).

    Returns ``(project, scope_user_id)`` where ``scope_user_id`` is the id all
    project-scoped service calls must use (the owner's id for shared access,
    so child rows stay in one consistent scope). Owner fast-path keeps legacy
    behavior identical. Raises 404 for missing/private/non-member projects
    and 403 when a read-only org member attempts a write.
    """
    try:
        return ws.projects.get_project(project_id, user_id), user_id
    except KeyError:
        pass
    if not rt.flags.get("sydney_orgs_v1"):
        raise HTTPException(status_code=404, detail="Project not found.")
    access = ws.projects.project_access(project_id, user_id)
    if access is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    if write and access["role"] not in ("owner", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Organization members have read-only access to this project.")
    project = ws.projects.get_project(project_id, access["owner_id"])
    return project, access["owner_id"]


@router.post("/projects")
def create_project(body: CreateProjectRequest, request: Request,
                   p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    if body.org_id or body.visibility == "org":
        _flag(rt, "sydney_orgs_v1")
    try:
        return ws.projects.create_project(
            p.user_id, body.title, body.description,
            org_id=body.org_id, visibility=body.visibility,
            objective=body.objective, status=body.status,
            next_milestone=body.next_milestone,
            key_questions=body.key_questions).as_dict()
    except KeyError:
        raise HTTPException(status_code=404,
                            detail="Organization not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/projects")
def list_projects(request: Request, scope: str = "mine",
                  p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    if scope != "mine":
        _flag(rt, "sydney_orgs_v1")
    try:
        projects = ws.projects.list_projects(p.user_id, scope=scope)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"projects": [pr.as_dict() for pr in projects]}


@router.get("/projects/{project_id}")
def get_project(project_id: str, request: Request,
                p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        project, scope_uid = _project_access(request, ws, rt, project_id,
                                             p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    return {**project.as_dict(),
            "chats": ws.projects.list_chats(project_id, scope_uid),
            "documents": ws.projects.list_documents(project_id, scope_uid),
            "tasks": ws.projects.list_tasks(project_id, scope_uid),
            "decisions": ws.projects.list_decisions(project_id, scope_uid),
            "risks": ws.projects.list_risks(project_id, scope_uid),
            "milestones": ws.projects.list_milestones(project_id, scope_uid)}


@router.get("/projects/{project_id}/stats")
@router.post("/projects/{project_id}/stats")
def project_stats(project_id: str, request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
        return ws.project_stats(project_id, scope_uid)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.post("/projects/{project_id}/chats")
def add_chat(project_id: str, body: AddChatRequest, request: Request,
             p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        # ownership: the conversation must belong to the caller (404-safe)
        request.app.state.accounts.load_conversation(p.user_id, body.chat_id)
    except (KeyError, ValueError):
        raise HTTPException(status_code=404, detail="Chat not found.") from None
    try:
        ws.projects.add_chat(project_id, p.user_id, body.chat_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    return {"project_id": project_id, "chat_id": body.chat_id, "linked": True}


class ArchiveRequest(BaseModel):
    archived: bool = True


class UpdateProjectRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    instructions: str | None = Field(default=None, max_length=20000)
    objective: str | None = Field(default=None, max_length=5000)
    status: str | None = Field(default=None, pattern="^(planning|active|review|done)$")
    next_milestone: str | None = Field(default=None, max_length=500)
    key_questions: list[str] | None = Field(default=None, max_length=100)


@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: UpdateProjectRequest, request: Request,
                   p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    instructions = body.instructions
    if instructions is not None and not rt.flags.get("sydney_project_instructions_v1"):
        instructions = None  # flag off: field accepted but ignored
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.update_project(project_id, scope_uid,
                                          body.title, body.description,
                                          instructions, body.objective,
                                          body.status, body.next_milestone,
                                          body.key_questions,
                                          actor_id=p.user_id).as_dict()
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


class CreateProjectTaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    owner: str = Field(default="", max_length=200)
    due_date: str | None = Field(default=None, max_length=32)


class UpdateProjectTaskRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    status: str | None = Field(default=None, pattern="^(todo|doing|done)$")
    owner: str | None = Field(default=None, max_length=200)
    due_date: str | None = Field(default=None, max_length=32)


class CreateProjectDecisionRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    rationale: str = Field(default="", max_length=20000)


class UpdateProjectDecisionRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    rationale: str | None = Field(default=None, max_length=20000)
    status: str | None = Field(default=None, pattern="^(open|decided|superseded)$")


class CreateProjectRiskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    likelihood: str = Field(default="medium", pattern="^(low|medium|high)$")
    severity: str = Field(default="medium", pattern="^(low|medium|high)$")
    mitigation: str = Field(default="", max_length=20000)


class UpdateProjectRiskRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    likelihood: str | None = Field(default=None, pattern="^(low|medium|high)$")
    severity: str | None = Field(default=None, pattern="^(low|medium|high)$")
    mitigation: str | None = Field(default=None, max_length=20000)
    status: str | None = Field(default=None, pattern="^(open|mitigating|accepted|closed)$")


class CreateProjectMilestoneRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    target_date: str | None = Field(default=None, max_length=32)


class UpdateProjectMilestoneRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    target_date: str | None = Field(default=None, max_length=32)
    done: bool | None = None


@router.post("/projects/{project_id}/tasks")
def create_project_task(project_id: str, body: CreateProjectTaskRequest,
                        request: Request,
                        p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.create_task(project_id, scope_uid, body.title,
                                       body.owner, body.due_date,
                                       actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/projects/{project_id}/tasks")
def list_project_tasks(project_id: str, request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id, p.user_id)
        return {"tasks": ws.projects.list_tasks(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.patch("/projects/{project_id}/tasks/{task_id}")
def update_project_task(project_id: str, task_id: str,
                        body: UpdateProjectTaskRequest, request: Request,
                        p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.update_task(project_id, scope_uid, task_id,
                                       body.status, body.title,
                                       body.owner, body.due_date,
                                       actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project resource not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/decisions")
def create_project_decision(project_id: str, body: CreateProjectDecisionRequest,
                            request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.create_decision(project_id, scope_uid,
                                           body.title, body.rationale,
                                           actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.get("/projects/{project_id}/decisions")
def list_project_decisions(project_id: str, request: Request,
                           p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id, p.user_id)
        return {"decisions": ws.projects.list_decisions(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.patch("/projects/{project_id}/decisions/{decision_id}")
def update_project_decision(project_id: str, decision_id: str,
                            body: UpdateProjectDecisionRequest, request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.update_decision(project_id, scope_uid, decision_id,
                                           body.status, body.title, body.rationale,
                                           actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project resource not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/risks")
def create_project_risk(project_id: str, body: CreateProjectRiskRequest,
                        request: Request,
                        p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.create_risk(project_id, scope_uid, body.title,
                                       body.likelihood, body.severity,
                                       body.mitigation, actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/projects/{project_id}/risks")
def list_project_risks(project_id: str, request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id, p.user_id)
        return {"risks": ws.projects.list_risks(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.patch("/projects/{project_id}/risks/{risk_id}")
def update_project_risk(project_id: str, risk_id: str,
                        body: UpdateProjectRiskRequest, request: Request,
                        p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.update_risk(project_id, scope_uid, risk_id,
                                       body.status, body.title,
                                       body.likelihood, body.severity,
                                       body.mitigation, actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project resource not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/milestones")
def create_project_milestone(project_id: str, body: CreateProjectMilestoneRequest,
                             request: Request,
                             p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.create_milestone(project_id, scope_uid, body.title,
                                            body.target_date, actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/projects/{project_id}/milestones")
def list_project_milestones(project_id: str, request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id, p.user_id)
        return {"milestones": ws.projects.list_milestones(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.patch("/projects/{project_id}/milestones/{milestone_id}")
def update_project_milestone(project_id: str, milestone_id: str,
                             body: UpdateProjectMilestoneRequest, request: Request,
                             p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return ws.projects.update_milestone(project_id, scope_uid, milestone_id,
                                            body.title, body.target_date, body.done,
                                            actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project resource not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/projects/{project_id}/archive")
def archive_project(project_id: str, body: ArchiveRequest, request: Request,
                    p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        ws.projects.set_archived(project_id, scope_uid, body.archived,
                                 actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    return {"project_id": project_id, "archived": body.archived}


@router.delete("/projects/{project_id}")
def delete_project(project_id: str, request: Request,
                   p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        return ws.projects.delete_project(project_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


# ---- project activity ---------------------------------------------------------

def _iso_epoch(ts: Any) -> float:
    """Best-effort ISO-8601/epoch -> epoch seconds (0.0 on failure)."""
    if isinstance(ts, (int, float)):
        return float(ts)
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _sydney_project_events(ws: Any, project_id: str, user_id: str) -> list[dict]:
    """Derive activity events from the sydney workspace tables.

    Covers project create/update, document upload/status, chat links,
    summaries, and canvas updates — all user-scoped via the projects DB.
    """
    events: list[dict] = []
    conn = ws.projects._connection  # noqa: SLF001 - same package

    def rows(sql: str, args: tuple) -> list[dict]:
        try:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        except Exception:  # noqa: BLE001 - additive tables may not exist yet
            return []

    for r in rows(
            "SELECT user_id, updated_by, created_at, updated_at, title FROM sydney_projects"
            " WHERE project_id=? AND user_id=?", (project_id, user_id)):
        events.append({"ts": _iso_epoch(r["created_at"]), "actor": r["user_id"],
                       "action": "project.created",
                       "detail": r.get("title") or project_id})
        if r.get("updated_at") and r["updated_at"] != r["created_at"]:
            events.append({"ts": _iso_epoch(r["updated_at"]),
                           "actor": r.get("updated_by") or r["user_id"],
                           "action": "project.updated",
                           "detail": r.get("title") or project_id})
    for r in rows(
            "SELECT document_id, user_id, created_by, updated_by, filename, status,"
            " created_at, updated_at"
            " FROM sydney_project_documents"
            " WHERE project_id=? AND user_id=? AND status != 'deleted'",
            (project_id, user_id)):
        created_actor = r.get("created_by") or r["user_id"]
        events.append({"ts": _iso_epoch(r["created_at"]), "actor": created_actor,
                       "action": "document.uploaded",
                       "detail": r.get("filename") or r["document_id"]})
        if r.get("updated_at") and r["updated_at"] != r["created_at"]:
            events.append({"ts": _iso_epoch(r["updated_at"]),
                           "actor": r.get("updated_by") or created_actor,
                           "action": "document.status_changed",
                           "detail": f"{r.get('filename') or r['document_id']} -> {r.get('status')}"})
    for r in rows(
            "SELECT chat_id, added_at FROM sydney_project_chats"
            " WHERE project_id=? AND user_id=?", (project_id, user_id)):
        events.append({"ts": _iso_epoch(r["added_at"]), "actor": user_id,
                       "action": "chat.linked", "detail": r["chat_id"]})
    for r in rows(
            "SELECT user_id, created_by, kind, style, created_at FROM sydney_summaries"
            " WHERE project_id=? AND user_id=?", (project_id, user_id)):
        events.append({"ts": _iso_epoch(r["created_at"]),
                       "actor": r.get("created_by") or r["user_id"],
                       "action": "summary.created",
                       "detail": r.get("style") or r.get("kind") or "summary"})
    for r in rows(
            "SELECT updated_at FROM sydney_project_canvas"
            " WHERE project_id=? AND user_id=?", (project_id, user_id)):
        events.append({"ts": _iso_epoch(r["updated_at"]), "actor": user_id,
                       "action": "canvas.updated", "detail": project_id})
    return events


@router.get("/projects/{project_id}/activity")
def project_activity(project_id: str, request: Request, limit: int = 200,
                     p: Principal = Depends(require_user)) -> dict:
    """Project activity feed: sydney workspace events merged with the
    platform activity log rows that reference this project (best-effort)."""
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    cap = min(max(int(limit), 1), 500)
    events = _sydney_project_events(ws, project_id, scope_uid)
    try:
        for event in ws.projects.list_project_activity(project_id, scope_uid, cap):
            # Project create/update are already derived above, with the
            # project title as detail. Keep the service's child-domain events.
            if event["action"] in ("project.created", "project.updated"):
                continue
            events.append({
                "ts": _iso_epoch(event["ts"]),
                "actor": event["actor"],
                "action": event["action"],
                "detail": event["detail"],
            })
    except Exception:  # noqa: BLE001 - additive child activity is best-effort
        pass
    platform = getattr(request.app.state, "platform", None)
    if platform is not None:
        try:
            for row in platform.query_activity(
                    user_id=p.user_id, q=project_id, limit=cap):
                events.append({
                    "ts": float(row.get("ts") or 0.0),
                    "actor": row.get("username") or row.get("user_id") or "user",
                    "action": row.get("action") or row.get("category") or "http",
                    "detail": row.get("detail") or row.get("path") or "",
                    "status": row.get("status"),
                })
        except Exception:  # noqa: BLE001 - platform merge is best-effort
            pass
    events.sort(key=lambda e: e.get("ts") or 0.0, reverse=True)
    return {"project_id": project_id, "events": events[:cap]}


# ---- documents ---------------------------------------------------------------

@router.post("/projects/{project_id}/documents")
async def upload_document(project_id: str, request: Request,
                          file: UploadFile = File(...),
                          title: str = Form(""),
                          p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    content = await file.read()
    filename = file.filename or "upload"
    try:
        suffix = ws.validate_upload(filename, len(content))
        digest = hashlib.sha256(content).hexdigest()
        document_id = ws.projects.add_document(
            project_id=project_id, user_id=scope_uid, filename=filename,
            media_type="upload", size_bytes=len(content), sha256=digest,
            metadata={"title": title}, actor_id=p.user_id)
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    # durable path: hand parsing to the sydney job workers so the request
    # thread never blocks on extraction. The worker gets cooperative
    # cancel/progress via the job context and document_status() already
    # surfaces queued/running parse jobs. Falls back to inline parsing when
    # the job runtime is unavailable or enqueue fails.
    jobs = None
    if rt.flags.get("sydney_jobs_v1"):
        try:
            jobs = rt.jobs
        except Exception:  # noqa: BLE001 - never break uploads on job runtime
            log.warning("sydney job runtime unavailable; parsing inline",
                        exc_info=True)
            jobs = None
    if jobs is not None:
        updir = layout_path(ws.data_root, "sydney/uploads", "sydney_uploads")
        updir.mkdir(parents=True, exist_ok=True)
        tmp = updir / f"{secrets.token_hex(12)}{suffix}"
        tmp.write_bytes(content)
        try:
            job = jobs.enqueue(
                "sydney.parse_document",
                {"target": "sydney",
                 "document_id": document_id,
                 "user_id": scope_uid,
                 "file_path": str(tmp),
                 "filename": filename},
                idempotency_key=f"sydney.parse_document:{document_id}:sydney")
        except Exception:  # noqa: BLE001 - fall back to inline parsing
            tmp.unlink(missing_ok=True)
            log.warning("failed to enqueue sydney parse job; parsing inline",
                        exc_info=True)
        else:
            return {"document_id": document_id, "project_id": project_id,
                    "filename": filename,
                    "accepted": True, "status": "queued",
                    "parse_status": "queued",
                    "job_id": job["job_id"], "job_status": job["status"]}
    try:
        parsed = ws.parse_upload(document_id, filename, content)
        ws.projects.update_document_status(
            document_id, scope_uid, "ready", actor_id=p.user_id)
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"document_id": document_id, "project_id": project_id, **parsed}


@router.post("/projects/{project_id}/documents/{document_id}/index")
def index_document(project_id: str, document_id: str, request: Request,
                   p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    # durable path: chunk+embed+index on the sydney job workers. Pre-validate
    # ownership/parse state so errors still surface synchronously.
    jobs = rt.jobs if rt.flags.get("sydney_jobs_v1") else None
    if jobs is not None:
        try:
            ws._load_parsed(document_id, scope_uid)  # noqa: SLF001
        except PermissionError:
            raise HTTPException(status_code=403, detail="Forbidden.") from None
        except KeyError:
            raise HTTPException(status_code=404, detail="Document not found.") from None
        try:
            ws.projects.update_document_status(
                document_id, scope_uid, "parsing", actor_id=p.user_id)
        except Exception:  # noqa: BLE001 - status hint is best-effort
            pass
        try:
            job = jobs.enqueue(
                "sydney.index_document",
                {"document_id": document_id, "project_id": project_id,
                 "user_id": scope_uid, "actor_id": p.user_id},
                idempotency_key=f"sydney.index_document:{project_id}:{document_id}")
        except Exception:  # noqa: BLE001 - fall back to inline indexing
            try:
                ws.projects.update_document_status(
                    document_id, scope_uid, "ready", actor_id=p.user_id)
            except Exception:  # noqa: BLE001
                pass
            return _index_inline(ws, document_id, project_id, scope_uid, p.user_id)
        return {"document_id": document_id, "project_id": project_id,
                "job_id": job["job_id"], "job_status": job["status"],
                "accepted": True, "status": "queued"}
    return _index_inline(ws, document_id, project_id, scope_uid, p.user_id)


def _index_inline(ws: Any, document_id: str, project_id: str,
                  user_id: str, actor_id: str | None = None) -> dict:
    try:
        return ws.index_document_chunks(
            document_id, user_id, project_id, actor_id=actor_id)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Forbidden.") from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def _batch_documents(ws: Any, project_id: str, user_id: str,
                     document_ids: list[str]) -> tuple[list[str], list[str], dict[str, str]]:
    """Validate requested ids against project membership + ownership + parsed content.

    Returns (ready, skipped, errors): ready ids can be processed; skipped ids do
    not belong to this user/project; errors maps id -> reason for docs that
    exist but cannot be processed (e.g. never parsed).
    """
    ready: list[str] = []
    skipped: list[str] = []
    errors: dict[str, str] = {}
    for raw in document_ids:
        did = str(raw).strip()
        if not did:
            continue
        if did in ready or did in skipped or did in errors:
            continue
        if (ws._document_project(did) != project_id  # noqa: SLF001
                or ws._document_owner(did) != user_id):  # noqa: SLF001
            skipped.append(did)
            continue
        try:
            ws._load_parsed(did, user_id)  # noqa: SLF001
        except KeyError:
            errors[did] = "document has no parsed content"
        except PermissionError:
            skipped.append(did)
        else:
            ready.append(did)
    return ready, skipped, errors


def _run_batch(rt: RamaSydneyRuntime, ws: Any, project_id: str, user_id: str,
               ready: list[str], skipped: list[str],
               errors: dict[str, str], kind: str,
               payload_for, inline_for) -> dict:
    """Enqueue durable jobs when the jobs runtime is available, else run inline."""
    enqueued: list[str] = []
    jobs = rt.jobs
    for did in ready:
        if jobs is not None:
            try:
                jobs.enqueue(kind, payload_for(did),
                             idempotency_key=f"{kind}:{project_id}:{did}")
                enqueued.append(did)
            except Exception as exc:  # noqa: BLE001 - report per-document
                errors[did] = str(exc)[:300]
        else:
            try:
                inline_for(did)
                enqueued.append(did)
            except Exception as exc:  # noqa: BLE001 - report per-document
                errors[did] = str(exc)[:300]
    return {"project_id": project_id, "enqueued": enqueued,
            "skipped": skipped, "errors": errors}


@router.post("/projects/{project_id}/batch-index")
def batch_index_documents(project_id: str, body: BatchDocumentsRequest,
                          request: Request,
                          p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    ready, skipped, errors = _batch_documents(
        ws, project_id, scope_uid, body.document_ids)
    return _run_batch(
        rt, ws, project_id, scope_uid, ready, skipped, errors,
        "sydney.index_document",
        payload_for=lambda did: {"document_id": did, "project_id": project_id,
                                  "user_id": scope_uid, "actor_id": p.user_id},
        inline_for=lambda did: ws.index_document_chunks(
            did, scope_uid, project_id, actor_id=p.user_id))


@router.post("/projects/{project_id}/batch-summarize")
def batch_summarize_documents(project_id: str, body: BatchSummarizeRequest,
                              request: Request,
                              p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_summaries_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    ready, skipped, errors = _batch_documents(
        ws, project_id, scope_uid, body.document_ids)
    return _run_batch(
        rt, ws, project_id, scope_uid, ready, skipped, errors,
        "sydney.summarize_document",
        payload_for=lambda did: {"document_id": did, "project_id": project_id,
                                  "user_id": scope_uid, "style": body.style,
                                  "max_words": body.max_words,
                                  "actor_id": p.user_id},
        inline_for=lambda did: ws.summarize(did, scope_uid, body.style,
                                            body.max_words, actor_id=p.user_id))


@router.delete("/documents/{document_id}")
def delete_document(document_id: str, request: Request,
                    p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    if ws._document_owner(document_id) != p.user_id:  # noqa: SLF001
        raise HTTPException(status_code=404, detail="Document not found.")
    ws.projects.update_document_status(document_id, p.user_id, "deleted",
                                       actor_id=p.user_id)
    return {"deleted": True, "document_id": document_id}


class NotesRequest(BaseModel):
    notes: str = Field(default="", max_length=100000)


@router.get("/projects/{project_id}/notes")
def get_notes(project_id: str, request: Request,
              p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
        return {"project_id": project_id,
                "notes": ws.get_notes(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.put("/projects/{project_id}/notes")
def set_notes(project_id: str, body: NotesRequest, request: Request,
              p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        return {"project_id": project_id,
                "notes": ws.set_notes(project_id, scope_uid, body.notes,
                                      actor_id=p.user_id)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.get("/documents/{document_id}/chunks")
def document_chunks(document_id: str, request: Request, limit: int = 200,
                    p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        return {"document_id": document_id,
                "chunks": ws.document_chunks(document_id, p.user_id, min(limit, 500))}
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except PermissionError:
        raise HTTPException(status_code=403, detail="Not your document.") from None


@router.get("/summaries")
def list_summaries(request: Request, project_id: str | None = None,
                   document_id: str | None = None,
                   p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_summaries_v1")
    return {"summaries": ws.list_summaries(p.user_id, project_id, document_id)}


@router.get("/documents/{document_id}")
def read_document(document_id: str, request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        return ws.read_document(document_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except PermissionError:
        raise HTTPException(status_code=403, detail="Not your document.") from None


@router.post("/documents/{document_id}/summarize")
def summarize_document(document_id: str, body: SummarizeRequest,
                       request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_summaries_v1")
    try:
        return ws.summarize(document_id, p.user_id, body.style, body.max_words)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Forbidden.") from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None


@router.post("/documents/{document_id}/treaty-analysis")
def treaty_analysis(document_id: str, request: Request,
                    p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_treaty_analysis_v1")
    try:
        return ws.analyze_treaty(document_id, p.user_id)
    except PermissionError:
        raise HTTPException(status_code=403, detail="Forbidden.") from None
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None


@router.post("/projects/{project_id}/ask")
def ask_project(project_id: str, body: AskRequest, request: Request,
                p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    return ws.ask(project_id, scope_uid, body.question,
                  body.document_ids, body.conversation_context)


# ---- conversation fork -------------------------------------------------------

@router.post("/chats/{chat_id}/fork")
def fork_chat(chat_id: str, body: ForkChatRequest, request: Request,
              p: Principal = Depends(require_user)) -> dict:
    """Fork a conversation at ``upto_message_id``.

    The source conversation keeps its full turn tree; its active leaf is moved
    to the fork message. A NEW conversation is created seeded with the active
    path up to that message so the user can continue a divergent branch.
    """
    rt, _ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    store = request.app.state.accounts
    try:
        conv = store.load_conversation(p.user_id, chat_id, with_tree=True)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=404,
                            detail="Conversation not found.") from None
    if conv.get("migration_failed"):
        raise HTTPException(status_code=409,
                            detail="Conversation could not be migrated for branching.")
    messages = [m for m in conv.get("messages") or [] if isinstance(m, dict)]
    if not any(m.get("schema_v") == 2 for m in messages):
        raise HTTPException(status_code=409,
                            detail="Conversation does not support branching yet.")
    by_id = {m.get("id"): m for m in messages}
    if body.upto_message_id not in by_id:
        raise HTTPException(status_code=404,
                            detail="Message not found in conversation.")
    # active path from the fork message up to the root
    path: list[dict] = []
    cur, seen = body.upto_message_id, set()
    while cur and cur in by_id and cur not in seen:
        seen.add(cur)
        node = by_id[cur]
        path.append(node)
        cur = node.get("parent_id")
    path.reverse()

    now = int(time.time() * 1000)
    # 1) leaf-switch the source conversation (tree preserved — no deletes)
    source = dict(conv)
    source["messages"] = messages
    source["schema_v"] = 2
    source["active_leaf_id"] = body.upto_message_id
    source["updatedAt"] = now
    try:
        store.save_conversation(p.user_id, source)
    except ConversationConflict:
        raise HTTPException(status_code=409,
                            detail="Conversation was modified elsewhere.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    # 2) new conversation seeded with the fork path
    forked = {
        "title": f"{conv.get('title') or 'Conversation'} (fork)",
        "messages": path,
        "updatedAt": now,
        "schema_v": 2,
        "active_leaf_id": body.upto_message_id,
        "branched_from": chat_id,
    }
    for key in ("project_id", "folder", "pinned"):
        if conv.get(key):
            forked[key] = conv[key]
    try:
        entry = store.save_conversation(p.user_id, forked)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

    return {
        "conversation_id": entry["id"],
        "forked_from": chat_id,
        "active_leaf_id": body.upto_message_id,
        "messages": [
            {"id": m.get("id"), "role": m.get("role"),
             "text": m.get("text"), "parent_id": m.get("parent_id")}
            for m in path
        ],
    }


# ---- project ↔ knowledge-collection references (B1) ---------------------------

def _collection_view(request: Request, p: Principal, project_id: str,
                     scope_uid: str | None = None) -> dict:
    """Referenced collections split into viewer-readable ids + hidden count."""
    rt, ws = _runtime(request)
    uid = scope_uid or p.user_id
    try:
        ws.projects.get_project(project_id, uid)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    stored = ws.projects.list_collection_refs(project_id, uid)
    visible = {c["collection_id"] for c in
               request.app.state.index.visible_collections(p.user_id)}
    readable = [cid for cid in stored if cid in visible]
    return {"collection_ids": readable, "hidden": len(stored) - len(readable)}


@router.get("/projects/{project_id}/collections")
def get_project_collections(project_id: str, request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_project_refs_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    return _collection_view(request, p, project_id, scope_uid)


@router.put("/projects/{project_id}/collections")
def put_project_collections(project_id: str, body: ProjectCollectionsRequest,
                            request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_project_refs_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    visible = {c["collection_id"] for c in
               request.app.state.index.visible_collections(p.user_id)}
    bad = [cid for cid in body.collection_ids if cid not in visible]
    if bad:
        raise HTTPException(status_code=404,
                            detail="One or more collections are not accessible.")
    ws.projects.set_collection_refs(project_id, scope_uid, body.collection_ids)
    return _collection_view(request, p, project_id, scope_uid)


# ---- chat → project lookup (B2) -------------------------------------------------

@router.get("/chats/{chat_id}/project")
def chat_project(chat_id: str, request: Request,
                 p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_projects_v1")
    found = ws.projects.get_chat_project(chat_id, p.user_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Chat is not linked to a project.")
    return found


# ---- document indexing status (B6) ----------------------------------------------

@router.get("/documents/{document_id}/status")
def document_status(document_id: str, request: Request,
                    p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_documents_v1")
    if ws._document_owner(document_id) != p.user_id:  # noqa: SLF001
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        return ws.document_status(document_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None


# ---- library (knowledge-store) document AI (B4) ---------------------------------

class LibrarySummarizeRequest(BaseModel):
    style: str = Field(default="executive",
                       pattern="^(executive|detailed|sectioned|critical)$")
    max_words: int = Field(default=500, ge=50, le=5000)


@router.post("/library/documents/{document_id}/summarize")
def library_summarize(document_id: str, body: LibrarySummarizeRequest,
                      request: Request,
                      p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_summaries_v1")
    try:
        return ws.library_summarize(document_id, p.user_id, body.style,
                                    body.max_words)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/library/documents/{document_id}/treaty-analysis")
def library_treaty_analysis(document_id: str, request: Request,
                            p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_treaty_analysis_v1")
    try:
        return ws.library_treaty_analysis(document_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.") from None


# ---- conflict pin (B8) ------------------------------------------------------------

@router.get("/projects/{project_id}/conflict-pin")
def get_conflict_pin(project_id: str, request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_conflict_pins_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
        return {"project_id": project_id,
                "conflict_pin": ws.projects.get_conflict_pin(project_id, scope_uid)}
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None


@router.put("/projects/{project_id}/conflict-pin")
def put_conflict_pin(project_id: str, body: ConflictPinRequest, request: Request,
                     p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_conflict_pins_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id, write=True)
        pin = ws.projects.set_conflict_pin(project_id, scope_uid, body.document_id,
                                           actor_id=p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project or document not found.") from None
    return {"project_id": project_id, "conflict_pin": pin}


# ---- export / speech -----------------------------------------------------------

@router.post("/chats/{chat_id}/export")
def export_chat(chat_id: str, body: ExportRequest, request: Request,
                p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_export_v1")
    try:
        conv = request.app.state.accounts.load_conversation(p.user_id, chat_id)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    out_dir = layout_path(rt.data_root, "sydney/exports", "sydney_exports") / p.user_id
    try:
        result = ws.export_chat(conv, body.format, out_dir)
        try:
            ws.artifacts.register_result(p.user_id, result)
        except Exception:  # noqa: BLE001 - tracking must not break export
            pass
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/exports")
def list_exports(request: Request,
                 p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_export_v1")
    try:
        return {"exports": ws.artifacts.list_artifacts(p.user_id)}
    except Exception:  # noqa: BLE001 - fall back to filesystem listing
        return {"exports": ws.list_exports(p.user_id)}


@router.get("/exports/{name}")
def download_export(name: str, request: Request,
                    p: Principal = Depends(require_user)):
    rt, ws = _runtime(request)
    _flag(rt, "sydney_export_v1")
    from pathlib import Path
    try:
        ws.artifacts.get_artifact(Path(name).name, p.user_id)  # ownership+expiry
    except KeyError:
        raise HTTPException(status_code=404, detail="Export not found.") from None
    except Exception as exc:
        if getattr(exc, "artifact", None) is not None:
            raise HTTPException(status_code=410, detail="Export expired.") from None
        pass
    f = layout_path(ws.data_root, "sydney/exports", "sydney_exports") / p.user_id / Path(name).name
    if not f.is_file():
        raise HTTPException(status_code=404, detail="Export not found.")
    from fastapi.responses import FileResponse
    media = {".zip": "application/zip", ".pdf": "application/pdf",
             ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             ".md": "text/markdown"}.get(f.suffix.lower(), "application/octet-stream")
    return FileResponse(f, filename=f.name, media_type=media)


@router.post("/projects/{project_id}/export")
def export_project(project_id: str, request: Request,
                   p: Principal = Depends(require_user)):
    rt, ws = _runtime(request)
    _flag(rt, "sydney_export_v1")
    try:
        _project, scope_uid = _project_access(request, ws, rt, project_id,
                                              p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    def _load(cid: str):
        return request.app.state.accounts.load_conversation(scope_uid, cid)
    try:
        blob, name = ws.export_project_zip(project_id, scope_uid, _load)
    except KeyError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    # B5: JSON contract {name,url,format,bytes,path}; the zip also lands in the
    # user's sydney_exports dir so GET /exports/{name} can serve it.
    return {"name": name,
            "url": f"/api/sydney/workspace/exports/{name}",
            "format": "zip", "bytes": len(blob),
            "path": str(layout_path(ws.data_root, "sydney/exports", "sydney_exports") / p.user_id / name)}


@router.post("/speech/read-aloud")
def read_aloud(body: ReadAloudRequest, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_read_aloud_v1")
    try:
        return ws.read_aloud_plan(body.text, rate=body.rate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/speech/dictation")
def dictation(request: Request,
              p: Principal = Depends(require_user)) -> dict:
    rt, ws = _runtime(request)
    _flag(rt, "sydney_dictation_v1")
    ua = request.headers.get("user-agent", "")
    return {"supported_hint": ws.dictation_supported(ua)}
