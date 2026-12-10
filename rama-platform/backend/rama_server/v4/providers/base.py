"""Shared contracts for v4 search/fetch providers.

Mirrors the OpenWeb-OWIS reference scaffold
(``docs/v4/packages/openweb_owis/08_REFERENCE_CODE/python/
search_service_scaffold.py``) so adapters drop into that shape unchanged.

An adapter is any object implementing :class:`SearchProvider` — conventionally
a class with ``name`` / ``category`` attributes and an async ``search`` method
returning ``list[SearchHit]``. Adapters must never raise bare ``Exception``
for provider-side failures; they raise the :class:`ProviderError` hierarchy so
:class:`~.registry.ProviderRegistry` can classify health correctly.
"""
from __future__ import annotations

import asyncio
import enum
import re
from dataclasses import dataclass, field
from datetime import datetime, UTC
from typing import Any, Protocol, runtime_checkable
from collections.abc import Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


# ------------------------------------------------------------- requests ---
@dataclass(frozen=True)
class SearchRequest:
    """Normalized search/fetch request handed to every provider."""

    query: str
    workspace_id: str = ""
    actor_id: str = ""
    limit: int = 10
    #: Optional domain allowlist; providers that cannot honor it must return
    #: an empty list rather than silently ignore the restriction.
    domains: Sequence[str] = field(default_factory=tuple)
    #: Free-form provider hints (e.g. feed URLs, API tags). Keys are
    #: provider-defined; unknown keys must be ignored.
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SearchHit:
    """One normalized result. ``url`` must be the canonical public URL."""

    provider: str
    title: str
    url: str
    snippet: str | None
    retrieved_at: datetime
    published_at: datetime | None = None
    source_id: str | None = None


# ------------------------------------------------------- error sanitizing --
#: Query-parameter names whose values are credentials. Matching is done on
#: the alphanumeric-normalized name (``apiKey``/``api_key``/``api-key`` all
#: normalize to ``apikey``). A parameter is sensitive when its normalized
#: name is in :data:`_SENSITIVE_PARAM_NAMES` or ends with a credential
#: suffix (``subscriptionkey``, ``access_token`` …). Over-redaction of an
#: exotic parameter is acceptable; leaking a key is not.
_SENSITIVE_PARAM_NAMES = {
    "key", "apikey", "token", "accesstoken", "authtoken", "refreshtoken",
    "idtoken", "secret", "clientsecret", "password", "passwd", "pwd",
    "credential", "credentials", "signature", "sig", "auth",
    "subscriptionkey", "privatekey", "accesskey", "sessiontoken",
    "bearertoken", "consumersecret", "appsecret",
}
_SENSITIVE_PARAM_SUFFIXES = (
    "key", "token", "secret", "password", "passwd", "credential",
    "signature",
)
_PARAM_NORM_RE = re.compile(r"[^a-z0-9]+")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\"<>)\]}]+")
#: Bare ``name=value`` / ``name: value`` credential assignments outside URLs
#: (e.g. echoed provider payloads, header dumps).
_CRED_ASSIGN_RE = re.compile(
    r"(?i)\b((?:api[-_ ]?key|apikey|access[-_ ]?token|auth[-_ ]?token|"
    r"refresh[-_ ]?token|id[-_ ]?token|client[-_ ]?secret|secret|password|"
    r"passwd|pwd|credential|signature|key|token|subscription[-_ ]?key)"
    r"(?:\s*[-_ ]?key)?)\s*[:=]\s*['\"]?[^\s'\",;&=?#]+")


def _normalize_param_name(name: str) -> str:
    return _PARAM_NORM_RE.sub("", str(name).lower())


def is_sensitive_param(name: str) -> bool:
    """True when a URL query-parameter name looks like a credential slot."""
    norm = _normalize_param_name(name)
    if not norm:
        return False
    if norm in _SENSITIVE_PARAM_NAMES:
        return True
    return any(
        norm.endswith(suffix) and len(norm) > len(suffix)
        for suffix in _SENSITIVE_PARAM_SUFFIXES
    )


def sanitize_url(url: str, *, mask: str = "***") -> str:
    """Return ``url`` with credential-bearing query params value-masked.

    Only the *values* of sensitive parameters are replaced — parameter
    names, path and host are preserved so diagnostics stay useful. URLs
    that fail to parse or carry no sensitive params are returned verbatim.
    """
    text = str(url or "")
    if not text or "?" not in text and "&" not in text:
        return text
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if not parts.query:
        return text
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    changed = False
    out: list[tuple[str, str]] = []
    for key, value in pairs:
        if is_sensitive_param(key):
            out.append((key, mask))
            changed = True
        else:
            out.append((key, value))
    if not changed:
        return text
    return urlunsplit((
        parts.scheme, parts.netloc, parts.path,
        urlencode(out, doseq=True), parts.fragment,
    ))


def sanitize_error_text(text: Any, *, secrets: Any = ()) -> str:
    """Scrub credentials out of an arbitrary error/diagnostic string.

    1. Removes every occurrence of each supplied secret value (the resolved
       API key/token — covers keys embedded in paths or non-URL contexts).
    2. Masks sensitive query parameters inside any ``http(s)://`` URL that
       appears in the text.
    """
    out = str(text or "")
    if not out:
        return out
    for secret in secrets or ():
        s = str(secret or "")
        if len(s) >= 4:
            out = out.replace(s, "***")
    out = _URL_IN_TEXT_RE.sub(
        lambda m: sanitize_url(m.group(0)), out)
    # Mask credential-shaped ``name=value`` assignments that survived
    # (provider echoes, non-URL contexts).
    return _CRED_ASSIGN_RE.sub(lambda m: f"{m.group(1)}=***", out)


