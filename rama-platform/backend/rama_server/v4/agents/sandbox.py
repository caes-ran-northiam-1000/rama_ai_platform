"""ToolSandbox — guarded in-process execution for v4 agent tool calls (v1).

Wraps registered tool handlers (``tools.ToolSpec.handler``) with the guard
layer from ``SAFE_TOOL_EXECUTION_REFERENCE.md``:

- **timeout enforcement** — ``SIGALRM``/``setitimer`` on the main thread,
  ``ThreadPoolExecutor`` + ``future.result(timeout)`` elsewhere. On timeout a
  :class:`SandboxTimeout` is raised; the worker thread is abandoned (it is a
  daemon and cannot be force-killed in-process — documented limitation).
- **output size caps** — arguments are size-capped before the call; results
  are serialized and truncated to ``max_result_bytes`` (same
  ``{"_truncated": True, "preview": ...}`` shape ``runtime._truncate`` uses).
- **arg sanitization** — path-like argument keys are checked against the
  :class:`~.isolation.IsolationContext` jail: ``..`` traversal, absolute
  paths outside the jail, and *any* path arg on a tool without filesystem
  capability are denied. Network-capable tools (scope prefix ``web``/``net``/
  ``http``/…) require the isolation profile's ``network`` flag.
- **capability checks** — the isolation context is the single source of
  truth for ambient access; the sandbox never consults ``os.environ`` or the
  process cwd itself.

v1 is **in-process**: Python cannot truly revoke filesystem/network access
from trusted handler code, so this layer *denies by policy at the boundary*
(arg sanitization + capability flags + audited reports) rather than
sandboxing syscalls. Subprocess/container isolation (non-root identity,
read-only fs, allowlisted network, rlimits) is the documented future per the
execution-boundary section of the reference — the :class:`ToolSandbox`
config already carries the knobs (``max_result_bytes``, ``timeout_seconds``)
a subprocess backend will need.

Adoption in ``runtime.py`` (no runtime edits required):

    sandbox = ToolSandbox()
    runner = AgentRunner(tool_registry=sandbox.wrap_registry(registry, isolation),
                         ...)
    # or wrap a custom executor:
    result = runner.run(manifest, executor=SandboxRunner(inner).executor(), ...)
"""
from __future__ import annotations

import concurrent.futures
import json
import signal
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable, Iterable, Mapping

from ._contracts import utcnow
from .isolation import IsolationContext, IsolationViolation
from .tools import ToolRegistry, ToolSpec


class SandboxViolation(PermissionError):
    """Raised when a tool call violates sandbox guards (args/capabilities)."""


class SandboxTimeout(TimeoutError):
    """Raised when a tool handler exceeds ``timeout_seconds``."""


# Argument keys that are treated as filesystem paths during sanitization.
DEFAULT_PATH_ARG_KEYS = frozenset({
    "path", "paths", "file", "files", "filepath", "file_path", "filename",
    "directory", "dir", "folder", "root", "cwd", "output", "output_path",
    "target", "destination", "dest", "source", "src", "attachment",
    "attachments", "upload", "download",
})

# Scope prefixes that imply network access (mirrors isolation._NETWORK_PREFIXES
# — duplicated as strings to avoid a private import).
_NETWORK_PREFIXES = frozenset({"web", "net", "network", "http", "https", "external"})


def _scope_prefix(scope: str) -> str:
    return str(scope).split(":", 1)[0].strip().lower()


def _is_network_scopes(scopes: Iterable[str]) -> bool:
    return any(_scope_prefix(s) in _NETWORK_PREFIXES for s in scopes)


@dataclass
class SandboxConfig:
    """Guard limits for :class:`ToolSandbox`."""

    timeout_seconds: float = 30.0
    max_arg_bytes: int = 64 * 1024        # serialized arguments cap
    max_result_bytes: int = 256 * 1024    # serialized result cap
    path_arg_keys: frozenset[str] = DEFAULT_PATH_ARG_KEYS
    extra_path_arg_keys: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0")
        if self.max_arg_bytes <= 0 or self.max_result_bytes <= 0:
            raise ValueError("size caps must be > 0")


