"""V5 agent-observability HTTP surface — WP-14 (MT4).

Read-only projections over the existing agent runtime stores — see
``rama_server.v5.agents.observability`` for the data sources and the
owner-or-admin scoping rules. No new storage, no writes.

Endpoints::

    GET /api/v5/agents/health              all agents + supervisor state
    GET /api/v5/missions/{id}/graph        delegation tree
                                           (missions→tasks→runs→agents→
                                           handoffs)
    GET /api/v5/agents/{id}/tasks          per-agent assignment history

Gating: ``v5.agent_observability`` flag (404 while off — flags gate
availability, never authz). Auth runs first via
``require_scope("knowledge:read")``: anonymous callers get 401 even when
the flag is off; authenticated callers with the flag off get a uniform
404. API keys need ``knowledge:read``; session users are unaffected.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_scope
from ..v5.agents import observability as v5_obs
from ..v5.flags import flag_enabled

router = APIRouter(tags=["v5-observability"])

OBS_FLAG = "v5.agent_observability"

read_dep = require_scope("knowledge:read")


def _require_flag(request: Request) -> None:
    """404 while the flag is off (after auth — see module docstring)."""
    if not flag_enabled(request.app.state.settings, OBS_FLAG):
        raise HTTPException(status_code=404, detail="Not found.")


@router.get("/api/v5/agents/health")
def v5_agents_health(
    request: Request,
    p: Principal = Depends(read_dep),
) -> dict[str, Any]:
    """Health rollup for every agent on every reachable supervisor.

    ``supervisor.reachable`` is ``false`` when nothing is wired into
    ``app.state`` — the surface still answers 200 with an empty agent
    list rather than erroring.
    """
    _require_flag(request)
    return v5_obs.collect_agent_health(request)


@router.get("/api/v5/missions/{mission_id}/graph")
def v5_mission_graph(
    mission_id: str,
    request: Request,
    p: Principal = Depends(read_dep),
) -> dict[str, Any]:
    """Delegation tree for one mission (owner-or-admin scoped).

    Unknown and not-visible missions both return 404 — no existence leak.
    """
    _require_flag(request)
    graph = v5_obs.mission_graph(request, mission_id, p)
    if graph is None:
        raise HTTPException(status_code=404, detail="Mission not found.")
    return graph


@router.get("/api/v5/agents/{agent_id}/tasks")
def v5_agent_tasks(
    agent_id: str,
    request: Request,
    p: Principal = Depends(read_dep),
) -> dict[str, Any]:
    """Assignment history for one agent (current assignments + event
    transitions). 404 when a supervisor is reachable but the agent is
    unknown; ``reachable: false`` payload when no supervisor is wired."""
    _require_flag(request)
    history = v5_obs.agent_task_history(request, agent_id)
    if history is None:
        raise HTTPException(status_code=404, detail="Agent not found.")
    return history
