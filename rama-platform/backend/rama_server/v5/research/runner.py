"""ResearchMissionRunner — drives the five durable mission steps.

Steps (Phase-5 blueprint §3 + Phase-3 spec)::

    plan -> retrieve -> extract -> synthesize -> verify

``plan`` is executed locally (question+scope+evidence requirements ->
normalized :class:`v4.research.pipeline.ResearchRequest` + plan artifact).
The four engine steps delegate to an injected ``executor``; the default
:class:`V4PipelineExecutor` runs the existing
``v4.research.ResearchPipeline`` (15-stage OWIS pipeline, durable
``v4_research_runs`` store, ``v4.research_run`` job contract) once and maps
its stage records onto the mission steps — heavy reuse, no parallel engine.

Stage→step mapping (v4 stage names → mission step)::

    retrieve   <- intent_classification, policy_gate, query_plan,
                  provider_execution, normalization, deduplication,
                  selection, safe_fetch
    extract    <- extraction, source_assessment, evidence_mapping
    synthesize <- synthesis, presentation
    verify     <- validation, persistence

An executor may instead implement per-step callables for finer control;
the runner only requires the ``execute(request, on_step)`` contract.
"""
from __future__ import annotations

import inspect
import logging
from typing import Any
from collections.abc import Awaitable, Callable, Mapping

from ...v4.missions._common import Principal
from ...v4.research.pipeline import ResearchRequest
from ...v4.research.stages import STAGES
from .service import ResearchMissionService
from . import ledger as mledger
from . import synthesis as msyn

log = logging.getLogger(__name__)

__all__ = [
    "ResearchMissionRunner",
    "V4PipelineExecutor",
    "STEP_STAGE_MAP",
    "ExecutorResult",
]

# v4 pipeline stage -> mission step (every STAGES entry must be covered).
STEP_STAGE_MAP: dict[str, str] = {}
for _s in ("intent_classification", "policy_gate", "query_plan",
           "provider_execution", "normalization", "deduplication",
           "selection", "safe_fetch"):
    STEP_STAGE_MAP[_s] = "retrieve"
for _s in ("extraction", "source_assessment", "evidence_mapping"):
    STEP_STAGE_MAP[_s] = "extract"
for _s in ("synthesis", "presentation"):
    STEP_STAGE_MAP[_s] = "synthesize"
for _s in ("validation", "persistence"):
    STEP_STAGE_MAP[_s] = "verify"
assert set(STEP_STAGE_MAP) == set(STAGES), "unmapped v4 research stages"

_ENGINE_STEPS = ("retrieve", "extract", "synthesize", "verify")


class ExecutorResult(Mapping):
    """Lightweight mapping wrapper so executors can return any mapping."""

    def __init__(self, data: Mapping[str, Any]) -> None:
        self._data = dict(data)

    # Mapping protocol
    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def to_dict(self) -> dict[str, Any]:
        return dict(self._data)


# Executor contract: ``async (request, on_step) -> Mapping`` where the
# returned mapping carries at least ``status``, ``run_id``, ``answer``,
# ``citations``, ``stages`` and optionally ``claims``, ``step_status``.
ExecutorFn = Callable[[ResearchRequest, Callable[[str, str], None]],
                      Awaitable[Mapping[str, Any]]]


class V4PipelineExecutor:
    """Default executor: one ``ResearchPipeline.run`` per mission.

    The v4 pipeline is a single-pass 15-stage engine; the mission's four
    engine steps are *derived* from its durable stage records rather than
    run as separate invocations — this keeps exactly one research runtime
    (no parallel pipeline) while still giving the mission per-step durable
    state. ``on_step`` is invoked as stages complete is not possible (the
    pipeline checkpoints internally); instead step status is computed from
    the final stage records — which ARE durably persisted per-stage in
    ``v4_research_runs.state_json`` — and reported once, honestly.
    """

    def __init__(self, pipeline: Any) -> None:
        self.pipeline = pipeline

    async def __call__(self, request: ResearchRequest,
                       on_step: Callable[[str, str], None]
                       ) -> Mapping[str, Any]:
        result = self.pipeline.run(request)
        if inspect.isawaitable(result):
            result = await result
        data = result.to_dict() if hasattr(result, "to_dict") else dict(result)
        data["_claims"] = _extract_claims(data)
        data["step_status"] = _steps_from_stages(data.get("stages") or [])
        return data


