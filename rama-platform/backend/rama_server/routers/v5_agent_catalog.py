"""V5 agent-catalog HTTP surface (registry discovery; distinct from /api/v5/agents runtime health) — ``GET /api/v5/agent-catalog[/{agent_id}]``.

Admin-only operational inventory over the unified :class:`AgentRegistry`
view (catalog registrations × supervisor health). Flag-gated by
``v5.agent_registry`` (404 while off before role checks). Member-safe,
sanitized discovery is provided separately by ``/api/v5/agents/discovery``.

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
from threading import Lock
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_admin, require_user, require_verified
from ..v5.agents.catalog import UnknownAgentError
from ..v5.agents.default_profiles import iter_default_profiles
from ..v5.agents.registry import AgentRegistry
from ..v5.agents.supervisor import SQLiteAgentStore
from ..v5.flags import v5_flag_enabled

log = logging.getLogger("rama.v5.agents")

router = APIRouter(prefix="/api/v5/agent-catalog", tags=["v5-agents"])

REGISTRY_FLAG = "v5.agent_registry"
_REGISTRY_INIT_LOCK = Lock()


def _flag_on(request: Request) -> bool:
    return v5_flag_enabled(request.app.state.settings, REGISTRY_FLAG)


def require_registry(request: Request) -> None:
    """404 while the flag is off (same posture as other v5 surfaces)."""
    if not _flag_on(request):
        raise HTTPException(404, "Not found.")


def require_registry_admin(request: Request) -> Principal:
    """Auth → flag → verified admin; inventory metadata is never member-wide."""
    principal = require_user(request)
    require_registry(request)
    return require_admin(require_verified(principal))


def agent_registry(request: Request) -> AgentRegistry:
    """Cached, rehydrated AgentRegistry over the durable supervisor store."""
    state = request.app.state
    # Sync routes can be entered from multiple worker threads. Serialize the
    # first open so exactly one SQLite handle is cached and later closed.
    with _REGISTRY_INIT_LOCK:
        registry = getattr(state, "v5_agent_registry", None)
        if registry is not None:
            return registry
        store: SQLiteAgentStore | None = None
        try:
            store = SQLiteAgentStore(
                store_path(state.settings.data_root, "v5", "v5_agents.sqlite3")
            )
            registry = AgentRegistry(
                profile_sources=[iter_default_profiles],
                store=store,
            )
            # Supervisor rows are the durable source of registration pins
            # and health. Rebuild the process-local catalog on first request
            # so a restart does not make persisted agents disappear.
            for record in registry.supervisor.list_agents():
                try:
                    registry.register_agent(
                        record.agent_id,
                        record.profile_key,
                        **dict(record.metadata or {}),
                    )
                except Exception as exc:  # noqa: BLE001 - stale profile fails closed
                    log.warning(
                        "agent-catalog rehydration skipped %r: %s",
                        record.agent_id, exc,
                    )
        except Exception:
            if store is not None:
                store.close()
            raise
        state.v5_agent_registry_store = store
        state.v5_agent_registry = registry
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
                p: Principal = Depends(require_registry_admin)) -> dict[str, Any]:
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
