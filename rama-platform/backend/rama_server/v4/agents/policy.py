"""Deny-by-default tool authorization for v4 agents.

Ported from ``docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/
agent_policy.py`` with two additions required by the agent framework spec:

- ``ApprovalToken`` — approval is scoped, time-bound and bound to a specific
  action payload hash (see 07/APPROVAL_AND_EVALUATION.md: "Approval is not
  authorization").
- ``evaluate_tool_call`` — non-raising variant that returns a
  ``PolicyDecision`` so callers can audit every decision.

``authorize_tool_call`` keeps the scaffold's exact signature and raising
semantics for drop-in compatibility.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolGrant:
    """Permission grant: which tool, which data scopes, side-effect policy."""
    tool_id: str
    scopes: frozenset[str] = frozenset()
    side_effecting: bool = False
    requires_approval: bool = False

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ToolGrant":
        if isinstance(raw, str):
            return cls(tool_id=raw)
        scopes = raw.get("scopes") or raw.get("data_scopes") or ()
        return cls(
            tool_id=str(raw.get("tool_id") or raw.get("id") or ""),
            scopes=frozenset(str(s) for s in scopes),
            side_effecting=bool(raw.get("side_effecting", False)),
            requires_approval=bool(raw.get("requires_approval", False)),
        )


@dataclass(frozen=True)
class ApprovalToken:
    """A scoped, expiring, payload-bound approval.

    ``payload_hash`` binds the approval to a specific action payload (e.g.
    sha256 of canonical JSON of the tool arguments) so an approval cannot be
    replayed against a different action.
    """
    token_id: str
    tool_id: str
    scope: str
    payload_hash: str | None = None
    granted_by: str | None = None
    expires_at: float | None = None  # epoch seconds; None = no expiry
    revoked: bool = False

    @classmethod
    def issue(cls, *, token_id: str, tool_id: str, scope: str,
              payload: Any = None, granted_by: str | None = None,
              ttl_seconds: float | None = None,
              now: float | None = None) -> "ApprovalToken":
        payload_hash = None
        if payload is not None:
            payload_hash = hashlib.sha256(
                json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
        base = time.time() if now is None else now
        return cls(
            token_id=token_id,
            tool_id=tool_id,
            scope=scope,
            payload_hash=payload_hash,
            granted_by=granted_by,
            expires_at=(base + ttl_seconds) if ttl_seconds is not None else None,
        )


def payload_hash(payload: Any) -> str:
    """Canonical hash used to bind approvals to action payloads."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str
    tool_id: str
    scope: str
    required_approval: bool = False


def _matching_grant(requested_tool: str, grants: tuple[ToolGrant, ...]) -> ToolGrant | None:
    return next((g for g in grants if g.tool_id == requested_tool), None)


def _approval_ok(grant: ToolGrant, requested_scope: str, requested_tool: str,
                 payload: Any, approval_tokens: Any,
                 now: float | None = None) -> tuple[bool, str | None]:
    """Return (ok, token_id_or_reason). Only called when approval is required."""
    approval_tokens = _norm_tokens(approval_tokens)
    if not approval_tokens:
        return False, "no approval token supplied"
    ts = time.time() if now is None else now
    want_hash = payload_hash(payload)
    for tok in approval_tokens:
        if tok.revoked:
            continue
        if tok.expires_at is not None and tok.expires_at <= ts:
            continue
        if tok.tool_id != requested_tool or tok.scope != requested_scope:
            continue
        if tok.payload_hash is not None and tok.payload_hash != want_hash:
            continue  # bound to a different payload — not reusable
        return True, tok.token_id
    return False, "no valid approval token for tool+scope+payload"


def _norm_grants(grants: Any) -> tuple[ToolGrant, ...]:
    if grants is None:
        return ()
    if isinstance(grants, ToolGrant):
        return (grants,)
    if isinstance(grants, (str, dict)):
        return (ToolGrant.from_dict(grants),)
    return tuple(grants)


def _norm_tokens(tokens: Any) -> tuple[ApprovalToken, ...] | None:
    if tokens is None:
        return None
    if isinstance(tokens, ApprovalToken):
        return (tokens,)
    return tuple(tokens)


def evaluate_tool_call(*, requested_tool: str, requested_scope: str,
                       grants: tuple[ToolGrant, ...] | list[ToolGrant] | ToolGrant | Any,
                       approval_tokens: tuple[ApprovalToken, ...] | list[ApprovalToken] | ApprovalToken | None = None,
                       payload: Any = None,
                       now: float | None = None) -> PolicyDecision:
    """Non-raising authorization check. Deny-by-default."""
    grant = _matching_grant(requested_tool, _norm_grants(grants))
    if grant is None:
        return PolicyDecision(False, "Tool is not granted to this agent",
                              requested_tool, requested_scope)
    if requested_scope and requested_scope not in grant.scopes:
        return PolicyDecision(False, "Requested data scope is not granted",
                              requested_tool, requested_scope)
    needs_approval = grant.side_effecting and grant.requires_approval
    if needs_approval:
        ok, detail = _approval_ok(grant, requested_scope, requested_tool,
                                  payload, approval_tokens, now=now)
        if not ok:
            return PolicyDecision(False, f"A valid approval is required ({detail})",
                                  requested_tool, requested_scope,
                                  required_approval=True)
    return PolicyDecision(True, "granted", requested_tool, requested_scope,
                          required_approval=needs_approval)


def authorize_tool_call(*, requested_tool: str, requested_scope: str,
                        grants: tuple[ToolGrant, ...],
                        approval_granted: bool = False,
                        approval_tokens: tuple[ApprovalToken, ...] | list[ApprovalToken] | None = None,
                        payload: Any = None,
                        now: float | None = None) -> None:
    """Scaffold-compatible raising check (deny-by-default).

    ``approval_granted=True`` is the scaffold's coarse flag; when
    ``approval_tokens`` are supplied they are verified properly (scope +
    payload binding + expiry). A bare ``approval_granted`` only satisfies the
    check when no tokens are provided — callers that need real assurance
    should pass tokens.
    """
    decision = evaluate_tool_call(
        requested_tool=requested_tool,
        requested_scope=requested_scope,
        grants=grants,
        approval_tokens=approval_tokens,
        payload=payload,
        now=now,
    )
    if decision.allowed:
        return
    # Scaffold parity: a bare ``approval_granted`` flag satisfies the check only
    # when no verifiable tokens were supplied (coarse, caller-attested path).
    if decision.required_approval and approval_granted and not approval_tokens:
        return
    raise PermissionError(decision.reason)


def verify_approval(token: ApprovalToken, *, tool_id: str, scope: str,
                    payload: Any = None, now: float | None = None) -> bool:
    """Standalone check that a single token authorizes a specific call."""
    ok, _ = _approval_ok(
        ToolGrant(tool_id=tool_id, scopes=frozenset({scope}),
                  side_effecting=True, requires_approval=True),
        scope, tool_id, payload, (token,), now=now,
    )
    return ok
