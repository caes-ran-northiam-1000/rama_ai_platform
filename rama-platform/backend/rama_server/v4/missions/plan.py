"""Mission → plan generation (v1).

Decomposes a mission's goal into an executable plan artifact. v1 is
heuristic/template-based; an optional LLM callable can be supplied behind the
``use_llm`` flag. Produces a plan artifact, stores it on the mission
(``plan_json``/``plan_version``/``plan_hash``) and transitions the mission to
``awaiting_approval``. Plan generation is NOT plan approval — execution must
still pass through the approval/authorization path.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from collections.abc import Callable

from ._common import (
    ForbiddenError,
    InvalidTransitionError,
    MissionError,
    Principal,
    dumps,
    loads,
)
from .service import MissionService

# Statuses from which a (re)generated plan may be proposed.
PLANNABLE_STATUSES = frozenset({"draft", "planned"})

PlanGenerator = Callable[[dict[str, Any]], dict[str, Any]]


def canonical_hash(payload: dict[str, Any]) -> str:
    """Stable sha256 over canonical JSON — used for approval payload binding."""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _split_subquestions(goal: str, existing: list[Any]) -> list[str]:
    """Use stored subquestions when present; else heuristically split the goal."""
    cleaned: list[str] = []
    for item in existing or []:
        text = item.get("text") if isinstance(item, dict) else str(item)
        if text and text.strip():
            cleaned.append(text.strip().rstrip("?"))
    if cleaned:
        return cleaned
    # Heuristic: sentences ending in '?' are subquestions; else one per clause.
    parts = re.split(r"(?<=[.!?])\s+|\n+", goal.strip())
    questions = [p.strip() for p in parts if p.strip().endswith("?")]
    if questions:
        return [q.rstrip("?") for q in questions]
    # Fall back: treat the goal itself as the single research question.
    return [goal.strip().rstrip("?")[:300]]


def heuristic_plan(mission: dict[str, Any]) -> dict[str, Any]:
    """Template-based plan: fixed research pipeline mapped onto mission fields."""
    goal = mission.get("goal", "")
    subquestions = _split_subquestions(goal, mission.get("subquestions") or [])
    deliverables = mission.get("deliverables") or []
    deliverable_titles = [
        d.get("title") if isinstance(d, dict) else str(d) for d in deliverables
    ]
    evidence_standard = mission.get("evidence_standard") or (
        "Claims must cite a source version with a locator and quote."
    )
    stop_conditions = mission.get("stop_conditions") or [
        "Stop when all subquestions have evidence or an explicit gap note."
    ]
    scope = mission.get("scope") or {}

    def step(
        step_id: str,
        kind: str,
        title: str,
        description: str,
        *,
        inputs: list[str],
        outputs: list[str],
        requires_evidence: bool = False,
        approval_gate: bool = False,
    ) -> dict[str, Any]:
        return {
            "id": step_id,
            "kind": kind,
            "title": title,
            "description": description,
            "inputs": inputs,
            "outputs": outputs,
            "requires_evidence": requires_evidence,
            "approval_gate": approval_gate,
        }

    steps = [
        step(
            "step-1",
            "scope",
            "Confirm scope, constraints and evidence standard",
            "Lock the mission scope, out-of-scope list, constraints and the "
            "evidence standard before any collection begins.",
            inputs=["mission.scope", "mission.goal"],
            outputs=["confirmed_scope"],
            approval_gate=True,
        ),
        step(
            "step-2",
            "discover",
            "Discover candidate sources",
            "Search connectors and the knowledge corpus for sources relevant "
            "to each subquestion; dedupe and rank by authority and recency.",
            inputs=["confirmed_scope", "mission.subquestions"],
            outputs=["source_candidates"],
        ),
        step(
            "step-3",
            "collect_evidence",
            "Collect and cite evidence",
            "Capture source versions, extract claims and link evidence with "
            "locators and quotes per the evidence standard.",
            inputs=["source_candidates"],
            outputs=["claims", "evidence_links"],
            requires_evidence=True,
        ),
        step(
            "step-4",
            "synthesize",
            "Synthesize findings per subquestion",
            "Answer each subquestion, record conflicts, gaps and confidence; "
            "flag high-impact claims for review.",
            inputs=["claims", "evidence_links"],
            outputs=["findings", "open_questions"],
            requires_evidence=True,
        ),
        step(
            "step-5",
            "deliver",
            "Produce deliverables",
            "Assemble the requested deliverables from findings and evidence.",
            inputs=["findings"],
            outputs=deliverable_titles or ["mission_report"],
        ),
        step(
            "step-6",
            "review",
            "Human review and sign-off",
            "Owner reviews deliverables against the evidence standard and "
            "approves completion or requests changes.",
            inputs=["deliverables_draft"],
            outputs=["approved_deliverables"],
            approval_gate=True,
        ),
    ]

    return {
        "schema": "v4.mission.plan/1",
        "generated_by": "heuristic",
        "goal": goal,
        "subquestions": subquestions,
        "steps": steps,
        "evidence_standard": evidence_standard,
        "stop_conditions": list(stop_conditions),
        "deliverables": deliverable_titles,
        "scope_summary": scope if isinstance(scope, dict) else {"raw": scope},
        "risks": [
            "Source coverage may be incomplete for niche subquestions.",
            "High-impact claims require human review before delivery.",
        ],
        "resource_estimate": {
            "steps": len(steps),
            "expected_sources": "10-50",
            "llm_calls": "bounded per step; see budget",
        },
        "requires_approval": True,
        "note": "Plan generation is not approval; execution re-checks authorization.",
    }


def llm_plan(
    mission: dict[str, Any], generator: PlanGenerator
) -> dict[str, Any]:
    """LLM-backed plan generation (opt-in). Falls back is the caller's job."""
    raw = generator(mission)
    if not isinstance(raw, dict) or "steps" not in raw:
        raise MissionError("LLM plan generator must return a dict with 'steps'")
    plan = dict(raw)
    plan.setdefault("schema", "v4.mission.plan/1")
    plan["generated_by"] = "llm"
    plan.setdefault("requires_approval", True)
    return plan


