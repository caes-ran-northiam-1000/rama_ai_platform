"""P0.9 — continuous bounded orchestration: parent decision contract.

The orchestration engine asks an :class:`OrchestrationEvaluator` to judge
the ORIGINAL objective + completion criteria against validated task
outcomes — not merely "did the batch finish". The evaluator returns a
structured :class:`OrchestrationDecision`; anything that doesn't validate
is an honest ``failed`` verdict, never a fabricated plan.

Verdicts:
- ``complete``  — criteria satisfied; mission may succeed.
- ``continue``  — bounded follow-up tasks required.
- ``blocked``   — cannot safely proceed (missing capability, contradiction).
- ``failed``    — the evaluation itself failed (bad output, pipeline error).
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Protocol

log = logging.getLogger(__name__)

SCHEMA_VERSION = "v5.orchestration/1"

VERDICTS = ("complete", "continue", "blocked", "failed")

#: default bounds — explicit, enforced, honest stop on exhaustion.
DEFAULT_MAX_ROUNDS = 3
DEFAULT_MAX_TASKS_PER_ROUND = 4
DEFAULT_MAX_TOTAL_TASKS = 12


class OrchestrationDecisionError(ValueError):
    """Evaluator output failed structural validation."""


@dataclass(frozen=True)
class FollowUpTask:
    """One bounded follow-up the parent proposes."""
    id: str
    objective: str
    agent_type: str = "researcher"
    dependencies: tuple[str, ...] = ()
    authorized_resources: tuple[Mapping[str, Any], ...] = ()
    expected_result: str = ""


@dataclass(frozen=True)
class OrchestrationDecision:
    verdict: str
    follow_ups: tuple[FollowUpTask, ...] = ()
    unresolved_criteria: tuple[str, ...] = ()
    synthesis: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        if self.verdict not in VERDICTS:
            raise OrchestrationDecisionError(
                f"verdict must be one of {VERDICTS}, got {self.verdict!r}")
        if self.verdict == "continue" and not self.follow_ups:
            raise OrchestrationDecisionError(
                "continue verdict requires at least one follow-up task")
        if self.verdict != "continue" and self.follow_ups:
            raise OrchestrationDecisionError(
                f"{self.verdict} verdict must not carry follow-up tasks")


@dataclass(frozen=True)
class OrchestrationContext:
    """Everything the evaluator may see — original objective, criteria,
    per-round state and terminal task outcomes. No rejected/unvalidated
    content: callers pass only durable job/task states."""
    mission_id: str
    round: int
    objective: str
    completion_criteria: tuple[str, ...]
    task_outcomes: tuple[Mapping[str, Any], ...]
    prior_decisions: tuple[Mapping[str, Any], ...] = ()
    # P0.9.1: validated handoff content (accepted/already_reviewed only)
    # correlated to this mission's parent_task_id — summaries, evidence
    # refs, criteria. Rejected/errored handoffs never appear here.
    handoff_results: tuple[Mapping[str, Any], ...] = ()


class OrchestrationEvaluator(Protocol):
    def evaluate(self, ctx: OrchestrationContext) -> OrchestrationDecision: ...


def decision_from_mapping(raw: Mapping[str, Any]) -> OrchestrationDecision:
    """Strict structural validation of an evaluator payload."""
    if not isinstance(raw, Mapping):
        raise OrchestrationDecisionError("decision must be a mapping")
    verdict = str(raw.get("verdict") or "").strip().lower()
    follow: list[FollowUpTask] = []
    for item in (raw.get("follow_ups") or ()):
        if not isinstance(item, Mapping):
            raise OrchestrationDecisionError(
                "follow_ups entries must be mappings")
        tid = str(item.get("id") or "").strip()
        obj = str(item.get("objective") or "").strip()
        if not tid or not obj:
            raise OrchestrationDecisionError(
                "follow-up requires non-empty id and objective")
        deps = tuple(str(d) for d in (item.get("dependencies") or ()))
        res = tuple(item.get("authorized_resources") or ())
        follow.append(FollowUpTask(
            id=tid, objective=obj,
            agent_type=str(item.get("agent_type") or "researcher"),
            dependencies=deps,
            authorized_resources=res,
            expected_result=str(item.get("expected_result") or "")))
    return OrchestrationDecision(
        verdict=verdict,
        follow_ups=tuple(follow),
        unresolved_criteria=tuple(
            str(c) for c in (raw.get("unresolved_criteria") or ())),
        synthesis=str(raw.get("synthesis") or ""),
        reason=str(raw.get("reason") or ""))


# ------------------------------------------------------- pipeline evaluator


class PipelineOrchestrationEvaluator:
    """LLM-backed evaluator over the existing ``AnswerPipeline``.

    Asks the model for a strict JSON decision; anything unparseable or
    structurally invalid becomes an honest ``failed`` verdict — the loop
    never dispatches work from prose it can't validate.
    """

    _PROMPT = (
        "You are the orchestration evaluator for a bounded multi-agent "
        "mission. Decide whether the ORIGINAL objective and completion "
        "criteria are satisfied by the task outcomes below.\n\n"
        "Objective: {objective}\n"
        "Completion criteria:\n{criteria}\n"
        "Round: {round}\n"
        "Task outcomes (terminal states only):\n{outcomes}\n"
        "Validated child handoff results (accepted only):\n{handoffs}\n\n"
        "Respond with ONLY a JSON object, no prose:\n"
        '{{"verdict": "complete"|"continue"|"blocked"|"failed",\n'
        ' "synthesis": "final answer when complete",\n'
        ' "unresolved_criteria": ["..."],\n'
        ' "reason": "why",\n'
        ' "follow_ups": [{{"id": "t2", "objective": "...", '
        '"agent_type": "researcher", "dependencies": [], '
        '"authorized_resources": [], "expected_result": "..."}}]}}\n'
        "Rules: 'continue' requires 1-4 concrete follow_ups whose "
        "dependencies reference existing task ids; 'complete' requires "
        "every criterion addressed; never invent evidence."
    )

    def __init__(self, pipeline_getter: Callable[[], Any]) -> None:
        self._pipeline_getter = pipeline_getter

    def evaluate(self, ctx: OrchestrationContext) -> OrchestrationDecision:
        pipeline = self._pipeline_getter()
        if pipeline is None or not hasattr(pipeline, "run"):
            return OrchestrationDecision(
                verdict="failed",
                reason="pipeline unavailable for evaluation")
        outcomes = json.dumps(list(ctx.task_outcomes), default=str)[:8000]
        handoffs = json.dumps(list(ctx.handoff_results),
                              default=str)[:12000]
        criteria = "\n".join(f"- {c}" for c in ctx.completion_criteria) \
            or "(none specified)"
        prompt = self._PROMPT.format(
            objective=ctx.objective, criteria=criteria,
            round=ctx.round, outcomes=outcomes, handoffs=handoffs)
        from ..agents.implementations import (
            ResearcherImplementation as _R)
        import asyncio
        req = _AnswerRequest_min(prompt)
        cancel = threading.Event()
        try:
            try:
                done = _R._collect(pipeline, req, cancel)
            except RuntimeError as exc:
                if "running event loop" in str(exc):
                    done = _R._run_in_thread(pipeline, req, cancel)
                else:
                    raise
        except Exception as exc:  # noqa: BLE001 - honest failure
            return OrchestrationDecision(
                verdict="failed", reason=f"pipeline error: {exc}")
        text = str(done.get("answer") or "").strip()
        if done.get("cancelled") or done.get("error") or not text:
            return OrchestrationDecision(
                verdict="failed",
                reason=f"pipeline produced no decision "
                       f"(error={done.get('error')!r})")
        # strict JSON extraction — first {...} block only
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return OrchestrationDecision(
                verdict="failed",
                reason="evaluator returned non-JSON output")
        try:
            raw = json.loads(text[start:end + 1])
            return decision_from_mapping(raw)
        except (ValueError, OrchestrationDecisionError) as exc:
            return OrchestrationDecision(
                verdict="failed",
                reason=f"invalid decision payload: {exc}")


def _AnswerRequest_min(question: str) -> Any:
    """Minimal AnswerRequest — same bounded shape implementations use."""
    from ...rag.pipeline import AnswerRequest
    return AnswerRequest(
        question=question, history=[], collection_ids=[],
        use_knowledge=False, memories=[], project_instructions="",
        attachments_text="")


__all__ = [
    "DEFAULT_MAX_ROUNDS", "DEFAULT_MAX_TASKS_PER_ROUND",
    "DEFAULT_MAX_TOTAL_TASKS", "FollowUpTask", "OrchestrationContext",
    "OrchestrationDecision", "OrchestrationDecisionError",
    "OrchestrationEvaluator", "PipelineOrchestrationEvaluator",
    "VERDICTS", "decision_from_mapping",
]
