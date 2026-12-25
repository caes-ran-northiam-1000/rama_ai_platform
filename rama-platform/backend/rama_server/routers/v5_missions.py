"""V5 mission HTTP surface — /api/v5/missions*.

P0.8.1: thin authenticated layer over ``MissionExecutionService`` — the
executable mission lifecycle (plan → durable dispatch → dependency-aware
advance → cancel → recovery) that runs on the SAME Sydney JobStore the
``v5.task`` worker pool drains. No second queue, no orchestration logic
in the router — handlers validate input, bind the server-side actor and
delegate.

Prompt 10 adds the member-facing workbench contract: authorized mission
list, title/objective/project metadata, safe capability discovery and a
user-level create flow that resolves a capability reference into a
registered agent server-side. Project-linked missions authorize through
the existing Sydney ProjectService — never through client claims.

Gating: ``v5.task_runtime_v2`` (same flag as ``api/v5/tasks`` — missions
ARE task-runtime dispatch). Flag off → 404.

Authz: authenticated + verified user; the mission actor is ALWAYS the
server-side principal (``{"user_id": p.user_id}``) — caller-supplied
actor fields are ignored. Personal missions are owner-only (admins
bypass); project missions additionally require project read (GET) or
project write (mutations) via ProjectService.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_user, require_verified
from ..v5.flags import flag_enabled
from ..v5.execution.coordinator import MissionContext
from ..v5.execution.graph import TaskNode
from ..v5.execution.mission_service import shared_mission_service
from ..v5.execution.policy import ExecutionLimits

router = APIRouter(tags=["v5-missions"])

MISSION_FLAG = "v5.task_runtime_v2"

#: bounded member-facing plan size — matches orchestration's
#: DEFAULT_MAX_TOTAL_TASKS ceiling; the graph validator still applies.
MAX_MISSION_TASKS = 12


def _principal(request: Request) -> Principal:
    p = require_user(request)
    if not flag_enabled(request.app.state.settings, MISSION_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_verified(p)


def _service(request: Request) -> Any:
    try:
        return shared_mission_service(request.app.state)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail=str(exc)) from exc


def _check_owner(snapshot: dict[str, Any], p: Principal) -> None:
    actor = snapshot.get("actor") or {}
    owner = actor.get("user_id") if isinstance(actor, dict) else actor
    if owner != p.user_id and not p.is_admin:
        raise HTTPException(404, "mission not found")


# ---------------------------------------------------------------------------
# project access (Prompt 10) — same semantics as the sydney workspace
# ``_project_access`` primitive and ``v5_context._project_member``:
# owner fast-path, then org-share read; writes need owner/admin role.
# ---------------------------------------------------------------------------

def _projects(request: Request) -> Any | None:
    """ProjectService when the sydney projects surface is enabled."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not getattr(rt, "flags", {}).get("sydney_projects_v1"):
        return None
    ws = getattr(rt, "workspace", None)
    return getattr(ws, "projects", None) if ws is not None else None


def _project_access(request: Request, p: Principal,
                    project_id: str, *, write: bool = False) -> str | None:
    """Authorize ``p`` on ``project_id``.

    Returns the project owner/scope id on success; raises 404 when the
    project is missing/invisible and 403 when a read-only org member
    attempts a write. ``None`` when the projects feature is disabled —
    callers treat that as "no project access".
    """
    projects = _projects(request)
    if projects is None:
        raise HTTPException(404, "Project not found.")
    try:
        projects.get_project(project_id, p.user_id)
        return p.user_id
    except KeyError:
        pass
    rt = getattr(request.app.state, "sydney", None)
    orgs_on = bool(getattr(rt, "flags", {}).get("sydney_orgs_v1"))
    access = projects.project_access(project_id, p.user_id) if orgs_on else None
    if access is None:
        raise HTTPException(404, "Project not found.")
    if write and access["role"] not in ("owner", "admin"):
        raise HTTPException(
            status_code=403,
            detail="Organization members have read-only access to this project.")
    return str(access["owner_id"])


