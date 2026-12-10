"""V5 agent-runtime composition root (MT-4 WP-02/03).

Production wiring for the contract-layer modules in
``rama_server.v5.agents``: catalog + SQLite-backed supervisor + worker
adapter + the real tool gateway + handoff ref/approval adapters.

Flag-gated by ``v5.agent_runtime`` (default OFF, depends on
``v5.resource_contracts``). ``build_agent_runtime`` returns ``None`` when
the flag is off; ``get_agent_runtime`` is the lazy, cached accessor the
app uses — it builds on FIRST agent request (never at boot) and maps any
mandatory-dependency failure to ``None`` (capability unavailable, never a
crash). Optional subsystems (tool gateway, evidence lineage, approvals)
degrade honestly: missing pieces deny the affected calls, they do not
fabricate capability.

Shutdown: the returned :class:`AgentRuntime` owns the SQLite handles it
opened (agent store, tool-audit sink, approvals service, claims ledger)
and releases them in :meth:`AgentRuntime.close` — call it from the app
lifespan.
"""
from __future__ import annotations

from ...data_paths import store_path
import logging
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from .. import resources as v5_resources
from ..flags import flag_enabled
from .catalog import (
    CatalogError,
    CatalogService,
    UnknownAgentError,
    UnknownProfileError,
)
from .default_profiles import iter_default_profiles
from .handoff import AgentHandoff, ArtifactRef, EvidenceRef
from .handoff_validation import HandoffRefResolver
from .supervisor import (
    AgentHealth,
    AgentNotRegisteredError,
    AgentSupervisor,
    SQLiteAgentStore,
)
from .worker import AgentWorkerAdapter
from ..tools import real_tools
from ..tools.gateway import (
    BoundToolGateway,
    InMemoryToolGateway,
    ToolAuditEvent,
)

log = logging.getLogger("rama.v5.agents.composition")

SCHEMA_VERSION = "v5.agents.composition/1"

#: V5 flag gating the whole agent runtime (default OFF).
AGENT_RUNTIME_FLAG = "v5.agent_runtime"

#: Health states from which the catalog may offer an agent for dispatch —
#: mirrors ``AgentSupervisor``'s assignable set. UNHEALTHY/QUARANTINED and
#: unknown agents are unavailable (fail closed).
_DISPATCHABLE_HEALTH = frozenset(
    {AgentHealth.REGISTERED, AgentHealth.AVAILABLE, AgentHealth.DEGRADED}
)

#: app.state attribute caching the lazily built runtime. ``"unset"`` means
#: never attempted; ``None`` means attempted-and-unavailable.
STATE_ATTR = "v5_agent_runtime"
_UNSET = "unset"


class AgentRuntimeError(RuntimeError):
    """Mandatory dependency failed while composing the agent runtime."""


# --------------------------------------------------------------------- audit


class SQLiteToolAuditSink:
    """Durable ``AuditSink`` for the production tool gateway.

    Every ``ToolAuditEvent`` is appended to an in-memory ``.events`` deque
    (bounded — consumed by ``v5.trust`` aggregation) AND inserted into
    ``v5_tool_audit.sqlite3``. Insert failures propagate: in strict gateway
    mode an unrecorded allow must never reach execution.
    """

    _DDL = """
    CREATE TABLE IF NOT EXISTS v5_tool_audit_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        tool_id TEXT NOT NULL,
        tool_version TEXT,
        principal_id TEXT,
        decision TEXT NOT NULL,
        reason TEXT,
        capability TEXT,
        side_effect TEXT,
        trace_id TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_v5_tool_audit_ts
        ON v5_tool_audit_events(ts);
    CREATE INDEX IF NOT EXISTS idx_v5_tool_audit_tool
        ON v5_tool_audit_events(tool_id, ts);
    """

    def __init__(self, path: str | Path, *, memory: int = 1000) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._conn = sqlite3.connect(
            str(path), timeout=5.0, check_same_thread=False
        )
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(self._DDL)
        self._conn.commit()
        # bounded mirror for trust.py-style in-memory readers
        self.events: deque[ToolAuditEvent] = deque(maxlen=memory)

    def emit(self, event: ToolAuditEvent) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("SQLiteToolAuditSink is closed")
            self.events.append(event)
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO v5_tool_audit_events(
                        ts, tool_id, tool_version, principal_id, decision,
                        reason, capability, side_effect, trace_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event.ts, event.tool_id, event.tool_version,
                        event.principal_id, event.decision, event.reason,
                        event.capability, event.side_effect, event.trace_id,
                    ),
                )

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True


