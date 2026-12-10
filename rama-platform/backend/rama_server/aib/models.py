"""Typed event and dashboard state contracts for AIB."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AIBEvent(BaseModel):
    event_id: str
    topic: str
    timestamp: float
    request_id: str | None = None
    config_version: str | None = None
    status: Literal["idle", "running", "ok", "error"] = "ok"
    duration_ms: float | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ComponentState(BaseModel):
    name: str
    status: Literal["healthy", "degraded", "offline", "unknown"]
    detail: str = ""
    last_updated: float


class AIBState(BaseModel):
    generated_at: float
    overview: dict[str, Any]
    components: list[ComponentState]
    config: dict[str, Any]
    pipeline: dict[str, Any]
    storage: dict[str, Any]
    metrics: dict[str, Any]
    events: list[AIBEvent]
    alerts: list[dict[str, Any]]