class MissionPlanner:
    """Generates plan artifacts and moves missions to awaiting_approval."""

    def __init__(self, service: MissionService):
        self.service = service

    def generate_plan(
        self,
        principal: Principal,
        mission_id: str,
        *,
        use_llm: bool = False,
        llm_generator: PlanGenerator | None = None,
        approval_service: Any | None = None,
        approver_id: str | None = None,
        expires_at: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Build a plan artifact for ``mission_id`` and request approval.

        - ``use_llm`` + ``llm_generator``: LLM path (opt-in flag).
        - ``approval_service``: optional ApprovalService used to open an
          approval request bound to the plan hash (action ``mission.plan``).
        """
        row = self.service.raw_row(principal, mission_id)
        status = row["status"]
        if status not in PLANNABLE_STATUSES:
            raise InvalidTransitionError(
                f"cannot plan mission in status {status!r}; "
                f"allowed: {sorted(PLANNABLE_STATUSES)}"
            )
        # Honour the declared chain draft -> planned -> awaiting_approval:
        # a draft mission is moved to `planned` first (version+1), then the
        # plan artifact write moves it to awaiting_approval (version+1).
        if status == "draft":
            self.service.transition(principal, mission_id, "planned")

        mission = self.service._to_dict(row)
        if use_llm and llm_generator is not None:
            plan = llm_plan(mission, llm_generator)
        else:
            plan = heuristic_plan(mission)

        plan["generated_at"] = _utcnow()
        plan_hash = canonical_hash(
            {"mission_id": mission_id, "plan": plan, "plan_version": row["plan_version"] + 1}
        )

        mission_out = self.service._write_plan(
            principal,
            mission_id,
            plan=plan,
            plan_hash=plan_hash,
            to_status="awaiting_approval",
        )

        approval = None
        if approval_service is not None:
            approval = approval_service.create(
                principal,
                action_type="mission.plan",
                action_payload={
                    "mission_id": mission_id,
                    "plan_version": mission_out["plan_version"],
                    "plan_hash": plan_hash,
                },
                purpose=f"Approve execution plan for mission: {mission['title']}",
                data_scope={
                    "workspace_id": mission.get("workspace_id"),
                    "project_id": mission.get("project_id"),
                },
                permissions=["knowledge:read", "mission:plan-execute"],
                consequence=(
                    "Approving authorizes plan execution within the stated "
                    "scope, budget and stop conditions. Approval is not "
                    "authorization; access is re-checked at execution time."
                ),
                reversible=False,
                cost=mission.get("budget"),
                evidence={"plan_hash": plan_hash, "subquestions": plan.get("subquestions")},
                choices=["approve", "deny", "request_changes"],
                approver_id=approver_id,
                mission_id=mission_id,
                expires_at=expires_at,
            )

        return {
            "mission": mission_out,
            "plan": plan,
            "plan_hash": plan_hash,
            "approval": approval,
        }


def _utcnow() -> str:
    from ._common import utcnow

    return utcnow()


__all__ = [
    "MissionPlanner",
    "heuristic_plan",
    "llm_plan",
    "canonical_hash",
    "PLANNABLE_STATUSES",
    "PlanGenerator",
    "loads",
    "dumps",
    "ForbiddenError",
]
