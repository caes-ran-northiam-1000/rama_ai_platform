"""WorkflowEngine — trigger evaluation + bounded action execution.

v1 scope (``10_AUTOMATION_AND_EXTENSIBILITY/WORKFLOWS_SCHEDULES.md``):

- ``tick()`` scans enabled workflows: due ``schedule`` triggers (interval /
  daily / cron-lite via ``model.next_schedule_after``) and ``event``
  triggers (subscribed domain-event types queried through ``v4.events``
  ``EventStore.query`` since a per-workflow cursor, deduped via
  ``v4_workflow_seen_events``). ``webhook``/``manual`` are ingress-driven.
- Actions are *registered tool calls only*: each ``ActionSpec.type`` is
  resolved against an agent ``ToolRegistry`` (``v4.agents.tools``). There is
  no code execution path — an unregistered tool id fails the step.
- Authorization is deny-by-default via ``v4.agents.policy.evaluate_tool_call``
  with a ``ToolGrant`` built from the action's ``permission_scope``.
- Approval gates: when an action sets ``approval: true`` (or the resolved
  tool spec declares ``requires_approval``), the engine first looks for a
  valid ``v4.missions.approvals`` grant bound to the exact action payload;
  if none exists it files an approval request and parks the run in
  ``awaiting_approval``. With no approvals service wired, approval-gated
  actions fail closed.
- Budgets: ``limits.max_actions`` / ``max_runtime_seconds`` / ``max_cost`` /
  ``max_runs``, plus cooperative cancel via ``JobContext``-like objects or
  ``engine.cancel_run(run_id)``.
- Audit: every run/step writes ``v4_workflow_run(s/steps)`` rows and emits
  ``workflow.*`` domain events through an ``EventStore`` when available.

Job contract (registered by the composition layer, NOT here):

- ``"v4.workflow_tick"`` payload ``{}`` -> ``engine.tick()``
- ``"v4.workflow_run"`` payload ``{"workflow_id": "..."}`` -> single run

Handler signature matches ``sydney.jobs_runtime.make_handlers``:
``handler(payload: Mapping, ctx: JobContext | None = None) -> Mapping``.
See :func:`make_handlers`.
"""
from __future__ import annotations

from ...data_paths import store_path
import json
import logging
import re
import time
import uuid
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterable, Mapping

from .model import (
    ActionSpec,
    Trigger,
    WorkflowDefinition,
    WorkflowDefinitionError,
    next_schedule_after,
)
from .service import WorkflowError, WorkflowNotFoundError, WorkflowService

log = logging.getLogger(__name__)

JOB_KIND_TICK = "v4.workflow_tick"
JOB_KIND_RUN = "v4.workflow_run"
JOB_KINDS = (JOB_KIND_TICK, JOB_KIND_RUN)

_DEFAULT_TENANT = "default"
_TEMPLATE_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")


class WorkflowCancelled(Exception):
    """Cooperative cancellation observed between work units."""