# ------------------------------------------------------------ exceptions ---
class ProviderErrorKind(enum.StrEnum):
    """Normalized provider-error taxonomy (PROVIDER_ADAPTER_CONTRACTS.md).

    Values intentionally overlap the canonical OWIS vocabulary so boundary
    mappers can pass them through unchanged.
    """

    AUTHENTICATION = "authentication"
    PERMISSION = "permission"
    QUOTA = "quota"
    RATE_LIMIT = "rate_limit"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    NETWORK = "network"
    INVALID_REQUEST = "invalid_request"
    UNAVAILABLE = "provider_unavailable"
    PROVIDER_UNAVAILABLE = "unavailable"
    CONTENT_BLOCKED = "content_blocked"
    BLOCKED = "blocked"
    UNSUPPORTED_TYPE = "unsupported_type"
    PARSE_FAILURE = "parse_failure"
    POLICY_DENIED = "policy_denied"


class ProviderError(Exception):
    """Base class for provider-side failures (maps to health states).

    ``kind`` carries the normalized taxonomy value for event/metric tagging.
    """

    kind: ProviderErrorKind = ProviderErrorKind.PROVIDER_UNAVAILABLE


class ProviderRateLimited(ProviderError):
    """HTTP 429 / quota exhaustion / explicit retry hint."""

    kind = ProviderErrorKind.RATE_LIMIT


class ProviderAuthError(ProviderError):
    """HTTP 401/403 or missing/expired credentials."""

    kind = ProviderErrorKind.AUTHENTICATION


class ProviderUnavailable(ProviderError):
    """Timeout, DNS, 5xx, connection reset — transient upstream failure."""

    kind = ProviderErrorKind.UNAVAILABLE


class ProviderHTTPError(ProviderError):
    """HTTP response with an error status; carries ``status`` for mapping."""

    kind = ProviderErrorKind.INVALID_REQUEST

    def __init__(self, status: int, url: str, detail: str = "") -> None:
        self.status = int(status)
        # Never retain a credential-bearing URL — sanitize at construction so
        # ``exc.url`` and ``str(exc)`` are safe for logs and API responses.
        self.url = sanitize_url(url)
        safe_detail = sanitize_error_text(detail)
        super().__init__(
            f"HTTP {self.status} for {self.url}"
            + (f": {safe_detail}" if safe_detail else ""))


def classify_http(status: int) -> type[ProviderError]:
    """Map an HTTP status to the right ProviderError subclass."""
    if status == 429:
        return ProviderRateLimited
    if status in (401, 403):
        return ProviderAuthError
    if status >= 500:
        return ProviderUnavailable
    return ProviderHTTPError


@runtime_checkable
class SearchProvider(Protocol):
    """Minimal provider contract.

    ``category`` is one of ``web_search``, ``news``, ``market_data``,
    ``fetch``, ``archive`` (see :data:`~.registry.CATEGORIES`).
    """

    name: str
    category: str

    async def search(self, request: SearchRequest) -> list[SearchHit]: ...


# --------------------------------------------------------------- helpers ---
def utcnow() -> datetime:
    return datetime.now(UTC)


def run_blocking(fn, *args, **kwargs):
    """Run a blocking callable off the event loop.

    Adapters are async but stdlib-only fetches block; this keeps the FastAPI
    loop responsive. Safe to call from sync tests too.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return fn(*args, **kwargs)
    return loop.run_in_executor(None, lambda: fn(*args, **kwargs))


# ----------------------------------------------------------- http fetch ---
_ALLOWED_SCHEMES = {"http", "https"}
_DEFAULT_UA = "rama-v4-provider/0.1 (+https://rama.local)"


def fetch_url_bytes(url: str, *, timeout: float = 15.0,
                    max_bytes: int = 2 * 1024 * 1024,
                    headers: dict[str, str] | None = None) -> bytes:
    """Fetch ``url`` with a scheme allowlist, timeout and hard byte cap.

    Stdlib-only (``urllib``) so adapters stay dependency-free. Raises
    :class:`ProviderHTTPError` (or a subclass via :func:`classify_http`) on
    HTTP errors and :class:`ProviderUnavailable` on network failures.
    """
    from urllib.parse import urlparse
    import urllib.error
    import urllib.request

    parsed = urlparse(url)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise ProviderHTTPError(
            0, url, f"scheme '{parsed.scheme or '?'}' not allowed")

    req_headers = {"User-Agent": _DEFAULT_UA, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - scheme allowlisted
            status = int(getattr(resp, "status", 200) or 200)
            if status >= 400:
                _raise_for_status(status, url)
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ProviderUnavailable(
                        f"{sanitize_url(url)}: response exceeds "
                        f"{max_bytes} bytes")
                chunks.append(chunk)
            return b"".join(chunks)
    except ProviderError:
        raise
    except urllib.error.HTTPError as exc:  # pragma: no cover - urlopen raises for >=400
        _raise_for_status(exc.code, url)
    except (OSError, ValueError) as exc:
        raise ProviderUnavailable(
            sanitize_error_text(f"{url}: {exc}")) from None


def _raise_for_status(status: int, url: str) -> None:
    exc_cls = classify_http(status)
    if exc_cls is ProviderHTTPError:
        raise ProviderHTTPError(status, url)
    raise exc_cls(f"HTTP {status} for {sanitize_url(url)}")