# ------------------------------------------------------- handoff ref adapters


class _ResourceRequestShim:
    """Minimal ``request`` stand-in for ``v5.resources.resolve``.

    The resolver only touches ``request.app.state`` — adapters read
    ``app.state.index`` / ``app.state.v5_shelf_note_service`` /
    ``app.state.settings.data_root`` from it. Wrapping ``app_state`` keeps
    the REAL authz/visibility rules of each owning service.
    """

    __slots__ = ("app",)

    def __init__(self, app_state: Any) -> None:
        self.app = SimpleNamespace(state=app_state)


class ResourceBackedHandoffResolver:
    """``HandoffRefResolver`` over the real V5 resource/lineage services.

    - ``resolve_artifact`` tries ``ArtifactRef.uri`` then ``artifact_id``
      as ``rama://`` URNs through ``v5.resources.resolve`` (parse → owning
      service lookup → scope authz — the same path the HTTP surface uses).
      Non-URN refs and ``ResolutionError`` outcomes resolve to ``None``
      (unresolvable ⇒ handoff rejected upstream, fail closed).
    - ``resolve_evidence`` delegates to ``LineageService.resolve_evidence_ref``
      when a lineage service was wired; ``RESOLVED`` returns the normalized
      target, everything else ``None``.

    ``principal`` is the identity refs resolve *as* — typically the
    delegating parent's principal. ``None`` resolves as anonymous (owner-
    scoped refs will not resolve — honest, never widened).
    """

    def __init__(
        self,
        app_state: Any,
        principal: Any = None,
        *,
        lineage: Any = None,
    ) -> None:
        self._app_state = app_state
        self._principal = principal
        self._lineage = lineage
        self._shim: Any = None

    def _request(self) -> Any:
        if self._shim is None:
            self._shim = _ResourceRequestShim(self._app_state)
        return self._shim

    def _resolve_urn(self, candidate: Any) -> Any:
        if not isinstance(candidate, str):
            return None
        urn = candidate.strip()
        if not urn.lower().startswith("rama://"):
            return None
        try:
            return v5_resources.resolve(self._request(), urn, self._principal)
        except v5_resources.ResolutionError:
            return None
        except Exception:  # noqa: BLE001 - resolver failure ≠ unresolvable;
            log.exception("handoff artifact resolution failed for %r", urn)
            return None

    def resolve_artifact(self, ref: ArtifactRef) -> Any:
        for candidate in (ref.uri, ref.artifact_id):
            resolved = self._resolve_urn(candidate)
            if resolved is not None:
                return resolved
        return None

    def resolve_evidence(self, ref: EvidenceRef) -> Any:
        lineage = self._lineage
        if lineage is None:
            return None
        try:
            out = lineage.resolve_evidence_ref(ref.evidence_id)
        except Exception:  # noqa: BLE001 - surface as unresolvable
            log.exception("handoff evidence resolution failed for %r",
                          ref.evidence_id)
            return None
        if isinstance(out, Mapping) and out.get("resolution") == "resolved":
            return out.get("target")
        return None