def _visible_project_ids(request: Request, p: Principal) -> list[str] | None:
    """Project ids the principal may READ missions from.

    ``None`` means "projects feature unavailable" — the list then
    contains personal missions only. Admin principals get ``None`` too
    but are handled by ``include_all`` in the service query.
    """
    projects = _projects(request)
    if projects is None:
        return None
    rt = getattr(request.app.state, "sydney", None)
    scope = "all" if getattr(rt, "flags", {}).get("sydney_orgs_v1") else "mine"
    try:
        return [pr.project_id for pr in
                projects.list_projects(p.user_id, scope=scope)]
    except Exception:  # noqa: BLE001 - listing must not break missions
        return []


def _mission_authz(request: Request, snapshot: dict[str, Any],
                   p: Principal, *, write: bool = False) -> None:
    """Authorize one mission snapshot for read or mutation.

    Project-linked missions delegate to ProjectService; personal missions
    keep the existing owner-only (admin bypass) rule.
    """
    project_id = snapshot.get("project_id")
    scope_type = snapshot.get("scope_type") or "personal"
    if project_id or scope_type == "project":
        if not project_id:
            raise HTTPException(404, "mission not found")
        _project_access(request, p, str(project_id), write=write)
        return
    _check_owner(snapshot, p)


def _record_project_activity(request: Request, p: Principal,
                             action: str, mission: dict[str, Any]) -> None:
    """Best-effort project activity event via the platform activity log.

    The project activity feed merges ``platform.query_activity(q=project_id)``
    — the project id inside ``detail`` is what links the event. Failures
    never break the mission operation.
    """
    project_id = mission.get("project_id")
    if not project_id:
        return
    platform = getattr(request.app.state, "platform", None)
    if platform is None:
        return
    try:
        title = mission.get("title") or mission.get("mission_id") or ""
        platform.record_activity(
            ts=time.time(), user_id=p.user_id, via=p.via,
            method="POST", path="/api/v5/missions",
            category="v5.mission", action=action,
            detail=f"{title} [{project_id}]",
            meta={"mission_id": mission.get("mission_id"),
                  "project_id": project_id})
    except Exception:  # noqa: BLE001 - activity is best-effort
        pass


# ---------------------------------------------------------------------------
# request models
# ---------------------------------------------------------------------------

class MissionNodeIn(BaseModel):
    id: str
    kind: str = "task"
    payload: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    dependencies: list[str] = Field(default_factory=list)
    idempotent: bool = True


class MissionOrchestrationIn(BaseModel):
    """P0.9 continuous bounded orchestration config (optional)."""
    objective: str
    completion_criteria: list[str] = Field(default_factory=list)
    max_rounds: int | None = None
    max_tasks_per_round: int | None = None
    max_total_tasks: int | None = None


class MissionScopeIn(BaseModel):
    """Member-facing scope selection (Prompt 10)."""
    type: str = Field(pattern="^(personal|project)$")
    project_id: str | None = Field(default=None, max_length=200)


class MissionTaskIn(BaseModel):
    """Member-facing plan task — resolved to an ``agent.task`` node."""
    id: str = Field(min_length=1, max_length=120)
    objective: str = Field(min_length=1, max_length=4000)
    capability_ref: str | None = Field(default=None, max_length=200)
    dependencies: list[str] = Field(default_factory=list)

class MissionLimitsIn(BaseModel):
    max_concurrency: int = Field(default=0, ge=0, le=12)
    max_attempts_per_task: int = Field(default=0, ge=0, le=10)


class MissionStartIn(BaseModel):
    # Legacy node-graph path (nodes) OR member-facing plan (tasks).
    nodes: list[MissionNodeIn] | None = None
    tasks: list[MissionTaskIn] | None = None
    title: str | None = Field(default=None, max_length=300)
    objective: str | None = Field(default=None, max_length=8000)
    capability_ref: str | None = Field(default=None, max_length=200)
    mission_id: str | None = None
    run_id: str | None = None
    scope: str | MissionScopeIn | None = None
    orchestration: MissionOrchestrationIn | None = None
    limits: MissionLimitsIn | None = None


