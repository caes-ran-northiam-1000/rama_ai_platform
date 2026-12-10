"""Adapters that capture reproducibility records from existing pipelines.

Sources of truth (read-only — this module never mutates them):

- ``rama_server.rag.pipeline.AnswerPipeline.run`` — async event stream
  (``plan`` / ``sources`` / ``token`` / ``done`` / ``error``). Capture via
  :class:`PipelineCapture` (feed each event) or :func:`capture_pipeline_run`
  for an already-materialized event list, or :func:`capture_done_event` for
  just the terminal ``done`` payload.
- ``rama_server.v4.agents.runtime.AgentRunner`` — ``AgentRunResult.to_dict()``
  / ``AgentRun.to_record()`` payloads → :func:`capture_agent_run`.
- ``rama_server.sydney.platform_hardening.sydney_jobs.JobStore`` — job rows /
  ``Job`` objects (payload + result + status) → :func:`capture_sydney_job`.

Every adapter returns a plain record dict ready for
``ReproStore.create`` / ``ReproService.create``; pass ``store=`` to persist
directly.
"""
from __future__ import annotations

from typing import Any
from collections.abc import Iterable, Mapping

from ._common import (
    hash_obj,
    loads,
    new_id,
    utcnow,
)
from .record import ReproRecord, ReproStore


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _maybe_json(value: Any) -> Any:
    """Parse JSON strings (agent run records store *_json columns as text)."""
    if isinstance(value, str):
        return loads(value, value)
    return value


def _as_mapping(obj: Any) -> dict[str, Any]:
    if isinstance(obj, Mapping):
        return dict(obj)
    if hasattr(obj, "to_dict"):
        try:
            return dict(obj.to_dict())
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in vars(obj).items() if not k.startswith("_")}
    return {}


