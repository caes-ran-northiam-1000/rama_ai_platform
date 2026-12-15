"""Rama v4 HTTP surface — ``/api/v4/*``.

Versioned, flag-gated API over the ``rama_server.v4`` service packages
(missions + approvals + events + scoped memory + agents). All routes require
an authenticated principal (``require_user`` — session CSRF for mutations,
api-key scopes honoured) and 404 while ``v4_core_v1`` is off.

Error contract: v4 domain errors return ``{code, message, request_id}`` via
``v4.http.v4_api``; optimistic concurrency uses the mission ``version``
column as an ETag (``If-Match`` optional precondition → 412 on conflict).
Visibility is owner/admin scoped through ``v4.missions._common.Principal``
(tenant from the ``"v4"`` config section, default ``"default"``).

Mount (parent-owned): ``app.include_router(v4.router)`` — routes carry
their own ``/api/v4`` prefixes, no extra prefix needed.
"""
from __future__ import annotations

from ..data_paths import store_path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from ..security import Principal
from ..v4 import http as v4http
from datetime import UTC

router = APIRouter(tags=["v4"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class MissionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    goal: str = Field(min_length=1, max_length=20000)
    project_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    scope: dict[str, Any] | None = None
    evidence_standard: str | None = Field(default=None, max_length=2000)
    subquestions: list[Any] | None = None
    deliverables: list[Any] | None = None
    budget: dict[str, Any] | None = None
    stop_conditions: list[Any] | None = None
    open_questions: list[Any] | None = None


class MissionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=300)
    goal: str | None = Field(default=None, min_length=1, max_length=20000)
    project_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    scope: dict[str, Any] | None = None
    evidence_standard: str | None = Field(default=None, max_length=2000)
    subquestions: list[Any] | None = None
    deliverables: list[Any] | None = None
    budget: dict[str, Any] | None = None
    stop_conditions: list[Any] | None = None
    open_questions: list[Any] | None = None


class TransitionBody(BaseModel):
    to: str | None = Field(default=None, max_length=40)
    to_status: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=2000)


class PlanBody(BaseModel):
    use_llm: bool = False
    note: str | None = Field(default=None, max_length=2000)


class CancelBody(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class ApprovalDecide(BaseModel):
    decision: str = Field(min_length=1, max_length=40)
    note: str | None = Field(default=None, max_length=2000)
    decision_payload_hash: str | None = Field(default=None, max_length=128)


class MemoryCreate(BaseModel):
    content: str = Field(min_length=1, max_length=100000)
    scope: str = Field(default="personal", pattern="^(personal|project|org|session)$")
    source: str = Field(default="user_stated",
                        pattern="^(user_stated|inferred|imported)$")
    provenance: str = Field(default="", max_length=500)
    workspace_id: str | None = Field(default=None, max_length=200)
    org_id: str | None = Field(default=None, max_length=200)
    session_id: str | None = Field(default=None, max_length=200)
    project_id: str | None = Field(default=None, max_length=200)
    permissions: dict[str, Any] | None = None
    expires_at: str | None = Field(default=None, max_length=64)


class MemoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str | None = Field(default=None, min_length=1, max_length=100000)
    expires_at: str | None = Field(default=None, max_length=64)
    permissions: dict[str, Any] | None = None
    reason: str = Field(default="", max_length=500)
    org_id: str | None = Field(default=None, max_length=200)
    project_id: str | None = Field(default=None, max_length=200)


class AgentRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any] | None = None
    plan: list[dict[str, Any]] | None = None
    trigger: str = Field(default="manual", max_length=40)
    version: str | None = Field(default=None, max_length=40)
    approval_token: str | None = Field(default=None, max_length=500)
    approval_id: str | None = Field(default=None, max_length=200)
    workspace_id: str | None = Field(default=None, max_length=200)
    sandbox: bool = False


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _collab_db_path(request: Request):
    return store_path(request.app.state.settings.data_root, "v4", "v4_collab.sqlite3")


