"""15-stage research pipeline state machine.

Stage order mirrors ``docs/v4/packages/openweb_owis/05_RESEARCH_PIPELINE/
END_TO_END_PIPELINE.md`` exactly. Each stage records status, timing and
artifacts so a run can be inspected, resumed and audited.

Resumability
------------
:class:`ResearchState` is fully JSON-serializable (``to_dict`` /
``from_dict``). A job payload may carry ``resume_run_id``; the run store
persists ``state_json`` after every stage transition, so a worker can reload
the state and continue at the first non-completed stage.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, UTC
from enum import Enum
from typing import Any
from collections.abc import Awaitable, Callable, Mapping

__all__ = [
    "STAGES",
    "StageStatus",
    "StageRecord",
    "ResearchState",
    "StageEngine",
    "PipelineAbort",
]


# Canonical 15-stage order (END_TO_END_PIPELINE.md).
STAGES: tuple[str, ...] = (
    "intent_classification",   # 1
    "policy_gate",              # 2
    "query_plan",               # 3
    "provider_execution",       # 4
    "normalization",            # 5
    "deduplication",            # 6
    "selection",                # 7
    "safe_fetch",               # 8
    "extraction",               # 9
    "source_assessment",        # 10
    "evidence_mapping",         # 11
    "synthesis",                # 12
    "validation",               # 13
    "presentation",             # 14
    "persistence",              # 15
)

_STAGE_INDEX = {name: i for i, name in enumerate(STAGES)}


class StageStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class PipelineAbort(Exception):
    """Raised inside a stage handler to stop the run cleanly.

    ``status`` becomes the run status (e.g. ``"denied"``,
    ``"insufficient_evidence"``); the stage that raised is marked
    ``completed`` with the abort reason recorded as an artifact note.
    """

    def __init__(self, status: str, reason: str = "") -> None:
        super().__init__(reason or status)
        self.status = status
        self.reason = reason or status


def _utcnow() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class StageRecord:
    name: str
    status: StageStatus = StageStatus.PENDING
    started_at: str | None = None
    finished_at: str | None = None
    elapsed_ms: float | None = None
    artifacts: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_ms": self.elapsed_ms,
            "artifacts": self.artifacts,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> StageRecord:
        return cls(
            name=str(data.get("name") or ""),
            status=StageStatus(str(data.get("status") or "pending")),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            elapsed_ms=data.get("elapsed_ms"),
            artifacts=dict(data.get("artifacts") or {}),
            error=data.get("error"),
        )


@dataclass
class ResearchState:
    """Mutable pipeline state carried across stages and persisted for resume."""

    run_id: str
    mode: str
    request: dict[str, Any]
    workspace_id: str = ""
    owner_id: str = ""
    tenant_id: str = ""
    job_id: str | None = None
    stages: dict[str, StageRecord] = field(default_factory=dict)
    # Cross-stage artifact bag. Must stay JSON-serializable — handlers store
    # plain dicts/lists, never pydantic models or provider objects.
    artifacts: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        for name in STAGES:
            self.stages.setdefault(name, StageRecord(name=name))

    # -- stage helpers -----------------------------------------------------
    def stage(self, name: str) -> StageRecord:
        return self.stages[name]

    def is_completed(self, name: str) -> bool:
        return self.stages[name].status == StageStatus.COMPLETED

    def first_incomplete_index(self) -> int:
        for name in STAGES:
            if self.stages[name].status != StageStatus.COMPLETED:
                return _STAGE_INDEX[name]
        return len(STAGES)

    # -- serialization ------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "request": self.request,
            "workspace_id": self.workspace_id,
            "owner_id": self.owner_id,
            "tenant_id": self.tenant_id,
            "job_id": self.job_id,
            "stages": {n: self.stages[n].to_dict() for n in STAGES},
            # Underscore-prefixed artifact keys hold live Python objects
            # (pydantic models, service handles) and are excluded from the
            # serialized checkpoint.
            "artifacts": {k: v for k, v in self.artifacts.items()
                          if not k.startswith("_")},
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ResearchState:
        state = cls(
            run_id=str(data.get("run_id") or uuid.uuid4().hex),
            mode=str(data.get("mode") or "quick"),
            request=dict(data.get("request") or {}),
            workspace_id=str(data.get("workspace_id") or ""),
            owner_id=str(data.get("owner_id") or ""),
            tenant_id=str(data.get("tenant_id") or ""),
            job_id=data.get("job_id"),
            artifacts=dict(data.get("artifacts") or {}),
            notes=list(data.get("notes") or []),
        )
        for name, raw in (data.get("stages") or {}).items():
            if name in _STAGE_INDEX:
                state.stages[name] = StageRecord.from_dict(raw)
        return state


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------
StageHandler = Callable[[ResearchState], Awaitable[None]]
ProgressCallback = Callable[[str, float | None], None]
CancelCheck = Callable[[], bool]


class StageEngine:
    """Executes stage handlers in canonical order.

    Handlers are ``async (state) -> None`` callables that mutate
    ``state.artifacts``. A handler may raise :class:`PipelineAbort` to end
    the run with a non-error status, or any other exception to fail it.
    """

    def __init__(self, handlers: Mapping[str, StageHandler]) -> None:
        unknown = set(handlers) - set(STAGES)
        if unknown:
            raise ValueError(f"unknown stage names: {sorted(unknown)}")
        self.handlers = dict(handlers)

    async def run(
        self,
        state: ResearchState,
        *,
        progress: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
        on_stage: Callable[[ResearchState, str], None] | None = None,
    ) -> str:
        """Run remaining stages. Returns final run status."""
        for name in STAGES:
            record = state.stage(name)
            if record.status == StageStatus.COMPLETED:
                continue  # resume: already done
            if should_cancel is not None and should_cancel():
                record.status = StageStatus.FAILED
                record.error = "cancelled"
                return "cancelled"
            handler = self.handlers.get(name)
            if handler is None:
                # Stage has no implementation — record honestly, don't fake it.
                record.status = StageStatus.SKIPPED
                record.finished_at = _utcnow()
                record.artifacts["reason"] = "no handler registered"
                continue
            record.status = StageStatus.RUNNING
            record.started_at = _utcnow()
            started = time.monotonic()
            if progress is not None:
                progress(name, None)
            if on_stage is not None:
                on_stage(state, name)
            try:
                await handler(state)
            except PipelineAbort as abort:
                record.status = StageStatus.COMPLETED
                record.finished_at = _utcnow()
                record.elapsed_ms = (time.monotonic() - started) * 1000
                record.artifacts["abort_status"] = abort.status
                record.artifacts["abort_reason"] = abort.reason
                state.notes.append(f"{name}: {abort.reason}")
                return abort.status
            except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
                record.status = StageStatus.FAILED
                record.finished_at = _utcnow()
                record.elapsed_ms = (time.monotonic() - started) * 1000
                record.error = f"{type(exc).__name__}: {exc}"[:1000]
                raise
            record.status = StageStatus.COMPLETED
            record.finished_at = _utcnow()
            record.elapsed_ms = (time.monotonic() - started) * 1000
        return "completed"
