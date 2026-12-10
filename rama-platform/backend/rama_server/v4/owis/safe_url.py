"""URL and IP policy primitives for the OWIS safe-fetch gateway.

This module is the production counterpart of
``docs/v4/packages/openweb_owis/08_REFERENCE_CODE/python/safe_url_policy_scaffold.py``.
The scaffold only performs *static* URL checks and explicitly warns that it is
insufficient: a real SSRF defence must resolve DNS and validate every resolved
address **at connect time**, on every redirect hop.

Responsibilities:

* ``validate_url`` — static checks: http/https only, no embedded credentials,
  allowlisted ports, sane hostname, no control characters/backslashes.
* ``resolve_and_validate_ips`` — DNS resolution + IP classification. Every
  address returned by the resolver must be globally routable; loopback,
  private, link-local (incl. cloud metadata 169.254.169.254 / fe80::/10),
  multicast, reserved, unspecified and IPv4-mapped/6to4/Teredo-embedded
  private addresses are rejected. If *any* resolved address is bad the whole
  hostname is rejected (mixed-resolution / rebinding defence).

``fetch.py`` calls these both before issuing a request and inside its custom
httpcore network backend, so validation happens again at the moment the TCP
connection is opened — the TOCTOU window between "check" and "connect" is
closed for the initial request and re-opened (and re-closed) for every
redirect.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443, 8080})

_SCHEME_DEFAULT_PORT = {"http": 80, "https": 443}
_MAX_URL_LENGTH = 8192
_MAX_HOSTNAME_LENGTH = 253

# Hostnames must be plain DNS names or IP literals. We deliberately reject
# anything with characters that have historically caused parser differentials
# between URL validators and HTTP clients (backslash, whitespace, controls).
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9.\-]+$")


class BlockedURL(Exception):
    """Raised when a URL or resolved address violates fetch policy."""


@dataclass(frozen=True)
class UrlPolicy:
    """Static URL policy. DNS/IP policy lives in ``resolve_and_validate_ips``."""

    allowed_schemes: frozenset[str] = ALLOWED_SCHEMES
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS
    max_url_length: int = _MAX_URL_LENGTH


def _effective_port(parts, scheme: str) -> int:
    try:
        port = parts.port
    except ValueError as exc:
        raise BlockedURL(f"Malformed port in URL: {exc}") from exc
    return port if port is not None else _SCHEME_DEFAULT_PORT.get(scheme, -1)


def validate_url(url: str, policy: UrlPolicy | None = None) -> tuple[str, str, int]:
    """Statically validate ``url``.

    Returns ``(normalized_url, hostname, port)`` on success.
    Raises :class:`BlockedURL` on any policy violation. Does *not* resolve DNS —
    callers must still pass the hostname through ``resolve_and_validate_ips``
    at connect time.
    """
    policy = policy or UrlPolicy()
    if not isinstance(url, str) or not url:
        raise BlockedURL("URL must be a non-empty string")
    if len(url) > policy.max_url_length:
        raise BlockedURL("URL exceeds maximum length")
    # Reject control characters, whitespace and backslashes outright: several
    # HTTP clients historically disagree on how these are normalised, which is
    # a classic SSRF/redirect-smuggling vector.
    if any(ord(c) < 0x21 or ord(c) == 0x7F for c in url) or "\\" in url:
        raise BlockedURL("URL contains forbidden characters")

    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise BlockedURL(f"Malformed URL: {exc}") from exc

    scheme = (parts.scheme or "").lower()
    if scheme not in policy.allowed_schemes:
        raise BlockedURL(f"Scheme '{parts.scheme}' is not allowed (http/https only)")

    if parts.username is not None or parts.password is not None:
        raise BlockedURL("Embedded URL credentials are forbidden")
    # Belt-and-braces: catch userinfo that urlsplit may have folded into host.
    if "@" in (parts.netloc or ""):
        raise BlockedURL("Embedded URL credentials are forbidden")

    try:
        host = parts.hostname
    except ValueError as exc:
        raise BlockedURL(f"Malformed host: {exc}") from exc
    if not host:
        raise BlockedURL("URL must contain a hostname")
    host = host.rstrip(".").lower()
    if not host or len(host) > _MAX_HOSTNAME_LENGTH:
        raise BlockedURL("Hostname missing or too long")

    # IPv6 literals arrive without brackets via .hostname; plain DNS names must
    # match the conservative hostname shape. IP literals skip the regex.
    try:
        ipaddress.ip_address(host)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False
    if not is_ip_literal:
        try:
            host.encode("idna")
        except UnicodeError as exc:
            raise BlockedURL(f"Hostname is not valid IDNA: {exc}") from exc
        if not _HOSTNAME_RE.match(host):
            raise BlockedURL("Hostname contains forbidden characters")

    port = _effective_port(parts, scheme)
    if port not in policy.allowed_ports:
        raise BlockedURL(f"Port {port} is not allowed by policy")

    # Rebuild a canonical URL so downstream consumers never see userinfo or
    # oddities. Keep path/query verbatim (percent-encoding preserved).
    netloc = host if ":" not in host else f"[{host}]"
    if port != _SCHEME_DEFAULT_PORT[scheme]:
        netloc = f"{netloc}:{port}"
    normalized = f"{scheme}://{netloc}{parts.path or '/'}"
    if parts.query:
        normalized += f"?{parts.query}"
    return normalized, host, port


def _ip_blocked_reason(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """Return a human-readable block reason, or ``None`` if globally routable."""
    # IPv4-mapped IPv6 (e.g. ::ffff:127.0.0.1) must be judged by its embedded
    # IPv4 address, not by IPv6 rules.
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        # Judge purely by the embedded IPv4 address; a public mapping is fine.
        return _ip_blocked_reason(mapped)
    # 6to4 (2002::/16) and Teredo (2001::/32) embed IPv4 addresses that
    # ipaddress.is_global does not always vet; check the embedded address.
    if isinstance(ip, ipaddress.IPv6Address):
        six_to_four = getattr(ip, "sixtofour", None)
        if six_to_four is not None:
            reason = _ip_blocked_reason(six_to_four)
            if reason:
                return f"6to4-embedded {reason}"
        teredo = getattr(ip, "teredo", None)
        if teredo is not None:
            server = teredo[1] if isinstance(teredo, tuple) and len(teredo) > 1 else None
            if server is not None:
                reason = _ip_blocked_reason(ipaddress.IPv4Address(server))
                if reason:
                    return f"Teredo-embedded {reason}"
    for flag, label in (
        ("is_unspecified", "unspecified"),
        ("is_loopback", "loopback"),
        ("is_link_local", "link-local"),
        ("is_multicast", "multicast"),
        ("is_reserved", "reserved"),
        ("is_private", "private"),
    ):
        if getattr(ip, flag, False):
            return label
    if not ip.is_global:
        # Documentation ranges (192.0.2/24, 2001:db8::/32), CGNAT 100.64/10,
        # benchmarking 198.18/15, etc. — anything not globally routable.
        return "non-global"
    return None


def ip_blocked_reason(ip: str) -> str | None:
    """Public helper: classify a single IP literal string."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "unparseable IP"
    return _ip_blocked_reason(addr)