def _context(body: MissionStartIn, p: Principal,
             project_id: str | None = None) -> MissionContext:
    if isinstance(body.scope, MissionScopeIn):
        scope_ns = (f"project:{project_id}" if project_id
                    else f"user:{p.user_id}")
    else:
        scope_ns = body.scope or f"user:{p.user_id}"
    return MissionContext(
        mission_id=body.mission_id or f"mission-{uuid.uuid4().hex[:12]}",
        run_id=body.run_id or f"run-{uuid.uuid4().hex[:12]}",
        scope=scope_ns,
        actor={"user_id": p.user_id},
        limits=ExecutionLimits(
            max_concurrency=(body.limits.max_concurrency if body.limits else 0),
            max_attempts_per_task=(body.limits.max_attempts_per_task
                                   if body.limits else 0),
        ),
    )


def _owner_user_id(p: Principal) -> str | None:
    """User id for ownership enforcement; ``None`` for admins (bypass)."""
    return None if p.is_admin else p.user_id


def _nodes(body: MissionStartIn) -> list[TaskNode]:
    return [TaskNode(
        id=n.id, kind=n.kind, payload=dict(n.payload),
        metadata=dict(n.metadata),
        dependencies=tuple(n.dependencies), idempotent=n.idempotent)
        for n in (body.nodes or [])]


# ---------------------------------------------------------------------------
# capability resolution (Prompt 10 §7) — member-safe projection of the
# agent catalog. The browser selects a ``capability_ref``
# (``agent_type`` or ``agent_type@version`` profile key); the server
# resolves it to a registered, available agent_id. Internal agent ids,
# profile internals and health details are never exposed.
# ---------------------------------------------------------------------------

def _agent_runtime(request: Request) -> Any:
    from ..v5.agents import composition
    rt = composition.get_agent_runtime(request.app.state)
    if rt is None:
        raise HTTPException(
            status_code=503, detail="Agent runtime unavailable.")
    return rt


def _capability_profile(runtime: Any, ref: str) -> Any:
    """Resolve a member-facing capability ref to an AgentProfile.

    Accepts an exact ``agent_type@version`` profile key or a bare
    ``agent_type`` (highest version wins — same rule as
    ``CatalogService.resolve``). Raises 422 for unknown refs.
    """
    cat = getattr(runtime, "catalog", None)
    if cat is None:
        raise HTTPException(503, "Agent runtime unavailable.")
    ref = (ref or "").strip()
    try:
        return cat.get_profile(ref)
    except Exception:  # noqa: BLE001 - UnknownProfileError etc.
        pass
    try:
        return cat.resolve(ref)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            422, f"unknown capability reference: {ref!r}") from exc


def _runnable_candidates(runtime: Any) -> list[Any]:
    """Catalog candidates whose pinned profiles have a real implementation."""
    cat = getattr(runtime, "catalog", None)
    worker = getattr(runtime, "worker", None)
    can_execute = getattr(worker, "can_execute", None)
    if cat is None or not callable(can_execute):
        return []
    return [
        candidate for candidate in cat.candidates(loads={})
        if can_execute(candidate.agent_id, candidate.profile)
    ]


def _available_agent_id(runtime: Any, profile: Any) -> str:
    """First registered, healthy agent with a runnable implementation.

    A healthy registration alone is insufficient: unsupported agent types
    must not be advertised or accepted for dispatch.
    """
    key = profile.profile_key
    for candidate in _runnable_candidates(runtime):
        if candidate.profile.profile_key == key:
            return str(candidate.agent_id)
    raise HTTPException(
        422, f"capability {key!r} is currently unavailable or unimplemented")


def _resolve_capability(request: Request, ref: str) -> tuple[str, Any]:
    """capability_ref -> (agent_id, profile). Server-side only."""
    runtime = _agent_runtime(request)
    profile = _capability_profile(runtime, ref)
    return _available_agent_id(runtime, profile), profile


# ---------------------------------------------------------------------------
# routes — ``/capabilities`` MUST precede ``/{mission_id}`` so the literal
# segment is not captured as an id.
# ---------------------------------------------------------------------------

