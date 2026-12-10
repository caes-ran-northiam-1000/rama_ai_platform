"""V5 agent-catalog HTTP surface (registry discovery; distinct from /api/v5/agents runtime health) — ``GET /api/v5/agent-catalog[/{agent_id}]``.

Read-only discovery over the unified :class:`AgentRegistry` view
(catalog registrations × supervisor health). Flag-gated by
``v5.agent_registry`` (404 while off — flags gate availability, never
authz); every route still requires a principal with ``knowledge:read``
for API keys (session users unaffected).

The registry is built lazily on first use and cached on
``app.state.v5_agent_registry``: the catalog is in-memory (profiles from
``default_profiles`` plus any configured sources) while the supervisor
persists through ``SQLiteAgentStore`` at
``{data_root}/v5_agents.sqlite3`` so health/quarantine/task state
survives restarts.
"""
from __future__ import annotations

from ..data_paths import store_path
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_scope
from ..v5.agents.catalog import UnknownAgentError
from ..v5.agents.default_profiles import iter_default_profiles
from ..v5.agents.registry import AgentRegistry
from ..v5.agents.supervisor import SQLiteAgentStore
from ..v5.flags import v5_flag_enabled

log = logging.getLogger("rama.v5.agents")

router = APIRouter(prefix="/api/v5/agent-catalog", tags=["v5-agents"])

REGISTRY_FLAG = "v5.agent_registry"
read_dep = require_scope("knowledge:read")


def _flag_on(request: Request) -> bool:
    return v5_flag_enabled(request.app.state.settings, REGISTRY_FLAG)


def require_registry(request: Request) -> None:
    """404 while the flag is off (same posture as other v5 surfaces)."""
    if not _flag_on(request):
        raise HTTPException(404, "Not found.")


def agent_registry(request: Request) -> AgentRegistry:
    """Cached ``AgentRegistry`` over catalog + sqlite-backed supervisor."""
    registry = getattr(request.app.state, "v5_agent_registry", None)
    if registry is None:
        store = SQLiteAgentStore(
            store_path(request.app.state.settings.data_root, "v5", "v5_agents.sqlite3")
        )
        registry = AgentRegistry(
            profile_sources=[iter_default_profiles],
            store=store,
        )
        request.app.state.v5_agent_registry = registry
    return registry


def _list_payload(registry: AgentRegistry) -> dict[str, Any]:
    agents = [v.to_dict() for v in registry.list_agents()]
    counts: dict[str, int] = {}
    for view in agents:
        counts[view["state"]] = counts.get(view["state"], 0) + 1
    return {
        "schema": "v5.agents.registry/1",
        "agents": agents,
        "counts": counts,
        "total": len(agents),
    }


@router.get("")
def list_agents(request: Request,
                p: Principal = Depends(read_dep)) -> dict[str, Any]:
    """All registered agents with derived ``state`` + ``load``."""
    require_registry(request)
    return _list_payload(agent_registry(request))


@router.get("/{agent_id}")
def get_agent(agent_id: str,
              request: Request,
              p: Principal = Depends(read_dep)) -> dict[str, Any]:
    """One agent's unified view; 404 when unregistered."""
    require_registry(request)
    registry = agent_registry(request)
    try:
        view = registry.agent_view(agent_id)
    except UnknownAgentError as exc:
        raise HTTPException(404, "Agent not found.") from exc
    return view.to_dict()
