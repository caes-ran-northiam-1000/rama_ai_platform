"""SecretVault — resolve ``secret_ref`` indirections to secret values.

Supported reference formats (all resolved lazily at call time):

- ``env:NAME``            — environment variable ``NAME``
- ``settings:path.key``   — dotted path inside ``config.json`` (``Settings.raw``);
                            also walks plain attributes on a ``Settings`` object
- ``file:/abs/path``      — contents of an absolute file (``~`` expanded),
                            trailing whitespace stripped

Rules enforced here:

- Plaintext is never persisted. The only in-memory copy is a TTL-bounded
  resolve cache; ``invalidate()``/``clear()`` drop it immediately.
- ``repr``/``str`` never include secret material — only the reference string.
- File reads are size-capped and restricted to absolute paths.
- ``redact()`` scrubs any previously resolved value from arbitrary text so
  providers/logs can sanitize messages before they are recorded.

Integration with :mod:`rama_server.settings`: pass the loaded ``Settings``
object (or its ``raw`` dict) to the constructor. A ``secrets`` section in
``config.json`` mapping logical names to refs is honored by
:meth:`SecretVault.resolve_key`::

    "secrets": {"hn_api": "env:HN_API_KEY", "archive_token": "file:/run/secrets/archive"}
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

log = logging.getLogger(__name__)

_MAX_FILE_BYTES = 64 * 1024
_MAX_TRACKED_VALUES = 256


class SecretError(Exception):
    """Base class for vault failures."""


class SecretNotFound(SecretError):
    """The reference is well-formed but the underlying secret is absent."""


class SecretRefError(SecretError):
    """The reference string itself is malformed or unsupported."""


class SecretVault:
    """Resolves ``secret_ref`` strings to secret values with TTL caching.

    Thread-safe. Construct once per process (or per ``Settings``) and share;
    resolution is cheap after the first fetch because of the cache.
    """

    def __init__(self, settings: Any = None, *, cache_ttl: float = 300.0,
                 max_file_bytes: int = _MAX_FILE_BYTES) -> None:
        self._settings = settings
        self._ttl = max(0.0, float(cache_ttl))
        self._max_file_bytes = int(max_file_bytes)
        self._lock = threading.RLock()
        # ref -> (expires_at_monotonic, value)
        self._cache: dict[str, tuple[float, str]] = {}
        # resolved values kept only so redact() can scrub them from logs
        self._values: dict[str, None] = {}

    # ------------------------------------------------------------ public --
    def resolve(self, ref: str) -> str:
        """Resolve ``ref`` to its secret value. Raises on any failure."""
        if not isinstance(ref, str) or not ref.strip():
            raise SecretRefError("secret_ref must be a non-empty string")
        ref = ref.strip()
        with self._lock:
            hit = self._cache.get(ref)
            if hit is not None and hit[0] > time.monotonic():
                return hit[1]
        value = self._resolve_uncached(ref)
        if not value:
            raise SecretNotFound(f"secret reference '{ref}' resolved to an empty value")
        with self._lock:
            self._cache[ref] = (time.monotonic() + self._ttl, value)
            if len(self._values) >= _MAX_TRACKED_VALUES:
                self._values.clear()
            self._values[value] = None
        return value

    def try_resolve(self, ref: str | None) -> str | None:
        """Like :meth:`resolve` but returns ``None`` instead of raising."""
        if not ref:
            return None
        try:
            return self.resolve(ref)
        except SecretError as exc:
            log.warning("secret resolution failed for %r: %s", ref, exc)
            return None

    def resolve_key(self, name: str) -> str | None:
        """Resolve a logical secret name via the ``secrets`` config section.

        Looks up ``settings.raw["secrets"][name]`` (or ``settings.secrets``)
        as a ``secret_ref`` and resolves it. Returns ``None`` when no such
        entry exists — callers should treat that as "feature not configured".
        """
        raw = self._raw_settings()
        section = raw.get("secrets") if isinstance(raw, dict) else None
        if not isinstance(section, dict):
            section = getattr(self._settings, "secrets", None)
        if not isinstance(section, dict) or name not in section:
            return None
        return self.try_resolve(str(section[name]))

    def invalidate(self, ref: str) -> None:
        with self._lock:
            self._cache.pop(ref.strip(), None)

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._values.clear()

    def redact(self, text: str) -> str:
        """Scrub resolved secret values *and* secret-looking patterns."""
        if not text:
            return text
        with self._lock:
            values = list(self._values)
        return redact_secrets(text, values=values)

    def __repr__(self) -> str:  # never leak values
        with self._lock:
            cached = len(self._cache)
        return f"SecretVault(cached={cached}, ttl={self._ttl}s, max_file_bytes={self._max_file_bytes})"

    __str__ = __repr__

    # ----------------------------------------------------------- private --
    def _raw_settings(self) -> Mapping[str, Any]:
        raw = getattr(self._settings, "raw", None)
        return raw if isinstance(raw, Mapping) else {}

    def _resolve_uncached(self, ref: str) -> str:
        scheme, sep, rest = ref.partition(":")
        if not sep or not rest:
            raise SecretRefError(
                f"malformed secret_ref '{ref}' (expected env:NAME, "
                "settings:path.to.key or file:/abs/path)")
        scheme = scheme.strip().lower()
        rest = rest.strip()
        if scheme == "env":
            return self._from_env(rest)
        if scheme == "settings":
            return self._from_settings(rest)
        if scheme == "file":
            return self._from_file(rest)
        raise SecretRefError(f"unsupported secret_ref scheme '{scheme}' in '{ref}'")

    @staticmethod
    def _from_env(name: str) -> str:
        value = os.environ.get(name)
        if value is None:
            raise SecretNotFound(f"environment variable '{name}' is not set")
        return value

    def _from_settings(self, path: str) -> str:
        """Walk a dotted path — the raw config tree first, then Settings attrs."""
        parts = [p.strip() for p in path.split(".")]
        if any(not p for p in parts):
            raise SecretRefError(f"empty path segment in 'settings:{path}'")
        for root in (self._raw_settings(), self._settings):
            if root is None:
                continue
            node: Any = root
            for part in parts:
                node = self._walk(node, part)
                if node is _MISSING:
                    break
            else:
                return self._stringify_setting(node, path)
        raise SecretNotFound(f"settings path '{path}' not found")

    @staticmethod
    def _walk(node: Any, part: str) -> Any:
        if isinstance(node, Mapping):
            return node.get(part, _MISSING)
        if isinstance(node, (list, tuple)) and part.isdigit():
            idx = int(part)
            return node[idx] if idx < len(node) else _MISSING
        return getattr(node, part, _MISSING)

    @staticmethod
    def _stringify_setting(node: Any, path: str) -> str:
        if node is None:
            raise SecretNotFound(f"settings path '{path}' is null")
        value = str(node).strip()
        if not value:
            raise SecretNotFound(f"settings path '{path}' is empty")
        return value

    def _from_file(self, raw_path: str) -> str:
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            raise SecretRefError(
                f"file: secret_ref must be an absolute path, got '{raw_path}'")
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise SecretNotFound(f"secret file '{path}' unreadable: {exc}") from None
        if size > self._max_file_bytes:
            raise SecretRefError(
                f"secret file '{path}' is {size} bytes (max {self._max_file_bytes})")
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SecretNotFound(f"secret file '{path}' unreadable: {exc}") from None
        if not value:
            raise SecretNotFound(f"secret file '{path}' is empty")
        return value


_MISSING = object()


# ------------------------------------------------------------- SecretRef --
@dataclass(frozen=True)
class SecretRef:
    """Typed handle to a secret stored *by reference*, never by value.

    Provider/connector configs should carry ``SecretRef("env:FOO")`` (or a
    bare ``"FOO"`` treated as ``env:FOO``) instead of embedding credentials.
    Resolution is deferred to :meth:`resolve` so configs remain safe to
    serialize, log and store.
    """

    ref: str

    def __post_init__(self) -> None:
        ref = (self.ref or "").strip()
        if not ref:
            raise SecretRefError("SecretRef requires a non-empty reference")
        # Bare names are treated as environment variables for convenience.
        if ":" not in ref:
            ref = f"env:{ref}"
        object.__setattr__(self, "ref", ref)

    def resolve(self, vault: SecretVault | None = None) -> str:
        return (vault or default_vault()).resolve(self.ref)

    def try_resolve(self, vault: SecretVault | None = None) -> str | None:
        return (vault or default_vault()).try_resolve(self.ref)

    def __str__(self) -> str:
        return self.ref

    def __repr__(self) -> str:
        return f"SecretRef({self.ref!r})"


# --------------------------------------------------------- redaction -----
import re as _re

_SECRET_KEY_RE = _re.compile(
    r'("(?:[^"\\]|\\.)*(?:key|token|secret|password|passwd|credential|auth)'
    r'(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*"|\'[^\']*\'|[^\s,}\]]+)',
    _re.IGNORECASE)
_BEARER_RE = _re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_ASSIGN_RE = _re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd)\b"
    r"(\s*[=:]\s*)([^\s,;&'\"]{6,})")


_SECRET_KEY_NAME_RE = _re.compile(
    r"key|token|secret|password|passwd|credential|auth", _re.IGNORECASE)


def redact_secrets(text: Any, values: Iterable[str] | None = None) -> Any:
    """Scrub secret-looking material from ``text``.

    Two passes: (1) every string in ``values`` is replaced verbatim — pass
    values previously resolved through a :class:`SecretVault`; (2) a
    conservative pattern pass masks JSON/dict-style ``"api_key": "…"``,
    ``key=value`` assignments and ``Bearer …`` tokens. ``dict``/``list``
    inputs are redacted recursively (structure preserved); other non-string
    input is returned unchanged. Module-level so log pipelines can use it
    without a vault instance.
    """
    if isinstance(text, dict):
        out = {}
        for k, v in text.items():
            # A secret-looking key means the whole value is sensitive,
            # regardless of whether the value itself matches a pattern.
            if isinstance(k, str) and _SECRET_KEY_NAME_RE.search(k) \
                    and isinstance(v, (str, dict, list)):
                out[k] = "***"
            else:
                out[k] = redact_secrets(v, values)
        return out
    if isinstance(text, (list, tuple)):
        return type(text)(redact_secrets(v, values) for v in text)
    if not isinstance(text, str) or not text:
        return text
    for value in values or ():
        if value and len(str(value)) >= 4:
            text = text.replace(str(value), "***")
    text = _SECRET_KEY_RE.sub(lambda m: f'{m.group(1)}: "***"', text)
    text = _ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _BEARER_RE.sub(r"\1***", text)
    return text


def default_vault(settings: Any = None) -> SecretVault:
    """Convenience factory — a process-wide vault is the caller's choice;
    this just builds one bound to ``settings`` (or ``load_settings()``)."""
    if settings is None:
        try:
            from ..settings import load_settings
            settings = load_settings()
        except Exception:  # noqa: BLE001 - vault must work without settings
            settings = None
    return SecretVault(settings)