def _extract_claims(run_data: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Recover claim records persisted by the v4 persistence stage.

    ``ResearchRunResult.to_dict`` exposes ``claims_registered`` but not the
    claim rows; when the pipeline was given an ``evidence_service`` the
    claims live in ``v4_claims``. For the mission artifact we fall back to
    citation-marker sentences in the answer — still claim-shaped, honestly
    labelled ``persisted=False`` — so claim→evidence links exist even
    without the OWIS evidence service.
    """
    claims: list[dict[str, Any]] = []
    answer = str(run_data.get("answer") or "")
    for sentence in _sentences_with_markers(answer):
        claims.append({"text": sentence, "markers": _markers(sentence),
                       "claim_id": None, "persisted": False})
    return claims


def _sentences_with_markers(answer: str) -> list[str]:
    import re
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", answer or ""):
        sent = sent.strip()
        if sent and "[S" in sent:
            out.append(sent[:1000])
    return out[:50]


def _markers(text: str) -> list[str]:
    import re
    seen: list[str] = []
    for m in re.finditer(r"\[S(\d+)\]", text or ""):
        marker = f"S{m.group(1)}"
        if marker not in seen:
            seen.append(marker)
    return seen


def _steps_from_stages(stages: list[Mapping[str, Any]]) -> dict[str, str]:
    """Collapse v4 stage records into per-mission-step statuses."""
    outcome: dict[str, str] = {s: "skipped" for s in _ENGINE_STEPS}
    saw_any = {s: False for s in _ENGINE_STEPS}
    for rec in stages:
        if not isinstance(rec, Mapping):
            continue
        step = STEP_STAGE_MAP.get(str(rec.get("name") or ""))
        if step is None:
            continue
        status = str(rec.get("status") or "pending")
        saw_any[step] = True
        if status == "failed":
            outcome[step] = "failed"
        elif status == "completed" and outcome[step] != "failed":
            outcome[step] = "completed"
        elif status == "skipped" and outcome[step] == "skipped":
            outcome[step] = "skipped"
    # A step with no completed/failed signal but some pending stays pending.
    for step in _ENGINE_STEPS:
        if outcome[step] == "skipped" and not saw_any[step]:
            outcome[step] = "pending"
    return outcome


class ResearchMissionRunner:
    """Executes a mission's five steps against the mission service.

    Parameters
    ----------
    service:
        :class:`ResearchMissionService` (owns store + approvals).
    executor:
        ``async (ResearchRequest, on_step) -> Mapping`` producing the run
        result. Defaults to :class:`V4PipelineExecutor` when ``pipeline`` is
        given; a custom mapping of per-step callables is also accepted.
    pipeline:
        Optional ``v4.research.ResearchPipeline`` — shorthand for the
        default executor.
    """

    def __init__(self, service: ResearchMissionService, *,
                 executor: ExecutorFn | None = None,
                 pipeline: Any | None = None,
                 request_overrides: Mapping[str, Any] | None = None,
                 claim_ledger: Any | None = None,
                 answer_verifier: Any | None = None,
                 ) -> None:
        self.service = service
        if executor is not None:
            self.executor = executor
        elif pipeline is not None:
            self.executor = V4PipelineExecutor(pipeline)
        else:
            self.executor = None
        self.request_overrides = dict(request_overrides or {})
        #: Optional ``v5.evidence.claims.ClaimLedgerService`` (research
        #: domain). When set, synthesis claims + claim→evidence links are
        #: persisted to the ledger during ``verify`` — see
        #: :mod:`.ledger`. ``None`` keeps the legacy artifact-only path.
        self.claim_ledger = claim_ledger
        #: Optional WP-17 ``AnswerVerifier`` (``v5/verification.py``).
        #: Injected only when ``v5.evidence_verification`` is enabled —
        #: ``None`` keeps the honest ``verification: {status: disabled}``
        #: block on the mission result. Advisory only: it annotates the
        #: result, never rewrites the answer.
        self.answer_verifier = answer_verifier

    # ------------------------------------------------------------------ plan
    def _build_request(self, mission: Mapping[str, Any]
                       ) -> tuple[ResearchRequest, dict[str, Any]]:
        """Step `plan`: mission → normalized ResearchRequest + plan record."""
        scope = dict(mission.get("scope") or {})
        reqs = dict(mission.get("evidence_requirements") or {})
        mode = str(reqs.get("mode") or scope.get("mode") or "quick")
        extra = dict(reqs.get("extra") or scope.get("extra") or {})
        # The UI's explicit collection selection is the retrieval boundary.
        # Carry it into the canonical pipeline request instead of merely
        # recording it as mission metadata.
        selected_collections = scope.get("collection_ids", [])
        if "corpus_collection_ids" not in extra:
            extra["corpus_collection_ids"] = list(selected_collections or [])
        # Evidence requirements may pin retrieval constraints.
        for key in ("domains", "excluded_domains", "language", "region",
                    "published_after", "published_before", "target_time",
                    "limit", "fetch_limit", "select_limit", "sources",
                    "corpus_collection_ids", "collection_ids"):
            if key in reqs and key not in extra:
                extra[key] = reqs[key]
        request_dict = {
            "query": mission["question"],
            "mode": mode,
            "workspace_id": mission.get("workspace_id") or "",
            "owner_id": mission.get("owner_id") or "",
            "tenant_id": mission.get("tenant_id") or "default",
            "mission_id": mission["id"],
            "project_id": mission.get("project_id"),
            **self.request_overrides,
        }
        request_dict.update({k: v for k, v in extra.items()
                             if k not in request_dict})
        request = ResearchRequest.from_payload({"request": request_dict})
        plan = {
            "question": mission["question"],
            "mode": request.mode,
            "scope": scope,
            "evidence_requirements": reqs,
            "planned_queries": [request.query],
            "request": request.to_dict(),
        }
        return request, plan

    # ------------------------------------------------------------------ run
    async def run(self, principal: Principal, mission_id: str
                  ) -> dict[str, Any]:
        """Execute plan→retrieve→extract→synthesize→verify for a mission.

        Returns the mission record (with ``steps`` + ``result``). On engine
        failure the mission is marked ``failed`` with the error recorded —
        never silently retried or bypassed.
        """
        mission = self.service.get(principal, mission_id)
        if mission["status"] not in {"draft", "planned"}:
            raise ValueError(
                f"mission {mission_id!r} is {mission['status']}; "
                "only draft/planned missions can run")
        if self.executor is None:
            raise ValueError("no executor configured for the runner")

        # -- step: plan -----------------------------------------------------
        self.service.begin_step(principal, mission_id, "plan")
        try:
            request, plan = self._build_request(mission)
        except Exception as exc:  # noqa: BLE001
            self.service.finish_step(principal, mission_id, "plan",
                                     status="failed",
                                     error=f"{type(exc).__name__}: {exc}")
            self.service.fail(principal, mission_id,
                              f"plan failed: {exc}")
            raise
        self.service.finish_step(principal, mission_id, "plan",
                                 detail={"mode": request.mode,
                                         "queries": plan["planned_queries"]})
        self.service.record_plan(principal, mission_id, plan,
                                 request.to_dict())
        self.service.mark_running(principal, mission_id)

        # -- steps: retrieve → extract → synthesize → verify ---------------
        # The default executor is a single-pass engine, so "retrieve" is the
        # only step with live running-time; the remaining steps record their
        # derived status once the engine's durable stage records are known.
        step_status: dict[str, str] = {}
        try:
            self.service.begin_step(principal, mission_id, "retrieve")
            run_data = await self.executor(request, self._on_step)
            run_data = dict(run_data)
            step_status = dict(run_data.pop("step_status", {}) or {})
            if not step_status:
                # Custom executors may omit step_status — derive it from
                # v4-style stage records when present.
                step_status = _steps_from_stages(
                    run_data.get("stages") or [])
            # Rejoin bundle-resolved source identity (source_id,
            # content_hash, lineage…) onto citations — to_dict drops it.
            run_data["citations"] = msyn.enrich_citations_from_bundle(
                run_data.get("citations") or [],
                run_data.get("evidence_bundle"))
            # Claims: executor may supply them; else derive marker-claims.
            claims = run_data.pop("_claims", None)
            if claims is None:
                claims = _extract_claims(run_data)
            claims = msyn.claim_evidence_links(
                claims, run_data.get("citations") or [],
                run_id=str(run_data.get("run_id") or ""))
            # Claim ledger (Phase-3): persist claims + claim→evidence
            # links when a research-domain ledger is wired. Mutates the
            # claim dicts (claim_id/persisted) so the synthesis output
            # below carries real rama://claim/<id> URNs. Failures are
            # isolated per claim inside persist_synthesis_claims and
            # reported on the result — never fail the mission here.
            ledger_stats = None
            if self.claim_ledger is not None:
                ledger_stats = mledger.persist_synthesis_claims(
                    self.claim_ledger,
                    mission={**mission, "id": mission_id},
                    run_data=run_data,
                    claims=claims)
            for step in _ENGINE_STEPS:
                if step != "retrieve":
                    self.service.begin_step(principal, mission_id, step)
                st = step_status.get(step, "completed")
                self.service.finish_step(
                    principal, mission_id, step,
                    status=("failed" if st == "failed"
                            else "completed" if st in {"completed", "skipped"}
                            else "pending"),
                    detail={"engine_status": st})
            failed_steps = [s for s, st in step_status.items()
                            if st == "failed"]
            if failed_steps or str(run_data.get("status")) in {
                    "failed", "denied", "cancelled"}:
                err = (run_data.get("error")
                       or f"engine steps failed: {failed_steps}")
                self.service.fail(principal, mission_id, str(err))
                return self.service.get(principal, mission_id)

            output = msyn.build_synthesis_output(
                {**mission, "id": mission_id}, run_data, claims=claims)
            # WP-17 advisory verification (flag-gated upstream): attaches
            # the AnswerVerifier report — uncertainty level, contested /
            # unsupported / uncited counts, per-claim assessments — under
            # ``result["verification"]``. Never mutates the answer text.
            verification = msyn.answer_verification(
                run_data, verifier=self.answer_verifier)
            result = {
                "synthesis": output,
                "run_status": run_data.get("status"),
                "claims": claims,
                "claim_ledger": ledger_stats,
                "verification": verification,
            }
            updated = self.service.record_result(
                principal, mission_id, result,
                run_id=str(run_data.get("run_id") or "") or None)
            return updated
        except Exception as exc:  # noqa: BLE001 - honest failure state
            log.exception("research mission %s failed", mission_id)
            # Don't leave engine steps stuck in 'running'.
            try:
                current = self.service.get(principal, mission_id)
                for step in _ENGINE_STEPS:
                    rec = next((s for s in current.get("steps", [])
                                if s["step"] == step), None)
                    if rec and rec["status"] == "running":
                        self.service.finish_step(
                            principal, mission_id, step, status="failed",
                            error=f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001
                pass
            try:
                self.service.fail(principal, mission_id,
                                  f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001
                pass
            raise

    def _on_step(self, step: str, status: str) -> None:
        """Optional executor→runner step callback (informational)."""
        log.debug("research mission step %s -> %s", step, status)
