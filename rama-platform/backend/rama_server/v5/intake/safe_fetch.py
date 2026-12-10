"""SSRF-hardened URL fetch adapter for V5 source intake.

Routes intake URL capture/inspect/browse through the OWIS safe-fetch
gateway (``rama_server.v4.owis.fetch`` + ``safe_url``) instead of the
legacy ``knowledge.connectors.fetch_url_content`` urllib path, which had a
check-then-fetch TOCTOU (``_assert_public_url`` resolved DNS, then urllib
re-resolved and auto-followed redirects with no per-hop revalidation).

The OWIS fetcher provides: http/https only, no embedded credentials,
allowlisted ports, connect-time DNS resolution + IP pinning via
``_PolicyNetworkBackend`` (every resolved address must be globally
routable), and manual redirect following with full revalidation of every
hop.

Unlike ``owis.fetch.fetch_url`` — which hashes the body and discards it —
this adapter streams the decoded body to a snapshot file so the intake
versioned-capture contract (bytes + sha256 + content_type persisted under
``data_root/intake/snapshots/``) is preserved. The same policy transport,
per-hop ``validate_url`` checks, byte cap and redirect budget are reused;
only the body sink differs (disk instead of memory-then-drop).

Honesty contract: every outcome is reported via ``SafeFetchResult.status``
(``fetched``/``partial``/``metadata_only``/``blocked``/``failed`` — the
OWIS ``FetchStatus`` vocabulary). If the OWIS fetcher cannot be imported
(e.g. ``httpx``/``httpcore`` missing) the result is ``failed`` — callers
MUST surface that and must never fall back to urllib.
"""
from __future__ import annotations

import hashlib
import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

log = logging.getLogger("rama.v5.intake.safe_fetch")

#: Intake snapshot byte ceiling — matches the legacy connector fetch cap
#: (``connectors.URL_FETCH_MAX_BYTES``) so existing capture behaviour is
#: preserved while gaining the hardened transport.
INTAKE_FETCH_MAX_BYTES = 20 * 1024 * 1024
INTAKE_FETCH_TIMEOUT = 15.0
INTAKE_FETCH_OVERALL_TIMEOUT = 60.0

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


@dataclass
class SafeFetchResult:
    """Outcome of an intake URL fetch.

    ``status`` is the OWIS ``FetchStatus`` string value. ``path`` /
    ``filename`` / ``sha256`` / ``size`` are populated only for a complete
    ``fetched`` body written under ``dest_dir``.
    """

    status: str
    requested_url: str
    final_url: str = ""
    redirect_chain: list[str] = field(default_factory=list)
    status_code: int | None = None
    mime: str | None = None
    content_type: str = ""
    path: Path | None = None
    filename: str | None = None
    size: int = 0
    sha256: str | None = None
    error: str | None = None


def _owis() -> tuple[Any, Any, Any, Any]:
    """Lazy OWIS imports — keeps this module importable (and intake
    local_doc/api flows alive) when the fetcher's deps are absent."""
    from rama_server.v4.owis import fetch as owis_fetch
    from rama_server.v4.owis.contracts import FetchStatus
    from rama_server.v4.owis.safe_url import BlockedURL, validate_url
    return owis_fetch, FetchStatus, BlockedURL, validate_url


def default_policy() -> Any:
    """FetchPolicy tuned for intake snapshots (bytes persisted to disk)."""
    _, _, _, _ = _owis()  # raises ImportError honestly if unavailable
    from rama_server.v4.owis.fetch import FetchPolicy
    return FetchPolicy(
        max_bytes=INTAKE_FETCH_MAX_BYTES,
        timeout_seconds=INTAKE_FETCH_TIMEOUT,
        overall_timeout_seconds=INTAKE_FETCH_OVERALL_TIMEOUT,
    )


def _result(status: str, url: str, **kw: Any) -> SafeFetchResult:
    if "chain" in kw:
        kw["redirect_chain"] = kw.pop("chain")
    return SafeFetchResult(status=status, requested_url=url, **kw)


def _filename_for(headers: Any, url: str) -> str:
    """Best-effort safe filename, reusing the connector helpers so the
    snapshot naming contract (``<sha16>_<name>`` + parser-known ext) is
    unchanged."""
    from ...knowledge import connectors
    filename = connectors._response_filename(headers, url)  # noqa: SLF001
    mime = ""
    try:
        mime = (headers.get("content-type", "") or "").split(";")[0].strip().lower()
    except Exception:  # noqa: BLE001
        mime = ""
    if Path(filename).suffix.lower() not in connectors._default_extensions():  # noqa: SLF001
        ext = connectors._CONTENT_TYPE_EXT.get(mime, "")  # noqa: SLF001
        if ext:
            filename = connectors._safe_filename(Path(filename).stem + ext)  # noqa: SLF001
    return filename


