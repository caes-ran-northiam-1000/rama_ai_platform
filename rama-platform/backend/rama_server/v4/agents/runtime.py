"""AgentRunner — bounded execution of agent manifests (v4, L0-L2).

Execution protocol (07/AGENT_FRAMEWORK.md), v1 scope:

1. load + validate manifest, check lifecycle state and autonomy level
2. create immutable-ish run record (inputs hash, status, timestamps)
3. execute a *declared* plan or a registered ``executor`` callable — never
   arbitrary code; all tool calls go through ``RunContext.call_tool`` which
   enforces policy (deny-by-default), scope, approval tokens and budgets
   (max steps / tool calls / wall clock / tokens)
4. persist run record to ``v4_agent_runs`` + every policy decision to
   ``v4_agent_policy_decisions``
5. emit domain events (``agent.run.*``, ``agent.tool.*``) via event sink

Autonomy levels (v1):
- L0 — manual trigger only (``trigger="manual"``)
- L1 — requires a server-side approval: ``approval_token``/``approval_id``
  must resolve through ``approval_resolver`` to an approval record bound to
  this run's action payload (agent id + version + tenant + workspace +
  inputs). Arbitrary strings are denied — a token's *presence* is never
  treated as approval (AGT-001).
- L2 — scoped auto-execution within budgets
- L3/L4 — reserved; rejected

Every tool call is executed through :class:`ToolSandbox` (``tool_sandbox``)
under a per-run :class:`IsolationContext` derived from the manifest's
effective scopes — deny-by-default arg sanitization, capability checks,
timeout and result caps (AGT-003).
"""
from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Callable, Iterator

from ... import dbutil
from ._contracts import Actor, DomainEvent, utcnow
from .manifest import (
    RUNNABLE_STATES,
    SANDBOX_RUNNABLE_STATES,
    AgentManifest,
    AgentManifestStore,
    AgentStateError,
)
from .isolation import IsolationContext
from .policy import (
    ApprovalToken,
    PolicyDecision,
    evaluate_tool_call,
    payload_hash,
)
from .tools import ToolContext, ToolRegistry, builtin_registry

TERMINAL_STATUSES = frozenset({
    "completed", "failed", "denied", "budget_exceeded",
    "pending_approval", "cancelled",
})