@dataclass
class SandboxReport:
    """Audit record for one sandboxed tool invocation."""

    tool_id: str
    ok: bool
    duration_ms: float = 0.0
    timed_out: bool = False
    truncated: bool = False
    result_bytes: int = 0
    violations: list[str] = field(default_factory=list)
    capabilities: dict[str, Any] = field(default_factory=dict)
    isolation: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_id": self.tool_id, "ok": self.ok,
            "duration_ms": self.duration_ms, "timed_out": self.timed_out,
            "truncated": self.truncated, "result_bytes": self.result_bytes,
            "violations": list(self.violations),
            "capabilities": dict(self.capabilities),
            "isolation": dict(self.isolation),
            "error": self.error, "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# Timeout helper
# ---------------------------------------------------------------------------

def _run_with_timeout(fn: Callable[[], Any], timeout: float) -> Any:
    """Run ``fn`` with a wall-clock timeout.

    Main thread → ``SIGALRM`` (interrupts even blocking C calls). Worker
    threads → ``ThreadPoolExecutor`` + ``future.result(timeout)``; on timeout
    the thread is abandoned (documented v1 limitation — it cannot be killed
    in-process, and it is a daemon so it cannot block interpreter exit).
    """
    if (threading.current_thread() is threading.main_thread()
            and hasattr(signal, "SIGALRM")):
        def _handler(signum, frame):  # noqa: ANN001
            raise SandboxTimeout(f"tool call exceeded {timeout}s timeout")

        old = signal.signal(signal.SIGALRM, _handler)
        signal.setitimer(signal.ITIMER_REAL, timeout)
        try:
            return fn()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)

    executor = concurrent.futures.ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="v4-sandbox")
    future = executor.submit(fn)
    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        raise SandboxTimeout(
            f"tool call exceeded {timeout}s timeout") from exc
    finally:
        # wait=False: do not block on a timed-out worker.
        executor.shutdown(wait=False, cancel_futures=True)


# ---------------------------------------------------------------------------
# Sandbox
# ---------------------------------------------------------------------------