def _open_stream(client: Any, url: str, policy: Any) -> Any:
    owis_fetch, _, _, _ = _owis()
    return client.stream("GET", url, headers=owis_fetch._request_headers(policy))  # noqa: SLF001


def fetch_url_to_file(url: str, dest_dir: Path, *,
                      policy: Any | None = None) -> SafeFetchResult:
    """Safely fetch ``url`` and stream the decoded body to ``dest_dir``.

    Mirrors ``owis.fetch.fetch_url`` hop-for-hop (static ``validate_url``
    per hop, connect-time DNS/IP validation + pinning inside the policy
    transport, manual redirect following, decoded-byte cap, overall
    deadline) but retains the body on disk. Never raises for policy or
    network failures — the outcome is encoded in ``result.status``.
    """
    try:
        import httpx  # noqa: PLC0415 - fetcher dep, checked honestly
        owis_fetch, FetchStatus, BlockedURL, validate_url = _owis()
    except Exception as exc:  # noqa: BLE001 - honest unavailability
        return _result("failed", url, error=f"safe fetch unavailable: {exc}")
    try:
        policy = policy or default_policy()
    except Exception as exc:  # noqa: BLE001
        return _result("failed", url, error=f"safe fetch unavailable: {exc}")

    dest = Path(dest_dir)
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _result("failed", url, error=f"dest dir: {exc}")

    started = time.monotonic()
    chain: list[str] = []
    current = url

    def _deadline_exceeded() -> bool:
        return (time.monotonic() - started) > policy.overall_timeout_seconds

    try:
        client = owis_fetch._build_client(policy)  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001
        return _result("failed", url, error=f"client init: {exc}")

    with client:
        for hop in range(policy.max_redirects + 1):
            if _deadline_exceeded():
                return _result("failed", current, chain=chain,
                               final_url=current,
                               error="overall timeout exceeded")
            try:
                validate_url(current, policy.url_policy)
            except BlockedURL as exc:
                return _result("blocked", url, chain=chain,
                               final_url=current, error=str(exc))
            chain.append(current)

            try:
                with _open_stream(client, current, policy) as resp:
                    status_code = resp.status_code
                    mime = owis_fetch._mime_of(resp.headers.get("content-type"))  # noqa: SLF001
                    content_length = resp.headers.get("content-length")
                    try:
                        content_length = int(content_length) if content_length else None
                    except ValueError:
                        content_length = None

                    if status_code in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            return _result(
                                "metadata_only", url, chain=chain,
                                final_url=current, status_code=status_code,
                                mime=mime, error="redirect without Location")
                        if hop == policy.max_redirects:
                            return _result(
                                "partial", url, chain=chain, final_url=current,
                                status_code=status_code, mime=mime,
                                error=f"redirect limit ({policy.max_redirects}) exceeded")
                        current = urljoin(current, location)
                        continue

                    if status_code >= 400:
                        return _result(
                            "metadata_only", url, chain=chain, final_url=current,
                            status_code=status_code, mime=mime,
                            error=f"HTTP {status_code}")

                    if not owis_fetch._mime_allowed(mime, policy):  # noqa: SLF001
                        return _result(
                            "metadata_only", url, chain=chain, final_url=current,
                            status_code=status_code, mime=mime,
                            error=f"content-type {mime!r} not in allowlist")

                    filename = _filename_for(resp.headers, current)
                    hasher = hashlib.sha256()
                    part = dest / f".part-{uuid.uuid4().hex}"
                    size = 0
                    truncated = False
                    read_error: str | None = None
                    content_type = ""
                    try:
                        content_type = (resp.headers.get("content-type", "")
                                        or "").split(";")[0].strip().lower()
                        with part.open("wb") as fh:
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
                                fh.write(chunk)
                                hasher.update(chunk)
                                size += len(chunk)
                                if truncated:
                                    break
                    except Exception as exc:  # noqa: BLE001 - transport/decode
                        read_error = f"read error: {exc}"

                    if read_error or truncated or size == 0:
                        try:
                            part.unlink(missing_ok=True)
                        except OSError:
                            pass
                        if read_error and size == 0:
                            return _result("failed", url, chain=chain,
                                           final_url=current,
                                           status_code=status_code, mime=mime,
                                           error=read_error)
                        if size == 0 and not read_error:
                            return _result("failed", url, chain=chain,
                                           final_url=current,
                                           status_code=status_code, mime=mime,
                                           error="empty response")
                        return _result("partial", url, chain=chain,
                                       final_url=current, status_code=status_code,
                                       mime=mime, content_type=content_type,
                                       size=size,
                                       sha256=hasher.hexdigest() if size else None,
                                       error=(read_error
                                              or "response exceeds byte cap"))

                    # Promote the part file to its content-addressed name —
                    # same ``<sha16>_<filename>`` contract as before.
                    out = dest / f"{hasher.hexdigest()[:16]}_{filename}"
                    try:
                        part.replace(out)
                    except OSError:
                        # Same bytes re-captured: reuse the existing file.
                        try:
                            part.unlink(missing_ok=True)
                        except OSError:
                            pass
                    return _result(
                        "fetched", url, chain=chain, final_url=current,
                        status_code=status_code, mime=mime,
                        content_type=content_type,
                        path=out, filename=filename, size=size,
                        sha256=hasher.hexdigest(),
                        error=read_error)

            except (BlockedURL, owis_fetch._BlockedAddress) as exc:  # noqa: SLF001
                return _result("blocked", url, chain=chain,
                               final_url=current, error=str(exc))
            except Exception as exc:  # noqa: BLE001 - httpx errors, DNS, OS
                if isinstance(exc, httpx.TimeoutException):
                    return _result("failed", url, chain=chain,
                                   final_url=current, error=f"timeout: {exc}")
                if isinstance(exc, httpx.HTTPError):
                    return _result("failed", url, chain=chain,
                                   final_url=current,
                                   error=f"transport error: {exc}")
                return _result("failed", url, chain=chain,
                               final_url=current, error=f"network error: {exc}")

    return _result("failed", url, chain=chain, final_url=current,
                   error="redirect limit exceeded")