class WorkflowRunError(RuntimeError):
    """A workflow run failed (action error, policy denial, budget)."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _resolve_path(context: dict[str, Any], path: str) -> Any:
    node: Any = context
    for part in str(path).split("."):
        if not part:
            continue
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, (list, tuple)) and part.isdigit():
            idx = int(part)
            node = node[idx] if 0 <= idx < len(node) else None
        else:
            return None
    return node


def _render_templates(value: Any, context: dict[str, Any]) -> Any:
    """Substitute ``{{dotted.path}}`` placeholders in strings (bounded)."""
    if isinstance(value, str):
        def _sub(m: re.Match[str]) -> str:
            resolved = _resolve_path(context, m.group(1))
            if resolved is None:
                return ""
            if isinstance(resolved, str):
                return resolved
            import json
            return json.dumps(resolved, default=str)
        return _TEMPLATE_RE.sub(_sub, value)
    if isinstance(value, dict):
        return {k: _render_templates(v, context) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_render_templates(v, context) for v in value]
    return value


def _as_tool_registry(tools: Any):
    """Accept ToolRegistry | dict[str, callable] | None -> ToolRegistry|None."""
    if tools is None or tools is False:
        return None
    try:
        from ..agents.tools import ToolRegistry, ToolSpec  # noqa: F401
    except Exception:  # noqa: BLE001 - agents package optional
        if isinstance(tools, dict):
            return tools
        return tools
    if isinstance(tools, ToolRegistry):
        return tools
    if isinstance(tools, dict):
        reg = ToolRegistry()
        for tool_id, handler in tools.items():
            if isinstance(handler, ToolSpec):
                reg.register(handler)
            else:
                reg.register_callable(str(tool_id), handler)
        return reg
    if isinstance(tools, (list, tuple)):
        reg = ToolRegistry()
        for spec in tools:
            if isinstance(spec, ToolSpec):
                reg.register(spec)
            elif isinstance(spec, dict) and spec.get("tool_id"):
                reg.register_callable(spec["tool_id"], spec["handler"],
                                      **{k: v for k, v in spec.items()
                                         if k not in ("tool_id", "handler")})
        return reg
    return tools  # duck-typed registry with .get()/.require()


def _registry_get(reg: Any, tool_id: str) -> Any:
    if reg is None:
        return None
    if isinstance(reg, dict):
        spec = reg.get(tool_id)
        if spec is None:
            return None
        if hasattr(spec, "handler"):
            return spec
        return _DictToolSpec(tool_id, spec)
    get = getattr(reg, "get", None) or getattr(reg, "require", None)
    if get is None:
        return None
    try:
        return get(tool_id)
    except Exception:  # noqa: BLE001 - deny-by-default
        return None


class _DictToolSpec:
    """Minimal ToolSpec stand-in for dict-based registries."""

    def __init__(self, tool_id: str, handler: Callable):
        self.tool_id = tool_id
        self.handler = handler
        self.scopes = frozenset()
        self.side_effecting = False
        self.requires_approval = False
        self.description = ""

    def grant(self):  # pragma: no cover - convenience parity
        try:
            from ..agents.policy import ToolGrant
            return ToolGrant(tool_id=self.tool_id, scopes=self.scopes,
                             side_effecting=self.side_effecting,
                             requires_approval=self.requires_approval)
        except Exception:  # noqa: BLE001
            return None


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------

class WorkflowEngine:
    """Evaluates triggers and executes workflow actions.

    Parameters
    ----------
    service:
        ``WorkflowService`` instance, sqlite path, or live connection.
    tools:
        ``ToolRegistry`` (or dict/list of callables) — actions resolve
        against it. ``None`` builds ``agents.tools.builtin_registry()`` when
        the agents package imports; ``False`` disables tools entirely.
    approvals:
        ``v4.missions.approvals.ApprovalService`` (or any object exposing
        ``find_valid``/``create``). ``None`` -> approval-gated actions fail.
    events:
        ``v4.events.EventStore`` (or object with ``.query``/``.append``) used
        for event-trigger polling and audit emission. ``None`` -> derived
        from the service db path when possible.
    emit:
        Optional ``callable(event_type: str, payload: dict)`` audit sink;
        overrides the EventStore-backed default.
    services:
        Extra service bag handed to tools via ``ToolContext.services``.
    clock / sleep:
        Injectable time sources (tests).
    """

    def __init__(self, service: WorkflowService | str | Path | Any = None, *,
                 tools: Any = None,
                 approvals: Any = None,
                 events: Any = None,
                 emit: Callable[[str, dict[str, Any]], Any] | None = None,
                 services: dict[str, Any] | None = None,
                 clock: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] | None = None,
                 default_tenant: str = _DEFAULT_TENANT):
        if service is None:
            from ...data_paths import canonical_data_root
            service = store_path(canonical_data_root(), "v4", "v4_automation.sqlite3")
        if isinstance(service, WorkflowService):
            self.service = service
        else:
            self.service = WorkflowService(service)
        self._owns_service = not isinstance(service, WorkflowService)

        self.tools = _as_tool_registry(tools)
        if self.tools is None and tools is not False:
            try:
                from ..agents.tools import builtin_registry
                self.tools = builtin_registry()
            except Exception:  # noqa: BLE001
                self.tools = None

        self.approvals = approvals
        self.services = dict(services or {})
        self._clock = clock or _utcnow
        self._sleep = sleep or time.sleep
        self.default_tenant = default_tenant
        self._cancelled: set[str] = set()
        self._cancel_lock = __import__("threading").Lock()

        self._events = events if events is not None else self._default_events()
        self._emit_override = emit

    # -- wiring ---------------------------------------------------------------

    def _default_events(self) -> Any:
        """Best-effort EventStore over the same sqlite file (or None)."""
        try:
            from ..events import EventStore
        except Exception:  # noqa: BLE001
            return None
        try:
            path = self.service.db_path
            if path is not None:
                return EventStore.for_path(path)
            return EventStore.for_connection(self.service.conn)
        except Exception:  # noqa: BLE001
            return None

    def close(self) -> None:
        if self._owns_service:
            self.service.close()

    def __enter__(self) -> WorkflowEngine:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- audit -----------------------------------------------------------------

    def _audit(self, event_type: str, *, workflow_id: str,
               run_id: str | None = None, tenant_id: str = _DEFAULT_TENANT,
               payload: dict[str, Any] | None = None) -> None:
        """Emit a ``workflow.*`` domain event; never raises."""
        try:
            if self._emit_override is not None:
                self._emit_override(event_type, dict(payload or {}))
                return
            store = self._events
            if store is None:
                return
            append = getattr(store, "append", None)
            if append is None:
                return
            append({
                "event_type": event_type,
                "event_version": 1,
                "actor": {"kind": "service", "service": "v4.automation",
                          "tenant_id": tenant_id},
                "object_type": "workflow",
                "object_id": workflow_id,
                "correlation_id": run_id or uuid.uuid4().hex,
                "payload": dict(payload or {}),
            })
        except Exception:  # noqa: BLE001 - audit must never break runs
            log.debug("workflow audit emit failed", exc_info=True)

    # -- cancel ----------------------------------------------------------------

    def cancel_run(self, run_id: str) -> None:
        with self._cancel_lock:
            self._cancelled.add(run_id)
        run = self.service.get_run(run_id)
        if run is not None and run.get("status") in ("running", "pending",
                                                     "awaiting_approval"):
            self.service.finish_run(run_id, status="cancelled",
                                    error="cancelled via engine.cancel_run")
            self._audit("workflow.run.cancelled",
                        workflow_id=str(run.get("workflow_id")),
                        run_id=run_id,
                        tenant_id=str(run.get("tenant_id") or self.default_tenant))

    def _check_cancel(self, run_id: str, ctx: Any = None) -> None:
        if ctx is not None:
            is_cancelled = getattr(ctx, "is_cancelled", None)
            if callable(is_cancelled) and is_cancelled():
                raise WorkflowCancelled("job context cancelled")
            raise_if = getattr(ctx, "raise_if_cancelled", None)
            if callable(raise_if):
                try:
                    raise_if()
                except Exception as exc:  # noqa: BLE001 - JobCancelled etc.
                    raise WorkflowCancelled(str(exc)) from exc
        with self._cancel_lock:
            if run_id in self._cancelled:
                raise WorkflowCancelled("run cancelled")

    # -- trigger context ---------------------------------------------------------

    def _build_context(self, definition: WorkflowDefinition, *,
                       trigger_type: str, trigger_ref: str | None,
                       event: Mapping[str, Any] | None,
                       payload: Mapping[str, Any] | None,
                       run_id: str) -> dict[str, Any]:
        return {
            "workflow": {"workflow_id": definition.workflow_id,
                         "version": definition.version,
                         "name": definition.name},
            "trigger": {"type": trigger_type, "ref": trigger_ref},
            "event": dict(event) if event is not None else None,
            "payload": dict(payload or {}),
            "run_id": run_id,
            "now": self._clock().isoformat(),
        }

    # -- conditions ---------------------------------------------------------------

    def _conditions_pass(self, definition: WorkflowDefinition,
                         context: dict[str, Any]) -> tuple[bool, str | None]:
        return definition.conditions_pass(context)

    # -- actions ------------------------------------------------------------------

    def _tool_context(self, run_id: str, workflow_id: str,
                      scopes: Iterable[str]) -> Any:
        try:
            from ..agents.tools import ToolContext
            return ToolContext(
                run_id=run_id,
                agent_id=f"workflow:{workflow_id}",
                scopes=frozenset(scopes),
                services=self.services,
            )
        except Exception:  # noqa: BLE001 - agents package optional
            return {"run_id": run_id, "agent_id": f"workflow:{workflow_id}",
                    "scopes": frozenset(scopes), "services": self.services}

    def _policy_check(self, action: ActionSpec, spec: Any,
                      arguments: dict[str, Any],
                      approval: dict[str, Any] | None = None
                      ) -> tuple[bool, str, str]:
        """Returns (allowed, reason, decision_label). Deny-by-default.

        ``approval`` is a validated ``v4_approvals`` row (from
        ``ApprovalService.find_valid``); when present a payload-bound
        ``ApprovalToken`` is synthesized per checked scope so
        ``evaluate_tool_call`` sees the same assurance the missions path
        produces.
        """
        try:
            from ..agents.policy import ToolGrant, evaluate_tool_call
        except Exception:  # noqa: BLE001 - no agents package -> allow only
            # when the registry itself resolved the tool (registry IS the
            # permission boundary in that degraded mode).
            return True, "no policy module; registry-resolved", "registry_only"

        # AGT-002: action.permission_scope may only NARROW the tool's
        # server-declared scopes — never expand them. Effective grant is
        # the intersection; a workflow cannot grant itself scopes the
        # registered tool spec does not declare.
        spec_scopes = frozenset(getattr(spec, "scopes", ()) or ())
        claimed = frozenset(action.permission_scope or ())
        grant_scopes = (claimed & spec_scopes) if claimed else spec_scopes
        grant = ToolGrant(
            tool_id=action.type,
            scopes=grant_scopes,
            side_effecting=bool(getattr(spec, "side_effecting", False)),
            requires_approval=(bool(getattr(spec, "requires_approval", False))
                               or bool(action.approval)),
        )
        # every effective permission scope must individually authorize
        scopes_to_check = sorted(grant_scopes) or [""]
        for scope in scopes_to_check:
            tokens = None
            if approval is not None:
                try:
                    from ..agents.policy import ApprovalToken
                    tokens = (ApprovalToken.issue(
                        token_id=str(approval.get("id")
                                     or approval.get("approval_id")
                                     or "approval"),
                        tool_id=action.type,
                        scope=scope,
                        payload=arguments,
                        granted_by=approval.get("decided_by"),
                    ),)
                except Exception:  # noqa: BLE001
                    tokens = None
            decision = evaluate_tool_call(
                requested_tool=action.type,
                requested_scope=scope,
                grants=(grant,),
                approval_tokens=tokens,
                payload=arguments,
            )
            if not decision.allowed:
                return False, decision.reason, "denied"
        needs_approval = bool(action.approval) or (
            grant.side_effecting and grant.requires_approval)
        return True, ("approval_required" if needs_approval else "granted"), \
            "approval_required" if needs_approval else "granted"

    # -- approvals ---------------------------------------------------------------

    def _approval_action_type(self, action: ActionSpec) -> str:
        return f"workflow.action:{action.type}"

    def _approval_payload(self, definition: WorkflowDefinition,
                          action: ActionSpec, arguments: dict[str, Any],
                          context: dict[str, Any]) -> dict[str, Any]:
        """Deterministic payload approvals bind to (no run_id — reusable)."""
        return {
            "workflow_id": definition.workflow_id,
            "action_type": action.type,
            "arguments": arguments,
        }

    def _find_approval(self, tenant_id: str, action_type: str,
                       payload: dict[str, Any]) -> dict[str, Any] | None:
        svc = self.approvals
        if svc is None:
            return None
        find = getattr(svc, "find_valid", None)
        if callable(find):
            try:
                return find(tenant_id=tenant_id, action_type=action_type,
                            action_payload=payload)
            except TypeError:
                try:
                    return find(tenant_id, action_type, payload)
                except Exception:  # noqa: BLE001
                    return None
            except Exception:  # noqa: BLE001
                return None
        # duck-typed callable
        if callable(svc):
            try:
                return svc(tenant_id=tenant_id, action_type=action_type,
                           action_payload=payload)
            except Exception:  # noqa: BLE001
                return None
        return None

    def _request_approval(self, tenant_id: str, definition: WorkflowDefinition,
                          action: ActionSpec, arguments: dict[str, Any],
                          context: dict[str, Any], run_id: str) -> str | None:
        """File an approval request; returns approval_id or None."""
        svc = self.approvals
        payload = self._approval_payload(definition, action, arguments, context)
        try:
            if hasattr(svc, "create"):
                from ..missions._common import Principal  # type: ignore
                principal = Principal(tenant_id=tenant_id,
                                      user_id="workflow-engine")
                record = svc.create(
                    principal,
                    action_type=self._approval_action_type(action),
                    action_payload=payload,
                    purpose=(f"workflow {definition.workflow_id} action "
                             f"{action.type}"),
                    consequence=("executes a registered tool call; "
                                 "side effects depend on the tool"),
                    data_scope={"permission_scope": list(action.permission_scope)},
                    permissions=list(action.permission_scope),
                    reversible=False,
                    evidence={"run_id": run_id,
                              "workflow_id": definition.workflow_id},
                )
                return str(record.get("id") or record.get("approval_id"))
            request = getattr(svc, "request", None) or getattr(svc, "open", None)
            if callable(request):
                record = request(
                    tenant_id=tenant_id,
                    action_type=self._approval_action_type(action),
                    action_payload=payload,
                    purpose=f"workflow {definition.workflow_id} action {action.type}",
                )
                if isinstance(record, dict):
                    return str(record.get("id") or record.get("approval_id"))
                return str(record)
        except Exception as exc:  # noqa: BLE001
            log.warning("workflow approval request failed: %s", exc)
        return None

    # -- run execution -------------------------------------------------------------

    def run_workflow(self, workflow_id: str, *,
                     trigger_type: str = "manual",
                     trigger_ref: str | None = None,
                     event: Mapping[str, Any] | None = None,
                     payload: Mapping[str, Any] | None = None,
                     tenant_id: str | None = None,
                     ctx: Any = None,
                     force: bool = False) -> dict[str, Any]:
        """Execute one workflow run (all retry attempts included).

        Returns the final run record dict. ``awaiting_approval`` is a
        non-terminal park state: the run row stays open until a later
        ``resume_run``/``run_workflow`` re-check finds the approval.
        """
        tenant = tenant_id or self.default_tenant
        row = self.service.conn.execute(
            "SELECT * FROM v4_workflows WHERE workflow_id=? AND tenant_id=?",
            (workflow_id, tenant)).fetchone()
        if row is None:
            # fall back to any tenant (single-tenant deployments)
            row = self.service.conn.execute(
                "SELECT * FROM v4_workflows WHERE workflow_id=?",
                (workflow_id,)).fetchone()
            if row is None:
                raise WorkflowNotFoundError(
                    f"workflow {workflow_id!r} not found")
            tenant = str(row["tenant_id"])
        definition = WorkflowDefinition.from_dict(json.loads(row["definition_json"]))

        if not definition.enabled and not force:
            return {"run_id": None, "workflow_id": workflow_id,
                    "status": "skipped", "reason": "workflow disabled"}

        # lifetime run cap
        if definition.limits.max_runs is not None:
            if self.service.count_runs(workflow_id) >= definition.limits.max_runs:
                self._audit("workflow.run.skipped",
                            workflow_id=workflow_id, tenant_id=tenant,
                            payload={"reason": "max_runs reached"})
                return {"run_id": None, "workflow_id": workflow_id,
                        "status": "skipped", "reason": "max_runs reached"}

        max_attempts = definition.retry.max_attempts
        backoff = definition.retry.backoff_seconds
        last_run: dict[str, Any] | None = None

        for attempt in range(1, max_attempts + 1):
            run = self.service.begin_run(
                workflow_id=workflow_id, tenant_id=tenant,
                trigger_type=trigger_type, trigger_ref=trigger_ref,
                inputs={"payload": dict(payload or {}),
                        "event_id": (event or {}).get("event_id")
                        if isinstance(event, Mapping) else None},
                attempt=attempt)
            run_id = str(run["run_id"])
            self._audit("workflow.run.started",
                        workflow_id=workflow_id, run_id=run_id,
                        tenant_id=tenant,
                        payload={"trigger_type": trigger_type,
                                 "trigger_ref": trigger_ref,
                                 "attempt": attempt})
            try:
                last_run = self._execute_run(
                    definition, run, tenant_id=tenant,
                    trigger_type=trigger_type, trigger_ref=trigger_ref,
                    event=event, payload=payload, ctx=ctx)
                status = last_run.get("status")
                if status == "awaiting_approval":
                    return last_run  # parked; no retry while awaiting human
                if status == "failed" and attempt < max_attempts:
                    if backoff > 0:
                        self._sleep(min(backoff * attempt, 300))
                    continue
                return last_run
            except WorkflowCancelled as exc:
                self.service.finish_run(run_id, status="cancelled",
                                        error=str(exc))
                self._audit("workflow.run.cancelled",
                            workflow_id=workflow_id, run_id=run_id,
                            tenant_id=tenant, payload={"error": str(exc)})
                return self.service.get_run(run_id)
            except Exception as exc:  # noqa: BLE001
                last_run = self.service.get_run(run_id)
                log.warning("workflow %s run %s attempt %d failed: %s",
                            workflow_id, run_id, attempt, exc)
                if attempt < max_attempts and backoff > 0:
                    self._sleep(min(backoff * attempt, 300))
                    continue
                # final failure recorded inside _execute_run when possible;
                # ensure a terminal row exists
                if last_run is not None and last_run.get("status") == "running":
                    last_run = self.service.finish_run(
                        run_id, status="failed", error=str(exc)[:2000])
                self._audit("workflow.run.failed",
                            workflow_id=workflow_id, run_id=run_id,
                            tenant_id=tenant,
                            payload={"error": str(exc)[:500],
                                     "attempt": attempt})
                self._notify_failure(definition, last_run, str(exc))
                return last_run or {"run_id": run_id, "status": "failed",
                                    "error": str(exc)}
        return last_run or {"run_id": None, "workflow_id": workflow_id,
                            "status": "failed", "error": "no attempts"}

    def _execute_run(self, definition: WorkflowDefinition,
                     run: dict[str, Any], *, tenant_id: str,
                     trigger_type: str, trigger_ref: str | None,
                     event: Mapping[str, Any] | None,
                     payload: Mapping[str, Any] | None,
                     ctx: Any) -> dict[str, Any]:
        run_id = str(run["run_id"])
        context = self._build_context(
            definition, trigger_type=trigger_type, trigger_ref=trigger_ref,
            event=event, payload=payload, run_id=run_id)

        ok, failed_cond = self._conditions_pass(definition, context)
        if not ok:
            finished = self.service.finish_run(
                run_id, status="skipped",
                condition_failed=failed_cond,
                outputs={"condition_failed": failed_cond})
            self._audit("workflow.run.skipped",
                        workflow_id=definition.workflow_id, run_id=run_id,
                        tenant_id=tenant_id,
                        payload={"condition_failed": failed_cond})
            return finished

        steps: list[dict[str, Any]] = []
        outputs: dict[str, Any] = {}
        total_cost = 0.0
        actions_executed = 0
        deadline = self._clock().timestamp() + definition.limits.max_runtime_seconds
        run_error: str | None = None
        awaiting: dict[str, Any] | None = None

        for seq, action in enumerate(definition.actions):
            self._check_cancel(run_id, ctx)
            if self._clock().timestamp() > deadline:
                run_error = "max_runtime_seconds exceeded"
                break
            if actions_executed >= definition.limits.max_actions:
                run_error = "max_actions exceeded"
                break
            if definition.limits.max_cost is not None \
                    and total_cost >= definition.limits.max_cost:
                run_error = "max_cost exceeded"
                break

            step = self._execute_action(
                definition, action, seq, run_id=run_id, tenant_id=tenant_id,
                context=context, deadline=deadline, ctx=ctx)
            steps.append(step)
            self.service.add_step(
                run_id, seq=seq, action_type=action.type,
                status=step["status"], approval_id=step.get("approval_id"),
                policy_decision=step.get("policy_decision"),
                result=step.get("result"), error=step.get("error"),
                duration_ms=step.get("duration_ms"))
            total_cost += float(step.get("cost") or 0.0)

            if step["status"] == "awaiting_approval":
                awaiting = step
                break
            actions_executed += 1
            if step["status"] == "failed":
                outputs[f"action_{seq}_error"] = step.get("error")
                if definition.failure_policy == "continue":
                    continue
                run_error = f"action {seq} ({action.type}) failed: {step.get('error')}"
                break
            if step["status"] == "denied":
                outputs[f"action_{seq}_denied"] = step.get("error")
                if definition.failure_policy == "continue":
                    continue
                run_error = f"action {seq} ({action.type}) denied: {step.get('error')}"
                break
            if step.get("result") is not None:
                outputs[f"action_{seq}"] = step["result"]

        if awaiting is not None:
            finished = self.service.finish_run(
                run_id, status="awaiting_approval",
                outputs=outputs, cost=total_cost, steps=steps,
                error=f"awaiting approval {awaiting.get('approval_id')}")
            self._audit("workflow.run.awaiting_approval",
                        workflow_id=definition.workflow_id, run_id=run_id,
                        tenant_id=tenant_id,
                        payload={"approval_id": awaiting.get("approval_id"),
                                 "action": awaiting.get("action_type")})
            return finished

        if run_error:
            finished = self.service.finish_run(
                run_id, status="failed", error=run_error[:2000],
                outputs=outputs, cost=total_cost, steps=steps)
            self._audit("workflow.run.failed",
                        workflow_id=definition.workflow_id, run_id=run_id,
                        tenant_id=tenant_id,
                        payload={"error": run_error[:500]})
            if definition.failure_policy == "stop_and_notify":
                self._notify_failure(definition, finished, run_error)
            return finished

        finished = self.service.finish_run(
            run_id, status="succeeded", outputs=outputs,
            cost=total_cost, steps=steps)
        self._audit("workflow.run.succeeded",
                    workflow_id=definition.workflow_id, run_id=run_id,
                    tenant_id=tenant_id,
                    payload={"actions": len(steps), "cost": total_cost})
        self.service.mark_run_at(definition.workflow_id,
                                 self._clock().isoformat())
        return finished

    def _execute_action(self, definition: WorkflowDefinition,
                        action: ActionSpec, seq: int, *,
                        run_id: str, tenant_id: str,
                        context: dict[str, Any], deadline: float,
                        ctx: Any) -> dict[str, Any]:
        started = time.monotonic()
        spec = _registry_get(self.tools, action.type)
        base = {"seq": seq, "action_type": action.type, "status": "failed"}
        if spec is None:
            return {**base, "error": f"tool not registered: {action.type}",
                    "duration_ms": _ms(started)}

        arguments = _render_templates(dict(action.input), context)

        # approval gate FIRST: an approval-required action must find a valid
        # v4_approvals grant (or file a request and park) before policy runs.
        needs_approval = bool(action.approval) or bool(
            getattr(spec, "requires_approval", False))
        approval_record: dict[str, Any] | None = None
        approval_id = None
        if needs_approval:
            payload = self._approval_payload(definition, action,
                                             arguments, context)
            found = self._find_approval(
                tenant_id, self._approval_action_type(action), payload)
            if found is None:
                if self.approvals is None:
                    # fail closed: no approval inbox wired -> cannot gate
                    return {**base, "status": "failed",
                            "error": (f"action {action.type} requires "
                                      "approval but no approvals service "
                                      "is configured"),
                            "duration_ms": _ms(started)}
                approval_id = self._request_approval(
                    tenant_id, definition, action, arguments, context, run_id)
                if approval_id is None:
                    return {**base, "status": "failed",
                            "error": (f"action {action.type} requires "
                                      "approval but the request could not "
                                      "be filed"),
                            "duration_ms": _ms(started)}
                return {**base, "status": "awaiting_approval",
                        "approval_id": approval_id,
                        "error": "approval required; request filed",
                        "duration_ms": _ms(started)}
            approval_record = found
            approval_id = str(found.get("id") or found.get("approval_id"))

        # policy: deny-by-default (sees the approval token when gated)
        allowed, reason, decision = self._policy_check(
            action, spec, arguments, approval=approval_record)
        base["policy_decision"] = decision
        if not allowed:
            return {**base, "status": "denied", "error": reason,
                    "approval_id": approval_id,
                    "duration_ms": _ms(started)}

        # invoke the registered callable — never arbitrary code
        handler = getattr(spec, "handler", spec)
        if not callable(handler):
            return {**base, "status": "failed",
                    "error": f"tool {action.type} has no callable handler",
                    "duration_ms": _ms(started)}
        try:
            tool_ctx = self._tool_context(
                run_id, definition.workflow_id, action.permission_scope)
            result = handler(arguments, tool_ctx)
        except Exception as exc:  # noqa: BLE001 - per-action isolation
            return {**base, "status": "failed", "error": str(exc)[:1000],
                    "approval_id": approval_id,
                    "duration_ms": _ms(started)}

        cost = 0.0
        if isinstance(result, Mapping):
            try:
                cost = float(result.get("cost") or 0.0)
            except (TypeError, ValueError):
                cost = 0.0
        return {**base, "status": "succeeded", "result": result,
                "approval_id": approval_id, "cost": cost,
                "duration_ms": _ms(started)}

    def _notify_failure(self, definition: WorkflowDefinition,
                        run: dict[str, Any] | None, error: str) -> None:
        """Best-effort failure notification via audit event + notifier."""
        notifier = self.services.get("notifier")
        if callable(notifier):
            try:
                notifier({
                    "workflow_id": definition.workflow_id,
                    "run_id": (run or {}).get("run_id"),
                    "status": (run or {}).get("status"),
                    "error": error,
                })
            except Exception:  # noqa: BLE001
                log.debug("workflow notifier failed", exc_info=True)

    # -- resume parked runs ---------------------------------------------------------

    def resume_run(self, run_id: str, *, tenant_id: str | None = None,
                   ctx: Any = None) -> dict[str, Any] | None:
        """Inspect a run parked in ``awaiting_approval``.

        v1 semantics: approvals bind to the *deterministic* action payload
        (workflow_id + tool + rendered arguments — no run id), so once a
        human approves via ``v4.missions.approvals``, the next
        ``run_workflow``/scheduled run passes the gate. This method reports
        the parked run + pending approval ids; it does not re-execute.
        """
        run = self.service.get_run(run_id)
        if run is None:
            return None
        steps = self.service.list_steps(run_id)
        pending = [s.get("approval_id") for s in steps
                   if s.get("status") == "awaiting_approval"
                   and s.get("approval_id")]
        return {"run": run, "steps": steps, "pending_approvals": pending,
                "note": "approve via v4.missions.approvals, then re-run "
                        "the workflow to proceed past the gate"}

    # -- tick ------------------------------------------------------------------------

    def tick(self, *, ctx: Any = None, now: datetime | None = None) -> dict[str, Any]:
        """One scheduler pass: due schedules + subscribed event types.

        Returns a summary ``{due, started, skipped, errors, event_matches}``.
        """
        now = now or self._clock()
        summary = {"due": 0, "started": [], "skipped": [], "errors": [],
                   "event_matches": 0, "cancelled": False}

        # 1) schedule triggers ----------------------------------------------------
        # Iterate enabled workflows in Python (no json_extract dependency) so
        # NULL next_run_at cursors self-initialize instead of never firing.
        for row in self.service.list(enabled=True):
            if ctx is not None:
                try:
                    ctx.raise_if_cancelled()
                except Exception as exc:  # noqa: BLE001
                    summary["cancelled"] = True
                    summary["errors"].append(f"tick cancelled: {exc}")
                    break
            wf_id = str(row["workflow_id"])
            try:
                definition = self._definition_from_dict(row.get("definition"))
                if definition.trigger.kind != "schedule":
                    continue
                due_at = _parse_ts(row.get("next_run_at"))
                if due_at is None:
                    # first sighting: initialize cursor, don't fire yet
                    nxt = next_schedule_after(definition.trigger, now)
                    self.service.claim_schedule(
                        wf_id, next_run_at=nxt.isoformat() if nxt else None)
                    continue
                if due_at > now:
                    continue
                summary["due"] += 1
                # advance cursor BEFORE running (crash-safe)
                nxt = next_schedule_after(definition.trigger, now)
                self.service.claim_schedule(
                    wf_id, next_run_at=nxt.isoformat() if nxt else None)
                if nxt is None:
                    summary["skipped"].append({"workflow_id": wf_id,
                                               "reason": "no next occurrence"})
                    continue
                run = self.run_workflow(
                    wf_id, trigger_type="schedule",
                    trigger_ref=f"schedule:{definition.trigger.schedule_kind}",
                    tenant_id=str(row["tenant_id"]), ctx=ctx)
                if run.get("run_id"):
                    summary["started"].append(run["run_id"])
                else:
                    summary["skipped"].append(
                        {"workflow_id": wf_id,
                         "reason": run.get("reason") or run.get("status")})
            except Exception as exc:  # noqa: BLE001 - per-workflow isolation
                log.warning("schedule tick failed for %s: %s", wf_id, exc)
                summary["errors"].append(f"{wf_id}: {exc}")

        # 2) event triggers ---------------------------------------------------------
        if ctx is not None:
            try:
                ctx.raise_if_cancelled()
            except Exception as exc:  # noqa: BLE001
                summary["cancelled"] = True
                summary["errors"].append(f"tick cancelled: {exc}")
                return summary
        poll = self._poll_event_triggers(now, ctx=ctx)
        # merge (don't overwrite) — schedule pass already populated these
        summary["event_matches"] += poll.get("event_matches", 0)
        summary["started"].extend(poll.get("started") or [])
        summary["errors"].extend(poll.get("errors") or [])
        if poll.get("cancelled"):
            summary["cancelled"] = True
        return summary

    def _poll_event_triggers(self, now: datetime,
                             *, ctx: Any) -> dict[str, Any]:
        out = {"event_matches": 0, "started": [], "errors": []}
        store = self._events
        query = getattr(store, "query", None) if store is not None else None
        if query is None:
            return out
        try:
            rows = self.service.list(enabled=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("workflow list failed: %s", exc)
            return out
        for row in rows:
            wf_id = str(row["workflow_id"])
            try:
                definition = self._definition_from_dict(row.get("definition"))
                trig: Trigger = definition.trigger
                if trig.kind != "event" or not trig.event_type:
                    continue
                state = self.service.get_state(wf_id)
                cursor = state.get("event_cursor")
                events = query(event_type=trig.event_type,
                               since=cursor, limit=100, ascending=True) or []
                new_cursor = cursor
                for event in events:
                    event_id = str(event.get("event_id") or "")
                    occurred = str(event.get("occurred_at") or "")
                    if not event_id:
                        continue
                    if self.service.seen_event(wf_id, event_id):
                        new_cursor = occurred or new_cursor
                        continue
                    # claim dedup slot before running (at-most-once per event)
                    self.service.mark_event_seen(wf_id, event_id)
                    summary_run = self.run_workflow(
                        wf_id, trigger_type="event", trigger_ref=event_id,
                        event=event,
                        tenant_id=str(row["tenant_id"]), ctx=ctx)
                    self.service.mark_event_seen(
                        wf_id, event_id, run_id=summary_run.get("run_id"))
                    out["event_matches"] += 1
                    if summary_run.get("run_id"):
                        out["started"].append(summary_run["run_id"])
                    if occurred and (new_cursor is None
                                     or occurred > str(new_cursor)):
                        new_cursor = occurred
                if new_cursor != cursor:
                    state["event_cursor"] = new_cursor
                    self.service.set_state(wf_id, state)
            except Exception as exc:  # noqa: BLE001
                log.warning("event trigger failed for %s: %s", wf_id, exc)
                out["errors"].append(f"{wf_id}: {exc}")
        return out

    # -- direct ingress --------------------------------------------------------------

    def handle_event(self, event: Mapping[str, Any], *,
                     ctx: Any = None) -> list[dict[str, Any]]:
        """Push-style event dispatch: run every enabled workflow subscribed
        to ``event['event_type']`` (deduped). Returns run records."""
        event_type = str((event or {}).get("event_type") or "")
        if not event_type:
            return []
        runs: list[dict[str, Any]] = []
        for row in self.service.list(enabled=True):
            try:
                raw_def = row.get("definition")
                if raw_def is None:
                    raw_def = json.loads(row.get("definition_json") or "{}")
                definition = WorkflowDefinition.from_dict(raw_def)
            except Exception:  # noqa: BLE001
                continue
            trig = definition.trigger
            if trig.kind != "event" or trig.event_type != event_type:
                continue
            event_id = str(event.get("event_id") or uuid.uuid4().hex)
            if self.service.seen_event(definition.workflow_id, event_id):
                continue
            self.service.mark_event_seen(definition.workflow_id, event_id)
            run = self.run_workflow(
                definition.workflow_id, trigger_type="event",
                trigger_ref=event_id, event=event,
                tenant_id=str(row.get("tenant_id") or self.default_tenant),
                ctx=ctx)
            self.service.mark_event_seen(
                definition.workflow_id, event_id,
                run_id=run.get("run_id"))
            runs.append(run)
        return runs

    def trigger_webhook(self, workflow_id: str, payload: Mapping[str, Any],
                        *, tenant_id: str | None = None,
                        token: str | None = None,
                        ctx: Any = None) -> dict[str, Any]:
        """Webhook placeholder ingress: validates the configured token (when
        set) and runs the workflow with trigger_type='webhook'. The actual
        HTTP route is owned by the composition layer."""
        tenant = tenant_id or self.default_tenant
        definition = self.service.get_definition(tenant, workflow_id)
        if definition.trigger.kind != "webhook":
            raise WorkflowError(
                f"workflow {workflow_id!r} trigger is not webhook")
        expected = definition.trigger.webhook_token
        if expected and token != expected:
            raise WorkflowError("invalid webhook token")
        return self.run_workflow(
            workflow_id, trigger_type="webhook",
            trigger_ref=f"webhook:{workflow_id}", payload=payload,
            tenant_id=tenant, ctx=ctx)

    def trigger_manual(self, workflow_id: str, *,
                       payload: Mapping[str, Any] | None = None,
                       tenant_id: str | None = None,
                       ctx: Any = None,
                       force: bool = True) -> dict[str, Any]:
        return self.run_workflow(
            workflow_id, trigger_type="manual", payload=payload,
            tenant_id=tenant_id, ctx=ctx, force=force)

    # -- internals ---------------------------------------------------------------------

    @staticmethod
    def _definition_from_dict(raw: Any) -> WorkflowDefinition:
        if raw is None:
            raise WorkflowDefinitionError("empty workflow definition")
        if isinstance(raw, str):
            raw = json.loads(raw)
        return WorkflowDefinition.from_dict(raw)


def _ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000.0, 3)


# ---------------------------------------------------------------------------
# job-kind contract (registration owned by the composition layer)
# ---------------------------------------------------------------------------

def _resolve_engine(source: Any, **kwargs: Any) -> WorkflowEngine:
    """Accept WorkflowEngine | WorkflowService | path | app_state-ish."""
    if isinstance(source, WorkflowEngine):
        return source
    if isinstance(source, WorkflowService):
        return WorkflowEngine(service=source, **kwargs)
    # app_state-ish: .data_root or .settings.data_root
    data_root = getattr(source, "data_root", None)
    if data_root is None:
        settings = getattr(source, "settings", None)
        data_root = getattr(settings, "data_root", None)
    if data_root is not None:
        return WorkflowEngine(
            service=store_path(data_root, "v4", "v4_automation.sqlite3"), **kwargs)
    return WorkflowEngine(service=source, **kwargs)


def make_handlers(source: Any = None, **engine_kwargs: Any
                  ) -> dict[str, Callable[..., Mapping[str, Any]]]:
    """Build ``{"v4.workflow_tick": fn, "v4.workflow_run": fn}`` handlers.

    ``source`` may be a ``WorkflowEngine`` (used as-is), a sqlite path /
    connection, a ``WorkflowService``, or an app-state-like object with
    ``data_root``/``settings.data_root`` (state lands in
    ``<data_root>/v4_automation.sqlite3``). Extra ``engine_kwargs`` are
    forwarded to ``WorkflowEngine`` only when an engine is constructed here.

    Handler contract (matches ``sydney.jobs_runtime.make_handlers``)::

        handler(payload: Mapping[str, Any], ctx: JobContext | None = None)
            -> Mapping[str, Any]

    - ``v4.workflow_tick`` payload ``{}`` -> one scheduler pass.
    - ``v4.workflow_run`` payload ``{"workflow_id": "<id>"}``
      (``trigger_type``/``payload``/``tenant_id`` optional) -> single run.
    """
    engine = _resolve_engine(source, **engine_kwargs)

    def workflow_tick(payload: Mapping[str, Any],
                      ctx: Any = None) -> Mapping[str, Any]:
        summary = engine.tick(ctx=ctx)
        return {"kind": JOB_KIND_TICK, **summary}

    def workflow_run(payload: Mapping[str, Any],
                     ctx: Any = None) -> Mapping[str, Any]:
        payload = dict(payload or {})
        workflow_id = str(payload.get("workflow_id") or "").strip()
        if not workflow_id:
            raise ValueError(f"{JOB_KIND_RUN} payload requires 'workflow_id'")
        run = engine.run_workflow(
            workflow_id,
            trigger_type=str(payload.get("trigger_type") or "manual"),
            trigger_ref=payload.get("trigger_ref"),
            payload=(payload.get("payload")
                     if isinstance(payload.get("payload"), Mapping) else None),
            tenant_id=payload.get("tenant_id"),
            ctx=ctx,
            force=bool(payload.get("force", True)))
        return {"kind": JOB_KIND_RUN, "workflow_id": workflow_id, **run}

    return {JOB_KIND_TICK: workflow_tick, JOB_KIND_RUN: workflow_run}


__all__ = [
    "JOB_KIND_RUN",
    "JOB_KIND_TICK",
    "JOB_KINDS",
    "WorkflowCancelled",
    "WorkflowEngine",
    "WorkflowRunError",
    "make_handlers",
]