class V4ApprovalVerifier:
    """``ApprovalVerifier`` over the V4 ``v4_approvals`` table.

    ``approval_ref`` is the approval id (``apr_…``). Verification mirrors
    ``ApprovalService.validate_for_execution``'s grant semantics by id:
    the row must exist, be ``approved``, unrevoked and unexpired. Action-
    intent binding stays with the caller that created the approval — the
    handoff contract carries no action payload to re-hash here, so this
    verifier answers "was this approval granted and still live", the same
    question ``validate_handoff`` asks.
    """

    def __init__(self, approvals: Any) -> None:
        self._approvals = approvals

    @staticmethod
    def _expired(expires_at: Any) -> bool:
        if not expires_at:
            return False
        try:
            exp = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        except ValueError:
            return True  # unparseable expiry — fail closed
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > exp

    def verify(self, approval_ref: str, handoff: AgentHandoff) -> bool:
        if not approval_ref or self._approvals is None:
            return False
        conn = getattr(self._approvals, "conn", None)
        if conn is None:
            return False
        try:
            row = conn.execute(
                "SELECT status, expires_at, revoked_at FROM v4_approvals "
                "WHERE id = ?",
                (str(approval_ref).strip(),),
            ).fetchone()
        except Exception:  # noqa: BLE001 - verification failure → deny
            log.exception("approval verification query failed")
            return False
        if row is None:
            return False
        try:
            status = row["status"]
            expires_at = row["expires_at"]
            revoked_at = row["revoked_at"]
        except (KeyError, IndexError, TypeError):
            return False
        if str(status) != "approved" or revoked_at is not None:
            return False
        return not self._expired(expires_at)


# ------------------------------------------------------------- composition


def _agent_availability(supervisor: AgentSupervisor):
    """Catalog availability callback bound to supervisor health."""

    def _available(registration: Any) -> bool:
        try:
            health = supervisor.health(registration.agent_id)
        except AgentNotRegisteredError:
            return False
        return health in _DISPATCHABLE_HEALTH

    return _available


def _rehydrate_registrations(
    catalog: CatalogService, supervisor: AgentSupervisor
) -> int:
    """Re-register persisted supervisor agents into the catalog.

    ``SQLiteAgentStore`` rows survive restarts, but ``CatalogService`` is
    process-local — without this step a restarted process would have
    supervisor records with no catalog binding (workers can't resolve
    profiles, candidates() is empty). Unknown/dropped profiles and
    duplicate ids are skipped, never fatal.
    """
    restored = 0
    for record in supervisor.list_agents():
        try:
            catalog.get_registration(record.agent_id)
            continue  # already bound this process
        except UnknownAgentError:
            pass
        try:
            catalog.register_agent(
                record.agent_id,
                record.profile_key,
                **dict(record.metadata or {}),
            )
            restored += 1
        except (CatalogError, UnknownProfileError, ValueError) as exc:
            log.warning(
                "agent rehydration skipped %r: %s",
                record.agent_id, exc,
            )
    return restored


def _scope_authz_check(spec: Any, caller: Any, params: Any) -> bool | str:
    """Gateway-level scope check for agent-dispatched tools.

    The executors enforce owner/visibility scoping inside the real
    services; this callback is the gateway-side floor: a caller with no
    user binding cannot dispatch at all. Capability membership is already
    enforced by the gateway's capability check.
    """
    scope = getattr(caller, "scope", None) or {}
    uid = scope.get("user_id") or getattr(caller, "principal_id", None)
    if not uid:
        return "caller has no user scope binding"
    return True


def _build_lineage(settings: Any, app_state: Any, principal: Any) -> Any:
    """Best-effort ``LineageService`` for evidence-ref resolution.

    Returns ``None`` when the claims ledger or resolvers can't be built —
    evidence refs then resolve to ``None`` (fail closed).
    """
    try:
        from ..evidence.claims import ClaimLedgerService
        from ..evidence.lineage import LineageService, build_resolvers
        from ..index_service import V5IndexService

        claims = ClaimLedgerService(
            store_path(settings.data_root, "v5", "v5_evidence.sqlite3"))
        index_service = getattr(app_state, "v5_index_service", None)
        if index_service is None:
            raw_index = getattr(app_state, "index", None)
            if raw_index is not None:
                index_service = V5IndexService(raw_index)
        intake = None
        try:
            from ..intake.service import SourceIntakeService
            intake = SourceIntakeService.shared(settings)
        except Exception:  # noqa: BLE001 - intake is one resolver of many
            log.debug("v5 agent runtime: intake service unavailable",
                      exc_info=True)
        user_id = getattr(principal, "user_id", None)
        resolvers = build_resolvers(
            index_service=index_service,
            intake=intake,
            claims=claims,
            user_id=user_id,
            principal=principal,
        )
        return LineageService(claims=claims, resolvers=resolvers)
    except Exception:  # noqa: BLE001 - evidence resolution is optional
        log.warning("v5 agent runtime: evidence lineage unavailable",
                    exc_info=True)
        return None