def resolve_and_validate_ips(
    host: str, port: int, policy: UrlPolicy | None = None
) -> list[str]:
    """Resolve ``host`` and return validated IP literals, or raise.

    * IP-literal hosts skip DNS and are classified directly.
    * DNS failures propagate as ``socket.gaierror`` (caller maps to "failed").
    * Any non-public resolved address raises :class:`BlockedURL`.
    * Requires *every* resolved address to be public — a hostname that
      round-robins between public and private space is rejected outright.
    """
    policy = policy or UrlPolicy()
    if port not in policy.allowed_ports:
        raise BlockedURL(f"Port {port} is not allowed by policy")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        reason = _ip_blocked_reason(literal)
        if reason:
            raise BlockedURL(f"IP literal {host} is blocked ({reason})")
        return [str(literal)]

    # IDNA-encode before resolution so unicode hostnames behave like the
    # HTTP client's wire format.
    try:
        lookup = host.encode("idna").decode("ascii")
    except UnicodeError:
        lookup = host
    infos = socket.getaddrinfo(lookup, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    seen: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        # Strip any IPv6 zone/scope id before classification.
        ip_str = ip_str.split("%", 1)[0]
        if ip_str not in seen:
            seen.add(ip_str)
            ips.append(ip_str)
    if not ips:
        raise socket.gaierror(f"DNS resolution for {host!r} returned no addresses")

    for ip_str in ips:
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            raise BlockedURL(f"Resolver returned unparseable address {ip_str!r}") from None
        reason = _ip_blocked_reason(addr)
        if reason:
            raise BlockedURL(
                f"Host {host!r} resolves to blocked address {ip_str} ({reason})"
            )
    return ips