class ToolSandbox:
    """Guarded executor for registered tool callables.

    Parameters
    ----------
    config:
        :class:`SandboxConfig` limits (timeout, arg/result size caps).
    isolation:
        Default :class:`~.isolation.IsolationContext` used when a wrapped
        handler's ``ToolContext`` does not carry one. ``None`` → a deny-all
        context (no network, no filesystem, scrubbed env) so forgetting to
        configure isolation fails closed.
    """

    def __init__(self, *, config: SandboxConfig | None = None,
                 isolation: IsolationContext | None = None):
        self.config = config or SandboxConfig()
        self.default_isolation = isolation or IsolationContext.for_scopes(())
        self.reports: list[SandboxReport] = []

    # -- sanitization ---------------------------------------------------------
    def _path_keys(self) -> frozenset[str]:
        return (self.config.path_arg_keys
                | {k.lower() for k in self.config.extra_path_arg_keys})

    def sanitize_args(self, args: Mapping[str, Any],
                      isolation: IsolationContext,
                      *, tool_scopes: Iterable[str] = ()) -> dict[str, Any]:
        """Return a sanitized deep-ish copy of ``args`` or raise.

        - serialized size must fit ``max_arg_bytes``;
        - path-like keys (see ``path_arg_keys``) are validated against the
          isolation jail when the tool holds filesystem capability, and are
          *rejected outright* when it does not (a non-file tool has no
          business receiving ``/etc/passwd`` or ``../../x``);
        - network-capable tools require ``isolation.profile.network``.
        """
        try:
            blob = json.dumps(args, sort_keys=True, default=str)
        except (TypeError, ValueError) as exc:
            raise SandboxViolation(f"arguments are not JSON-serializable: {exc}") from exc
        if len(blob.encode("utf-8")) > self.config.max_arg_bytes:
            raise SandboxViolation(
                f"arguments exceed {self.config.max_arg_bytes} byte cap")

        has_fs = isolation.profile.filesystem
        path_keys = self._path_keys()

        def _check(value: Any, key: str | None) -> None:
            if key is not None and key.lower() in path_keys \
                    and isinstance(value, str) and value.strip():
                if has_fs:
                    isolation.check_path(value)  # raises on escape/denial
                elif ".." in value or value.startswith(("/", "~")) \
                        or (len(value) > 1 and value[1] == ":"):
                    raise SandboxViolation(
                        f"path-like argument {key}={value!r} rejected: tool "
                        "has no filesystem capability")
            elif isinstance(value, Mapping):
                for k, v in value.items():
                    _check(v, str(k))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    # list items inherit the parent key's path-ness only when
                    # the key itself is path-like (e.g. "paths": [...])
                    _check(item, key)

        for k, v in (args or {}).items():
            _check(v, str(k))
        return dict(args or {})

    def check_capabilities(self, tool_id: str,
                           scopes: Iterable[str],
                           isolation: IsolationContext) -> None:
        """Deny network tools without the network capability."""
        if _is_network_scopes(scopes) and not isolation.profile.network:
            raise SandboxViolation(
                f"tool {tool_id!r} requires network access but the "
                "isolation context grants none")

    # -- execution -------------------------------------------------------------
    def run(self, tool_id: str, handler: Callable[..., Any],
            args: Mapping[str, Any] | None,
            *, tool_ctx: Any = None,
            isolation: IsolationContext | None = None,
            scopes: Iterable[str] = ()) -> Any:
        """Execute ``handler(args, tool_ctx)`` under all guards.

        Returns the (possibly truncated) result. Raises
        :class:`SandboxViolation` / :class:`SandboxTimeout` /
        :class:`IsolationViolation` on guard failures; the original handler
        exception propagates unchanged otherwise.
        """
        iso = isolation or self._isolation_from_ctx(tool_ctx)
        report = SandboxReport(
            tool_id=tool_id, ok=False,
            capabilities=iso.profile.describe(),
            isolation={"run_id": iso.run_id, "agent_id": iso.agent_id,
                       "scopes": sorted(iso.scopes)},
            created_at=utcnow().isoformat(),
        )
        t0 = time.monotonic()
        try:
            self.check_capabilities(tool_id, scopes, iso)
            clean_args = self.sanitize_args(args or {}, iso,
                                            tool_scopes=scopes)
            result = _run_with_timeout(
                lambda: handler(clean_args, tool_ctx),
                self.config.timeout_seconds)
            result, truncated, nbytes = self._cap_result(result)
            report.ok = True
            report.truncated = truncated
            report.result_bytes = nbytes
            return result
        except SandboxTimeout as exc:
            report.timed_out = True
            report.error = str(exc)
            report.violations.append("timeout")
            raise
        except (SandboxViolation, IsolationViolation) as exc:
            report.violations.append(str(exc))
            report.error = str(exc)
            raise
        finally:
            report.duration_ms = round((time.monotonic() - t0) * 1000, 1)
            self.reports.append(report)

    @staticmethod
    def _isolation_from_ctx(tool_ctx: Any) -> IsolationContext:
        """Pull an IsolationContext off ToolContext.metadata/services if present."""
        for holder in (getattr(tool_ctx, "metadata", None),
                       getattr(tool_ctx, "services", None)):
            if isinstance(holder, Mapping):
                iso = holder.get("isolation")
                if isinstance(iso, IsolationContext):
                    return iso
        return IsolationContext.for_scopes(())  # deny-all fallback

    def _cap_result(self, result: Any) -> tuple[Any, bool, int]:
        """Serialize + cap the result; returns (value, truncated, nbytes)."""
        try:
            blob = json.dumps(result, sort_keys=True, default=str)
        except (TypeError, ValueError):
            blob = json.dumps(str(result), default=str)
        nbytes = len(blob.encode("utf-8"))
        if nbytes <= self.config.max_result_bytes:
            return result, False, nbytes
        preview = blob[: self.config.max_result_bytes]
        return {"_truncated": True, "preview": preview,
                "result_bytes": nbytes}, True, nbytes

    # -- registry / executor adapters -------------------------------------------
    def wrap_handler(self, spec: ToolSpec,
                     isolation: IsolationContext | None = None
                     ) -> Callable[[dict[str, Any], Any], Any]:
        """Return a drop-in ``handler(args, ctx)`` that runs ``spec.handler``
        inside the sandbox. The returned callable keeps the same signature so
        it can be registered back into a :class:`ToolRegistry`."""
        def _wrapped(args: dict[str, Any], ctx: Any) -> Any:
            return self.run(
                spec.tool_id, spec.handler, args,
                tool_ctx=ctx, isolation=isolation, scopes=spec.scopes)
        return _wrapped

    def wrap_registry(self, registry: ToolRegistry, *,
                      isolation: IsolationContext | None = None
                      ) -> ToolRegistry:
        """Return a NEW registry whose handlers are all sandbox-wrapped.

        This is the zero-edit adoption path for ``AgentRunner``: pass the
        wrapped registry as ``tool_registry=`` and every ``ctx.call_tool``
        invocation is guarded without touching ``runtime.py``.
        """
        wrapped = ToolRegistry()
        for spec in registry.specs():
            wrapped.register(ToolSpec(
                tool_id=spec.tool_id,
                handler=self.wrap_handler(spec, isolation),
                scopes=spec.scopes,
                side_effecting=spec.side_effecting,
                requires_approval=spec.requires_approval,
                description=spec.description,
            ))
        return wrapped

    def wrap_spec(self, spec: ToolSpec,
                  isolation: IsolationContext | None = None) -> ToolSpec:
        """Single-spec variant of :meth:`wrap_registry`."""
        return ToolSpec(
            tool_id=spec.tool_id,
            handler=self.wrap_handler(spec, isolation),
            scopes=spec.scopes,
            side_effecting=spec.side_effecting,
            requires_approval=spec.requires_approval,
            description=spec.description,
        )