@dataclass
class AgentRuntime:
    """Live handle over the composed agent runtime.

    Owns every sqlite handle opened during composition; call
    :meth:`close` at shutdown. ``tool_gateway``/``handoff_resolver``/
    ``approval_verifier`` may be ``None`` — the affected capability is
    then unavailable (tool calls denied, approval-required handoffs
    rejected, refs unresolvable), never faked.
    """

    catalog: CatalogService
    supervisor: AgentSupervisor
    store: SQLiteAgentStore
    worker: AgentWorkerAdapter
    handoffs: Any = None
    tool_gateway: InMemoryToolGateway | None = None
    handoff_resolver: ResourceBackedHandoffResolver | None = None
    approval_verifier: V4ApprovalVerifier | None = None
    approvals: Any = None
    claims_ledger: Any = None
    audit_sink: SQLiteToolAuditSink | None = None
    implementations: Any = None
    rehydrated_agents: int = 0
    delegation_engine: Any = None
    delegation_store: Any = None
    on_event: Any = None
    event_sink: Any = None
    _closed: bool = field(default=False, init=False, repr=False)

    # ------------------------------------------------------------ binding

    def bind_for_principal(
        self,
        principal: Any,
        *,
        trace_id: str | None = None,
        **caller_kwargs: Any,
    ) -> BoundToolGateway | None:
        """Bind the tool gateway to one principal for a run/request.

        Returns ``None`` when no gateway was composed (flag off or
        configuration failure) — callers must treat that as "tools
        unavailable", not as allow.
        """
        if self.tool_gateway is None:
            return None
        return real_tools.bind_for_principal(
            self.tool_gateway, principal,
            trace_id=trace_id, **caller_kwargs,
        )

    def worker_for_principal(self, principal: Any, **kwargs: Any) -> AgentWorkerAdapter:
        """An ``AgentWorkerAdapter`` whose tool port is bound to
        ``principal`` — the object request handlers run agents through.

        With no gateway (or ``principal=None``) the adapter still runs
        implementations but every tool invoke is denied by the worker's
        no-gateway stand-in.
        """
        bound = self.bind_for_principal(principal, **kwargs)
        return AgentWorkerAdapter(
            self.catalog,
            tool_gateway=bound,
            implementations=self.implementations,
        )

    def review_parent_handoffs(
        self, parent_task_id: str, parent_ctx: Any = None
    ) -> list[dict[str, Any]]:
        """Parent receiving contract: list + validate + review the
        durable handoff inbox for ``parent_task_id`` through the existing
        ``validate_handoff`` gate and supervisor REVIEWED transition."""
        from ..execution.task_handler import review_parent_handoffs
        return review_parent_handoffs(
            self.handoffs, self.supervisor, parent_task_id, parent_ctx,
            resolver=self.handoff_resolver,
            approval_verifier=self.approval_verifier)

    # ------------------------------------------------------------ shutdown

    def close(self) -> None:
        """Release every sqlite handle this runtime opened. Idempotent."""
        if self._closed:
            return
        self._closed = True
        for closer in (
            getattr(self.claims_ledger, "close", None),
            getattr(self.approvals, "close", None),
            getattr(self.audit_sink, "close", None),
            getattr(self.handoffs, "close", None),
            getattr(self.store, "close", None),
        ):
            if closer is None:
                continue
            try:
                closer()
            except Exception:  # noqa: BLE001 - shutdown must not raise
                log.exception("v5 agent runtime: store close failed")
        if self.delegation_store is not None:
            try:
                self.delegation_store.close()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------ factory


