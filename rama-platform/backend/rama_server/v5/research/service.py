"""ResearchMissionService — V5 research-mission lifecycle + approval gate.

Wraps :class:`ResearchMissionStore` (durable missions + step rows) and
reuses the V4 missions infrastructure on the same sqlite connection:

- ``v4.missions._common.Principal`` for tenant/workspace/owner scoping;
- ``v4.missions._common.emit_event`` for ``v5.research_mission.*`` domain
  events in ``v4_domain_events``;
- ``v4.missions.approvals.ApprovalService`` for consequential actions —
  publish/export NEVER bypass it: execution requires
  ``ApprovalService.validate_for_execution`` on the exact action payload.

Mission shape (Phase-3 spec §2.1)::

    {question, scope, evidence_requirements, status}

with durable steps ``plan -> retrieve -> extract -> synthesize -> verify``
(see :mod:`.store`).
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Callable, Mapping

from ...v4.missions import _common as v4_common
from ...v4.missions.approvals import ApprovalService, payload_hash
from ...v4.missions._common import Principal
from .store import (
    MISSION_STATUSES,
    STEP_NAMES,
    TERMINAL_STATUSES,
    TRANSITIONS,
    ResearchMissionStore,
)

__all__ = [
    "ResearchMissionService",
    "MissionNotFoundError",
    "InvalidTransition",
    "ApprovalRequiredError",
    "CONSEQUENTIAL_ACTIONS",
    "ACTION_TYPES",
]

# Consequential research actions that MUST clear the V4 approval flow.
# Read-only steps (plan/retrieve/extract/synthesize/verify) never appear here.
CONSEQUENTIAL_ACTIONS = frozenset({"publish", "export"})
ACTION_TYPES = {
    "publish": "research.publish",
    "export": "research.export",
}

log = logging.getLogger(__name__)

# -- mission <-> durable-job bridge -----------------------------------------
# The ``v5.research_mission_run`` Sydney job kind (handler + registration
# live in :mod:`.jobs`) executes a whole mission inside the worker pool.
# Linkage is queryable two ways and needs NO extra mission column:
#
# - mission-run job: deterministic idempotency key
#   ``v5.research_mission_run:<mission_id>`` -> ``sydney_jobs`` row;
# - v4 engine run:  ``v5_research_missions.run_id`` ->
#   ``v4_research_runs.job_id`` (the ``v4.research_run`` job).
MISSION_JOB_KIND = "v5.research_mission_run"
MISSION_JOB_PREFIX = "v5.research_mission_run:"


def mission_job_key(mission_id: str) -> str:
    """Deterministic JobStore idempotency key for a mission's run job."""
    return f"{MISSION_JOB_PREFIX}{mission_id}"


def _job_field(job: Any, name: str) -> Any:
    """Read ``name`` off a Job dataclass or a plain mapping."""
    if job is None:
        return None
    if isinstance(job, Mapping):
        return job.get(name)
    return getattr(job, name, None)


class MissionNotFoundError(Exception):
    """Mission does not exist (or is outside the caller's scope)."""


class InvalidTransition(Exception):
    """Requested lifecycle transition is not allowed."""


class ApprovalRequiredError(Exception):
    """A consequential action was attempted without a valid approval."""

    def __init__(self, action: str, approval_id: str | None = None,
                 detail: str = "") -> None:
        super().__init__(
            f"action {action!r} requires an approved approval request"
            + (f" (pending: {approval_id})" if approval_id else "")
            + (f": {detail}" if detail else ""))
        self.action = action
        self.approval_id = approval_id