_RUN_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_agent_runs (
    run_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    agent_version TEXT NOT NULL,
    tenant_id TEXT,
    principal_id TEXT,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    inputs_hash TEXT NOT NULL,
    inputs_json TEXT,
    outputs_json TEXT,
    tools_called TEXT NOT NULL DEFAULT '[]',
    events_json TEXT NOT NULL DEFAULT '[]',
    policy_decisions TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    approval_ref TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms REAL
);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_agent
    ON v4_agent_runs(agent_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_status
    ON v4_agent_runs(status);

CREATE TABLE IF NOT EXISTS v4_agent_policy_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    agent_id TEXT,
    tool_id TEXT,
    scope TEXT,
    decision TEXT NOT NULL,
    reason TEXT,
    approval_token_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_agent_policy_run
    ON v4_agent_policy_decisions(run_id);
"""


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, default=str)


def _inputs_hash(inputs: Any) -> str:
    return hashlib.sha256(_canonical(inputs or {}).encode("utf-8")).hexdigest()


class BudgetExceeded(RuntimeError):
    """Raised inside a run when a budget (steps/tools/time/tokens) is hit."""


class RunDenied(PermissionError):
    """Raised when policy/autonomy denies execution."""


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class AgentRunStore:
    """SQLite store for ``v4_agent_runs`` + ``v4_agent_policy_decisions``."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as c:
            c.executescript(_RUN_SCHEMA)
            dbutil.stamp_schema_version(c, "v4.agents.runtime", 1)
            c.commit()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create_run(self, record: dict[str, Any]) -> None:
        cols = ("run_id", "agent_id", "agent_version", "tenant_id",
                "principal_id", "trigger", "status", "inputs_hash",
                "inputs_json", "outputs_json", "tools_called", "events_json",
                "policy_decisions", "error", "approval_ref",
                "started_at", "finished_at", "duration_ms")
        with self._lock, self._connect() as c:
            c.execute(
                f"INSERT INTO v4_agent_runs ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                tuple(record.get(k) for k in cols),
            )

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock, self._connect() as c:
            c.execute(f"UPDATE v4_agent_runs SET {sets} WHERE run_id=?",
                      (*fields.values(), run_id))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as c:
            row = c.execute("SELECT * FROM v4_agent_runs WHERE run_id=?",
                            (run_id,)).fetchone()
        return dict(row) if row else None

    def record_decision(self, *, run_id: str, agent_id: str, tool_id: str,
                        scope: str, decision: str, reason: str,
                        approval_token_id: str | None = None) -> None:
        with self._lock, self._connect() as c:
            c.execute(
                """INSERT INTO v4_agent_policy_decisions
                   (run_id, agent_id, tool_id, scope, decision, reason,
                    approval_token_id, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (run_id, agent_id, tool_id, scope, decision, reason,
                 approval_token_id, utcnow().isoformat()),
            )

    def decisions_for(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as c:
            rows = c.execute(
                "SELECT * FROM v4_agent_policy_decisions WHERE run_id=? "
                "ORDER BY id", (run_id,)).fetchall()
        return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Run context
# ---------------------------------------------------------------------------

class RunContext:
    """Sandboxed context exposed to plans/executors.

    ``call_tool`` is the ONLY way to invoke tools; it enforces budgets and
    policy on every call.
    """

    def __init__(self, *, runner: AgentRunner, run: AgentRun,
                 manifest: AgentManifest, inputs: dict[str, Any],
                 approval_tokens: tuple[ApprovalToken, ...],
                 tool_ctx: ToolContext):
        self._runner = runner
        self._run = run
        self.manifest = manifest
        self.inputs = inputs
        self.approval_tokens = approval_tokens
        self.tool_ctx = tool_ctx
        self.results: list[dict[str, Any]] = []

    # -- budgets --------------------------------------------------------------
    def check_budget(self, what: str = "step") -> None:
        self._runner._check_budget(self._run, self.manifest, what)

    def report_tokens(self, n: int) -> None:
        self._run.tokens_used += max(0, int(n))
        if self._run.tokens_used > self.manifest.max_tokens:
            raise BudgetExceeded(
                f"token budget exceeded ({self._run.tokens_used} > "
                f"{self.manifest.max_tokens})")

    @property
    def tokens_used(self) -> int:
        return self._run.tokens_used

    # -- events ---------------------------------------------------------------
    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        self._runner._emit(self._run, event_type, payload or {})

    # -- tools ----------------------------------------------------------------
    def call_tool(self, tool_id: str, *, scope: str | None = None,
                  arguments: dict[str, Any] | None = None,
                  args: dict[str, Any] | None = None) -> Any:
        return self._runner._call_tool(
            self._run, self.manifest, tool_id,
            scope=scope, arguments=arguments if arguments is not None else args,
            approval_tokens=self.approval_tokens,
        )


@dataclass
class AgentRun:
    """Mutable in-flight run state (persisted at end)."""
    run_id: str
    agent_id: str
    agent_version: str
    tenant_id: str
    principal_id: str
    trigger: str
    status: str = "running"
    inputs: dict[str, Any] = field(default_factory=dict)
    inputs_hash: str = ""
    outputs: Any = None
    tools_called: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    policy_decisions: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    approval_ref: str | None = None
    approval_info: dict[str, Any] | None = None
    isolation: IsolationContext | None = field(default=None, repr=False)
    tool_sandbox: Any = field(default=None, repr=False)
    tokens_used: int = 0
    steps: int = 0
    services: dict[str, Any] = field(default_factory=dict)
    started_at: str = ""
    finished_at: str = ""
    duration_ms: float = 0.0
    _t0: float = field(default_factory=time.monotonic, repr=False)

    def to_record(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "agent_version": self.agent_version,
            "tenant_id": self.tenant_id,
            "principal_id": self.principal_id,
            "trigger": self.trigger,
            "status": self.status,
            "inputs_hash": self.inputs_hash,
            "inputs_json": _canonical(self.inputs),
            "outputs_json": _canonical(self.outputs) if self.outputs is not None else None,
            "tools_called": _canonical(self.tools_called),
            "events_json": _canonical(self.events),
            "policy_decisions": _canonical(self.policy_decisions),
            "error": self.error,
            "approval_ref": self.approval_ref,
            "approval_info": self.approval_info,
            "started_at": self.started_at,
            "finished_at": self.finished_at or None,
            "duration_ms": self.duration_ms or None,
        }

    def finish(self, status: str, error: str | None = None) -> None:
        self.status = status
        self.error = error
        self.finished_at = utcnow().isoformat()
        self.duration_ms = round((time.monotonic() - self._t0) * 1000, 1)


@dataclass
class AgentRunResult:
    run_id: str
    agent_id: str
    agent_version: str
    status: str
    outputs: Any = None
    tools_called: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    policy_decisions: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    approval: dict[str, Any] | None = None
    duration_ms: float = 0.0
    started_at: str = ""
    finished_at: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "completed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "agent_id": self.agent_id,
            "agent_version": self.agent_version, "status": self.status,
            "outputs": self.outputs, "tools_called": self.tools_called,
            "events": self.events, "policy_decisions": self.policy_decisions,
            "error": self.error, "approval": self.approval,
            "duration_ms": self.duration_ms,
            "started_at": self.started_at, "finished_at": self.finished_at,
        }


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

EventSink = Callable[[DomainEvent], None]
Executor = Callable[[RunContext, dict[str, Any]], Any]
#: ``resolver(ref, action_payload) -> verdict`` — see :meth:`AgentRunner.run`.
ApprovalResolver = Callable[[str, dict[str, Any]], Any]


class AgentRunner:
    """Executes agent manifests under policy + budgets."""

    def __init__(self, *,
                 manifest_store: AgentManifestStore | None = None,
                 run_store: AgentRunStore | None = None,
                 tool_registry: ToolRegistry | None = None,
                 event_sink: EventSink | None = None,
                 tool_sandbox: Any | None = None,
                 approval_resolver: ApprovalResolver | None = None,
                 default_db_path: str | Path | None = None):
        if manifest_store is None and default_db_path is not None:
            manifest_store = AgentManifestStore(default_db_path)
        if run_store is None and default_db_path is not None:
            run_store = AgentRunStore(default_db_path)
        self.manifest_store = manifest_store
        self.run_store = run_store
        self.tools = tool_registry if tool_registry is not None else builtin_registry()
        self.event_sink = event_sink
        # Guard layer applied to EVERY tool invocation (AGT-003). ``None``
        # installs a default in-process ToolSandbox; pass ``False`` only for
        # tests that must exercise raw handler dispatch.
        if tool_sandbox is None:
            from .sandbox import ToolSandbox
            tool_sandbox = ToolSandbox()
        elif tool_sandbox is False:
            tool_sandbox = None
        self.tool_sandbox = tool_sandbox
        # Default server-side approval resolver for L1 runs (AGT-001); a
        # per-run ``approval_resolver`` argument overrides it.
        self.approval_resolver = approval_resolver
        # In-memory manifest fallback when no store is configured.
        self._mem_manifests: dict[tuple[str, str], AgentManifest] = {}

    # -- manifest resolution ---------------------------------------------------
    def register_manifest(self, manifest: AgentManifest) -> AgentManifest:
        manifest.validate()
        if self.manifest_store is not None:
            return self.manifest_store.save(manifest)
        self._mem_manifests[(manifest.agent_id, manifest.version)] = manifest
        return manifest

    def _resolve_manifest(self, manifest: AgentManifest | str | dict[str, Any]) -> AgentManifest:
        if isinstance(manifest, AgentManifest):
            manifest.validate()
            return manifest
        if isinstance(manifest, dict):
            return AgentManifest.from_dict(manifest)
        # string: "agent_id" or "agent_id@version" or yaml/json blob
        key = str(manifest)
        if "@" in key and "\n" not in key and not key.lstrip().startswith(("{", "-")):
            aid, _, ver = key.partition("@")
            m = self._get_stored(aid.strip(), ver.strip() or None)
            if m is None:
                raise KeyError(f"manifest not found: {key}")
            return m
        # try store lookup by id, else parse as yaml/json
        m = self._get_stored(key, None)
        if m is not None:
            return m
        from .manifest import load_manifest
        return load_manifest(key)

    def _get_stored(self, agent_id: str, version: str | None) -> AgentManifest | None:
        if self.manifest_store is not None:
            return self.manifest_store.get(agent_id, version)
        if version:
            return self._mem_manifests.get((agent_id, version))
        candidates = [m for (aid, _), m in self._mem_manifests.items() if aid == agent_id]
        return candidates[-1] if candidates else None

    # -- event emission ---------------------------------------------------------
    def _actor(self, run: AgentRun) -> Actor:
        aid = run.principal_id or run.agent_id
        return Actor(actor_id=aid, actor_type="agent",
                     tenant_id=run.tenant_id or "default")

    def _emit(self, run: AgentRun, event_type: str,
              payload: dict[str, Any]) -> dict[str, Any]:
        event = DomainEvent.create(
            event_type=event_type,
            actor=self._actor(run),
            object_type="agent_run",
            object_id=run.run_id,
            correlation_id=run.run_id,
            payload={"agent_id": run.agent_id, "agent_version": run.agent_version,
                     **payload},
        )
        rec = {
            "event_id": event.event_id,
            "event_type": event.event_type,
            "occurred_at": event.occurred_at.isoformat(),
            "payload": event.payload,
        }
        run.events.append(rec)
        if self.event_sink is not None:
            try:
                self.event_sink(event)
            except Exception:  # noqa: BLE001 - sink must never break a run
                pass
        return rec

    # -- budgets -----------------------------------------------------------------
    def _check_budget(self, run: AgentRun, m: AgentManifest,
                      what: str = "step") -> None:
        elapsed = time.monotonic() - run._t0
        if elapsed > m.max_runtime_seconds:
            raise BudgetExceeded(
                f"wall-clock budget exceeded ({elapsed:.1f}s > "
                f"{m.max_runtime_seconds}s)")
        if what == "tool_call" and len(run.tools_called) >= m.max_tool_calls:
            raise BudgetExceeded(
                f"tool-call budget exceeded ({m.max_tool_calls})")
        if what in ("step", "tool_call") and run.steps >= m.max_steps:
            raise BudgetExceeded(f"step budget exceeded ({m.max_steps})")
        if run.tokens_used > m.max_tokens:
            raise BudgetExceeded(
                f"token budget exceeded ({run.tokens_used} > {m.max_tokens})")

    # -- tool invocation -----------------------------------------------------------
    def _call_tool(self, run: AgentRun, manifest: AgentManifest, tool_id: str, *,
                   scope: str | None, arguments: dict[str, Any] | None,
                   approval_tokens: tuple[ApprovalToken, ...]) -> Any:
        args = dict(arguments or {})
        requested_scope = scope or (sorted(manifest.effective_scopes)[0]
                                    if manifest.effective_scopes else "")
        run.steps += 1
        self._check_budget(run, manifest, "tool_call")

        spec = self.tools.get(tool_id)
        grants = manifest.grants()
        decision = evaluate_tool_call(
            requested_tool=tool_id,
            requested_scope=requested_scope,
            grants=grants,
            approval_tokens=approval_tokens,
            payload=args,
        )
        # Tool's own declared scopes are an additional ceiling.
        if decision.allowed and spec is not None and spec.scopes:
            if requested_scope and requested_scope not in spec.scopes:
                decision = PolicyDecision(
                    False, "Tool does not support the requested scope",
                    tool_id, requested_scope)
        # Approval-required tools named in the manifest but missing the
        # side_effecting flag on the grant still need a token — covered by
        # requires_approval_for elevation in manifest.grants().
        token_id = None
        if decision.allowed:
            for tok in approval_tokens:
                if tok.tool_id == tool_id and (not tok.scope or tok.scope == requested_scope):
                    token_id = tok.token_id
                    break
        dec = {
            "tool_id": tool_id, "scope": requested_scope,
            "decision": "allow" if decision.allowed else "deny",
            "reason": decision.reason,
            "approval_token_id": token_id,
        }
        run.policy_decisions.append(dec)
        if self.run_store is not None:
            try:
                self.run_store.record_decision(
                    run_id=run.run_id, agent_id=run.agent_id,
                    tool_id=tool_id, scope=requested_scope,
                    decision=dec["decision"], reason=decision.reason,
                    approval_token_id=token_id)
            except Exception:  # noqa: BLE001
                pass
        if not decision.allowed:
            self._emit(run, "agent.tool.denied",
                       {"tool_id": tool_id, "scope": requested_scope,
                        "reason": decision.reason})
            raise RunDenied(f"policy denied {tool_id}: {decision.reason}")
        if spec is None:
            raise RunDenied(f"tool not registered: {tool_id}")

        t0 = time.monotonic()
        tool_ctx = ToolContext(
            run_id=run.run_id, agent_id=run.agent_id,
            scopes=frozenset({requested_scope} if requested_scope else manifest.effective_scopes),
            services=self._services(run),
            metadata={"manifest_version": manifest.version,
                      "isolation": run.isolation},
        )
        try:
            # AGT-003: every tool invocation goes through the sandbox guard
            # layer (arg sanitization, capability checks, timeout, result
            # caps) — never the raw handler — whenever a sandbox is
            # configured (default: always).
            if run.tool_sandbox is not None:
                result = run.tool_sandbox.run(
                    tool_id, spec.handler, args,
                    tool_ctx=tool_ctx, scopes=spec.scopes)
            else:
                result = spec.handler(args, tool_ctx)
            if inspect.isawaitable(result):
                raise RunDenied(
                    f"tool {tool_id} returned awaitable; async tools are not "
                    "supported in v1 (register a sync wrapper)")
        except RunDenied:
            raise
        except Exception as exc:  # noqa: BLE001 - tool errors fail the run cleanly
            run.tools_called.append({
                "tool_id": tool_id, "scope": requested_scope,
                "arguments_hash": payload_hash(args), "ok": False,
                "error": str(exc),
                "duration_ms": round((time.monotonic() - t0) * 1000, 1),
            })
            raise
        run.tools_called.append({
            "tool_id": tool_id, "scope": requested_scope,
            "arguments_hash": payload_hash(args), "ok": True,
            "result": self._truncate(result),
            "duration_ms": round((time.monotonic() - t0) * 1000, 1),
        })
        self._emit(run, "agent.tool.called",
                   {"tool_id": tool_id, "scope": requested_scope})
        return result

    def _services(self, run: AgentRun) -> dict[str, Any]:
        return run.services

    # -- main entry ---------------------------------------------------------------
    def run(self, manifest: AgentManifest | str | dict[str, Any], *,
            inputs: dict[str, Any] | None = None,
            trigger: str = "manual",
            actor: Actor | str | None = None,
            tenant_id: str = "default",
            workspace_id: str | None = None,
            approval_token: str | None = None,
            approval_id: str | None = None,
            approval_tokens: tuple[ApprovalToken, ...] | list[ApprovalToken] | None = None,
            approval_resolver: ApprovalResolver | None = None,
            plan: list[dict[str, Any]] | None = None,
            executor: Executor | None = None,
            services: dict[str, Any] | None = None,
            sandbox: bool = False) -> AgentRunResult:
        """Execute a manifest run. Returns an :class:`AgentRunResult`.

        ``approval_token``/``approval_id`` are *references* (approval record
        id or resolver-issued token id) — never proof by themselves. For L1
        manifests the reference is resolved server-side via
        ``approval_resolver`` (per-run arg, else the runner's
        ``approval_resolver``): ``resolver(ref, action_payload)`` must return
        a verdict mapping ``{"status": "approved"|"pending"|..., "id": ...,
        "payload_hash": ...}``, an :class:`ApprovalToken`, or ``None``.
        """
        m = self._resolve_manifest(manifest)
        inputs = dict(inputs or {})
        tokens = tuple(approval_tokens or ())
        principal_id = actor.actor_id if isinstance(actor, Actor) else (actor or m.owner or "anonymous")
        approval_ref = approval_id or approval_token

        run = AgentRun(
            run_id=str(uuid.uuid4()),
            agent_id=m.agent_id,
            agent_version=m.version,
            tenant_id=tenant_id,
            principal_id=principal_id,
            trigger=trigger,
            inputs=inputs,
            inputs_hash=_inputs_hash(inputs),
            started_at=utcnow().isoformat(),
            approval_ref=approval_ref,
            services=dict(services or {}),
        )
        # Per-run capability boundary + guard layer (AGT-003). The isolation
        # context is derived ONLY from the manifest's declared scopes; an
        # optional ``services["workspace_root"]``/``["file_root"]`` supplies
        # the filesystem jail root (absent → path checks fail closed).
        run.isolation = IsolationContext.for_manifest(
            m, run_id=run.run_id,
            file_root=(run.services.get("workspace_root")
                       or run.services.get("file_root")))
        run.tool_sandbox = self.tool_sandbox

        # -- pre-execution gates -------------------------------------------------
        runnable = RUNNABLE_STATES | (SANDBOX_RUNNABLE_STATES if sandbox else frozenset())
        if m.state not in runnable:
            run.finish("denied", f"manifest state {m.state!r} is not runnable")
            self._persist(run)
            self._emit(run, "agent.run.denied",
                       {"reason": run.error, "state": m.state})
            return self._result(run)

        # autonomy gating
        if m.autonomy_level == 0:
            if trigger != "manual":
                run.finish("denied", "L0 agents accept manual triggers only")
                self._persist(run)
                self._emit(run, "agent.run.denied", {"reason": run.error})
                return self._result(run)
        elif m.autonomy_level == 1:
            if not approval_ref:
                run.finish("pending_approval",
                           "L1 agent requires an approval token to run")
                self._persist(run)
                self._emit(run, "agent.run.pending_approval",
                           {"reason": run.error})
                return self._result(run)
            # AGT-001: a non-empty string is NOT approval. Resolve the
            # reference against the server-side approval service and verify
            # status / action / payload-hash binding before executing.
            verdict = self._verify_run_approval(
                approval_resolver or self.approval_resolver,
                approval_ref, run, m, inputs, workspace_id)
            run.approval_info = verdict
            status = str((verdict or {}).get("status") or "invalid")
            if status == "approved":
                resolved_id = (verdict or {}).get("id")
                if resolved_id:
                    run.approval_ref = str(resolved_id)
            elif status == "pending":
                run.finish(
                    "pending_approval",
                    "L1 agent approval is still pending a decision")
                self._persist(run)
                self._emit(run, "agent.run.pending_approval",
                           {"reason": run.error, "approval": verdict})
                return self._result(run)
            else:
                run.finish(
                    "denied",
                    str((verdict or {}).get("reason")
                        or "approval reference is not a valid server-side "
                           "approval for this run"))
                self._persist(run)
                self._emit(run, "agent.run.denied",
                           {"reason": run.error, "approval": verdict})
                return self._result(run)
        elif m.autonomy_level == 2:
            pass  # scoped auto within budgets — enforced during execution
        else:
            run.finish("denied", f"autonomy level L{m.autonomy_level} not supported in v1")
            self._persist(run)
            self._emit(run, "agent.run.denied", {"reason": run.error})
            return self._result(run)

        self._persist(run)
        started_payload = {"trigger": trigger,
                           "autonomy_level": m.autonomy_level,
                           "inputs_hash": run.inputs_hash}
        if run.approval_info:
            started_payload["approval"] = run.approval_info
        if run.isolation is not None:
            started_payload["isolation"] = run.isolation.describe()
        self._emit(run, "agent.run.started", started_payload)

        # -- execution -------------------------------------------------------------
        try:
            outputs = self._execute(run, m, inputs, plan, executor, tokens)
            run.outputs = outputs
            run.finish("completed")
        except BudgetExceeded as exc:
            run.finish("budget_exceeded", str(exc))
        except (RunDenied, PermissionError) as exc:
            run.finish("denied", str(exc))
        except AgentStateError as exc:
            run.finish("denied", str(exc))
        except Exception as exc:  # noqa: BLE001
            run.finish("failed", f"{type(exc).__name__}: {exc}")

        self._persist(run)
        evt = {"completed": "agent.run.completed",
               "failed": "agent.run.failed",
               "denied": "agent.run.denied",
               "budget_exceeded": "agent.run.budget_exceeded"}.get(run.status,
                                                                  "agent.run.finished")
        self._emit(run, evt, {"error": run.error,
                              "tool_calls": len(run.tools_called)})
        return self._result(run)

    # -- approval resolution (AGT-001) -----------------------------------------
    @staticmethod
    def approval_action_payload(manifest: AgentManifest, inputs: dict[str, Any], *,
                                tenant_id: str, workspace_id: str | None
                                ) -> dict[str, Any]:
        """Canonical action payload an L1 run approval binds to.

        Both the runner and the HTTP approval resolver must build this exact
        dict so ``action_payload_hash`` comparisons line up.
        """
        return {
            "action": "agent.run",
            "agent_id": manifest.agent_id,
            "agent_version": manifest.version,
            "tenant_id": tenant_id,
            "workspace_id": workspace_id,
            "inputs": inputs or {},
        }

    def _verify_run_approval(self, resolver: ApprovalResolver | None,
                             ref: str, run: AgentRun, m: AgentManifest,
                             inputs: dict[str, Any],
                             workspace_id: str | None) -> dict[str, Any]:
        """Resolve ``ref`` server-side; never trusts the string itself."""
        if resolver is None:
            return {"status": "invalid", "ref": ref,
                    "reason": "no approval service is configured for this "
                              "runner; L1 runs cannot be approved"}
        action_payload = self.approval_action_payload(
            m, inputs, tenant_id=run.tenant_id, workspace_id=workspace_id)
        try:
            raw = resolver(str(ref), action_payload)
        except Exception as exc:  # noqa: BLE001 - resolver failure fails closed
            return {"status": "invalid", "ref": str(ref),
                    "reason": f"approval lookup failed: "
                              f"{type(exc).__name__}: {exc}"}
        if raw is None:
            return {"status": "invalid", "ref": str(ref),
                    "reason": "approval reference does not resolve to a "
                              "server-side approval record"}
        # ApprovalToken verdicts (in-process resolvers) get payload/expiry
        # re-checked here so a resolver cannot smuggle an unbound token.
        if isinstance(raw, ApprovalToken):
            tok = raw
            if tok.payload_hash is not None and \
                    tok.payload_hash != payload_hash(action_payload):
                return {"status": "invalid", "ref": str(ref),
                        "reason": "approval token is bound to a different "
                                  "run payload"}
            if tok.revoked or (tok.expires_at is not None
                               and tok.expires_at <= time.time()):
                return {"status": "invalid", "ref": str(ref),
                        "reason": "approval token is expired or revoked"}
            return {"status": "approved", "id": tok.token_id,
                    "decided_by": tok.granted_by, "ref": str(ref)}
        if isinstance(raw, str):
            return {"status": "approved", "id": raw, "ref": str(ref)}
        if isinstance(raw, dict):
            verdict = dict(raw)
            verdict.setdefault("ref", str(ref))
            # When the verdict carries a payload hash it must match THIS
            # run's canonical action payload — blocks cross-run replay.
            vhash = verdict.get("payload_hash")
            if vhash is not None and \
                    vhash != payload_hash(action_payload):
                return {"status": "invalid", "ref": str(ref),
                        "reason": "approval verdict payload hash does not "
                                  "match this run"}
            status = str(verdict.get("status") or "").strip().lower()
            verdict["status"] = status or "invalid"
            if status not in ("approved", "pending", "denied", "expired",
                              "revoked", "invalid", "mismatch"):
                verdict["status"] = "invalid"
            if verdict["status"] != "approved":
                verdict.setdefault(
                    "reason",
                    f"approval is {verdict['status'] or 'invalid'}")
            return verdict
        return {"status": "invalid", "ref": str(ref),
                "reason": f"resolver returned unsupported verdict "
                          f"{type(raw).__name__}"}

    # -- execution internals ---------------------------------------------------------
    def _execute(self, run: AgentRun, m: AgentManifest, inputs: dict[str, Any],
                 plan: list[dict[str, Any]] | None,
                 executor: Executor | None,
                 tokens: tuple[ApprovalToken, ...]) -> Any:
        ctx = RunContext(
            runner=self, run=run, manifest=m, inputs=inputs,
            approval_tokens=tokens, tool_ctx=ToolContext(
                run_id=run.run_id, agent_id=run.agent_id,
                services=run.services))
        effective_plan = plan if plan is not None else inputs.get("plan")
        if executor is not None:
            self._check_budget(run, m, "step")
            run.steps += 1
            return executor(ctx, inputs)
        if effective_plan:
            outputs: list[Any] = []
            for step in effective_plan:
                self._check_budget(run, m, "step")
                if not isinstance(step, dict):
                    raise ValueError("plan steps must be objects")
                tool_id = step.get("tool") or step.get("tool_id")
                if not tool_id:
                    raise ValueError("plan step missing 'tool'")
                outputs.append(ctx.call_tool(
                    str(tool_id),
                    scope=step.get("scope"),
                    arguments=step.get("arguments", step.get("args")),
                ))
            return {"steps": outputs}
        # No executable content — record an auditable no-op run.
        return {"note": "no plan or executor supplied; audit-only run",
                "inputs_received": bool(inputs)}

    # -- persistence helpers ---------------------------------------------------------
    def _persist(self, run: AgentRun) -> None:
        if self.run_store is None:
            return
        rec = run.to_record()
        try:
            existing = self.run_store.get_run(run.run_id)
            if existing is None:
                self.run_store.create_run(rec)
            else:
                self.run_store.update_run(
                    run.run_id, status=rec["status"],
                    outputs_json=rec["outputs_json"],
                    tools_called=rec["tools_called"],
                    events_json=rec["events_json"],
                    policy_decisions=rec["policy_decisions"],
                    error=rec["error"], finished_at=rec["finished_at"],
                    duration_ms=rec["duration_ms"])
        except Exception:  # noqa: BLE001 - persistence must not crash the run path
            pass

    @staticmethod
    def _truncate(value: Any, limit: int = 4000) -> Any:
        try:
            s = _canonical(value)
        except Exception:  # noqa: BLE001
            return str(value)[:limit]
        if len(s) <= limit:
            return value
        return {"_truncated": True, "preview": s[:limit]}

    @staticmethod
    def _result(run: AgentRun) -> AgentRunResult:
        return AgentRunResult(
            run_id=run.run_id, agent_id=run.agent_id,
            agent_version=run.agent_version, status=run.status,
            outputs=run.outputs, tools_called=list(run.tools_called),
            events=list(run.events), policy_decisions=list(run.policy_decisions),
            error=run.error, approval=run.approval_info,
            duration_ms=run.duration_ms,
            started_at=run.started_at, finished_at=run.finished_at,
        )
