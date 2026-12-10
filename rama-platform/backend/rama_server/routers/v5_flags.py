"""V5 flags + contracts + session HTTP surface — additive, flag-gated,
auth-required."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from ..security import Principal, require_user
from ..v5.flags import effective_flags, flag_enabled
from ..v5.contracts import parse_urn, ResourceType

router = APIRouter(tags=["v5-flags"])


@router.get("/api/v5/flags")
def v5_flags(request: Request, p: Principal = Depends(require_user)) -> dict:
    """Effective V5 flag map for ops + client gating. Flags are NOT authz."""
    return {"flags": effective_flags(request.app.state.settings),
            "schema_version": "v5.contracts/1"}


@router.get("/api/v5/flags/{key:path}")
def v5_flag(key: str, request: Request,
            p: Principal = Depends(require_user)) -> dict:
    flags = effective_flags(request.app.state.settings)
    if key not in flags:
        from fastapi import HTTPException
        raise HTTPException(404, "Unknown flag.")
    return flags[key]


@router.get("/api/v5/urn/parse")
def urn_parse(urn: str, p: Principal = Depends(require_user)) -> dict:
    """Validate + decompose a rama:// URN (no resolution — read-only parse)."""
    from fastapi import HTTPException
    try:
        rtype, rid = parse_urn(urn)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"type": rtype.value, "id": rid, "urn": urn.strip()}


@router.get("/api/v5/session")
def v5_session(request: Request,
               p: Principal = Depends(require_user)) -> dict:
    """Authenticated session/identity context for the V5 shell (WP-06).

    Surfaces the EXISTING ``Principal`` — session cookie or ``rk_`` API key —
    resolved by the same ``require_user`` dependency as every V3/V4 route.
    No second identity system, no federated login: this is a read-only view
    of the identity the request already authenticated as.

    Flag-gated on ``v5.identity_links`` (the V5 identity flag). The auth
    dependency runs first, so the surface still requires authentication even
    when the flag is off; an authenticated caller with the flag off gets 404.
    """
    if not flag_enabled(request.app.state.settings, "v5.identity_links"):
        raise HTTPException(404, "Not Found.")
    user = p.user or {}
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
    return {
        "user_id": p.user_id,
        "username": user.get("username"),
        "display_name": name or user.get("username"),
        "role": "admin" if p.is_admin else "user",
        "via": p.via,
        "scopes": sorted(p.scopes),
        "email_verified": bool(user.get("email_verified")),
        "verification_required": bool(user.get("verification_required")),
        # CSRF token only exists for interactive sessions; API keys are
        # exempt from CSRF by design (scopes are the capability check).
        "csrf_token": p.csrf if p.via == "session" else None,
        "flag": "v5.identity_links",
        "schema_version": "v5.contracts/1",
    }


@router.get("/api/v5/resources/resolve")
def resource_resolve(urn: str, request: Request,
                     version: int | None = None,
                     p: Principal = Depends(require_user)) -> dict:
    """Resolve a rama:// URN to a typed resource (authz server-side).
    404 for missing/denied/unresolvable — existence never leaks."""
    from fastapi import HTTPException
    from ..v5.resources import resolve, ResolutionError, registered_types
    try:
        res = resolve(request, urn, p, version=version)
    except ResolutionError:
        raise HTTPException(404, "Resource not found.") from None
    return {"urn": urn, "type": res.ref.type.value, "id": res.ref.id,
            "state": res.state.value, "version": res.ref.version,
            "scope": res.ref.scope.model_dump(),
            "resolvable_types": registered_types(),
            "schema_version": "v5.contracts/1"}