# ---------------------------------------------------------------------------
# Executor adapter — compatible with runtime.Executor signature
# ---------------------------------------------------------------------------

Executor = Callable[[Any, dict[str, Any]], Any]  # (RunContext, inputs) -> outputs


class SandboxRunner:
    """Adapter exposing sandboxed execution with the ``AgentRunner`` executor
    signature ``executor(ctx, inputs) -> outputs``.

    Two usage modes:

    1. ``SandboxRunner(inner).executor()`` — wrap an existing executor so the
       whole executor body runs under the sandbox timeout/output cap, and a
       :class:`SandboxReport` is appended to ``ctx.results`` +
       ``ctx.tool_ctx.services["sandbox_reports"]`` for the evaluator.
    2. ``SandboxRunner(sandbox=sandbox)`` — a no-op executor that only
       produces a report (useful for audit-only runs).

    NOTE: this wraps the *executor* (the plan/LLM driver), not individual
    tool calls — tool-call guarding is :meth:`ToolSandbox.wrap_registry`.
    Both can be combined; ``runtime.py`` can adopt either without edits.
    """

    def __init__(self, inner: Executor | None = None, *,
                 sandbox: ToolSandbox | None = None,
                 isolation: IsolationContext | None = None):
        self.inner = inner
        self.sandbox = sandbox or ToolSandbox()
        self.isolation = isolation

    def executor(self) -> Executor:
        return self

    def __call__(self, ctx: Any, inputs: dict[str, Any]) -> Any:
        iso = self.isolation or self.sandbox._isolation_from_ctx(
            getattr(ctx, "tool_ctx", None))
        report = SandboxReport(
            tool_id="__executor__", ok=False,
            capabilities=iso.profile.describe(),
            isolation={"run_id": iso.run_id, "agent_id": iso.agent_id,
                       "scopes": sorted(iso.scopes)},
            created_at=utcnow().isoformat(),
        )
        t0 = time.monotonic()
        try:
            if self.inner is None:
                report.ok = True
                return {"note": "sandbox audit-only executor",
                        "inputs_received": bool(inputs)}
            result = _run_with_timeout(
                lambda: self.inner(ctx, inputs),
                self.sandbox.config.timeout_seconds)
            result, truncated, nbytes = self.sandbox._cap_result(result)
            report.ok = True
            report.truncated = truncated
            report.result_bytes = nbytes
            self._record(ctx, report.to_dict())
            return result
        except SandboxTimeout as exc:
            report.timed_out = True
            report.error = str(exc)
            self._record(ctx, report.to_dict())
            raise
        except Exception as exc:  # noqa: BLE001 - record then propagate
            report.error = f"{type(exc).__name__}: {exc}"
            self._record(ctx, report.to_dict())
            raise
        finally:
            report.duration_ms = round((time.monotonic() - t0) * 1000, 1)
            self.sandbox.reports.append(report)

    @staticmethod
    def _record(ctx: Any, report: dict[str, Any]) -> None:
        results = getattr(ctx, "results", None)
        if isinstance(results, list):
            results.append({"sandbox_report": report})
        services = getattr(getattr(ctx, "tool_ctx", None), "services", None)
        if isinstance(services, dict):
            services.setdefault("sandbox_reports", []).append(report)