def probe_url(url: str, *, policy: Any | None = None) -> SafeFetchResult:
    """Transient reachability probe — headers/redirects only, body never read.

    Same SSRF guarantees as :func:`fetch_url_to_file` (per-hop
    ``validate_url`` + connect-time DNS/IP pinning) but stops at the first
    non-redirect response and reports status/mime/chain without storing
    anything. ``status_code`` is populated for any completed response;
    ``status`` is ``blocked``/``failed``/``metadata_only``.
    """
    try:
        owis_fetch, FetchStatus, BlockedURL, validate_url = _owis()
    except Exception as exc:  # noqa: BLE001
        return _result("failed", url, error=f"safe fetch unavailable: {exc}")
    try:
        policy = policy or default_policy()
    except Exception as exc:  # noqa: BLE001
        return _result("failed", url, error=f"safe fetch unavailable: {exc}")

    chain: list[str] = []
    current = url
    try:
        client = owis_fetch._build_client(policy)  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001
        return _result("failed", url, error=f"client init: {exc}")

    with client:
        for hop in range(policy.max_redirects + 1):
            try:
                validate_url(current, policy.url_policy)
            except BlockedURL as exc:
                return _result("blocked", url, chain=chain,
                               final_url=current, error=str(exc))
            chain.append(current)
            try:
                with _open_stream(client, current, policy) as resp:
                    status_code = resp.status_code
                    mime = owis_fetch._mime_of(resp.headers.get("content-type"))  # noqa: SLF001
                    if status_code in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            return _result("metadata_only", url, chain=chain,
                                           final_url=current,
                                           status_code=status_code, mime=mime,
                                           error="redirect without Location")
                        if hop == policy.max_redirects:
                            return _result("partial", url, chain=chain,
                                           final_url=current,
                                           status_code=status_code, mime=mime,
                                           error="redirect limit exceeded")
                        current = urljoin(current, location)
                        continue
                    return _result("metadata_only", url, chain=chain,
                                   final_url=current, status_code=status_code,
                                   mime=mime)
            except (BlockedURL, owis_fetch._BlockedAddress) as exc:  # noqa: SLF001
                return _result("blocked", url, chain=chain,
                               final_url=current, error=str(exc))
            except Exception as exc:  # noqa: BLE001
                return _result("failed", url, chain=chain,
                               final_url=current, error=f"{type(exc).__name__}: {exc}")
    return _result("failed", url, chain=chain, final_url=current,
                   error="redirect limit exceeded")