def model_section_from_status(status: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize ``ModelManager.status()`` into the record's ``model`` block."""
    st = dict(status or {})
    keep = (
        "backend", "model", "model_path", "quantization", "engine",
        "device", "precision", "revision", "embedding_model",
        "embedding_backend", "context_length", "loaded", "runtime",
        "version", "provider",
    )
    out = {k: st[k] for k in keep if k in st and st[k] is not None}
    # Preserve anything else under a sub-key rather than dropping it.
    extra = {k: v for k, v in st.items() if k not in keep}
    if extra:
        out["status_extra"] = extra
    return out


def generation_params_dict(
    settings_raw: Mapping[str, Any] | None,
    request_generation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Effective GenParams for an AnswerPipeline run (mirrors pipeline.run)."""
    gen_cfg = {
        k: v
        for k, v in ((settings_raw or {}).get("generation") or {}).items()
        if k in {
            "temperature", "top_p", "top_k", "repetition_penalty",
            "context_length", "max_new_tokens",
        }
    }
    try:
        from ...llm.base import GenParams  # rama_server.llm.base

        params = GenParams.from_mapping(dict(request_generation or {}), gen_cfg)
        return {
            "max_new_tokens": params.max_new_tokens,
            "temperature": params.temperature,
            "top_p": params.top_p,
            "top_k": params.top_k,
            "repetition_penalty": params.repetition_penalty,
            "context_length": params.context_length,
            "stop": list(params.stop),
            "seed": params.seed,
        }
    except Exception:
        merged = {**gen_cfg, **{k: v for k, v in (request_generation or {}).items() if v is not None}}
        return dict(merged)


def _output_entry(name: str, payload: Any, *, store_text: bool = True) -> dict[str, Any]:
    """Build an outputs[] entry with a stable sha256."""
    if isinstance(payload, str):
        text = payload
        sha = hash_obj(payload)
    else:
        text = None
        sha = hash_obj(payload)
    entry: dict[str, Any] = {
        "name": name,
        "sha256": sha,
        "kind": "text" if isinstance(payload, str) else "json",
    }
    if isinstance(payload, str):
        entry["chars"] = len(payload)
        if store_text:
            entry["text"] = payload
    else:
        entry["value"] = payload
    return entry


# ---------------------------------------------------------------------------
# Answer pipeline capture
# ---------------------------------------------------------------------------

class PipelineCapture:
    """Streaming collector for ``AnswerPipeline.run`` events.

    Usage::

        cap = PipelineCapture(question=req.question, tenant_id=..., ...)
        async for ev in pipeline.run(req, cancel):
            cap.feed(ev)
        record = cap.to_record()          # or cap.persist(store)

    ``feed`` accepts the dict events yielded by the pipeline; unknown event
    types are ignored safely. ``to_record`` produces a record dict (hashes
    finalized by the store on create).
    """

    def __init__(
        self,
        *,
        question: str | None = None,
        tenant_id: str = "default",
        owner_id: str | None = None,
        workspace_id: str | None = None,
        project_id: str | None = None,
        correlation_id: str | None = None,
        run_ref: str | None = None,
        label: str = "",
        req: Any = None,                     # rag.pipeline.AnswerRequest
        pipeline: Any = None,                # AnswerPipeline (for prompts/status)
        models_status: Mapping[str, Any] | None = None,
        settings_raw: Mapping[str, Any] | None = None,
        generation: Mapping[str, Any] | None = None,
        prompt_version: str | None = None,
        agent: Mapping[str, Any] | None = None,
        scope: Mapping[str, Any] | None = None,
        extra_context: Mapping[str, Any] | None = None,
    ) -> None:
        self.tenant_id = tenant_id
        self.owner_id = owner_id
        self.workspace_id = workspace_id
        self.project_id = project_id
        self.correlation_id = correlation_id or new_id("cor")
        self.run_ref = run_ref
        self.label = label
        self._req = req
        self._pipeline = pipeline
        self._models_status = dict(models_status or {})
        self._settings_raw = dict(settings_raw or {})
        self._generation = dict(generation or (getattr(req, "generation", None) or {}))
        self._prompt_version = prompt_version
        self._agent = dict(agent) if agent else None
        self._scope = dict(scope or {})
        self._extra = dict(extra_context or {})

        # resolved lazily from req/pipeline when available
        self.question = question or getattr(req, "question", None)
        self._plan: dict[str, Any] | None = None
        self._retrieval_info: dict[str, Any] = {}
        self._sources: list[dict[str, Any]] = []
        self._done: dict[str, Any] | None = None
        self._error: str | None = None
        self._token_chars = 0
        self._started_at = utcnow()
        self._t0 = None  # perf_counter set on first event if available

    # -- event intake ---------------------------------------------------------

    def feed(self, event: Mapping[str, Any]) -> None:
        """Consume one pipeline event dict (``type``-dispatched)."""
        if not isinstance(event, Mapping):
            return
        etype = event.get("type")
        if etype == "plan":
            plan = event.get("plan")
            self._plan = plan if isinstance(plan, dict) else {"raw": plan}
        elif etype == "sources":
            recs = event.get("records") or []
            rinfo = event.get("retrieval") or {}
            self._retrieval_info = dict(rinfo) if isinstance(rinfo, dict) else {}
            self._sources = [self._source_entry(r) for r in recs]
        elif etype == "token":
            self._token_chars += len(str(event.get("text") or ""))
        elif etype == "error":
            self._error = str(event.get("error") or "pipeline error")
        elif etype == "done":
            self._done = dict(event)
        # unknown event types ignored

    @staticmethod
    def _source_entry(rec: Mapping[str, Any]) -> dict[str, Any]:
        """Public-record → source manifest entry (text hashed, not stored)."""
        entry = {
            k: rec.get(k)
            for k in (
                "cite_id", "record_id", "document_id", "document_name",
                "collection_id", "page", "heading", "question",
                "relevance", "rrf_score", "source_type", "vector_score",
            )
            if rec.get(k) is not None
        }
        text = rec.get("text")
        if isinstance(text, str):
            entry["text_sha256"] = hash_obj(text)
            entry["text_chars"] = len(text)
        return entry

    # -- record construction ----------------------------------------------------

    def _retrieval_section(self) -> dict[str, Any]:
        rinfo = dict(self._retrieval_info)
        # rinfo carries volatile timing; keep config-ish keys plus a timings
        # sub-block so comparisons stay meaningful.
        timings = {k: rinfo.pop(k) for k in (
            "retrieval_ms", "embed_ms",
        ) if k in rinfo}
        section: dict[str, Any] = {
            "backend": rinfo.get("backend"),
            "queries": rinfo.get("queries") or [],
            "candidates": rinfo.get("candidates"),
            "after_gate": rinfo.get("after_gate"),
            "selected": rinfo.get("selected"),
            "coverage": rinfo.get("coverage"),
            "expansions": rinfo.get("expansions"),
            "rankings": rinfo.get("rankings"),
            "embed_model": rinfo.get("model") or rinfo.get("embedding_model"),
            "reranker": rinfo.get("reranker") or rinfo.get("reranker_version"),
            "settings": {
                k: v for k, v in (self._settings_raw.get("retrieval") or {}).items()
            } or None,
        }
        section = {k: v for k, v in section.items() if v is not None}
        if timings:
            section["_stage_timings"] = timings
        return section

    def _model_section(self, done: Mapping[str, Any] | None) -> dict[str, Any]:
        status = dict(self._models_status)
        if done:
            tel = done.get("telemetry") or {}
            status.setdefault("backend", tel.get("engine"))
            status.setdefault("model", done.get("model") or tel.get("model"))
        model = model_section_from_status(status)
        params = generation_params_dict(self._settings_raw, self._generation)
        if params:
            model["params"] = params
        # Quantization/backend details often live on the backend info object;
        # callers may pass them via models_status or extra_context.
        return model

    def _prompt_section(self) -> dict[str, Any]:
        system_prompt = None
        pipe = self._pipeline
        if pipe is not None and hasattr(pipe, "system_prompt"):
            try:
                system_prompt = pipe.system_prompt
            except Exception:
                system_prompt = None
        if system_prompt is None and self._settings_raw:
            system_prompt = (self._settings_raw.get("generation") or {}).get("system_prompt")
        prompt: dict[str, Any] = {}
        if self._prompt_version:
            prompt["version"] = self._prompt_version
        if isinstance(system_prompt, str) and system_prompt:
            prompt["sha256"] = hash_obj(system_prompt)
            prompt["chars"] = len(system_prompt)
        contract = None
        if self._plan:
            contract = self._plan.get("contract") or self._plan.get("response_contract")
        if contract:
            prompt["contract_sha256"] = hash_obj(contract)
        return prompt

    def _timings_section(self, done: Mapping[str, Any] | None) -> dict[str, Any]:
        tel = (done or {}).get("telemetry") or {}
        timings = dict((done or {}).get("timings") or {})
        if tel.get("stage_ms"):
            timings["stage_ms"] = tel["stage_ms"]
        if tel.get("ttft_ms") is not None:
            timings["ttft_ms"] = tel["ttft_ms"]
        timings["tokens_streamed_chars"] = self._token_chars or None
        return {k: v for k, v in timings.items() if v is not None}

    def to_record(self) -> dict[str, Any]:
        """Assemble the record dict (not yet persisted)."""
        done = self._done or {}
        tel = done.get("telemetry") or {}
        answer = done.get("answer")
        outputs = []
        if isinstance(answer, str) and answer:
            outputs.append(_output_entry("answer", answer))
        # Preserve auxiliary structured outputs (evaluation, grounding, tags)
        # under separate named outputs so each has its own hash.
        for key in ("evaluation", "grounding"):
            val = done.get(key)
            if val:
                outputs.append(_output_entry(key, val, store_text=False))
        if done.get("citations") is not None:
            outputs.append(_output_entry("citations", done.get("citations"), store_text=False))

        status = "failed" if (self._error or done.get("error")) else "completed"
        if done.get("cancelled"):
            status = "cancelled"

        rec = ReproRecord(
            kind="answer_pipeline",
            label=self.label or (self.question or "")[:80],
            tenant_id=self.tenant_id,
            owner_id=self.owner_id,
            workspace_id=self.workspace_id,
            project_id=self.project_id,
            correlation_id=self.correlation_id,
            run_ref=self.run_ref,
            status=status if status in {"completed", "failed", "cancelled"} else "completed",
            error=self._error or done.get("error"),
            started_at=self._started_at,
            finished_at=utcnow(),
            duration_ms=(done.get("timings") or {}).get("total_ms"),
            question=self.question,
            scope={**self._scope, **({"req": _public_req(self._req)} if self._req is not None else {})},
            plan=self._plan,
            sources=self._sources,
            retrieval=self._retrieval_section(),
            model=self._model_section(done or None),
            prompt=self._prompt_section(),
            agent=self._agent,
            tools=[],
            outputs=outputs,
            interventions=[],
            policy_decisions=[],
            evaluations={
                k: done.get(k)
                for k in ("evaluation", "grounding", "invalid_citations", "execution_mode")
                if done.get(k) is not None
            },
            timings=self._timings_section(done or None),
            notes=None,
        )
        # attach pass-through extras (cost, notes, interventions seeds)
        for k, v in self._extra.items():
            if hasattr(rec, k) and v is not None:
                setattr(rec, k, v)
        return rec.to_dict()

    def persist(self, store: ReproStore | None = None, **store_kwargs: Any) -> dict[str, Any]:
        data = self.to_record()
        if store is None:
            store = ReproStore(**store_kwargs)
            owned = True
        else:
            owned = False
        try:
            return store.create(data)
        finally:
            if owned:
                store.close()


def _public_req(req: Any) -> dict[str, Any]:
    """Non-sensitive AnswerRequest fields worth preserving as scope."""
    if req is None:
        return {}
    out: dict[str, Any] = {}
    for k in (
        "use_knowledge", "depth", "response_format", "comprehensive",
        "collection_ids", "user_id",
    ):
        v = getattr(req, k, None)
        if v is not None:
            out[k] = v
    hist = getattr(req, "history", None) or []
    if hist:
        out["history_turns"] = len(hist)
        out["history"] = [
            {"role": t.get("role"), "content": str(t.get("content") or "")[:500]}
            for t in hist[-6:] if isinstance(t, dict)
        ]
    mem = getattr(req, "memories", None) or []
    if mem:
        out["memories_count"] = len(mem)
    att = getattr(req, "attachments_text", None) or ""
    if att:
        out["attachments_chars"] = len(att)
        out["attachments_sha256"] = hash_obj(att)
    proj = getattr(req, "project_instructions", None) or ""
    if proj:
        out["project_instructions_sha256"] = hash_obj(proj)
    return out


def capture_pipeline_run(
    events: Iterable[Mapping[str, Any]],
    *,
    store: ReproStore | None = None,
    persist: bool = False,
    **capture_kwargs: Any,
) -> dict[str, Any]:
    """Build (optionally persist) a record from a materialized event list.

    ``events`` is the list/iterable of dicts yielded by
    ``AnswerPipeline.run`` (``plan``, ``sources``, ``token``, ``done``,
    ``error``). Extra kwargs are forwarded to :class:`PipelineCapture`.
    """
    cap = PipelineCapture(**capture_kwargs)
    for ev in events:
        cap.feed(ev)
    if persist or store is not None:
        return cap.persist(store)
    return cap.to_record()


async def acapture_pipeline_run(
    event_stream: Any,
    *,
    store: ReproStore | None = None,
    persist: bool = False,
    **capture_kwargs: Any,
) -> dict[str, Any]:
    """Async variant: consume an async iterator of pipeline events."""
    cap = PipelineCapture(**capture_kwargs)
    async for ev in event_stream:
        cap.feed(ev)
    if persist or store is not None:
        return cap.persist(store)
    return cap.to_record()


def capture_done_event(
    done: Mapping[str, Any],
    *,
    store: ReproStore | None = None,
    persist: bool = False,
    **capture_kwargs: Any,
) -> dict[str, Any]:
    """Build a record from only the terminal ``done`` event payload.

    Less complete than full-stream capture (no plan/sources unless passed
    via ``extra_context``/kwargs), but sufficient for output+hash capture.
    """
    cap = PipelineCapture(**capture_kwargs)
    cap.feed(dict(done))
    if persist or store is not None:
        return cap.persist(store)
    return cap.to_record()


# ---------------------------------------------------------------------------
# Agent run capture (v4/agents/runtime.py)
# ---------------------------------------------------------------------------

def capture_agent_run(
    run: Mapping[str, Any] | Any,
    *,
    manifest: Mapping[str, Any] | Any | None = None,
    store: ReproStore | None = None,
    persist: bool = False,
    **overrides: Any,
) -> dict[str, Any]:
    """Map an ``AgentRunResult.to_dict()`` / ``AgentRun.to_record()`` payload
    into a reproducibility record (``kind="agent_run"``).

    Accepts both shapes: ``inputs_json``/``outputs_json``/``tools_called``/
    ``policy_decisions`` may be JSON strings (store rows) or objects.
    """
    data = _as_mapping(run)
    inputs = _maybe_json(data.get("inputs") if "inputs" in data else data.get("inputs_json"))
    inputs = inputs if isinstance(inputs, dict) else ({"value": inputs} if inputs is not None else {})
    outputs_raw = _maybe_json(data.get("outputs") if "outputs" in data else data.get("outputs_json"))
    tools = _maybe_json(data.get("tools_called") if "tools_called" in data else data.get("tools"))
    tools = tools if isinstance(tools, list) else []
    decisions = _maybe_json(data.get("policy_decisions"))
    decisions = decisions if isinstance(decisions, list) else []
    events = _maybe_json(data.get("events") if "events" in data else data.get("events_json"))
    events = events if isinstance(events, list) else []

    question = inputs.get("question") or inputs.get("query") or inputs.get("goal")
    agent_id = data.get("agent_id")
    agent_version = data.get("agent_version")

    man = _as_mapping(manifest) if manifest is not None else {}
    agent_section = {
        "agent_id": agent_id or man.get("agent_id"),
        "version": agent_version or man.get("version"),
        "manifest_hash": hash_obj(man) if man else None,
    }
    agent_section = {k: v for k, v in agent_section.items() if v is not None}

    status_map = {
        "completed": "completed", "succeeded": "completed",
        "failed": "failed", "denied": "denied",
        "cancelled": "cancelled", "budget_exceeded": "failed",
        "pending_approval": "running",
    }
    raw_status = str(data.get("status") or "completed")
    status = status_map.get(raw_status, "completed")

    outputs = []
    if outputs_raw is not None:
        outputs.append(_output_entry("outputs", outputs_raw, store_text=False))

    tenant_override = overrides.pop("tenant_id", None)
    rec = ReproRecord(
        kind="agent_run",
        label=str(overrides.pop("label", None) or data.get("trigger") or agent_id or "agent run")[:80],
        tenant_id=str(data.get("tenant_id") or tenant_override or "default"),
        owner_id=data.get("principal_id") or data.get("owner_id"),
        correlation_id=data.get("correlation_id"),
        run_ref=data.get("run_id"),
        status=status,
        error=data.get("error"),
        started_at=data.get("started_at"),
        finished_at=data.get("finished_at"),
        duration_ms=data.get("duration_ms"),
        question=question if isinstance(question, str) else None,
        scope={"inputs": inputs, "trigger": data.get("trigger")},
        agent=agent_section or None,
        tools=tools,
        outputs=outputs,
        policy_decisions=decisions,
        evaluations={"events": events[-20:]} if events else {},
        notes=data.get("notes"),
    )
    for k, v in overrides.items():
        if hasattr(rec, k) and v is not None:
            setattr(rec, k, v)
    data_out = rec.to_dict()
    if persist or store is not None:
        st = store or ReproStore()
        owned = store is None
        try:
            return st.create(data_out)
        finally:
            if owned:
                st.close()
    return data_out


# ---------------------------------------------------------------------------
# Sydney job capture (platform_hardening JobStore)
# ---------------------------------------------------------------------------

def capture_sydney_job(
    job: Mapping[str, Any] | Any,
    *,
    store: ReproStore | None = None,
    persist: bool = False,
    **overrides: Any,
) -> dict[str, Any]:
    """Map a sydney ``Job`` row/object into a reproducibility record.

    ``payload`` → scope/inputs, ``result`` → outputs (+hash), status mapped
    onto record statuses (``succeeded`` → ``completed``).
    """
    data = _as_mapping(job)
    # JobStore rows expose payload/result as JSON strings; Job objects as dicts.
    payload = _maybe_json(data.get("payload"))
    payload = payload if isinstance(payload, dict) else ({"value": payload} if payload is not None else {})
    result = _maybe_json(data.get("result"))
    kind = str(data.get("kind") or "sydney_job")
    status_raw = str(data.get("status") or "")
    status_map = {
        "succeeded": "completed", "completed": "completed", "done": "completed",
        "failed": "failed", "cancelled": "cancelled",
        "queued": "running", "running": "running", "leased": "running",
    }
    status = status_map.get(status_raw, "completed")

    question = payload.get("question") or payload.get("query") or payload.get("goal")
    outputs = []
    if result is not None:
        outputs.append(_output_entry("result", result, store_text=False))

    tenant_override = overrides.pop("tenant_id", None)
    rec = ReproRecord(
        kind="sydney_job",
        label=str(overrides.pop("label", None) or kind)[:80],
        tenant_id=str(tenant_override or "default"),
        owner_id=data.get("created_by") or data.get("owner_id"),
        correlation_id=data.get("correlation_id"),
        run_ref=data.get("job_id"),
        status=status,
        error=data.get("error"),
        started_at=data.get("started_at") or data.get("created_at"),
        finished_at=data.get("finished_at") or data.get("updated_at"),
        duration_ms=data.get("duration_ms"),
        question=question if isinstance(question, str) else None,
        scope={"job_kind": kind, "payload": payload, "attempts": data.get("attempts")},
        outputs=outputs,
        notes=data.get("notes"),
    )
    for k, v in overrides.items():
        if hasattr(rec, k) and v is not None:
            setattr(rec, k, v)
    data_out = rec.to_dict()
    if persist or store is not None:
        st = store or ReproStore()
        owned = store is None
        try:
            return st.create(data_out)
        finally:
            if owned:
                st.close()
    return data_out


__all__ = [
    "PipelineCapture",
    "capture_pipeline_run",
    "acapture_pipeline_run",
    "capture_done_event",
    "capture_agent_run",
    "capture_sydney_job",
    "model_section_from_status",
    "generation_params_dict",
]
