"""Agent worker adapter — binds catalog profiles to runnable implementations.

Wave-2/3 of MA Part-4: this is the *execution seam* between the contract
layer (``catalog``/``profiles``/``context``/``handoff``) and whatever code
actually performs agent work. It is deliberately small:

- **Profile resolution** — the adapter resolves the agent's pinned
  ``profile_key`` through ``CatalogService`` so the run is bound to the
  exact ``agent_type@version`` the registration recorded, never to a
  silently-updated profile.
- **Least-privilege context** — the incoming ``AgentTaskContext`` is
  *narrowed* through ``context.build_task_context``: ``permitted_tool_ids``
  must already be a subset of the profile's declared ``tool_ids`` (the
  context contract pre-intersects them); any excess is a contract
  violation denied loudly via ``PrivilegeDenied``. The narrowed context
  also records the exact ``agent_profile_key`` the run is bound to.
- **Tool calls through the port only** — implementations never see a raw
  service handle. They receive a ``ScopedToolGateway`` that (a) denies any
  ``tool_id`` outside the narrowed ``permitted_tool_ids`` and (b) checks
  the run's cancel token before every call, so cancellation stops tool
  use cooperatively without the implementation knowing about the
  supervisor.
- **Validated handoff** — whatever the implementation returns must be an
  ``AgentHandoff`` whose ``task_id``/``from_agent_id``/``parent_task_id``
  match the run binding and which passes ``AgentHandoff.validate``.
  Parent-side acceptance checks (ref resolution, approval verification,
  acceptance-criteria accounting) live in ``handoff_validation`` — child
  output stays *untrusted until validated* per blueprint §4.2.

The real ``ToolGateway`` (policy-evaluated tool dispatch) is a later WP;
this module only fixes the *port* so implementations are written against
the enforced shape today.
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable
from collections.abc import Callable, Mapping

from .catalog import CatalogService, UnknownAgentError
from .context import AgentTaskContext, build_task_context
from .handoff import AgentHandoff, HandoffValidationError, HandoffStatus
from .profiles import AgentProfile

SCHEMA_VERSION = "v5.agents.worker/1"


class WorkerError(Exception):
    """Base class for worker-adapter failures."""


class UnknownImplementationError(WorkerError):
    """No ``AgentImplementation`` registered for the agent."""


class PrivilegeDenied(WorkerError):
    """The run asked for authority the bound profile does not declare.

    ``reasons`` lists every violation (mirrors ``DelegationDenied``).
    """

    def __init__(self, reasons: list[str] | tuple[str, ...]):
        self.reasons: tuple[str, ...] = tuple(reasons)
        super().__init__("; ".join(self.reasons) or "privilege denied")


class AgentCancelled(WorkerError):
    """Raised when a run's cancel token fires before/during execution."""


class ToolDenied(WorkerError):
    """A tool call outside the run's ``permitted_tool_ids`` was attempted."""


@runtime_checkable
class CancelToken(Protocol):
    """Cooperative cancellation probe checked before every tool call."""

    def cancelled(self) -> bool: ...


class _NeverCancel:
    """Default token — runs without an external cancel source."""

    def cancelled(self) -> bool:
        return False


@runtime_checkable
class ToolGateway(Protocol):
    """Port for tool invocation — the ONLY way an implementation may act.

    Implementations receive a :class:`ScopedToolGateway` (which satisfies
    this protocol) bound to the narrowed task context; the scoped wrapper
    enforces ``permitted_tool_ids`` and cancellation before delegating to
    the real gateway injected into the adapter.
    """

    def invoke(
        self,
        tool_id: str,
        params: Mapping[str, Any] | None = None,
    ) -> Any: ...


@runtime_checkable
class AgentImplementation(Protocol):
    """The runnable half of an agent — supplied by the runtime layer.

    ``run`` receives the *narrowed* task context and the scoped tool
    gateway, and must return an ``AgentHandoff`` describing its result.
    It must not perform I/O outside the gateway port, must not assume
    ambient authority, and should honor cancellation cooperatively (the
    gateway raises :class:`AgentCancelled` on cancelled calls).
    """

    def run(
        self,
        context: AgentTaskContext,
        tools: ToolGateway,
    ) -> AgentHandoff: ...


