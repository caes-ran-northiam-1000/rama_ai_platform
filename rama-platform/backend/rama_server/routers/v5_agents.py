"""V5 agent-runtime HTTP surface — /api/v5/agents*.

Thin read surface over the lazily-composed agent runtime
(``v5.agents.composition.get_agent_runtime``). The runtime is built on the
FIRST agent request — never at boot — so a broken optional dependency can
never slow or crash startup.

Gating: ``v5.agent_runtime`` (v5 FlagRegistry; config section ``v5``, key
``agent_runtime_v1``, depends on ``v5.resource_contracts``). Flag off →
404. Flag on but composition failed or returned ``None`` → 503
``Agent runtime unavailable`` — the capability is honestly absent, never
faked.

Authz: the full operational inventory is admin-only. The separate
member discovery projection omits metadata and gateway details; API keys
must carry ``knowledge:read`` to access that read-only view.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import (Principal, require_admin, require_scope, require_user,
                        require_verified)
from ..v5.agents import composition
from ..v5.agents.supervisor import AgentNotRegisteredError
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-agents"])

AGENT_FLAG = composition.AGENT_RUNTIME_FLAG


def require_agent_admin(request: Request) -> Principal:
    """Auth → flag → admin, in that order (mirrors ``v5_tasks``).

    Flag-off 404s uniformly for every authenticated caller — the route's
    existence never leaks to non-admins or anonymous users.
    """
    p = require_user(request)
    if not flag_enabled(request.app.state.settings, AGENT_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_admin(require_verified(p))


def _agent_row(runtime: composition.AgentRuntime, reg: object) -> dict:
    agent_id = str(reg.agent_id)
    try:
        health = runtime.supervisor.health(agent_id).value
    except AgentNotRegisteredError:
        health = "unregistered"
    return {
        "agent_id": agent_id,
        "profile_key": str(getattr(reg, "profile_key", "")),
        "health": health,
        "metadata": dict(getattr(reg, "metadata", {}) or {}),
    }


@router.get("/api/v5/agents")
def v5_agents_list(request: Request,
                   p: Principal = Depends(require_agent_admin)) -> dict:
    """List catalog agent registrations with live supervisor health.

    Registrations persisted in ``v5_agents.sqlite3`` are rehydrated into
    the catalog at composition time, so this reflects durable state across
    restarts.
    """
    runtime = composition.get_agent_runtime(request.app.state)
    if runtime is None:
        raise HTTPException(
            status_code=503,
            detail="Agent runtime unavailable.")
    return {
        "agents": [
            _agent_row(runtime, reg)
            for reg in runtime.catalog.list_agents()
        ],
        "profiles": [
            profile.profile_key
            for profile in runtime.catalog.list_profiles()
        ],
        "rehydrated_agents": getattr(runtime, "rehydrated_agents", []),
        "tool_gateway": getattr(runtime, "tool_gateway", None) is not None,
    }


def _member_verified(request: Request) -> Principal:
    """Apply the same auth → flag → verification order as the admin surface.

    A disabled feature is consistently absent (404); only an enabled runtime
    that cannot be composed is reported as unavailable (503).
    """
    principal = require_user(request)
    if not flag_enabled(request.app.state.settings, AGENT_FLAG):
        raise HTTPException(404, "Not Found.")
    return require_scope("knowledge:read")(require_verified(principal))


@router.get("/api/v5/agents/discovery")
def v5_agents_discovery(request: Request,
                        p: Principal = Depends(_member_verified)
                        ) -> dict:
    """Member-facing agent catalog discovery (Grace 3 FE-02).

    Returns declared profiles and registered agents with live health —
    no admin internals (metadata, audit, tool gateway details). Members
    see capability truth, not configuration secrets.
    """
    runtime = composition.get_agent_runtime(request.app.state)
    if runtime is None:
        raise HTTPException(
            status_code=503,
            detail="Agent runtime unavailable.")
    agents = []
    for reg in runtime.catalog.list_agents():
        row = _agent_row(runtime, reg)
        agents.append({
            "agent_id": row["agent_id"],
            "profile_key": row["profile_key"],
            "health": row["health"],
        })
    profiles = []
    for prof in runtime.catalog.list_profiles():
        profiles.append({
            "profile_key": prof.profile_key,
            "agent_type": getattr(prof, "agent_type", ""),
            "capabilities": sorted(
                getattr(prof, "capabilities", frozenset()) or ()),
            "tool_ids": sorted(
                getattr(prof, "tool_ids", frozenset()) or ()),
        })
    return {"agents": agents, "profiles": profiles}


__all__ = ["router"]
