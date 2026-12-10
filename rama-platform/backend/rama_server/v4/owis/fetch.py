"""OWIS safe-fetch gateway: ``fetch_url(url, policy) -> FetchResult``.

Production-grade SSRF-hardened HTTP(S) fetcher implementing the controls in
``docs/v4/packages/openweb_owis/06_SECURITY_AND_GOVERNANCE/SSRF_FETCH_AND_PARSER_SECURITY.md``:

* http/https only; embedded credentials, ``file:``/``ftp:``/``gopher:`` and
  non-allowlisted ports rejected before any socket is opened.
* DNS is resolved **at connect time** by a custom httpcore network backend
  (``_PolicyNetworkBackend``): every resolved address is validated and the TCP
  connection is pinned to a validated IP literal while TLS SNI/Host still use
  the real hostname. Because the pool keeps zero idle connections, *every*
  request — including each redirect hop — performs a fresh DNS resolution and
  re-validation (DNS-rebinding defence).
* Redirects are followed manually (max ``policy.max_redirects``, default 3)
  and every hop is revalidated end-to-end.
* Response limits: ``max_bytes`` on the *decoded* body (decompression-bomb
  cap), per-operation timeout plus an overall wall-clock deadline, and a
  content-type allowlist.
* Isolation: ``trust_env=False`` (no env proxies, no .netrc), an empty cookie
  jar, a fixed custom User-Agent, and no ambient credentials of any kind.
  Full OS-level sandboxing is a deployment concern; this module guarantees the
  application-layer boundary.

Status values mirror the OWIS ``FetchStatus`` contract
(``metadata_only | fetched | partial | blocked | failed`` — see
``04_DATA_CONTRACTS/CANONICAL_WEB_SOURCE_SCHEMA.json``).
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

import httpcore
import httpx
from httpcore._backends.sync import SyncBackend

from rama_server.v4.owis.contracts import FetchStatus
from rama_server.v4.owis.safe_url import (
    BlockedURL,
    UrlPolicy,
    resolve_and_validate_ips,
    validate_url,
)

__all__ = [
    "FetchPolicy",
    "FetchResult",
    "FetchStatus",
    "fetch_url",
]


# FetchStatus is imported from rama_server.v4.owis.contracts (the canonical
# OWIS enum: metadata_only | fetched | partial | blocked | failed) and
# re-exported here so callers have a single import surface.


@dataclass(frozen=True)
class FetchPolicy:
    """Tunables for :func:`fetch_url`. All limits are mandatory ceilings."""

    url_policy: UrlPolicy = field(default_factory=UrlPolicy)
    max_bytes: int = 2 * 1024 * 1024          # decoded body cap (decompression cap)
    timeout_seconds: float = 20.0             # per socket operation (connect/read/write)
    overall_timeout_seconds: float = 120.0    # wall-clock budget for the whole call
    max_redirects: int = 3
    max_text_chars: int = 200_000             # extracted-text cap
    user_agent: str = "RamaOWIS-SafeFetch/1.0 (+https://rama.local/owis)"
    # MIME families we are willing to ingest. Everything else yields a
    # metadata_only result — headers are recorded, body is discarded.
    allowed_mime_prefixes: tuple[str, ...] = (
        "text/",
        "application/pdf",
        "application/xhtml+xml",
        "application/json",
        "application/xml",
        "application/rss+xml",
        "application/atom+xml",
    )
    # text extraction for html/text bodies; PDF text extraction is opt-in
    # because it is heavier (runs the isolated rag parser subprocess).
    extract_text: bool = True
    extract_pdf_text: bool = False


@dataclass
class FetchResult:
    """Outcome of a fetch attempt. ``status`` is always a :class:`FetchStatus`."""

    status: FetchStatus
    final_url: str = ""
    redirect_chain: list[str] = field(default_factory=list)
    status_code: int | None = None
    mime: str | None = None
    content_length: int | None = None
    size_bytes: int = 0                      # decoded bytes actually stored
    sha256: str | None = None                # hex digest of decoded body
    text: str | None = None                  # extracted plain text, if any
    truncated: bool = False                  # byte/text cap was hit
    error: str | None = None


_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_HTML_MIMES = frozenset({"text/html", "application/xhtml+xml"})
_TEXT_MIMES = frozenset({"application/json", "application/xml",
                         "application/rss+xml", "application/atom+xml"})


class _BlockedAddress(Exception):
    """Internal: raised by the network backend when DNS yields a bad IP."""


def _mime_of(content_type: str | None) -> str | None:
    if not content_type:
        return None
    return content_type.split(";", 1)[0].strip().lower() or None


def _mime_allowed(mime: str | None, policy: FetchPolicy) -> bool:
    if mime is None:
        return False
    return any(mime == p or mime.startswith(p) for p in policy.allowed_mime_prefixes)


class _PolicyNetworkBackend(SyncBackend):
    """httpcore backend that validates DNS at connect time and pins the IP.

    ``connect_tcp`` is invoked once per new connection. It resolves the
    origin hostname, requires *every* answer to be a public address, then
    connects to the first validated literal. TLS still terminates against the
    real hostname because httpcore performs the TLS handshake with the origin
    host, independent of the TCP destination we hand it here.
    """

    def __init__(self, url_policy: UrlPolicy) -> None:
        super().__init__()
        self._url_policy = url_policy

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ips = resolve_and_validate_ips(host, port, self._url_policy)
        last_exc: Exception | None = None
        for ip in ips:
            try:
                return super().connect_tcp(
                    ip, port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (_BlockedAddress, BlockedURL):
                raise
            except Exception as exc:  # try the next validated address
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise httpcore.ConnectError(f"No route to {host}:{port}")


def _build_client(policy: FetchPolicy) -> httpx.Client:
    """Client with a policy-enforcing transport and zero ambient state."""
    limits = httpx.Limits(max_connections=8, max_keepalive_connections=0,
                          keepalive_expiry=0.0)
    transport = httpx.HTTPTransport(
        trust_env=False,          # no HTTP(S)_PROXY env vars, no .netrc
        http1=True,
        http2=False,              # keep the parser surface small
        limits=limits,
    )
    # Swap in a ConnectionPool whose network backend performs connect-time
    # DNS validation + IP pinning. Reusing the pool's SSL context keeps the
    # default verified TLS configuration.
    old_pool = transport._pool  # noqa: SLF001 - deliberate transport surgery
    transport._pool = httpcore.ConnectionPool(  # noqa: SLF001
        ssl_context=old_pool._ssl_context,      # noqa: SLF001
        max_connections=limits.max_connections,
        max_keepalive_connections=0,
        keepalive_expiry=0.0,
        http1=True,
        http2=False,
        network_backend=_PolicyNetworkBackend(policy.url_policy),
    )
    return httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(
            policy.timeout_seconds,
            connect=min(policy.timeout_seconds, 10.0),
        ),
        follow_redirects=False,   # redirects are revalidated manually
        trust_env=False,
        cookies=httpx.Cookies(),  # explicit empty jar — never persists
    )


def _request_headers(policy: FetchPolicy) -> dict[str, str]:
    return {
        "User-Agent": policy.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/pdf,"
                  "text/plain;q=0.9,*/*;q=0.5",
        # No 'br': keeps decompression inside stdlib gzip/zlib territory and
        # avoids a hard brotli dependency for untrusted input.
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en;q=0.8",
    }


def _decode_body(body: bytes, headers: httpx.Headers) -> str:
    charset = None
    content_type = headers.get("content-type", "")
    for part in content_type.split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            charset = part.split("=", 1)[1].strip().strip('"')
            break
    for enc in (charset, "utf-8"):
        if not enc:
            continue
        try:
            return body.decode(enc, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def _extract_text(mime: str | None, body: bytes, headers: httpx.Headers,
                  policy: FetchPolicy) -> str | None:
    """Best-effort text extraction reusing ``rama_server.rag.parsers``."""
    if not policy.extract_text or not body:
        return None
    try:
        if mime in _HTML_MIMES:
            from rama_server.rag import parsers
            text = parsers._html_to_text(_decode_body(body, headers))  # noqa: SLF001
        elif mime and (mime.startswith("text/") or mime in _TEXT_MIMES):
            text = _decode_body(body, headers)
        elif mime == "application/pdf" and policy.extract_pdf_text:
            text = _extract_pdf_text(body, policy)
        else:
            return None
    except Exception:
        return None
    if text is None:
        return None
    return text[: policy.max_text_chars]


def _extract_pdf_text(body: bytes, policy: FetchPolicy) -> str | None:
    """Run the rag PDF parser in its isolated subprocess on a temp file."""
    from rama_server.rag import parsers

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(body)
        tmp_path = Path(tmp.name)
    try:
        timeout = max(5, min(60, int(policy.timeout_seconds)))
        sections = parsers.parse_binary_isolated(tmp_path, "pdf", timeout=timeout)
        return "\n\n".join(s.get("text", "") for s in sections if s.get("text"))
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _result(status: FetchStatus, *, url: str = "", chain: list[str] | None = None,
            error: str | None = None, **kw) -> FetchResult:
    return FetchResult(status=status, final_url=url,
                       redirect_chain=list(chain or []), error=error, **kw)


def fetch_url(url: str, policy: FetchPolicy | None = None) -> FetchResult:
    """Safely fetch ``url`` and return a :class:`FetchResult`.

    Never raises for policy or network failures — the outcome is encoded in
    ``result.status``. ``FetchStatus.BLOCKED`` means the URL/IP/redirect
    destination violated SSRF policy; ``FAILED`` means a transport or
    protocol error; ``METADATA_ONLY`` means the response was received but its
    content was not ingestible (HTTP error status, disallowed MIME);
    ``PARTIAL`` means the body was truncated by a limit; ``FETCHED`` is a
    complete ingestible response.
    """
    policy = policy or FetchPolicy()
    started = time.monotonic()
    chain: list[str] = []
    current = url

    def _deadline_exceeded() -> bool:
        return (time.monotonic() - started) > policy.overall_timeout_seconds

    try:
        client = _build_client(policy)
    except Exception as exc:  # transport construction should not fail, but be safe
        return _result(FetchStatus.FAILED, url=url, error=f"client init: {exc}")

    with client:
        for _hop in range(policy.max_redirects + 1):
            if _deadline_exceeded():
                return _result(FetchStatus.FAILED, url=current, chain=chain,
                               error="overall timeout exceeded")
            # Static validation on every hop — including every redirect target.
            try:
                validate_url(current, policy.url_policy)
            except BlockedURL as exc:
                return _result(FetchStatus.BLOCKED, url=current, chain=chain,
                               error=str(exc))
            chain.append(current)

            try:
                with client.stream("GET", current, headers=_request_headers(policy)) as resp:
                    status_code = resp.status_code
                    mime = _mime_of(resp.headers.get("content-type"))
                    content_length = resp.headers.get("content-length")
                    try:
                        content_length = int(content_length) if content_length else None
                    except ValueError:
                        content_length = None

                    # Redirect: do NOT read the body; revalidate the target on
                    # the next loop iteration (fresh DNS at connect time).
                    if status_code in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            return _result(
                                FetchStatus.METADATA_ONLY, url=current, chain=chain,
                                status_code=status_code, mime=mime,
                                content_length=content_length,
                                error="redirect without Location header")
                        if _hop == policy.max_redirects:
                            return _result(
                                FetchStatus.PARTIAL, url=current, chain=chain,
                                status_code=status_code, mime=mime,
                                content_length=content_length,
                                error=f"redirect limit ({policy.max_redirects}) exceeded")
                        current = urljoin(current, location)
                        continue

                    # Error statuses: metadata only, body deliberately unread.
                    if status_code >= 400:
                        return _result(
                            FetchStatus.METADATA_ONLY, url=current, chain=chain,
                            status_code=status_code, mime=mime,
                            content_length=content_length,
                            error=f"HTTP {status_code}")

                    if not _mime_allowed(mime, policy):
                        return _result(
                            FetchStatus.METADATA_ONLY, url=current, chain=chain,
                            status_code=status_code, mime=mime,
                            content_length=content_length,
                            error=f"content-type {mime!r} not in allowlist")

                    # Stream the decoded body under the byte cap. iter_bytes()
                    # applies gzip/deflate decoding, so max_bytes is also the
                    # decompression cap.
                    hasher = hashlib.sha256()
                    chunks: list[bytes] = []
                    size = 0
                    truncated = False
                    read_error: str | None = None
                    try:
                        for chunk in resp.iter_bytes():
                            if _deadline_exceeded():
                                truncated = True
                                read_error = "overall timeout exceeded"
                                break
                            if not chunk:
                                continue
                            remaining = policy.max_bytes - size
                            if len(chunk) > remaining:
                                chunk = chunk[:remaining]
                                truncated = True
                            chunks.append(chunk)
                            hasher.update(chunk)
                            size += len(chunk)
                            if truncated:
                                break
                    except httpx.DecodingError as exc:
                        read_error = f"unsupported content-encoding: {exc}"
                    except httpx.HTTPError as exc:
                        read_error = f"read error: {exc}"

                    body = b"".join(chunks)
                    if read_error and size == 0:
                        return _result(
                            FetchStatus.FAILED, url=current, chain=chain,
                            status_code=status_code, mime=mime,
                            content_length=content_length, error=read_error)
                    if read_error and size > 0:
                        truncated = True

                    text = _extract_text(mime, body, resp.headers, policy)
                    if text is not None and len(text) >= policy.max_text_chars:
                        truncated = True

                    status = (FetchStatus.PARTIAL if truncated else FetchStatus.FETCHED)
                    return _result(
                        status, url=current, chain=chain,
                        status_code=status_code, mime=mime,
                        content_length=content_length, size_bytes=size,
                        sha256=hasher.hexdigest() if size else None,
                        text=text, truncated=truncated,
                        error=read_error)

            except (BlockedURL, _BlockedAddress) as exc:
                # Raised by the network backend when connect-time DNS
                # resolution yields a blocked address.
                return _result(FetchStatus.BLOCKED, url=current, chain=chain,
                               error=str(exc))
            except httpx.TimeoutException as exc:
                return _result(FetchStatus.FAILED, url=current, chain=chain,
                               error=f"timeout: {exc}")
            except httpx.HTTPError as exc:
                return _result(FetchStatus.FAILED, url=current, chain=chain,
                               error=f"transport error: {exc}")
            except Exception as exc:
                # DNS failures (socket.gaierror), raw OS errors and anything
                # httpcore did not map are all fetch failures, never blocks.
                return _result(FetchStatus.FAILED, url=current, chain=chain,
                               error=f"network error: {exc}")

        return _result(FetchStatus.FAILED, url=current, chain=chain,
                       error="redirect limit exceeded")
