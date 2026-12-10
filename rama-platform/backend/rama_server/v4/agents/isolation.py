"""Capability-scoped isolation contexts for v4 agent tool execution (v1).

Per ``docs/v4/packages/additional_resources/03_AI_AND_AGENT_ENGINEERING/
SAFE_TOOL_EXECUTION_REFERENCE.md`` ("Execution boundary") and
``07_INTELLIGENCE_AND_AGENTS/AGENT_FRAMEWORK.md`` step 5 ("Run in sandbox
with bounded resources"), every tool call must run inside a context that
carries *only* the capabilities the agent manifest declared — never ambient
process privileges.

v1 is **in-process isolation with strict guards**: there is no OS-level
boundary yet (subprocess/container isolation is the documented future per
ADR; see ``sandbox.py`` module notes). What this module guarantees today:

- **Deny ambient secrets** — :meth:`IsolationContext.scrubbed_env` strips
  environment variables whose names look secret-bearing (``*TOKEN*``,
  ``*SECRET*``, ``*PASSWORD*``, ``*API_KEY*``, …) unless explicitly
  allow-listed. Handlers receive the scrubbed mapping, not ``os.environ``.
- **cwd jail** — :meth:`IsolationContext.check_path` resolves a candidate
  path and rejects ``..`` traversal, absolute paths outside the declared
  file roots, and *any* path access when the manifest granted no
  filesystem scope.
- **Capability flags** — :class:`CapabilityProfile` is derived from the
  manifest's ``effective_scopes``: ``web:*``/``net:*`` → network,
  ``fs:*``/``file:*``/``knowledge:*``/``notes:*``/``storage:*`` →
  filesystem, ``secrets:*``/``vault:*`` → secrets, ``exec:*``/``shell:*`` →
  subprocess (always denied in v1 — there is no safe in-process exec).

Scope strings are manifest-controlled (``data_scopes``/``allowed_scopes``),
so capability derivation is deterministic and auditable; the evaluator can
replay :meth:`CapabilityProfile.describe` from the run record.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ._contracts import utcnow


class IsolationViolation(PermissionError):
    """Raised when a tool call exceeds its capability-scoped context."""


# ---------------------------------------------------------------------------
# Capability derivation
# ---------------------------------------------------------------------------

_NETWORK_PREFIXES = frozenset({"web", "net", "network", "http", "https", "external"})
_FILESYSTEM_PREFIXES = frozenset({
    "fs", "file", "files", "knowledge", "notes", "note", "storage",
    "workspace", "data", "documents", "docs",
})
_SECRETS_PREFIXES = frozenset({"secret", "secrets", "vault", "credential", "credentials"})
_SUBPROCESS_PREFIXES = frozenset({"exec", "shell", "subprocess", "process", "code"})

# Env-var names that look secret-bearing. Matched case-insensitively against
# the whole name; allow-listing is the only way past this.
_SECRET_ENV_RE = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|PWD|CREDENTIAL|API_?KEY|PRIVATE_?KEY|"
    r"ACCESS_?KEY|AUTH|SESSION|COOKIE|BEARER)",
    re.IGNORECASE,
)


def _scope_prefix(scope: str) -> str:
    return str(scope).split(":", 1)[0].strip().lower()


@dataclass(frozen=True)
class CapabilityProfile:
    """What an execution context is allowed to touch. Deny-by-default."""

    network: bool = False
    filesystem: bool = False
    secrets: bool = False
    subprocess: bool = False  # always False in v1 — see module docstring
    filesystem_roots: tuple[str, ...] = ()

    @classmethod
    def from_scopes(cls, scopes: Iterable[str], *,
                    file_roots: Iterable[str | Path] | None = None,
                    allow_subprocess: bool = False) -> CapabilityProfile:
        prefixes = {_scope_prefix(s) for s in scopes if str(s).strip()}
        roots = tuple(str(Path(r).resolve()) for r in (file_roots or ()))
        return cls(
            network=bool(prefixes & _NETWORK_PREFIXES),
            filesystem=bool(prefixes & _FILESYSTEM_PREFIXES) or bool(roots),
            secrets=bool(prefixes & _SECRETS_PREFIXES),
            # v1 has no safe in-process exec — the flag exists for forward
            # compatibility but is forced False unless a future isolation
            # backend explicitly opts in via allow_subprocess=True.
            subprocess=bool(prefixes & _SUBPROCESS_PREFIXES) and allow_subprocess,
            filesystem_roots=roots,
        )

    def describe(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "filesystem": self.filesystem,
            "secrets": self.secrets,
            "subprocess": self.subprocess,
            "filesystem_roots": list(self.filesystem_roots),
        }


# ---------------------------------------------------------------------------
# Isolation context
# ---------------------------------------------------------------------------

@dataclass
class IsolationContext:
    """Per-run (or per-call) capability boundary handed to the sandbox.

    ``env`` is the *scrubbed* environment — handlers must use it instead of
    ``os.environ`` when they need configuration. ``file_root`` is the jail
    root for filesystem-capable tools; when ``profile.filesystem`` is False
    every path check fails closed.
    """

    run_id: str
    agent_id: str
    scopes: frozenset[str]
    profile: CapabilityProfile = field(
        default_factory=lambda: CapabilityProfile())
    file_root: Path | None = None
    env: dict[str, str] = field(default_factory=dict)
    created_at: str = ""

    # -- constructors ---------------------------------------------------------
    @classmethod
    def for_scopes(cls, scopes: Iterable[str], *, run_id: str = "",
                   agent_id: str = "", file_root: str | Path | None = None,
                   file_roots: Iterable[str | Path] | None = None,
                   base_env: Mapping[str, str] | None = None,
                   env_allow: Iterable[str] | None = None,
                   allow_subprocess: bool = False) -> IsolationContext:
        scope_set = frozenset(str(s) for s in scopes if str(s).strip())
        roots = list(file_roots or ())
        if file_root is not None:
            roots.insert(0, file_root)
        profile = CapabilityProfile.from_scopes(
            scope_set, file_roots=roots, allow_subprocess=allow_subprocess)
        jail = Path(file_root).resolve() if file_root is not None else None
        return cls(
            run_id=run_id, agent_id=agent_id, scopes=scope_set,
            profile=profile, file_root=jail,
            env=cls.scrubbed_env(base_env, env_allow),
            created_at=utcnow().isoformat(),
        )

    @classmethod
    def for_manifest(cls, manifest: Any, *, run_id: str = "",
                     file_root: str | Path | None = None,
                     file_roots: Iterable[str | Path] | None = None,
                     base_env: Mapping[str, str] | None = None,
                     env_allow: Iterable[str] | None = None,
                     allow_subprocess: bool = False) -> IsolationContext:
        """Build a context from an ``AgentManifest`` (duck-typed)."""
        scopes = getattr(manifest, "effective_scopes", None)
        if scopes is None:
            scopes = getattr(manifest, "allowed_scopes", ()) or ()
        agent_id = str(getattr(manifest, "agent_id", "") or "")
        return cls.for_scopes(
            scopes, run_id=run_id, agent_id=agent_id,
            file_root=file_root, file_roots=file_roots, base_env=base_env,
            env_allow=env_allow, allow_subprocess=allow_subprocess)

    # -- environment ------------------------------------------------------------
    @staticmethod
    def scrubbed_env(base: Mapping[str, str] | None = None,
                     allow: Iterable[str] | None = None) -> dict[str, str]:
        """Return an env mapping with secret-looking variables removed.

        ``allow`` names specific variables to keep even if they match the
        secret pattern (e.g. ``LLM_BASE_URL`` is fine; ``OPENAI_API_KEY`` is
        not, unless the manifest holds a ``secrets:*`` scope *and* the caller
        explicitly allow-lists it).
        """
        src = dict(os.environ if base is None else base)
        keep = {str(k) for k in (allow or ())}
        return {k: v for k, v in src.items()
                if k in keep or not _SECRET_ENV_RE.search(k)}

    # -- capability checks ------------------------------------------------------
    def require_network(self, what: str = "network access") -> None:
        if not self.profile.network:
            raise IsolationViolation(
                f"{what} denied: manifest scopes grant no network capability")

    def require_secrets(self, what: str = "secret access") -> None:
        if not self.profile.secrets:
            raise IsolationViolation(
                f"{what} denied: manifest scopes grant no secrets capability")

    def require_subprocess(self, what: str = "subprocess execution") -> None:
        # v1: always denied — no in-process exec is safe.
        raise IsolationViolation(
            f"{what} denied: subprocess execution is not supported by the "
            "v1 in-process sandbox (see SAFE_TOOL_EXECUTION_REFERENCE.md)")

    # -- path jail ----------------------------------------------------------------
    def check_path(self, raw: Any, *, must_exist: bool = False) -> Path:
        """Resolve ``raw`` inside the filesystem jail or raise.

        Rules (fail closed):
        - no filesystem scope → every path is denied;
        - non-string/empty → denied;
        - ``..`` segments after normalization → denied (defence in depth —
          ``resolve()`` would catch escapes anyway);
        - resolved path must live under ``file_root`` (or one of the profile's
          ``filesystem_roots`` when no explicit ``file_root`` was set);
        - ``must_exist=True`` additionally requires the path to exist.
        """
        if not self.profile.filesystem:
            raise IsolationViolation(
                "filesystem access denied: manifest scopes grant no "
                "filesystem capability")
        if not isinstance(raw, (str, os.PathLike)) or not str(raw).strip():
            raise IsolationViolation(f"invalid path argument: {raw!r}")
        text = os.fspath(raw)
        # Reject obvious traversal before resolving (clearer audit reason).
        parts = Path(text).parts
        if ".." in parts:
            raise IsolationViolation(
                f"path traversal rejected: {text!r} contains '..'")
        candidate = Path(text)
        if not candidate.is_absolute():
            if self.file_root is None:
                raise IsolationViolation(
                    f"relative path {text!r} has no jail root to resolve against")
            candidate = self.file_root / candidate
        resolved = candidate.resolve()
        roots = ([self.file_root] if self.file_root is not None else [])
        roots += [Path(r) for r in self.profile.filesystem_roots]
        if not roots:
            raise IsolationViolation(
                "path denied: no filesystem jail root configured")
        for root in roots:
            try:
                resolved.relative_to(root.resolve())
            except ValueError:
                continue
            if must_exist and not resolved.exists():
                raise IsolationViolation(f"path does not exist: {text!r}")
            return resolved
        raise IsolationViolation(
            f"path escapes filesystem jail: {text!r} -> {resolved}")

    # -- reporting ------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "scopes": sorted(self.scopes),
            "capabilities": self.profile.describe(),
            "file_root": str(self.file_root) if self.file_root else None,
            "env_keys": sorted(self.env),
            "created_at": self.created_at,
        }