def _scope(request: Request, p: Principal):
    """v4 Principal with collab workspace memberships resolved (COL-001).

    ``v4http.scope_principal`` leaves ``workspace_ids`` empty; here we
    union the caller's collab workspace memberships
    (``v4_collab.sqlite3`` — the membership source of truth) with the
    user's own ``workspace_id`` binding so mission visibility matches the
    collaboration role model. Admins keep tenant-wide visibility.
    """
    import dataclasses

    principal = v4http.scope_principal(p, v4http.v4_tenant(request))
    if principal.is_admin:
        return principal
    ids: set[str] = set()
    raw = p.user.get("workspace_id") if isinstance(p.user, dict) else None
    if raw:
        ids.add(str(raw))
    try:
        from ..v4.collab import _common as collab_common
        ids.update(collab_common.member_workspace_ids(
            _collab_db_path(request), principal.tenant_id,
            principal.user_id))
    except Exception:  # noqa: BLE001 - membership lookup fails closed
        import logging
        logging.getLogger(__name__).debug(
            "v4: collab membership lookup failed", exc_info=True)
    if not ids:
        return principal
    return dataclasses.replace(principal, workspace_ids=tuple(sorted(ids)))


def _require_mission_workspace(request: Request, principal, workspace_id):
    """403 when binding a mission to a collab workspace the caller is not
    a member of. Unknown (non-collab) workspace ids remain free-form tags —
    visibility still requires the id in the reader's ``workspace_ids``.
    """
    if not workspace_id or principal.is_admin:
        return
    try:
        from ..v4.collab import _common as collab_common
        db = _collab_db_path(request)
        if not collab_common.workspace_exists(db, principal.tenant_id,
                                             workspace_id):
            return
        role = collab_common.workspace_member_role(
            db, principal.tenant_id, workspace_id, principal.user_id)
    except Exception:  # noqa: BLE001 - fails closed for known workspaces
        import logging
        logging.getLogger(__name__).debug(
            "v4: mission workspace check failed", exc_info=True)
        role = None
    if role is None:
        raise HTTPException(
            status_code=403,
            detail="Not a member of this workspace.")


def _etag(response: Response, mission: dict) -> None:
    response.headers["ETag"] = v4http.etag_header(mission.get("version", 1))


def _mission_expected(request: Request, svc, principal, mission_id: str,
                      if_match: int | None) -> int:
    """Resolve the optimistic-concurrency precondition.

    ``If-Match`` wins; when absent we read the current version so PATCH can
    stay optional-precondition per the API contract.
    """
    if if_match is not None:
        return if_match
    return int(svc.get(principal, mission_id)["version"])


def _agent_unavailable(request: Request):
    return v4http.error_response(
        request, 503, "feature_unavailable",
        "The v4 agent runtime is not available on this deployment.")


# ---------------------------------------------------------------------------
# health
# ---------------------------------------------------------------------------

@router.get("/api/v4/health")
@v4http.v4_api
def v4_health(request: Request, p: Principal = Auth) -> dict:
    flags = v4http.v4_flags(request.app.state.settings)
    modules = {}
    for name, mod in (("missions", "rama_server.v4.missions"),
                      ("events", "rama_server.v4.events"),
                      ("memory", "rama_server.v4.memory.service"),
                      ("agents", "rama_server.v4.agents")):
        try:
            __import__(mod)
            modules[name] = True
        except Exception:  # noqa: BLE001
            modules[name] = False
    return {
        "status": "ok",
        "api": "v4",
        "enabled": flags.get(v4http.V4_FLAG, False),
        "flags": flags,
        "tenant_id": v4http.v4_tenant(request),
        "modules": modules,
        "storage": {
            "missions_db": str(v4http.v4_db_path(request)),
            "memory_db": str(v4http.v4_memory_db_path(request)),
        },
    }


# ---------------------------------------------------------------------------
# missions
# ---------------------------------------------------------------------------

