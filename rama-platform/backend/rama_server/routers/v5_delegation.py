"""V5 delegation HTTP surface — /api/v5/missions/{id}/delegations*.

Plan 14 WP-D: the production delegation entry point. Thin authorized
wrapper over ``delegation_bridge.delegate_child_task`` — the server
derives parent identity, principal ownership, profile resolution and
the effective grant; the client only expresses what it asks for.

Gating: ``v5.agent_runtime`` flag (same capability flag as the agent
runtime the delegation engine lives in). Flag off → 404; runtime
unavailable → 503.

Authz: authenticated + verified user; mission ownership enforced via
the mission snapshot actor (owner or admin) — the same posture as
``v5_missions``. Parent task must belong to the mission; child agent
must be a catalog registration; the engine validates the grant.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..security import Principal, require_user, require_verified
from ..v5.agents import composition
from ..v5.agents.context import build_task_context
from ..v5.agents.delegation import DelegationDenied, DelegationRequest
from ..v5.agents.delegation_engine import DelegationError
from ..v5.execution.delegation_bridge import delegate_child_task
from ..v5.execution.mission_service import shared_mission_service
from ..v5.execution.task_handler import (
    HandoffDecisionError,
    decide_parent_handoff,
)
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-delegation"])

AGENT_FLAG = composition.AGENT_RUNTIME_FLAG


def _principal(request: Request) -> Principal:
    p = require_user(request)
    if not flag_enabled(request.app.state.settings, AGENT_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_verified(p)


def _runtime(request: Request) -> Any:
    rt = composition.get_agent_runtime(request.app.state)
    if rt is None:
        raise HTTPException(503, "Agent runtime unavailable.")
    return rt


def _svc(request: Request) -> Any:
    return shared_mission_service(request.app.state)


def _mission_for(request: Request, mission_id: str, p: Principal) -> dict:
    """Mission snapshot + ownership (owner or admin; 404 otherwise —
    never leak existence)."""
    try:
        snap = _svc(request).status(mission_id)
    except KeyError:
        raise HTTPException(404, "mission not found")
    actor = snap.get("actor") or {}
    owner = actor.get("user_id") if isinstance(actor, dict) else actor
    if owner != p.user_id and not p.is_admin:
        raise HTTPException(404, "mission not found")
    return snap


def _parent_context(runtime: Any, svc: Any, mission_id: str,
                    parent_task_id: str) -> Any:
    """Reconstruct the trusted parent AgentTaskContext from the
    PERSISTED mission node + catalog profile — never request claims."""
    node = svc.task_node(mission_id, parent_task_id)
    if node is None:
        raise HTTPException(404, "parent task not found in mission")
    payload = node.payload if isinstance(node.payload, dict) else {}
    agent_id = payload.get("agent_id")
    if not agent_id:
        raise HTTPException(422, "parent task has no agent binding")
    try:
        reg = runtime.catalog.get_registration(str(agent_id))
        profile = runtime.catalog.get_profile(reg.profile_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"parent agent unresolvable: {exc}")
    tools = payload.get("permitted_tool_ids")
    if tools is None:
        tools = sorted(profile.tool_ids)
    depth = payload.get("delegation_depth") or 0
    params = payload.get("parameters") or {}
    budget = payload.get("budget")
    if isinstance(budget, dict):
        from rama_server.v5.contracts import TaskBudget
        try:
            budget = TaskBudget.model_validate(budget)
        except Exception:  # noqa: BLE001
            budget = None
    return build_task_context(
        task_id=parent_task_id,
        objective=str(payload.get("objective") or
                      f"mission task {parent_task_id}"),
        agent_profile_key=profile.profile_key,
        parent_task_id=payload.get("parent_task_id"),
        delegation_depth=int(depth),
        authorized_resources=(),
        permitted_tool_ids=tools,
        budget=budget,
        parameters=params,
    )


class DelegationIn(BaseModel):
    """Client request — expresses intent only. Authority is derived."""
    parent_task_id: str
    child_agent_id: str
    objective: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    tool_ids: list[str] | None = None
    budget: dict[str, Any] | None = None
    max_delegation_depth: int | None = None
    max_child_agents: int | None = None
    child_task_id: str | None = None


def _child_profile(runtime: Any, agent_id: str) -> Any:
    try:
        reg = runtime.catalog.get_registration(agent_id)
        return runtime.catalog.get_profile(reg.profile_key)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(404, f"child agent not found: {agent_id}")


def _node_public(node: Any) -> dict[str, Any]:
    """Safe delegation projection — no authority internals, no
    fingerprint (operational identifiers + work description only)."""
    return {
        "task_id": node.task_id,
        "parent_task_id": node.parent_task_id,
        "agent_id": node.agent_id,
        "agent_type": node.agent_type,
        "delegation_depth": node.delegation_depth,
        "objective": node.objective,
        "children": list(node.children),
    }


@router.post("/api/v5/missions/{mission_id}/delegations",
             status_code=201)
def v5_delegate_child(mission_id: str, body: DelegationIn,
                      request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    runtime = _runtime(request)
    engine = getattr(runtime, "delegation_engine", None)
    if engine is None:
        raise HTTPException(503, "Delegation runtime unavailable.")
    svc = _svc(request)
    _mission_for(request, mission_id, p)
    pctx = _parent_context(runtime, svc, mission_id, body.parent_task_id)
    profile = _child_profile(runtime, body.child_agent_id)
    agent_type = str(getattr(profile, "agent_type", "") or "")
    budget = body.budget
    if budget is not None:
        from rama_server.v5.contracts import TaskBudget
        try:
            budget = TaskBudget.model_validate(budget)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, f"invalid budget: {exc}")
    req = DelegationRequest(
        child_agent_id=body.child_agent_id,
        child_agent_type=agent_type,
        capabilities=frozenset(getattr(profile, "capabilities", ()) or ()),
        tool_ids=frozenset(body.tool_ids)
        if body.tool_ids is not None
        else frozenset(getattr(profile, "tool_ids", ()) or ()),
        domains=frozenset(getattr(profile, "domains", ()) or ()),
        max_delegation_depth=(
            body.max_delegation_depth
            if body.max_delegation_depth is not None
            else int(getattr(profile, "max_delegation_depth", 0) or 0)),
        max_child_agents=(
            body.max_child_agents
            if body.max_child_agents is not None
            else int(getattr(profile, "max_child_agents", 0) or 0)),
        budget=budget,
        reason="api delegation",
    )
    try:
        delegated, snap = delegate_child_task(
            svc, engine, mission_id=mission_id,
            parent_context=pctx, request=req,
            objective=body.objective or None,
            child_task_id=body.child_task_id,
            parameters=body.parameters or None,
            catalog=runtime.catalog,
            parent_agent_id=str(
                (svc.task_node(mission_id, body.parent_task_id)
                 .payload or {}).get("agent_id")),
            event_sink=getattr(runtime, "on_event", None),
        )
    except DelegationDenied as exc:
        raise HTTPException(403, f"delegation denied: {exc}")
    except DelegationError as exc:
        raise HTTPException(409, str(exc))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - mission/key/catalog errors
        msg = str(exc)
        if "not found" in msg.lower() or isinstance(exc, KeyError):
            raise HTTPException(404, msg)
        raise HTTPException(422, msg)
    out = {"delegated": delegated is not None, "mission": snap}
    if delegated is not None:
        out["delegation"] = {
            "child_task_id": delegated.spec.child_task_id,
            "agent_id": delegated.spec.agent_id,
            "agent_type": delegated.spec.agent_type,
            "delegation_depth": delegated.spec.delegation_depth,
            "objective": delegated.spec.objective,
        }
    return out


@router.get("/api/v5/missions/{mission_id}/delegations")
def v5_list_delegations(mission_id: str, request: Request,
                        p: Principal = Depends(_principal)) -> dict:
    runtime = _runtime(request)
    engine = getattr(runtime, "delegation_engine", None)
    if engine is None:
        raise HTTPException(503, "Delegation runtime unavailable.")
    svc = _svc(request)
    snap = _mission_for(request, mission_id, p)
    task_ids = {t["task_id"] for t in snap.get("tasks", [])}
    seen, out = set(), []
    for tid in sorted(task_ids):
        for child in engine.children(tid):
            if child.task_id not in seen:
                seen.add(child.task_id)
                out.append(_node_public(child))
    return {"delegations": out}


@router.get("/api/v5/missions/{mission_id}/handoffs")
def v5_pending_handoffs(mission_id: str, request: Request,
                        p: Principal = Depends(_principal)) -> dict:
    """Handoffs awaiting parent review for tasks in this mission —
    read-only listing; decisions go through accept/reject."""
    runtime = _runtime(request)
    svc = _svc(request)
    snap = _mission_for(request, mission_id, p)
    handoffs = getattr(runtime, "handoffs", None)
    supervisor = getattr(runtime, "supervisor", None)
    rows = []
    for t in snap.get("tasks", []):
        tid = t["task_id"]
        if handoffs is None:
            break
        try:
            for h in handoffs.list_for_parent(tid):
                try:
                    state = supervisor.task_state(
                        h.from_agent_id, h.task_id)
                except Exception:  # noqa: BLE001
                    state = None
                review = (getattr(handoffs, "get_review", lambda x: None)
                          (h.handoff_id))
                rows.append({
                    "handoff_id": h.handoff_id,
                    "task_id": h.task_id,
                    "from_agent_id": h.from_agent_id,
                    "parent_task_id": h.parent_task_id,
                    "status": h.status.value,
                    "summary": h.summary,
                    "task_state": state.value if state else None,
                    "review": review,
                })
        except Exception:  # noqa: BLE001 - listing must not break
            continue
    return {"handoffs": rows}


class ReviewIn(BaseModel):
    reason: str | None = None


def _decide(request: Request, mission_id: str, handoff_id: str,
            decision: str, p: Principal,
            reason: str | None = None) -> dict:
    runtime = _runtime(request)
    svc = _svc(request)
    snap = _mission_for(request, mission_id, p)
    handoffs = getattr(runtime, "handoffs", None)
    supervisor = getattr(runtime, "supervisor", None)
    if handoffs is None or supervisor is None:
        raise HTTPException(503, "handoff runtime unavailable")
    # the handoff's parent task must belong to THIS mission
    task_ids = {t["task_id"] for t in snap.get("tasks", [])}
    found = None
    for tid in task_ids:
        try:
            for h in handoffs.list_for_parent(tid):
                if h.handoff_id == handoff_id:
                    found = h
                    break
        except Exception:  # noqa: BLE001
            continue
        if found is not None:
            break
    if found is None:
        raise HTTPException(404, "handoff not found in mission")
    parent_ctx = build_task_context(
        task_id=found.parent_task_id,
        objective=f"parent task {found.parent_task_id}")
    resolver = getattr(runtime, "handoff_resolver", None)
    verifier = getattr(runtime, "approval_verifier", None)
    try:
        return decide_parent_handoff(
            handoffs, supervisor, found.parent_task_id, handoff_id,
            decision, reason=reason, parent_ctx=parent_ctx,
            resolver=resolver, approval_verifier=verifier)
    except HandoffDecisionError as exc:
        raise HTTPException(409, str(exc))


@router.post("/api/v5/missions/{mission_id}/handoffs/{handoff_id}/accept")
def v5_accept_handoff(mission_id: str, handoff_id: str,
                      request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    return _decide(request, mission_id, handoff_id, "accepted", p)


@router.post("/api/v5/missions/{mission_id}/handoffs/{handoff_id}/reject")
def v5_reject_handoff(mission_id: str, handoff_id: str, body: ReviewIn,
                      request: Request,
                      p: Principal = Depends(_principal)) -> dict:
    return _decide(request, mission_id, handoff_id, "rejected", p,
                   reason=body.reason)


__all__ = ["router"]