@router.get("/api/v5/missions/capabilities")
def v5_mission_capabilities(request: Request,
                            p: Principal = Depends(_principal)) -> dict:
    """Member-safe capability projection for the mission creator.

    Exposes only what a member needs to choose: stable ref, agent type,
    description, declared capability tags and current availability.
    No agent ids, profile keys beyond the ref itself, tool lists or
    operational health.
    """
    runtime = _agent_runtime(request)
    cat = getattr(runtime, "catalog", None)
    if cat is None:
        raise HTTPException(503, "Agent runtime unavailable.")
    healthy_candidates = cat.candidates(loads={})
    runnable_keys = {
        candidate.profile.profile_key
        for candidate in _runnable_candidates(runtime)
    }
    healthy_keys = {
        candidate.profile.profile_key for candidate in healthy_candidates
    }
    items = []
    for prof in cat.list_profiles():
        available = prof.profile_key in runnable_keys
        reason = (
            None if available
            else "implementation_missing" if prof.profile_key in healthy_keys
            else "no_available_agent"
        )
        items.append({
            "ref": prof.profile_key,
            "agent_type": prof.agent_type,
            "version": prof.version,
            "description": prof.description,
            "capabilities": sorted(prof.capabilities),
            "available": available,
            "availability_reason": reason,
        })
    return {"items": items, "schema_version": "v5.contracts/1"}


@router.get("/api/v5/missions")
def v5_mission_list(request: Request,
                    scope: str = Query(default="all",
                                       pattern="^(all|personal|project)$"),
                    state: str | None = Query(default=None, max_length=40),
                    project_id: str | None = Query(default=None,
                                                   max_length=200),
                    limit: int = Query(default=50, ge=1, le=200),
                    cursor: str | None = Query(default=None, max_length=20),
                    p: Principal = Depends(_principal)) -> dict:
    """Authorized mission discovery — personal + project-readable only."""
    svc = _service(request)
    try:
        offset = int(cursor) if cursor else 0
    except ValueError:
        raise HTTPException(422, "invalid cursor") from None
    project_ids = None if p.is_admin else _visible_project_ids(request, p)
    try:
        return svc.list_missions(
            owner_user_id=None if p.is_admin else p.user_id,
            project_ids=project_ids,
            include_all=bool(p.is_admin),
            state=state, project_id=project_id, scope=scope,
            limit=limit, offset=offset)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/v5/missions")