def build_agent_runtime(
    settings: Any,
    app_state: Any = None,
    *,
    principal: Any = None,
    implementations: Any = None,
) -> AgentRuntime | None:
    """Compose the V5 agent runtime. ``None`` when the flag is off.

    Parameters
    ----------
    settings:
        ``Settings``-like object (``data_root``, ``section()``, ``raw``).
    app_state:
        The app's state object (``app.state``) — supplies the shared
        ``index``/``v5_index_service`` for resource + lineage resolution
        and receives nothing itself. ``None`` is allowed for tests; ref
        resolution then degrades to unresolvable (fail closed).
    principal:
        Optional default principal for handoff ref/evidence resolution.
    implementations:
        ``AgentWorkerAdapter`` implementation mapping/callable, carried on
        the runtime for per-principal worker construction.

    Raises :class:`AgentRuntimeError` when a MANDATORY dependency (agent
    store, supervisor, catalog) cannot be constructed. Optional
    dependencies (tool gateway, approvals, evidence lineage) degrade to
    ``None`` with a logged warning.
    """
    if settings is None or not flag_enabled(settings, AGENT_RUNTIME_FLAG):
        return None

    data_root = Path(settings.data_root)

    # ---- mandatory: durable agent state + supervisor + catalog ----------
    try:
        store = SQLiteAgentStore(store_path(data_root, "v5", "v5_agents.sqlite3"))
    except Exception as exc:  # noqa: BLE001
        raise AgentRuntimeError(
            f"v5 agent store unavailable: {exc}") from exc
    try:
        supervisor = AgentSupervisor(store)
    except Exception as exc:  # noqa: BLE001
        store.close()
        raise AgentRuntimeError(
            f"v5 agent supervisor unavailable: {exc}") from exc

    try:
        catalog = CatalogService(
            (iter_default_profiles,),
            availability=_agent_availability(supervisor),
        )
    except Exception as exc:  # noqa: BLE001
        store.close()
        raise AgentRuntimeError(
            f"v5 agent catalog unavailable: {exc}") from exc

    rehydrated = _rehydrate_registrations(catalog, supervisor)
    if rehydrated:
        log.info("v5 agent runtime: rehydrated %d agent registration(s)",
                 rehydrated)

    # ---- optional: V4 approvals (approval-gated tools + handoffs) --------
    approvals = None
    try:
        from ...v4.missions.approvals import ApprovalService
        approvals = ApprovalService(data_root / "v4.sqlite3")
    except Exception:  # noqa: BLE001 - approvals degrade, never crash
        log.warning("v5 agent runtime: V4 ApprovalService unavailable",
                    exc_info=True)

    # ---- optional: durable-audit tool gateway ----------------------------
    audit_sink: SQLiteToolAuditSink | None = None
    tool_gateway: InMemoryToolGateway | None = None
    try:
        audit_sink = SQLiteToolAuditSink(store_path(data_root, "v5", "v5_tool_audit.sqlite3"))
        bundle = real_tools.ToolServiceBundle.from_settings(
            settings, approvals=approvals)
        tool_gateway = real_tools.build_tool_gateway(
            settings=settings,
            services=bundle,
            audit_sink=audit_sink,
            authz_check=_scope_authz_check,
        )
    except Exception:  # noqa: BLE001 - tool surface degrades to denied
        log.warning("v5 agent runtime: tool gateway unavailable",
                    exc_info=True)
        tool_gateway = None
        if audit_sink is not None:
            try:
                audit_sink.close()
            except Exception:  # noqa: BLE001
                pass
            audit_sink = None

    # ---- optional: evidence lineage for handoff evidence refs ------------
    claims_ledger = None
    lineage = None
    try:
        lineage = _build_lineage(settings, app_state, principal)
    except Exception:  # noqa: BLE001 - already logged inside helper
        lineage = None
    # _build_lineage owns its claims ledger internally via LineageService's
    # claims arg — keep a handle ONLY if we built one here. To keep
    # lifecycle simple the ledger is owned by the lineage path; expose it
    # for shutdown when reachable.
    claims_ledger = getattr(lineage, "claims", None) if lineage else None

    ref_resolver = ResourceBackedHandoffResolver(
        app_state, principal, lineage=lineage)
    approval_verifier = (
        V4ApprovalVerifier(approvals) if approvals is not None else None
    )

    # ---- optional: durable handoff store shared with v5.task jobs --------
    # Same file the legacy task_handler builder used, so existing handoff
    # rows survive the unification. In-memory fallback keeps the handler
    # functional (dedup/persist) when sqlite is unavailable — honestly
    # degraded, never silently dropped.
    handoffs = None
    try:
        from ..execution.task_handler import (
            InMemoryHandoffStore,
            SQLiteHandoffStore,
        )
        try:
            handoffs = SQLiteHandoffStore(
                store_path(data_root, "v5", "v5_agent_handoffs.sqlite3"))
        except Exception:  # noqa: BLE001 - degrade to in-memory
            log.warning("v5 agent runtime: durable handoff store "
                        "unavailable; using in-memory", exc_info=True)
            handoffs = InMemoryHandoffStore()
    except Exception:  # noqa: BLE001 - import/contract failure
        log.warning("v5 agent runtime: handoff store unavailable",
                    exc_info=True)
        handoffs = None

    # Worker bound to no principal: tool calls are denied until a
    # per-principal worker is built via ``worker_for_principal``.
    worker = AgentWorkerAdapter(
        catalog, tool_gateway=None, implementations=implementations)

    # ---- optional: durable delegation engine (Plan 14 WP-02) ------------
    # Delegation graph/authority state persists across restarts; task
    # execution state stays in mission/JobStore — this store holds ONLY
    # delegation relationships and narrowed-authority snapshots.
    delegation_engine = None
    delegation_store = None
    try:
        from .delegation_engine import DelegationEngine
        from .delegation_store_sqlite import SqliteDelegationStore
        delegation_store = SqliteDelegationStore(
            store_path(data_root, "v5", "v5_delegation.sqlite3"))
        delegation_engine = DelegationEngine(
            catalog, store=delegation_store)
    except Exception:  # noqa: BLE001 - delegation degrades, never crashes
        log.warning("v5 agent runtime: delegation engine unavailable",
                    exc_info=True)
        if delegation_store is not None:
            try:
                delegation_store.close()
            except Exception:  # noqa: BLE001
                pass
            delegation_store = None
        delegation_engine = None

    return AgentRuntime(
        catalog=catalog,
        supervisor=supervisor,
        store=store,
        worker=worker,
        handoffs=handoffs,
        tool_gateway=tool_gateway,
        handoff_resolver=ref_resolver,
        approval_verifier=approval_verifier,
        approvals=approvals,
        claims_ledger=claims_ledger,
        audit_sink=audit_sink,
        implementations=implementations,
        rehydrated_agents=rehydrated,
        delegation_engine=delegation_engine,
        delegation_store=delegation_store,
    )


