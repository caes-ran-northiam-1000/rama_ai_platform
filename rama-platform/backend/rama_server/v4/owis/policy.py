"""OWIS remote-data policy gate.

Implements the pre-call determinations required by
``06_SECURITY_AND_GOVERNANCE/REMOTE_DATA_AND_APPROVAL_POLICY.md``:

- actor and workspace identity;
- data classification of query and parameters;
- provider approval status (allowlist);
- purpose/budget hooks (budget fields live on the request/plan);
- per-call decision, persisted as decision-id + metadata only — never the
  query payload.

Default behavior:
- public/general queries allowed only through configured, allowlisted
  providers;
- queries containing private document excerpts are denied unless an explicit
  redaction/approval flag is present on the request;
- restricted data is denied unless an explicit approved policy flag exists;
- providers outside the allowlist are denied (owner/admin approval required).
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Protocol
from collections.abc import Iterable

from .approvals import (
    CATEGORY_PRIVATE_EXCERPT,
    CATEGORY_RESTRICTED,
    RemoteDataApprovalService,
    payload_hash_for_plan,
)
from .contracts import (
    DataCategory,
    PolicyDecision,
    PolicyOutcome,
    QueryPlan,
    SearchRequest,
    utcnow,
)

# Heuristic markers for private document excerpts smuggled into a web query.
# Production planners should set ``contains_private_excerpt`` explicitly; these
# patterns are a defense-in-depth backstop.
_PRIVATE_EXCERPT_PATTERNS = [
    re.compile(r"<{2,}\s*(excerpt|private|confidential)", re.IGNORECASE),
    re.compile(r"\[(excerpt|private excerpt|confidential)\]", re.IGNORECASE),
    re.compile(r"BEGIN (PRIVATE|CONFIDENTIAL|EXCERPT)"),
]
_LONG_QUOTE_RE = re.compile(r'"([^"]{240,})"')


class PolicyDecisionStore(Protocol):
    """Persistence for policy decisions — metadata only, no query payload."""

    def record(self, decision: PolicyDecision) -> None: ...

    def get(self, policy_decision_id: str) -> PolicyDecision | None: ...


class InMemoryPolicyDecisionStore:
    """Default store. Swap for a durable/audit-backed store in production."""

    def __init__(self) -> None:
        self._decisions: dict[str, PolicyDecision] = {}

    def record(self, decision: PolicyDecision) -> None:
        self._decisions[decision.policy_decision_id] = decision

    def get(self, policy_decision_id: str) -> PolicyDecision | None:
        return self._decisions.get(policy_decision_id)


class ActorContext:
    """Minimal actor identity for policy evaluation."""

    def __init__(self, actor_id: str, role: str = "user",
                 attributes: dict[str, Any] | None = None) -> None:
        self.actor_id = actor_id
        self.role = role
        self.attributes = dict(attributes or {})


class WorkspaceContext:
    """Minimal workspace scope for policy evaluation."""

    def __init__(self, workspace_id: str,
                 data_classification: str | None = None,
                 remote_data_policy: dict[str, Any] | None = None,
                 tenant_id: str | None = None) -> None:
        self.workspace_id = workspace_id
        self.data_classification = data_classification
        self.remote_data_policy = dict(remote_data_policy or {})
        self.tenant_id = tenant_id


def _looks_like_private_excerpt(text: str) -> bool:
    if not text:
        return False
    if any(p.search(text) for p in _PRIVATE_EXCERPT_PATTERNS):
        return True
    # A single very long verbatim quoted span is treated as a document excerpt.
    return bool(_LONG_QUOTE_RE.search(text))


class WebPolicy:
    """Per-call remote-data authorization for OWIS search/fetch.

    Parameters
    ----------
    provider_allowlist:
        Provider names approved for remote calls. ``None`` means "any provider
        the orchestrator was configured with"; an explicit set restricts to
        those names. New/unlisted providers are denied by default.
    store:
        Where decisions are persisted (id + metadata only).
    require_workspace:
        When True (default), empty workspace/actor ids are denied.
    """

    def __init__(
        self,
        provider_allowlist: Iterable[str] | None = None,
        store: PolicyDecisionStore | None = None,
        require_workspace: bool = True,
        clock=utcnow,
        approvals: RemoteDataApprovalService | None = None,
        dlp: Any | None = None,
    ) -> None:
        self.provider_allowlist = (
            set(provider_allowlist) if provider_allowlist is not None else None
        )
        self.store: PolicyDecisionStore = store or InMemoryPolicyDecisionStore()
        self.require_workspace = require_workspace
        self._clock = clock
        #: Server-side remote-data approval authority (SEC-002). When
        #: ``None``, sensitive categories can only pass via server-set plan
        #: flags (internal callers) — never via request-supplied values.
        self.approvals = approvals
        #: Optional ``v4.governance.dlp.DataLossPrevention`` preflight
        #: (GOV-001). When set, outbound query payloads are scanned before
        #: provider dispatch: ``block`` denies, ``redact`` rewrites the
        #: plan's outbound text.
        self.dlp = dlp

    # -- helpers -----------------------------------------------------------
    @staticmethod
    def _actor_id(actor: Any) -> str:
        if isinstance(actor, ActorContext):
            return actor.actor_id
        return str(actor)

    @staticmethod
    def _workspace_id(workspace: Any) -> str:
        if isinstance(workspace, WorkspaceContext):
            return workspace.workspace_id
        return str(workspace)

    @staticmethod
    def _workspace_classification(workspace: Any) -> str | None:
        if isinstance(workspace, WorkspaceContext):
            return workspace.data_classification
        return None

    @staticmethod
    def _tenant_id(workspace: Any) -> str:
        if isinstance(workspace, WorkspaceContext):
            return str(workspace.tenant_id or "")
        return ""

    def _deny(self, reason: str, rules: list[str], actor_id: str,
              workspace_id: str, providers: list[str],
              data_category: DataCategory = DataCategory.PUBLIC,
              approval_id: str | None = None) -> PolicyDecision:
        decision = PolicyDecision(
            policy_decision_id=uuid.uuid4().hex,
            outcome=PolicyOutcome.DENY,
            reason=reason,
            data_category=data_category,
            rules_evaluated=rules,
            actor_id=actor_id,
            workspace_id=workspace_id,
            provider_names=providers,
            decided_at=self._clock(),
            approval_id=approval_id,
        )
        self.store.record(decision)
        return decision

    def _allow(self, rules: list[str], actor_id: str, workspace_id: str,
               providers: list[str],
               data_category: DataCategory = DataCategory.PUBLIC,
               approval_id: str | None = None) -> PolicyDecision:
        decision = PolicyDecision(
            policy_decision_id=uuid.uuid4().hex,
            outcome=PolicyOutcome.ALLOW,
            reason="allowed by remote-data policy",
            data_category=data_category,
            rules_evaluated=rules,
            actor_id=actor_id,
            workspace_id=workspace_id,
            provider_names=providers,
            decided_at=self._clock(),
            approval_id=approval_id,
        )
        self.store.record(decision)
        return decision

    # -- classification -----------------------------------------------------
    def classify_data_category(
        self,
        query_plan: QueryPlan,
        workspace: Any = None,
    ) -> DataCategory:
        """Classify the data category of a planned external call."""
        classification = (
            query_plan.data_classification
            or self._workspace_classification(workspace)
            or ""
        ).lower()
        if classification in {"restricted", "confidential", "secret"}:
            return DataCategory.RESTRICTED
        texts = [query_plan.original_query, *query_plan.rewritten_queries]
        if query_plan.contains_private_excerpt or any(
            _looks_like_private_excerpt(t) for t in texts
        ):
            return DataCategory.PRIVATE_EXCERPT
        return DataCategory.PUBLIC

    # -- gate ---------------------------------------------------------------
    def authorize_search(
        self,
        actor: Any,
        workspace: Any,
        query_plan: QueryPlan,
    ) -> PolicyDecision:
        """Authorize one external search call. Always persists a decision."""
        rules: list[str] = []
        actor_id = self._actor_id(actor)
        workspace_id = self._workspace_id(workspace)
        providers = list(query_plan.provider_names)

        rules.append("identity.workspace_scope")
        if self.require_workspace and (not actor_id or not workspace_id):
            return self._deny(
                "actor and workspace identity are required for remote calls",
                rules, actor_id, workspace_id, providers,
            )

        rules.append("data_classification")
        category = self.classify_data_category(query_plan, workspace)

        consumed_approval: str | None = None
        if category == DataCategory.RESTRICTED:
            rules.append("remote_data.restricted_deny_unless_approved")
            approved = query_plan.restricted_approved or bool(
                isinstance(workspace, WorkspaceContext)
                and workspace.remote_data_policy.get("allow_restricted_remote")
            )
            if not approved:
                approval = self._verify_remote_approval(
                    query_plan, actor_id, workspace_id,
                    self._tenant_id(workspace), providers,
                    category=DataCategory.RESTRICTED)
                if approval is not None:
                    approved = True
                    consumed_approval = approval.approval_id
            if not approved:
                return self._deny(
                    "restricted data may not be sent to remote providers "
                    "without an explicit approved policy",
                    rules, actor_id, workspace_id, providers,
                    data_category=category,
                )
            rules.append("remote_data.restricted_approved")

        if category == DataCategory.PRIVATE_EXCERPT:
            rules.append("remote_data.private_excerpt_deny_unless_approved")
            # Approval flags live on the plan — populated ONLY by trusted
            # server-side code or by a verified remote-data approval (the
            # request body can never set them; see authorize_request).
            approved = query_plan.private_excerpt_approved or bool(
                isinstance(workspace, WorkspaceContext)
                and workspace.remote_data_policy.get(
                    "allow_private_excerpt_remote"
                )
            )
            if not approved:
                approval = self._verify_remote_approval(
                    query_plan, actor_id, workspace_id,
                    self._tenant_id(workspace), providers,
                    category=DataCategory.PRIVATE_EXCERPT)
                if approval is not None:
                    approved = True
                    consumed_approval = approval.approval_id
            if not approved:
                return self._deny(
                    "query contains private document excerpts; remote "
                    "processing is blocked by default (redact or obtain "
                    "explicit approval first)",
                    rules, actor_id, workspace_id, providers,
                    data_category=category,
                )
            rules.append("remote_data.private_excerpt_approved")

        rules.append("provider.allowlist")
        if not providers:
            return self._deny(
                "no providers configured for the query plan",
                rules, actor_id, workspace_id, providers, data_category=category,
            )
        if self.provider_allowlist is not None:
            unlisted = [p for p in providers if p not in self.provider_allowlist]
            if unlisted:
                return self._deny(
                    f"providers not on the approved allowlist: {sorted(unlisted)}; "
                    "new provider or scope escalation requires owner/admin approval",
                    rules, actor_id, workspace_id, providers,
                    data_category=category,
                )

        rules.append("budget.rate_limit.deferred")
        # Budget/rate-limit enforcement is applied per-call by the orchestrator
        # quotas; the policy records that the check point was evaluated.
        return self._allow(rules, actor_id, workspace_id, providers,
                           data_category=category,
                           approval_id=consumed_approval)

    # -- server-side approval resolution (SEC-002) -------------------------
    def _verify_remote_approval(
        self,
        query_plan: QueryPlan,
        actor_id: str,
        workspace_id: str,
        tenant_id: str,
        providers: list[str],
        *,
        category: DataCategory,
    ):
        """Resolve ``plan.remote_data_approval_id`` against the approval
        service. Returns the consumed :class:`RemoteDataApproval` or None.

        Every binding is verified inside the service: actor, workspace,
        tenant, provider set, exact payload hash, category coverage, expiry,
        revocation and bounded use. A failed verification consumes nothing.
        """
        approval_id = getattr(query_plan, "remote_data_approval_id", None)
        if not approval_id or self.approvals is None:
            return None
        category_value = (
            CATEGORY_RESTRICTED if category == DataCategory.RESTRICTED
            else CATEGORY_PRIVATE_EXCERPT
        )
        return self.approvals.verify(
            approval_id,
            actor_id=actor_id,
            workspace_id=workspace_id,
            tenant_id=tenant_id,
            providers=providers,
            payload_hash=payload_hash_for_plan(
                query_plan.original_query,
                query_plan.rewritten_queries,
            ),
            category=category_value,
            consume=True,
        )

    # Convenience wrapper mirroring the task signature used by the orchestrator.
    def authorize_request(
        self,
        request: SearchRequest,
        query_plan: QueryPlan,
    ) -> PolicyDecision:
        """Authorize a SearchRequest's query plan end-to-end.

        SEC-002: ``request.private_excerpt_approved`` /
        ``request.restricted_approved`` are NEVER consulted — request flags
        are untrusted client input. Approval flags are honored only when
        set on the *plan* by trusted server-side code, or when a verified
        :class:`RemoteDataApprovalService` record referenced via
        ``request.remote_data_approval_id`` arms them inside
        :meth:`authorize_search`.

        GOV-001: when a DLP scanner is configured, the outbound payload
        (original + rewritten queries) is checked *before* dispatch —
        ``block`` produces a deny decision; ``redact`` rewrites the plan's
        outbound text and marks ``plan.dlp_redacted`` so the orchestrator
        sends the redacted copy to providers.
        """
        # 1. Request approval flags are untrusted — deliberately NOT copied
        #    onto the plan. ``plan.remote_data_approval_id`` carries the
        #    server-verifiable approval reference instead.
        actor_id = self._actor_id(request.actor_id)
        workspace_id = self._workspace_id(request.workspace_id)
        tenant_id = str(getattr(request, "tenant_id", "") or "")
        workspace = WorkspaceContext(
            workspace_id,
            tenant_id=tenant_id or None,
        )

        # 2. DLP preflight on the exact outbound payload (GOV-001).
        rules: list[str] = []
        if self.dlp is not None:
            payload = {
                "query": query_plan.original_query,
                "rewritten_queries": list(query_plan.rewritten_queries or []),
            }
            dlp_decision = self.dlp.check_outbound(
                payload,
                context="provider_search",
                actor_id=actor_id or None,
                workspace_id=workspace_id or None,
                tenant_id=tenant_id or None,
            )
            if dlp_decision.blocked:
                return self._deny(
                    "dlp_blocked: outbound payload contains secret-class "
                    "material denied by data-loss-prevention policy",
                    ["dlp.provider_search", "dlp.block"],
                    actor_id, workspace_id,
                    list(query_plan.provider_names or []),
                )
            if dlp_decision.action == "redact":
                safe = self.dlp.redact_payload(payload)
                if isinstance(safe, dict):
                    query_plan.original_query = str(safe.get("query") or "")
                    query_plan.rewritten_queries = [
                        str(q) for q in (safe.get("rewritten_queries") or [])
                    ]
                    query_plan.dlp_redacted = True
                    rules.append("dlp.provider_search.redact")

        # 3. Delegate to the standard gate. Approval flags reach the plan
        #    only via plan.remote_data_approval_id verified inside
        #    authorize_search (or via trusted internal plan flags).
        decision = self.authorize_search(actor_id, workspace, query_plan)
        if rules:
            # Merge DLP rule markers into the persisted decision record.
            merged = list(decision.rules_evaluated or [])
            for r in rules:
                if r not in merged:
                    merged.insert(0, r)
            try:
                decision.rules_evaluated = merged
                self.store.record(decision)  # re-persist merged view
            except Exception:  # noqa: BLE001 - audit merge is best-effort
                pass
        return decision