@router.post("/api/v4/missions", status_code=201)
@v4http.v4_api
def v4_mission_create(body: MissionCreate, request: Request,
                      response: Response,
                      p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    _require_mission_workspace(request, principal, body.workspace_id)
    with v4http.mission_service(request) as svc:
        mission = svc.create(
            principal,
            title=body.title,
            goal=body.goal,
            project_id=body.project_id,
            workspace_id=body.workspace_id,
            scope=body.scope,
            evidence_standard=body.evidence_standard,
            subquestions=body.subquestions,
            deliverables=body.deliverables,
            budget=body.budget,
            stop_conditions=body.stop_conditions,
            open_questions=body.open_questions,
        )
    _etag(response, mission)
    return mission


@router.get("/api/v4/missions")
@v4http.v4_api
def v4_mission_list(request: Request,
                    cursor: str | None = Query(default=None, max_length=400),
                    limit: int = Query(default=25, ge=1, le=100),
                    workspace_id: str | None = Query(default=None, max_length=200),
                    owner_id: str | None = Query(default=None, max_length=200),
                    project_id: str | None = Query(default=None, max_length=200),
                    status: str | None = Query(default=None, max_length=40),
                    p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.mission_service(request) as svc:
        return svc.list(principal, workspace_id=workspace_id, owner_id=owner_id,
                        project_id=project_id, status=status,
                        cursor=cursor, limit=limit)


@router.get("/api/v4/missions/{mission_id}")
@v4http.v4_api
def v4_mission_get(mission_id: str, request: Request, response: Response,
                   p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.mission_service(request) as svc:
        mission = svc.get(principal, mission_id)
    _etag(response, mission)
    return mission


@router.patch("/api/v4/missions/{mission_id}")
@v4http.v4_api
def v4_mission_patch(mission_id: str, body: MissionPatch, request: Request,
                     response: Response, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    # Explicit nulls are only meaningful for nullable bindings; NOT NULL
    # columns (title/goal/*_json lists) reject None at the sqlite layer, so
    # drop them here and let "no fields" surface as a clean 400.
    nullable = {"project_id", "workspace_id", "scope", "evidence_standard",
                "budget"}
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items()
              if v is not None or k in nullable}
    if not fields:
        raise HTTPException(status_code=400, detail="No fields to update.")
    if "workspace_id" in fields:
        _require_mission_workspace(request, principal, fields["workspace_id"])
    with v4http.mission_service(request) as svc:
        expected = _mission_expected(request, svc, principal, mission_id,
                                     v4http.if_match_version(request))
        mission = svc.update(principal, mission_id,
                             expected_version=expected, **fields)
    _etag(response, mission)
    return mission


@router.delete("/api/v4/missions/{mission_id}")
@v4http.v4_api
def v4_mission_delete(mission_id: str, request: Request,
                      p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.mission_service(request) as svc:
        svc.delete(principal, mission_id,
                   expected_version=v4http.if_match_version(request))
    return {"deleted": True, "id": mission_id}


@router.post("/api/v4/missions/{mission_id}/plan")
@v4http.v4_api
def v4_mission_plan(mission_id: str, body: PlanBody, request: Request,
                    response: Response, p: Principal = Auth) -> dict:
    """Generate a plan artifact and open an approval request for it."""
    principal = _scope(request, p)
    from ..v4.missions import MissionPlanner

    with v4http.mission_service(request) as svc, \
            v4http.approval_service(request) as approvals:
        planner = MissionPlanner(svc)
        result = planner.generate_plan(
            principal, mission_id,
            use_llm=body.use_llm,          # heuristic unless an llm generator is wired
            approval_service=approvals,
            note=body.note,
        )
    mission = result.get("mission") or {}
    if mission.get("version"):
        _etag(response, mission)
    return result


@router.post("/api/v4/missions/{mission_id}/transition")
@v4http.v4_api
def v4_mission_transition(mission_id: str, body: TransitionBody,
                          request: Request, response: Response,
                          p: Principal = Auth) -> dict:
    to_status = body.to or body.to_status
    if not to_status:
        raise HTTPException(status_code=400,
                            detail="'to' (or 'to_status') is required.")
    principal = _scope(request, p)
    with v4http.mission_service(request) as svc:
        mission = svc.transition(
            principal, mission_id, to_status,
            expected_version=v4http.if_match_version(request),
            note=body.note,
        )
    _etag(response, mission)
    return mission


@router.post("/api/v4/missions/{mission_id}/cancel")
@v4http.v4_api
def v4_mission_cancel(mission_id: str, body: CancelBody, request: Request,
                      response: Response, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.mission_service(request) as svc:
        mission = svc.cancel(
            principal, mission_id,
            expected_version=v4http.if_match_version(request),
            note=body.note,
        )
    _etag(response, mission)
    return mission


# ---------------------------------------------------------------------------
# approvals
# ---------------------------------------------------------------------------

@router.get("/api/v4/approvals")
@v4http.v4_api
def v4_approval_list(request: Request,
                     cursor: str | None = Query(default=None, max_length=400),
                     limit: int = Query(default=25, ge=1, le=100),
                     status: str | None = Query(default=None, max_length=40),
                     mission_id: str | None = Query(default=None, max_length=200),
                     action_type: str | None = Query(default=None, max_length=120),
                     p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.approval_service(request) as svc:
        return svc.list(principal, status=status, mission_id=mission_id,
                        action_type=action_type, cursor=cursor, limit=limit)


@router.get("/api/v4/approvals/{approval_id}")
@v4http.v4_api
def v4_approval_get(approval_id: str, request: Request,
                    p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.approval_service(request) as svc:
        return svc.get(principal, approval_id)


@router.post("/api/v4/approvals/{approval_id}/decide")
@v4http.v4_api
def v4_approval_decide(approval_id: str, body: ApprovalDecide,
                       request: Request, p: Principal = Auth) -> dict:
    principal = _scope(request, p)
    with v4http.approval_service(request) as svc:
        return svc.decide(
            principal, approval_id, body.decision,
            decision_payload_hash=body.decision_payload_hash,
            note=body.note,
        )


# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------

@router.get("/api/v4/events")
@v4http.v4_api
def v4_events(request: Request,
              type: str | None = Query(default=None, alias="type",
                                       max_length=120),
              object_type: str | None = Query(default=None, max_length=80),
              object_id: str | None = Query(default=None, max_length=200),
              workspace_id: str | None = Query(default=None, max_length=200),
              since: str | None = Query(default=None, max_length=64),
              limit: int = Query(default=100, ge=1, le=500),
              p: Principal = Auth) -> dict:
    """Workspace(tenant)-scoped domain-event query.

    ``workspace_id`` post-filters rows carrying that workspace binding;
    events emitted before workspace propagation have ``workspace_id=NULL``
    and only appear in unfiltered queries.
    """
    store = v4http.event_store(request)
    rows = store.query(
        event_type=type, object_type=object_type, object_id=object_id,
        tenant_id=v4http.v4_tenant(request), since=since, limit=limit,
    )
    if workspace_id is not None:
        rows = [r for r in rows if r.get("workspace_id") == workspace_id]
    return {"items": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------

def _memory_actor(request: Request, p: Principal, *,
                  org_id: str | None = None,
                  project_id: str | None = None) -> dict[str, Any]:
    return v4http.memory_actor(p, org_id=org_id, project_id=project_id,
                               request=request)


@router.get("/api/v4/memory")
@v4http.v4_api
def v4_memory_list(request: Request,
                   scope: str | None = Query(default=None,
                                              pattern="^(personal|project|org|session)$"),
                   q: str | None = Query(default=None, alias="q", max_length=500),
                   include_pending: bool = Query(default=False),
                   include_expired: bool = Query(default=False),
                   org_id: str | None = Query(default=None, max_length=200),
                   project_id: str | None = Query(default=None, max_length=200),
                   limit: int = Query(default=100, ge=1, le=500),
                   offset: int = Query(default=0, ge=0),
                   p: Principal = Auth) -> dict:
    actor = _memory_actor(request, p, org_id=org_id, project_id=project_id)
    svc = v4http.memory_service(request)
    items = svc.list(actor, scope=scope, include_pending=include_pending,
                     include_expired=include_expired, query=q,
                     limit=limit, offset=offset)
    return {"items": items, "count": len(items)}


@router.post("/api/v4/memory", status_code=201)
@v4http.v4_api
def v4_memory_create(body: MemoryCreate, request: Request,
                     p: Principal = Auth) -> dict:
    # project-scope binds workspace_id; actor.project_id mirrors it so the
    # shared-scope read/write checks resolve consistently.
    actor = _memory_actor(
        request, p,
        org_id=body.org_id,
        project_id=body.project_id or body.workspace_id,
    )
    svc = v4http.memory_service(request)
    item = svc.create(
        actor, body.content,
        scope=body.scope, source=body.source, provenance=body.provenance,
        workspace_id=body.workspace_id, org_id=body.org_id,
        session_id=body.session_id, permissions=body.permissions,
        expires_at=body.expires_at,
    )
    return item


@router.get("/api/v4/memory/search")
@v4http.v4_api
def v4_memory_search(request: Request,
                     q: str = Query(min_length=1, max_length=500),
                     scope: str | None = Query(default=None,
                                                pattern="^(personal|project|org|session)$"),
                     include_pending: bool = Query(default=False),
                     org_id: str | None = Query(default=None, max_length=200),
                     project_id: str | None = Query(default=None, max_length=200),
                     limit: int = Query(default=20, ge=1, le=100),
                     p: Principal = Auth) -> dict:
    """Rank memories visible to the authenticated actor."""
    actor = _memory_actor(request, p, org_id=org_id, project_id=project_id)
    items = v4http.memory_service(request).search(
        actor, q, scope=scope, include_pending=include_pending, limit=limit,
    )
    return {"items": items, "count": len(items)}


@router.get("/api/v4/memory/{memory_id}")
@v4http.v4_api
def v4_memory_get(memory_id: str, request: Request,
                  include_pending: bool = Query(default=False),
                  include_expired: bool = Query(default=False),
                  org_id: str | None = Query(default=None, max_length=200),
                  project_id: str | None = Query(default=None, max_length=200),
                  p: Principal = Auth) -> dict:
    actor = _memory_actor(request, p, org_id=org_id, project_id=project_id)
    svc = v4http.memory_service(request)
    return svc.get(actor, memory_id, include_pending=include_pending,
                   include_expired=include_expired)


@router.patch("/api/v4/memory/{memory_id}")
@v4http.v4_api
def v4_memory_patch(memory_id: str, body: MemoryPatch, request: Request,
                    p: Principal = Auth) -> dict:
    actor = _memory_actor(request, p, org_id=body.org_id,
                          project_id=body.project_id)
    svc = v4http.memory_service(request)
    return svc.update(
        actor, memory_id,
        content=body.content, expires_at=body.expires_at,
        permissions=body.permissions, reason=body.reason,
    )


@router.delete("/api/v4/memory/{memory_id}")
@v4http.v4_api
def v4_memory_delete(memory_id: str, request: Request,
                     reason: str | None = Query(default=None, max_length=500),
                     org_id: str | None = Query(default=None, max_length=200),
                     project_id: str | None = Query(default=None, max_length=200),
                     p: Principal = Auth) -> dict:
    actor = _memory_actor(request, p, org_id=org_id, project_id=project_id)
    svc = v4http.memory_service(request)
    svc.delete(actor, memory_id, reason=reason or "")
    return {"deleted": True, "id": memory_id}


# ---------------------------------------------------------------------------
# agents
# ---------------------------------------------------------------------------

@router.get("/api/v4/agents")
@v4http.v4_api
def v4_agents_list(request: Request,
                   state: str | None = Query(default=None, max_length=40),
                   p: Principal = Auth) -> Any:
    rt = v4http.agent_runtime(request)
    if rt is None:
        return _agent_unavailable(request)
    manifests = rt["manifests"].list(state=state)
    return {
        "items": [m.to_dict() for m in manifests],
        "count": len(manifests),
    }


@router.post("/api/v4/agents/{agent_ref}/run")
@v4http.v4_api
def v4_agent_run(agent_ref: str, body: AgentRunBody, request: Request,
                 p: Principal = Auth) -> Any:
    """Run an agent manifest (bounded: budgets/autonomy enforced by AgentRunner).

    ``agent_ref`` accepts ``agent_id`` or ``agent_id@version``; ``body.version``
    overrides. L1 manifests without an approval reference return a run record
    with ``status="pending_approval"`` rather than executing.

    ``approval_token``/``approval_id`` are references to a server-side
    ``v4_approvals`` record (action_type ``"agent.run"``) — never proof by
    themselves. The record must be ``approved``, unexpired, unrevoked and
    bound to this run's canonical action payload (agent id/version, tenant,
    workspace, inputs). Arbitrary strings are rejected with 403.
    """
    rt = v4http.agent_runtime(request)
    if rt is None:
        return _agent_unavailable(request)

    agent_id, _, version = agent_ref.partition("@")
    version = body.version or (version or None)
    manifest = rt["manifests"].get(agent_id.strip(), version)
    if manifest is None:
        raise HTTPException(status_code=404, detail="Agent manifest not found.")

    tenant_id = v4http.v4_tenant(request)
    v4principal = _scope(request, p)
    resolver = _agent_run_approval_resolver(
        request, v4principal, tenant_id, manifest,
        body.inputs or {}, body.workspace_id)

    result = rt["runner"].run(
        manifest,
        inputs=body.inputs,
        plan=body.plan,
        trigger=body.trigger,
        actor=p.user_id,
        tenant_id=tenant_id,
        workspace_id=body.workspace_id,
        approval_token=body.approval_token,
        approval_id=body.approval_id,
        approval_resolver=resolver,
        sandbox=body.sandbox,
    )
    # AGT-001: a supplied-but-invalid approval reference is a 403, not a
    # silently-denied run record. Pending approvals still surface as
    # ``pending_approval`` run records (200).
    supplied_ref = body.approval_id or body.approval_token
    if (supplied_ref and manifest.autonomy_level == 1
            and result.status == "denied"
            and (result.approval or {}).get("status") != "approved"):
        raise HTTPException(
            status_code=403,
            detail="The supplied approval reference is not a valid, "
                   "unexpired, payload-bound approval for this agent run.")
    return result.to_dict()


# action_type under which L1 agent-run approvals are filed in v4_approvals.
AGENT_RUN_APPROVAL_ACTION_TYPES = frozenset({"agent.run"})


def _agent_run_approval_resolver(request: Request, principal: Any,
                                 tenant_id: str, manifest: Any,
                                 inputs: dict[str, Any],
                                 workspace_id: str | None):
    """Build the ``approval_resolver`` for :meth:`AgentRunner.run`.

    Loads the referenced ``v4_approvals`` record by id and verifies:
    tenant visibility (via ``ApprovalService.get``), ``action_type``,
    ``action_payload_hash`` over the canonical run payload, ``approved``
    status, no revocation, no expiry. Returns a normalized verdict dict —
    the runner re-checks ``payload_hash`` (agents-policy hash) so a verdict
    cannot be replayed against a different run.
    """
    from datetime import datetime

    from ..v4.agents.policy import payload_hash as agent_payload_hash
    from ..v4.agents.runtime import AgentRunner
    from ..v4.missions.approvals import payload_hash as approval_payload_hash

    action_payload = AgentRunner.approval_action_payload(
        manifest, inputs, tenant_id=tenant_id, workspace_id=workspace_id)
    expected_hash = approval_payload_hash(action_payload)
    agent_hash = agent_payload_hash(action_payload)

    def _expired(expires_at: Any) -> bool:
        if not expires_at:
            return False
        try:
            dt = datetime.fromisoformat(str(expires_at))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return datetime.now(UTC) > dt
        except ValueError:
            return True  # unparseable expiry fails closed

    def resolve(ref: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        # The runner must pass the same canonical payload we bound to.
        if payload != action_payload:
            return {"status": "invalid", "id": ref,
                    "reason": "action payload mismatch"}
        with v4http.approval_service(request) as svc:
            try:
                rec = svc.get(principal, str(ref))
            except Exception:  # noqa: BLE001 - not found / not visible
                return None
        if not isinstance(rec, dict):
            return None
        status = str(rec.get("status") or "").lower()
        verdict: dict[str, Any] = {
            "id": rec.get("id") or ref,
            "status": status,
            "action_type": rec.get("action_type"),
            "decided_by": rec.get("decided_by"),
            "requested_by": rec.get("requested_by"),
            "expires_at": rec.get("expires_at"),
            "payload_hash": agent_hash,
        }
        if status == "approved":
            if rec.get("revoked_at"):
                verdict["status"] = "revoked"
            elif _expired(rec.get("expires_at")):
                verdict["status"] = "expired"
            elif (rec.get("action_type") not in AGENT_RUN_APPROVAL_ACTION_TYPES
                  or rec.get("action_payload_hash") != expected_hash):
                verdict["status"] = "mismatch"
        elif status == "pending" and _expired(rec.get("expires_at")):
            verdict["status"] = "expired"
        return verdict

    return resolve