def v5_mission_start(body: MissionStartIn, request: Request,
                     p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)

    # ---- exact-mission authorization (Prompt 10.1 security fix) --------
    # When the caller supplies a mission_id that already exists, the
    # request is a resume/retry: authorize against the PERSISTED mission's
    # actual scope/project — never merely the scope named in this request.
    # A project-B request must not advance a project-A mission, a project
    # request must not resume a personal mission, and vice versa.
    if body.mission_id:
        try:
            existing = svc.status(body.mission_id)
        except KeyError:
            existing = None
        if existing is not None:
            req_scope = (body.scope if isinstance(body.scope, MissionScopeIn)
                         else None)
            req_type = req_scope.type if req_scope else "personal"
            req_pid = req_scope.project_id if req_scope else None
            ex_type = existing.get("scope_type") or "personal"
            ex_pid = existing.get("project_id")
            if ex_type != req_type or (ex_pid or None) != (req_pid or None):
                raise HTTPException(
                    409, "mission id is already bound to a different scope")
            _mission_authz(request, existing, p, write=True)

    orch = None
    if body.orchestration is not None:
        orch = body.orchestration.model_dump(exclude_none=True)

    # ---- member-facing plan path (Prompt 10) -------------------------
    if body.tasks is not None:
        if not body.tasks:
            raise HTTPException(422, "tasks must not be empty")
        if len(body.tasks) > MAX_MISSION_TASKS:
            raise HTTPException(
                422, f"at most {MAX_MISSION_TASKS} tasks per mission")
        objective = (body.objective or "").strip()
        if not objective:
            raise HTTPException(422, "objective is required")
        title = (body.title or "").strip() or objective[:120]

        # scope resolution + project authorization (write role required)
        scope_in = body.scope if isinstance(body.scope, MissionScopeIn) \
            else MissionScopeIn(type="personal")
        project_id: str | None = None
        scope_type = "personal"
        if scope_in.type == "project":
            if not scope_in.project_id:
                raise HTTPException(422, "project_id is required")
            _project_access(request, p, scope_in.project_id, write=True)
            project_id = scope_in.project_id
            scope_type = "project"

        # resolve capability refs -> registered agent ids (server-side)
        default_ref = (body.capability_ref or "").strip() or None
        nodes: list[TaskNode] = []
        resolved: dict[str, tuple[str, Any]] = {}
        for t in body.tasks:
            ref = (t.capability_ref or default_ref or "").strip()
            if not ref:
                raise HTTPException(
                    422, f"task {t.id!r} has no capability_ref")
            if ref not in resolved:
                resolved[ref] = _resolve_capability(request, ref)
            agent_id, profile = resolved[ref]
            nodes.append(TaskNode(
                id=t.id, kind="agent.task",
                payload={
                    "objective": t.objective,
                    "agent_id": agent_id,
                    "agent_type": profile.agent_type,
                },
                dependencies=tuple(t.dependencies),
                idempotent=True))

        meta = {
            "title": title,
            "objective": objective,
            "project_id": project_id,
            "scope_type": scope_type,
            "owner_user_id": p.user_id,
            "created_by": p.user_id,
            "updated_by": p.user_id,
        }
        try:
            snap = svc.start(
                nodes, _context(body, p, project_id=project_id),
                owner_user_id=(None if (project_id or p.is_admin)
                               else p.user_id),
                orchestration=orch, meta=meta)
        except PermissionError as exc:
            raise HTTPException(404, "mission not found") from exc
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        _record_project_activity(request, p, "mission.created", snap)
        return snap

    # ---- legacy node-graph path (unchanged contract) -----------------
    if not body.nodes:
        raise HTTPException(422, "nodes or tasks is required")
    try:
        return svc.start(_nodes(body), _context(body, p),
                         owner_user_id=_owner_user_id(p),
                         orchestration=orch)
    except PermissionError as exc:
        raise HTTPException(404, "mission not found") from exc
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/v5/missions/{mission_id}")
def v5_mission_status(mission_id: str, request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    try:
        snap = svc.status(mission_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    _mission_authz(request, snap, p)
    return snap


@router.get("/api/v5/missions/{mission_id}/tasks/{task_id}")
def v5_mission_task_detail(mission_id: str, task_id: str, request: Request,
                           p: Principal = Depends(_principal)) -> dict:
    """Mission-scoped task result and lifecycle details (never raw job payload)."""
    svc = _service(request)
    try:
        snap = svc.status(mission_id)
    except KeyError as exc:
        raise HTTPException(404, "Mission not found.") from exc
    _mission_authz(request, snap, p)
    detail = svc.task_detail(mission_id, task_id)
    if detail is None:
        raise HTTPException(404, "Mission task not found.")
    return {"task": detail, "schema_version": "v5.contracts/1"}


@router.post("/api/v5/missions/{mission_id}/advance")
def v5_mission_advance(mission_id: str, request: Request,
                       p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    # Authorization BEFORE mutation: advance() submits new jobs, so a
    # status read + access check must precede it — never advance-then-deny.
    try:
        existing = svc.status(mission_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    _mission_authz(request, existing, p, write=True)
    result = svc.advance(mission_id)
    try:
        from ..sydney.notifications.service import emit_notification
        snap = svc.status(mission_id)
        emit_notification(
            request.app.state, p.user_id, "mission.update",
            title=f"Mission {snap.get('state', 'updated')}",
            body=str(snap.get("title") or snap.get("question") or mission_id)[:140],
            link="view:missions")
    except Exception:  # noqa: BLE001
        pass
    return result


@router.post("/api/v5/missions/{mission_id}/cancel")
def v5_mission_cancel(mission_id: str, request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    svc = _service(request)
    try:
        existing = svc.status(mission_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    _mission_authz(request, existing, p, write=True)
    result = svc.cancel(mission_id)
    try:
        snap = svc.status(mission_id)
        _record_project_activity(request, p, "mission.cancelled", snap)
    except Exception:  # noqa: BLE001 - activity is best-effort
        pass
    return result


__all__ = ["router"]