class ResearchMissionService:
    """Service layer over ``v5_research.sqlite3`` + V4 approvals/events."""

    def __init__(
        self,
        store: ResearchMissionStore | str,
        *,
        run_store: Any | None = None,
        jobs: Any | Callable[[], Any] | None = None,
    ) -> None:
        """``run_store``: optional ``v4.research.ResearchRunStore`` (or any
        object with ``.get(run_id) -> row|None``) used to resolve
        ``mission.run_id -> v4_research_runs.job_id``.

        ``jobs``: optional Sydney job runtime (or compatible object with
        ``.cancel(job_id)`` and a ``.store.get_by_idempotency(key)`` probe —
        ``SydneyJobRuntime.store`` is a ``JobStore``). A zero-arg callable
        returning the runtime is also accepted so the bridge can resolve
        the runtime lazily (it may be built after this service)."""
        if isinstance(store, ResearchMissionStore):
            self.store = store
        else:
            self.store = ResearchMissionStore(store)
        self._approvals = ApprovalService(self.store.connection)
        self._run_store = run_store
        self._jobs = jobs

    def _jobs_runtime(self) -> Any | None:
        jobs = self._jobs
        if jobs is None:
            return None
        if callable(jobs) and not hasattr(jobs, "cancel"):
            try:
                return jobs()
            except Exception:  # noqa: BLE001 - resolver must not break flow
                return None
        return jobs

    # -- events -----------------------------------------------------------------
    def _emit(self, principal: Principal, event_type: str, mission_id: str,
              payload: Mapping[str, Any] | None = None) -> None:
        try:
            v4_common.emit_event(
                self.store.connection,
                tenant_id=principal.tenant_id,
                event_type=event_type,
                object_type="v5_research_mission",
                object_id=mission_id,
                actor=principal.actor_json(),
                payload=dict(payload or {}),
                correlation_id=mission_id,
            )
            self.store.connection.commit()
        except Exception:  # noqa: BLE001 - events must not break the flow
            pass

    # -- scope --------------------------------------------------------------------
    @staticmethod
    def _visible(principal: Principal, row: Mapping[str, Any]) -> bool:
        if principal.is_admin or row.get("owner_id") == principal.user_id:
            return True
        ws = row.get("workspace_id")
        return bool(ws) and ws in tuple(principal.workspace_ids or ())

    def _get_visible(self, principal: Principal,
                     mission_id: str) -> dict[str, Any]:
        row = self.store.get(mission_id)
        if row is None or not self._visible(principal, row):
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        return row

    def _require_mutable(self, principal: Principal,
                         mission_id: str) -> dict[str, Any]:
        row = self._get_visible(principal, mission_id)
        if row.get("status") in TERMINAL_STATUSES:
            raise InvalidTransition(
                f"mission {mission_id!r} is {row['status']} (terminal)")
        return row

    # -- CRUD ---------------------------------------------------------------------
    def create(
        self,
        principal: Principal,
        *,
        question: str,
        title: str = "",
        scope: Mapping[str, Any] | None = None,
        evidence_requirements: Mapping[str, Any] | None = None,
        project_id: str | None = None,
        workspace_id: str | None = None,
        mission_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a research mission in ``draft`` with all steps pending."""
        if not question or not str(question).strip():
            raise ValueError("question is required")
        mid = self.store.create_mission(
            question=str(question).strip(),
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id or "",
            owner_id=principal.user_id,
            project_id=project_id,
            title=title,
            scope=scope,
            evidence_requirements=evidence_requirements,
            mission_id=mission_id,
        )
        self._emit(principal, "v5.research_mission.created", mid,
                   {"question": str(question).strip()[:200]})
        return self.get(principal, mid)

    def get(self, principal: Principal, mission_id: str) -> dict[str, Any]:
        row = self._get_visible(principal, mission_id)
        row["steps"] = self.store.get_steps(mission_id)
        row["job_link"] = self._job_link(row)
        return row

    def set_project(self, principal: Principal, mission_id: str,
                    project_id: str | None) -> dict[str, Any]:
        row = self._get_visible(principal, mission_id)
        if row.get("owner_id") != principal.user_id:
            raise PermissionError("only the mission owner can change project linkage")
        self.store.update_mission(mission_id, project_id=project_id,
                                  bump_version=True)
        return self.get(principal, mission_id)

    def list(self, principal: Principal, *, status: str | None = None,
             workspace_id: str | None = None, limit: int = 50
             ) -> list[dict[str, Any]]:
        rows = self.store.list_missions(
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            owner_id=None if principal.is_admin else principal.user_id,
            status=status, limit=limit)
        # Non-admin principals also see workspace-shared missions.
        if not principal.is_admin and principal.workspace_ids:
            ws_rows = self.store.list_missions(
                tenant_id=principal.tenant_id,
                workspace_id=None, status=status, limit=limit * 4)
            seen = {r["id"] for r in rows}
            for r in ws_rows:
                if r["id"] in seen:
                    continue
                if r.get("workspace_id") in tuple(principal.workspace_ids):
                    rows.append(r)
                    seen.add(r["id"])
        rows.sort(key=lambda r: r.get("created_at") or "", reverse=True)
        return rows[: max(1, min(int(limit), 500))]

    # -- mission <-> job bridge ---------------------------------------------------
    def _mission_job(self, mission_id: str) -> Any | None:
        """The ``v5.research_mission_run`` job row for this mission, if any."""
        jobs = self._jobs_runtime()
        if jobs is None:
            return None
        store = getattr(jobs, "store", jobs)
        getter = getattr(store, "get_by_idempotency", None)
        if not callable(getter):
            return None
        try:
            return getter(mission_job_key(mission_id))
        except Exception:  # noqa: BLE001 - probe must not break reads
            return None

    def _run_job_id(self, run_id: str | None) -> str | None:
        """``v4_research_runs.job_id`` for a mission's linked v4 run."""
        if not run_id or self._run_store is None:
            return None
        try:
            run = self._run_store.get(str(run_id))
        except Exception:  # noqa: BLE001
            return None
        job_id = (run or {}).get("job_id")
        return str(job_id) if job_id else None

    def _job_link(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """Queryable mission->job linkage (no extra mission column)."""
        mission_id = str(row.get("id") or "")
        link: dict[str, Any] = {
            "mission_id": mission_id,
            "run_id": row.get("run_id"),
            "mission_job_id": None,
            "mission_job_kind": None,
            "mission_job_status": None,
            "run_job_id": None,
            "run_status": None,
        }
        job = self._mission_job(mission_id)
        if job is not None:
            link["mission_job_id"] = (
                _job_field(job, "job_id") or _job_field(job, "id"))
            link["mission_job_kind"] = _job_field(job, "kind")
            link["mission_job_status"] = _job_field(job, "status")
        run_id = row.get("run_id")
        if run_id and self._run_store is not None:
            try:
                run = self._run_store.get(str(run_id))
            except Exception:  # noqa: BLE001
                run = None
            if run:
                link["run_job_id"] = run.get("job_id")
                link["run_status"] = run.get("status")
        return link

    def job_link(self, principal: Principal,
                 mission_id: str) -> dict[str, Any]:
        """Return the mission's durable-job linkage (scope-checked)."""
        row = self._get_visible(principal, mission_id)
        return self._job_link(row)

    def _safe_cancel_job(self, job_id: str,
                         cancelled: list[str]) -> None:
        jobs = self._jobs_runtime()
        if jobs is None:
            return
        try:
            jobs.cancel(str(job_id))
            cancelled.append(str(job_id))
        except Exception as exc:  # noqa: BLE001 - cancel stays best-effort
            log.warning("mission cancel: job %s cancel failed: %s",
                        job_id, exc)

    def _propagate_cancel(self, mission_id: str,
                          row: Mapping[str, Any]) -> list[str]:
        """Best-effort cancel of every durable job behind the mission.

        Targets, in order: the ``v5.research_mission_run`` job (found via
        the deterministic idempotency key — covers missions still queued/
        running whose ``run_id`` is not yet recorded) and the underlying
        ``v4.research_run`` job resolved through ``run_id ->
        v4_research_runs.job_id``. Never raises; returns cancelled job ids.
        """
        if self._jobs_runtime() is None:
            return []
        cancelled: list[str] = []
        job = self._mission_job(mission_id)
        job_id = _job_field(job, "job_id") or _job_field(job, "id")
        if job_id and str(job_id) not in cancelled:
            self._safe_cancel_job(str(job_id), cancelled)
        run_job_id = self._run_job_id(row.get("run_id"))
        if run_job_id and run_job_id not in cancelled:
            self._safe_cancel_job(run_job_id, cancelled)
        return cancelled

    def cancel(self, principal: Principal, mission_id: str,
               *, note: str | None = None) -> dict[str, Any]:
        row = self._require_mutable(principal, mission_id)
        new_row = self.store.transition(mission_id, "cancelled")
        if new_row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        cancelled_jobs = self._propagate_cancel(mission_id, row)
        self._emit(principal, "v5.research_mission.cancelled", mission_id,
                   {"note": note, "cancelled_jobs": cancelled_jobs})
        return self.get(principal, mission_id)

    # -- step tracking (called by the runner) --------------------------------------
    def begin_step(self, principal: Principal, mission_id: str, step: str,
                   detail: Mapping[str, Any] | None = None) -> None:
        self._require_mutable(principal, mission_id)
        self.store.begin_step(mission_id, step, detail)
        self._emit(principal, "v5.research_step.started", mission_id,
                   {"step": step})

    def finish_step(self, principal: Principal, mission_id: str, step: str,
                    *, status: str = "completed",
                    detail: Mapping[str, Any] | None = None,
                    error: str | None = None) -> None:
        self._require_mutable(principal, mission_id)
        self.store.finish_step(mission_id, step, status=status,
                               detail=detail, error=error)
        self._emit(
            principal,
            "v5.research_step.completed" if status == "completed"
            else "v5.research_step.failed",
            mission_id, {"step": step, "status": status, "error": error})

    # -- planning / execution -------------------------------------------------------
    def record_plan(self, principal: Principal, mission_id: str,
                    plan: Mapping[str, Any],
                    request: Mapping[str, Any]) -> dict[str, Any]:
        """Persist the execution plan + normalized request; -> ``planned``."""
        self._require_mutable(principal, mission_id)
        self.store.update_mission(
            mission_id, plan=plan, request=request,
            bump_version=False)
        row = self.store.transition(mission_id, "planned")
        if row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        self._emit(principal, "v5.research_mission.planned", mission_id,
                   {"plan_keys": sorted(plan.keys())})
        return self.get(principal, mission_id)

    def mark_running(self, principal: Principal, mission_id: str) -> dict[str, Any]:
        self._require_mutable(principal, mission_id)
        row = self.store.transition(mission_id, "running")
        if row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        self._emit(principal, "v5.research_mission.running", mission_id, {})
        return self.get(principal, mission_id)

    def record_result(self, principal: Principal, mission_id: str,
                      result: Mapping[str, Any],
                      *, run_id: str | None = None) -> dict[str, Any]:
        """Store the synthesis artifact; -> ``evidence_ready``."""
        self._require_mutable(principal, mission_id)
        self.store.update_mission(
            mission_id, result=result, run_id=run_id, bump_version=False)
        row = self.store.transition(mission_id, "evidence_ready")
        if row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        self._emit(principal, "v5.research_mission.synthesis_ready",
                   mission_id, {"run_id": run_id})
        return self.get(principal, mission_id)

    def fail(self, principal: Principal, mission_id: str,
             error: str) -> dict[str, Any]:
        row = self.store.get(mission_id)
        if row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        if row["status"] not in TERMINAL_STATUSES:
            self.store.transition(mission_id, "failed")
        self.store.update_mission(mission_id, error=error, bump_version=False)
        self._emit(principal, "v5.research_mission.failed", mission_id,
                   {"error": str(error)[:300]})
        return self.get(principal, mission_id)

    def complete(self, principal: Principal, mission_id: str) -> dict[str, Any]:
        """Close an ``evidence_ready`` mission (post-approval actions done)."""
        self._require_mutable(principal, mission_id)
        row = self.store.transition(mission_id, "completed")
        if row is None:
            raise MissionNotFoundError(f"mission {mission_id!r} not found")
        self._emit(principal, "v5.research_mission.completed", mission_id, {})
        return self.get(principal, mission_id)

    # -- consequential actions (approval-gated) ---------------------------------------
    def request_action(
        self,
        principal: Principal,
        mission_id: str,
        action: str,
        *,
        payload: Mapping[str, Any] | None = None,
        purpose: str | None = None,
        consequence: str | None = None,
        approver_id: str | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        """Open an approval request for a consequential action.

        The approval is bound to ``sha256(canonical action payload)`` via the
        existing V4 ``ApprovalService`` — a later material change to the
        payload invalidates the grant (hash mismatch).
        """
        if action not in CONSEQUENTIAL_ACTIONS:
            raise ValueError(
                f"unknown consequential action {action!r}; "
                f"expected one of {sorted(CONSEQUENTIAL_ACTIONS)}")
        row = self._require_mutable(principal, mission_id)
        action_payload = {
            "action": action,
            "mission_id": mission_id,
            "artifact_hash": _artifact_hash(row.get("result")),
            **dict(payload or {}),
        }
        approval = self._approvals.create(
            principal,
            action_type=ACTION_TYPES[action],
            action_payload=action_payload,
            purpose=purpose or f"research mission {action}",
            consequence=consequence or (
                f"{action} exposes the mission's synthesis artifact"),
            data_scope={"mission_id": mission_id,
                        "workspace_id": row.get("workspace_id") or "",
                        "tenant_id": principal.tenant_id},
            permissions=[f"research.{action}"],
            reversible=(action == "export"),
            mission_id=mission_id,
            approver_id=approver_id,
            expires_at=expires_at,
        )
        self._emit(principal, "v5.research_action.requested", mission_id,
                   {"action": action, "approval_id": approval.get("id"),
                    "action_payload_hash": approval.get("action_payload_hash")})
        return approval

    def _action_payload(self, row: Mapping[str, Any], action: str,
                        extra: Mapping[str, Any] | None) -> dict[str, Any]:
        return {
            "action": action,
            "mission_id": row["id"],
            "artifact_hash": _artifact_hash(row.get("result")),
            **dict(extra or {}),
        }

    def execute_action(
        self,
        principal: Principal,
        mission_id: str,
        action: str,
        *,
        payload: Mapping[str, Any] | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        """Run a consequential action — ONLY with a valid approval.

        Never bypasses the approval flow: the exact action payload must have
        an approved, unexpired, unrevoked ``v4_approvals`` row. On success
        the action is recorded on the mission result and a domain event is
        emitted.
        """
        if action not in CONSEQUENTIAL_ACTIONS:
            raise ValueError(
                f"unknown consequential action {action!r}; "
                f"expected one of {sorted(CONSEQUENTIAL_ACTIONS)}")
        row = self._get_visible(principal, mission_id)
        if row.get("status") not in {"evidence_ready", "completed"}:
            raise InvalidTransition(
                f"mission must be evidence_ready/completed to {action}; "
                f"current status {row.get('status')!r}")
        action_payload = self._action_payload(row, action, payload)

        # --- approval gate: hard requirement, no bypass ---------------------
        try:
            grant = self._approvals.validate_for_execution(
                principal,
                action_type=ACTION_TYPES[action],
                action_payload=action_payload,
                tenant_id=principal.tenant_id,
            )
        except Exception as exc:  # ApprovalStateError or db error
            # Surface a pending request id when one exists for UX.
            pending = self._find_pending_action_approval(
                principal, mission_id, action, action_payload)
            raise ApprovalRequiredError(
                action, approval_id=(pending or {}).get("id"),
                detail=str(exc)[:300]) from exc

        # Record the executed action on the mission (additive, auditable).
        result = dict(row.get("result") or {})
        actions = list(result.get("executed_actions") or [])
        actions.append({
            "action": action,
            "approval_id": grant.get("id"),
            "action_payload_hash": grant.get("action_payload_hash"),
            "decided_by": grant.get("decided_by"),
            "executed_by": principal.user_id,
            "payload": action_payload,
        })
        result["executed_actions"] = actions
        self.store.update_mission(mission_id, result=result,
                                  bump_version=False)
        self._emit(principal, f"v5.research_action.executed", mission_id,
                   {"action": action, "approval_id": grant.get("id"),
                    "action_payload_hash": grant.get("action_payload_hash")})
        return {"mission_id": mission_id, "action": action,
                "approval_id": grant.get("id"), "status": "executed"}

    def _find_pending_action_approval(
        self, principal: Principal, mission_id: str, action: str,
        action_payload: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        try:
            page = self._approvals.list(
                principal, mission_id=mission_id,
                action_type=ACTION_TYPES[action], status="pending", limit=10)
        except Exception:  # noqa: BLE001
            return None
        phash = payload_hash(dict(action_payload))
        for item in page.get("items") or []:
            if item.get("action_payload_hash") == phash:
                return item
        return None

    # -- approvals view (read-only passthrough) -----------------------------------------
    def list_approvals(self, principal: Principal, mission_id: str,
                       *, status: str | None = None) -> list[dict[str, Any]]:
        self._get_visible(principal, mission_id)
        page = self._approvals.list(principal, mission_id=mission_id,
                                    status=status, limit=100)
        return page.get("items") or []


def _artifact_hash(result: Mapping[str, Any] | None) -> str:
    """Stable hash of the stored synthesis artifact for approval binding."""
    blob = json.dumps(dict(result or {}), ensure_ascii=False,
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()