def get_agent_runtime(app_state: Any) -> AgentRuntime | None:
    """Lazy, cached accessor — builds on FIRST agent request.

    ``app_state`` is ``app.state`` (needs ``.settings`` and, when present,
    ``.index``/``.v5_index_service``). Returns the cached runtime, builds
    it on first call, and caches ``None`` on flag-off or ANY failure —
    the agent capability is then simply unavailable (callers map that to
    404/503), never a boot-time or request-time crash.
    """
    cached = getattr(app_state, STATE_ATTR, _UNSET)
    # "unset" (or a missing attr) → build; None → cached-unavailable;
    # AgentRuntime → cached-live.
    if not (isinstance(cached, str) and cached == _UNSET):
        return cached
    settings = getattr(app_state, "settings", None)
    try:
        # Implementation provider seam: the app may register a real
        # AgentImplementation mapping/callable as
        # ``app_state.v5_agent_implementations`` before first use; absent
        # that, implementations stay None and worker.run fails honestly
        # (UnknownImplementationError) rather than fabricating output.
        runtime = build_agent_runtime(
            settings, app_state,
            implementations=getattr(
                app_state, "v5_agent_implementations", None))
    except Exception:  # noqa: BLE001 - capability unavailable, not fatal
        log.exception("v5 agent runtime composition failed")
        runtime = None
    try:
        setattr(app_state, STATE_ATTR, runtime)
    except Exception:  # noqa: BLE001 - exotic state objects
        pass
    return runtime


__all__ = [
    "AGENT_RUNTIME_FLAG",
    "SCHEMA_VERSION",
    "STATE_ATTR",
    "AgentRuntime",
    "AgentRuntimeError",
    "ResourceBackedHandoffResolver",
    "SQLiteToolAuditSink",
    "V4ApprovalVerifier",
    "build_agent_runtime",
    "get_agent_runtime",
]