class ScopedToolGateway:
    """Per-run ``ToolGateway`` enforcing tool allowlist + cancellation.

    Wraps the adapter's injected gateway port. Every ``invoke`` first
    checks the cancel token (``AgentCancelled`` if fired), then checks
    ``tool_id`` membership in the run context's ``permitted_tool_ids``
    (``ToolDenied`` otherwise), and only then delegates.
    """

    def __init__(
        self,
        gateway: ToolGateway,
        context: AgentTaskContext,
        cancel: CancelToken,
    ) -> None:
        self._gateway = gateway
        self._context = context
        self._cancel = cancel

    @property
    def context(self) -> AgentTaskContext:
        return self._context

    @property
    def permitted_tool_ids(self) -> frozenset[str]:
        return self._context.permitted_tool_ids

    def cancelled(self) -> bool:
        """Public read of the run's cancellation token."""
        return self._cancel.cancelled()

    def invoke(
        self,
        tool_id: str,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        if self._cancel.cancelled():
            raise AgentCancelled(
                f"run {self._context.task_id!r} cancelled before tool call"
            )
        if not isinstance(tool_id, str) or not tool_id.strip():
            raise ToolDenied("tool_id must be a non-empty string")
        tool_id = tool_id.strip()
        if tool_id not in self._context.permitted_tool_ids:
            raise ToolDenied(
                f"tool {tool_id!r} is not in the run's permitted_tool_ids "
                f"({', '.join(sorted(self._context.permitted_tool_ids)) or 'none'})"
            )
        return self._gateway.invoke(tool_id, params)


class AgentWorkerAdapter:
    """Executes ``AgentImplementation``s under catalog-bound profiles.

    Parameters
    ----------
    catalog:
        ``CatalogService`` holding profiles + agent registrations. The
        adapter resolves ``agent_id -> registration -> profile_key ->
        AgentProfile`` on every run so profile refreshes/re-registrations
        are honored without adapter state.
    tool_gateway:
        The real ``ToolGateway`` port (policy-evaluated dispatch lands in
        a later WP). May be ``None`` only for implementations that never
        call tools — any ``invoke`` then raises ``WorkerError``.
    implementations:
        Mapping of implementation lookup keys -> ``AgentImplementation``.
        Resolution order per run: ``agent_id``, then the profile's
        ``agent_type``, then ``"*"`` as a last-resort default. Pass a
        callable instead of a mapping to resolve dynamically
        (``Callable[[AgentRegistration, AgentProfile], impl]``).
    """

    def __init__(
        self,
        catalog: CatalogService,
        *,
        tool_gateway: ToolGateway | None = None,
        implementations: (
            Mapping[str, AgentImplementation]
            | Callable[[Any, AgentProfile], AgentImplementation]
            | None
        ) = None,
    ) -> None:
        if not isinstance(catalog, CatalogService):
            raise TypeError("catalog must be a CatalogService")
        self._catalog = catalog
        self._gateway = tool_gateway
        self._implementations = implementations

    # ------------------------------------------------------------ resolution

    def _resolve_implementation(
        self, agent_id: str, profile: AgentProfile
    ) -> AgentImplementation:
        impls = self._implementations
        if impls is None:
            raise UnknownImplementationError(
                f"no implementations configured for agent {agent_id!r}"
            )
        if callable(impls) and not isinstance(impls, Mapping):
            impl = impls(agent_id, profile)
        else:
            mapping = impls  # type: ignore[assignment]
            impl = (
                mapping.get(agent_id)
                or mapping.get(profile.agent_type)
                or mapping.get("*")
            )
        if impl is None or not callable(getattr(impl, "run", None)):
            raise UnknownImplementationError(
                f"no AgentImplementation for agent {agent_id!r} "
                f"(profile {profile.profile_key})"
            )
        return impl

    def can_execute(self, agent_id: str, profile: AgentProfile) -> bool:
        """Return whether this adapter can resolve a runnable implementation.

        This is a read-only capability check: the factory may construct its
        adapter, but the agent's run method is never called. Unsupported
        profiles fail closed so discovery cannot promise work that dispatch
        will reject later.
        """
        try:
            self._resolve_implementation(agent_id, profile)
        except UnknownImplementationError:
            return False
        return True

    def _resolve_profile(self, agent_id: str) -> tuple[Any, AgentProfile]:
        try:
            registration = self._catalog.get_registration(agent_id)
        except UnknownAgentError as exc:
            raise WorkerError(str(exc)) from exc
        return registration, self._catalog.get_profile(registration.profile_key)

    # --------------------------------------------------------- least privilege

    @staticmethod
    def narrow_context(
        context: AgentTaskContext, profile: AgentProfile
    ) -> AgentTaskContext:
        """Intersect the requested envelope with the profile's declaration.

        Only ``permitted_tool_ids`` is narrowed here — resources, budget
        and parameters were already explicitly authorized upstream and the
        context constructor already rejected secrets/transcripts. The
        profile binding is *recorded* (``agent_profile_key``) so the run
        is auditable against an exact ``agent_type@version``.
        """
        requested = context.permitted_tool_ids
        excess = requested - profile.tool_ids
        if excess:
            raise PrivilegeDenied(
                [
                    f"task context requests tool ids outside profile "
                    f"{profile.profile_key}: {', '.join(sorted(excess))}"
                ]
            )
        granted = requested & profile.tool_ids
        narrowed = build_task_context(
            task_id=context.task_id,
            objective=context.objective,
            agent_profile_key=profile.profile_key,
            parent_task_id=context.parent_task_id,
            delegation_depth=context.delegation_depth,
            authorized_resources=context.authorized_resources,
            permitted_tool_ids=granted,
            budget=context.budget,
            trace_id=context.trace_id,
            correlation_id=context.correlation_id,
            parameters=dict(context.parameters),
        )
        return narrowed

    # ------------------------------------------------------------------ run

    def run(
        self,
        agent_id: str,
        context: AgentTaskContext,
        *,
        to_agent_id: str | None = None,
        cancel: CancelToken | None = None,
    ) -> AgentHandoff:
        """Execute one bounded agent run; return a validated handoff.

        Steps: resolve registration+profile → narrow context → build the
        scoped tool gateway → invoke the implementation → verify the
        returned handoff binds to *this* run and passes structural
        validation. Raises ``WorkerError`` subclasses on any violation;
        ``AgentCancelled`` propagates from the gateway/implementation.
        """
        if not isinstance(context, AgentTaskContext):
            raise TypeError("context must be an AgentTaskContext")
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id must be a non-empty string")
        agent_id = agent_id.strip()
        token = cancel if cancel is not None else _NeverCancel()

        if token.cancelled():
            raise AgentCancelled(f"run {context.task_id!r} cancelled before start")

        _, profile = self._resolve_profile(agent_id)
        impl = self._resolve_implementation(agent_id, profile)
        narrowed = self.narrow_context(context, profile)

        if self._gateway is None:
            gateway: ToolGateway = _NoGateway(narrowed)
        else:
            gateway = ScopedToolGateway(self._gateway, narrowed, token)

        handoff = impl.run(narrowed, gateway)

        if token.cancelled():
            # Output produced after cancellation is untrusted — never
            # return it as a successful handoff.
            raise AgentCancelled(
                f"run {context.task_id!r} cancelled during execution"
            )

        self._check_handoff_binding(
            handoff, agent_id=agent_id, context=narrowed, to_agent_id=to_agent_id
        )
        return handoff

    # -------------------------------------------------------------- checks

    @staticmethod
    def _check_handoff_binding(
        handoff: Any,
        *,
        agent_id: str,
        context: AgentTaskContext,
        to_agent_id: str | None,
    ) -> AgentHandoff:
        """Verify the handoff is an ``AgentHandoff`` bound to this run."""
        if not isinstance(handoff, AgentHandoff):
            raise WorkerError(
                f"implementation returned {type(handoff).__name__}, "
                "expected AgentHandoff"
            )
        reasons: list[str] = []
        if handoff.task_id != context.task_id:
            reasons.append(
                f"handoff.task_id {handoff.task_id!r} != run task "
                f"{context.task_id!r}"
            )
        if handoff.from_agent_id != agent_id:
            reasons.append(
                f"handoff.from_agent_id {handoff.from_agent_id!r} != "
                f"agent {agent_id!r}"
            )
        if handoff.parent_task_id != context.parent_task_id:
            reasons.append(
                f"handoff.parent_task_id {handoff.parent_task_id!r} != "
                f"context.parent_task_id {context.parent_task_id!r}"
            )
        if to_agent_id is not None and handoff.to_agent_id != to_agent_id:
            reasons.append(
                f"handoff.to_agent_id {handoff.to_agent_id!r} != expected "
                f"{to_agent_id!r}"
            )
        if reasons:
            raise HandoffValidationError(reasons)
        try:
            handoff.validate()
        except HandoffValidationError:
            raise
        # A non-terminal handoff from a completed run is a contract smell —
        # the worker finished, so PENDING/IN_PROGRESS cannot be honest.
        if handoff.status in (HandoffStatus.PENDING, HandoffStatus.IN_PROGRESS):
            raise HandoffValidationError(
                [
                    f"run completed but handoff status is "
                    f"{handoff.status.value!r}; expected a terminal status"
                ]
            )
        return handoff


class _NoGateway:
    """Gateway stand-in when no real port was injected.

    Any tool call is denied — an implementation that needs tools cannot
    run against a worker configured without a gateway.
    """

    def __init__(self, context: AgentTaskContext) -> None:
        self._context = context

    def invoke(self, tool_id: str, params: Mapping[str, Any] | None = None) -> Any:
        raise WorkerError(
            f"no ToolGateway configured; cannot invoke tool {tool_id!r} "
            f"for task {self._context.task_id!r}"
        )


__all__ = [
    "SCHEMA_VERSION",
    "AgentCancelled",
    "AgentImplementation",
    "AgentWorkerAdapter",
    "CancelToken",
    "PrivilegeDenied",
    "ScopedToolGateway",
    "ToolDenied",
    "ToolGateway",
    "UnknownImplementationError",
    "WorkerError",
]
