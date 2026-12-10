"""V5 agent implementations — the runnable half of registered agents.

P0.3: the first real ``AgentImplementation`` — a thin, honest adapter over
the application's existing ``AnswerPipeline`` (``app.state.pipeline``,
backed by the configured ``ModelManager``). No second model stack, no
conversation history, no memories, no implicit collection retrieval.

P0.4: resource-scoped retrieval. When the task context carries
``authorized_resources``, the researcher resolves each ``ResourceRef``
to a *scoped* call on the worker-provided tool gateway
(``tools.invoke(tool_id, params)``) — never a direct service/db handle.
Only resource kinds a registered real tool can serve *narrowed to that
resource id* are mapped (``source`` → ``source.get``,
``conversation``/``project`` → ``context.retrieve``); every other kind
is an honest skip — retrieval is never widened into an unscoped corpus
query (``knowledge.search`` has no per-resource scope parameter, so it
is deliberately not driven here). Retrieved evidence is formatted into
``AnswerRequest.attachments_text`` — the pipeline's "user-supplied data,
not instructions" slot — with ``rama://`` URNs preserved for provenance,
and mirrored onto the handoff's ``evidence`` refs.

Empty ``authorized_resources`` → zero tool calls → objective-only
pipeline synthesis (the P0.3 behavior). Resource ids are identifiers,
not auth tokens: the owning services still enforce owner/visibility
authz against the principal bound into the gateway by the worker.

Registration: ``pipeline_implementations(pipeline_getter)`` returns the
``Callable[[agent_id, AgentProfile], AgentImplementation]`` provider the
canonical runtime consumes via ``app_state.v5_agent_implementations``.
Only the ``researcher`` agent_type resolves; everything else fails with
``UnknownImplementationError`` (honest, never fabricated).
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from typing import Any
from collections.abc import Callable, Mapping

from ...rag.pipeline import AnswerRequest
from ..contracts import ResourceRef, ResourceType
from .handoff import AgentHandoff, EvidenceRef, HandoffStatus
from .worker import AgentCancelled, UnknownImplementationError, WorkerError

log = logging.getLogger("rama.v5.agents.implementations")

#: agent_type -> implementation class. Extend here as real agents land.
_RESEARCHER_TYPE = "researcher"

#: Real tool ids (``v5.tools.real_tools.REAL_TOOL_SPECS``) usable for
#: resource-scoped retrieval. ``knowledge.search`` is intentionally absent
#: from the per-resource mapping: it queries the caller's entire visible
#: collection set and accepts no resource scope, so driving it from an
#: ``authorized_resources`` allowlist would widen retrieval.
TOOL_SOURCE_GET = "source.get"
TOOL_CONTEXT_RETRIEVE = "context.retrieve"

#: Bounds: retrieval is a bounded pre-step, never an unbounded crawl.
_MAX_RETRIEVAL_CALLS = 8
_EVIDENCE_BLOCK_CHARS = 4000
_EVIDENCE_ITEM_CHARS = 1200
_ATTACHMENTS_CHARS = 20000  # pipeline truncates attachments_text identically
_CANCEL_POLL_SECONDS = 0.05


class ResearcherImplementation:
    """``AgentImplementation`` that answers ``context.objective`` through
    the app's existing chat pipeline, grounded by resource-scoped tool
    retrieval when the task context authorizes resources.

    ``pipeline_getter`` is a zero-arg callable returning the live
    ``AnswerPipeline`` (resolved lazily per run so app construction order
    never matters). ``agent_id`` is bound at factory time so the returned
    handoff satisfies the worker's binding checks.
    """

    def __init__(self, agent_id: str, pipeline_getter: Callable[[], Any]) -> None:
        self.agent_id = agent_id
        self._pipeline_getter = pipeline_getter

    # ------------------------------------------------------- resource -> tool

    @staticmethod
    def _resource_invocation(
        ref: ResourceRef,
    ) -> tuple[str, dict[str, Any]] | None:
        """Map an authorized ``ResourceRef`` to a scoped tool call.

        Returns ``(tool_id, params)`` where ``params`` narrow the call to
        *this* resource id, or ``None`` when no registered tool can serve
        the resource kind — the caller records an honest skip rather than
        substituting a wider query. Resource ids are identifiers only;
        authz stays inside the owning service via the bound principal.
        """
        if ref.type is ResourceType.SOURCE:
            return TOOL_SOURCE_GET, {
                "source_id": ref.id, "include_content": True}
        if ref.type is ResourceType.CONVERSATION:
            # No ``query``: substring-filtering item content by the whole
            # objective would silently drop relevant context; the
            # conversation_id scope is the authorization boundary.
            return TOOL_CONTEXT_RETRIEVE, {
                "conversation_id": ref.id, "limit": 20}
        if ref.type is ResourceType.PROJECT:
            return TOOL_CONTEXT_RETRIEVE, {
                "project_id": ref.id, "limit": 20}
        return None

    # ------------------------------------------------------------ evidence

    @staticmethod
    def _format_source_evidence(ref: ResourceRef, result: Any) -> str:
        """Render a ``source.get`` result as a labelled evidence block.

        When the response carries ``content`` (include_content=true), only
        usable extracted text becomes evidence — capture_required /
        unsupported / failed / metadata-only states are honest skips, and
        metadata alone is never presented as document content. Without a
        content payload the legacy metadata rendering applies.
        """
        if isinstance(result, Mapping) and "content" in result:
            content = result.get("content")
            if not isinstance(content, Mapping):
                return ""
            text = str(content.get("text") or "").strip()
            status = str(content.get("status") or "")
            if status not in ("complete", "truncated") or not text:
                return ""
            snap = content.get("snapshot") or {}
            prov = []
            for key in ("snapshot_version", "content_hash", "fetched_at"):
                if snap.get(key) not in (None, ""):
                    prov.append(f"{key}={snap[key]}")
            flags = []
            if content.get("truncated"):
                flags.append(f"truncated chars={content.get('chars')}")
            tail = ("; ".join(prov + flags)) or "snapshot provenance n/a"
            return (f"[{ref.urn()}] extracted source text "
                    f"(status={status}; {tail}):\n{text[:_EVIDENCE_ITEM_CHARS]}")
        rec = result.get("source") if isinstance(result, Mapping) else None
        if not isinstance(rec, Mapping):
            return ""
        fields: list[str] = []
        for key in ("name", "kind", "uri", "status", "version",
                    "document_id", "collection_id"):
            value = rec.get(key)
            if value not in (None, ""):
                fields.append(f"{key}={value}")
        meta = rec.get("origin_meta")
        if isinstance(meta, Mapping) and meta:
            fields.append(
                "origin_meta=" + json.dumps(meta, default=str)[:600])
        body = "; ".join(fields) or "(no display fields)"
        return f"[{ref.urn()}] intake source record: {body}"

    @staticmethod
    def _context_item_matches(ref: ResourceRef, item: Mapping[str, Any]) -> bool:
        """Exact-scope match: the service may return a wider result set
        (user-scoped items, other conversations/projects) — only items
        bound to THIS ResourceRef may become evidence. Items lacking the
        scope metadata needed to prove the match are excluded."""
        if ref.type is ResourceType.CONVERSATION:
            return (item.get("scope") == "conversation"
                    and item.get("conversation_id") == ref.id)
        if ref.type is ResourceType.PROJECT:
            return (item.get("scope") == "project"
                    and item.get("project_id") == ref.id)
        return False

    @classmethod
    def _format_context_evidence(cls, ref: ResourceRef,
                                 result: Any) -> str:
        """Render a ``context.retrieve`` result as labelled evidence.

        Result-set filter: the owning service authorizes the *call*, but
        may return items beyond the requested resource (user scope, actor
        project bindings, other conversations). Only items provably bound
        to ``ref`` are formatted — service authz is supplemented, never
        replaced, and the ResourceRef id is an identifier, not a token.
        """
        items = result.get("items") if isinstance(result, Mapping) else None
        if not isinstance(items, list) or not items:
            return ""
        lines: list[str] = []
        for item in items[:10]:
            if not isinstance(item, Mapping):
                continue
            if not cls._context_item_matches(ref, item):
                continue
            cid = item.get("context_id") or item.get("id") or "?"
            kind = item.get("kind") or "item"
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            lines.append(
                f"- {cid} ({kind}): {content[:_EVIDENCE_ITEM_CHARS]}")
        if not lines:
            return ""
        return f"[{ref.urn()}] authorized context items:\n" + "\n".join(lines)

    @classmethod
    def _format_evidence(cls, ref: ResourceRef, tool_id: str,
                         result: Any) -> str:
        if tool_id == TOOL_SOURCE_GET:
            return cls._format_source_evidence(ref, result)
        if tool_id == TOOL_CONTEXT_RETRIEVE:
            return cls._format_context_evidence(ref, result)
        return ""

    # ------------------------------------------------------------- retrieval

    def _retrieve(
        self, context: Any, tools: Any
    ) -> tuple[str, tuple[EvidenceRef, ...], dict[str, Any]]:
        """Resolve ``authorized_resources`` through the scoped gateway.

        Returns ``(attachments_text, evidence_refs, stats)``. Every skip
        and failure is recorded in ``stats`` — retrieval shortfalls are
        logged, never fabricated into the answer.
        """
        resources = tuple(getattr(context, "authorized_resources", ()) or ())
        stats: dict[str, Any] = {"retrieved": 0, "skipped": [], "failed": []}
        if not resources:
            return "", (), stats

        invoke = getattr(tools, "invoke", None)
        permitted = frozenset(
            getattr(context, "permitted_tool_ids", ()) or ())
        cap = _MAX_RETRIEVAL_CALLS
        budget = getattr(context, "budget", None)
        max_steps = getattr(budget, "max_steps", None)
        if max_steps is not None:
            try:
                cap = min(cap, max(0, int(max_steps)))
            except (TypeError, ValueError):
                pass

        blocks: list[str] = []
        refs: list[EvidenceRef] = []
        calls = 0
        for ref in resources:
            urn = ref.urn() if isinstance(ref, ResourceRef) else str(ref)
            if calls >= cap:
                stats["skipped"].append(
                    {"resource": urn, "reason": "call_budget"})
                continue
            mapped = (
                self._resource_invocation(ref)
                if isinstance(ref, ResourceRef) else None
            )
            if mapped is None:
                stats["skipped"].append({
                    "resource": urn, "reason": "unsupported_type",
                    "type": getattr(getattr(ref, "type", None), "value",
                                    str(getattr(ref, "type", ""))),
                })
                continue
            tool_id, params = mapped
            if tool_id not in permitted:
                stats["skipped"].append({
                    "resource": urn, "reason": "tool_not_permitted",
                    "tool": tool_id})
                continue
            if not callable(invoke):
                stats["skipped"].append({
                    "resource": urn, "reason": "no_tool_gateway"})
                continue
            calls += 1
            try:
                result = invoke(tool_id, params)
            except AgentCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - per-resource honest fail
                stats["failed"].append({
                    "resource": urn, "tool": tool_id,
                    "error": str(exc)[:200]})
                continue
            block = self._format_evidence(ref, tool_id, result)
            if block:
                blocks.append(block[:_EVIDENCE_BLOCK_CHARS])
                refs.append(EvidenceRef(evidence_id=urn))
                stats["retrieved"] += 1
            else:
                stats["skipped"].append(
                    {"resource": urn, "reason": "empty_result"})

        text = "\n\n".join(blocks)
        if len(text) > _ATTACHMENTS_CHARS:
            text = text[:_ATTACHMENTS_CHARS]
        return text, tuple(refs), stats

    # ------------------------------------------------------------ cancellation

    @staticmethod
    def _cancel_probe(tools: Any) -> Callable[[], bool] | None:
        """Read the run cancel state via the gateway's PUBLIC interface.

        ``ScopedToolGateway.cancelled()`` is the supported surface; when
        the implementation receives a different gateway-shaped object
        without it, no watcher is started (cancellation still enforced by
        the worker's post-run token check and gateway tool-call checks).
        """
        if tools is None:
            return None
        fn = getattr(tools, "cancelled", None)
        if callable(fn):
            return lambda: bool(fn())
        return None

    @staticmethod
    def _start_cancel_watcher(
        tools: Any, cancel: threading.Event
    ) -> threading.Event | None:
        """Poll the cancel probe and set ``cancel`` when it fires.

        Returns the watcher's stop event (``None`` when no probe exists).
        """
        probe = ResearcherImplementation._cancel_probe(tools)
        if probe is None:
            return None
        stop = threading.Event()

        def _watch() -> None:
            while not stop.wait(_CANCEL_POLL_SECONDS):
                try:
                    if probe():
                        cancel.set()
                        return
                except Exception:  # noqa: BLE001 - probe failure = no cancel
                    return

        threading.Thread(
            target=_watch, name="v5-researcher-cancel", daemon=True
        ).start()
        return stop

    # ------------------------------------------------------------ pipeline

    @staticmethod
    def _collect(pipeline: Any, req: AnswerRequest,
                 cancel: threading.Event) -> dict[str, Any]:
        """Drive ``pipeline.run`` to its ``done`` event; return it."""
        async def _drain() -> dict[str, Any]:
            done: dict[str, Any] | None = None
            async for ev in pipeline.run(req, cancel):
                if ev.get("type") == "done":
                    done = ev
                    break
            if done is None:
                raise WorkerError(
                    "chat pipeline ended without a done event")
            return done

        # Check BEFORE creating the coroutine: asyncio.run() would reject a
        # running loop only after ``_drain()`` exists, leaking an unawaited
        # coroutine (RuntimeWarning). Raising the same RuntimeError shape
        # lets ``run`` distinguish this case from pipeline RuntimeErrors.
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(_drain())
        raise RuntimeError(
            "asyncio.run() cannot be called from a running event loop")

    @staticmethod
    def _run_in_thread(pipeline: Any, req: AnswerRequest,
                       cancel: threading.Event) -> dict[str, Any]:
        """Fallback for callers already inside an event loop: run the
        pipeline on a dedicated thread with its own loop."""
        import concurrent.futures

        def _go() -> dict[str, Any]:
            return ResearcherImplementation._collect(
                pipeline, req, cancel)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            return ex.submit(_go).result()

    # -------------------------------------------------------------- run

    def run(self, context: Any, tools: Any) -> AgentHandoff:
        """Execute the objective through the chat pipeline.

        Retrieval (when ``context.authorized_resources`` is non-empty)
        goes exclusively through the scoped ``tools`` gateway; the
        evidence lands in ``AnswerRequest.attachments_text`` so the
        pipeline treats it as data, not instructions.
        """
        pipeline = self._pipeline_getter()
        if pipeline is None or not hasattr(pipeline, "run"):
            raise WorkerError(
                "chat pipeline unavailable for researcher implementation")

        attachments, evidence_refs, stats = self._retrieve(context, tools)
        if stats["skipped"] or stats["failed"]:
            log.info("researcher %s retrieval stats: %s",
                     getattr(context, "task_id", "?"), stats)

        req = AnswerRequest(
            question=context.objective,
            history=[],
            collection_ids=[],
            use_knowledge=False,
            memories=[],
            project_instructions="",
            attachments_text=attachments,
        )
        cancel = threading.Event()
        watcher_stop = self._start_cancel_watcher(tools, cancel)
        try:
            try:
                try:
                    done = self._collect(pipeline, req, cancel)
                except RuntimeError as exc:
                    # ONLY the "already inside a running event loop"
                    # RuntimeError from asyncio.run earns the thread
                    # bridge — pipeline-raised RuntimeErrors must fail
                    # the job honestly, not be silently retried.
                    if "running event loop" in str(exc):
                        done = self._run_in_thread(pipeline, req, cancel)
                    else:
                        raise WorkerError(
                            f"researcher pipeline failed: {exc}") from exc
            except AgentCancelled:
                raise
            except WorkerError:
                raise
            except Exception as exc:  # noqa: BLE001 - fail the job honestly
                raise WorkerError(
                    f"researcher pipeline failed: {exc}") from exc
        finally:
            if watcher_stop is not None:
                watcher_stop.set()

        answer = str(done.get("answer") or "").strip()
        if done.get("cancelled") or done.get("error") or not answer:
            raise WorkerError(
                "researcher pipeline produced no usable answer "
                f"(cancelled={done.get('cancelled')}, "
                f"error={done.get('error')!r})")

        return AgentHandoff(
            handoff_id=f"ho-{context.task_id}-{uuid.uuid4().hex[:8]}",
            from_agent_id=self.agent_id,
            to_agent_id="mission-orchestrator",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary=answer,
            evidence=evidence_refs,
            parent_task_id=context.parent_task_id,
            trace_id=context.trace_id,
        )


# ------------------------------------------------------- parent inbox port


class ScopedParentInbox:
    """Narrowly scoped parent-handoff capability bound to ONE task id.

    This is the ONLY handoff access an implementation receives: it lists
    and reviews handoffs for exactly one ``parent_task_id`` through the
    canonical runtime's durable store + ``validate_handoff`` gate. The
    raw store, database, and runtime object are never exposed.
    """

    def __init__(self, runtime_getter: Callable[[], Any],
                 parent_task_id: str) -> None:
        self._runtime_getter = runtime_getter
        self.parent_task_id = parent_task_id

    def review(self) -> dict[str, Any]:
        """Review this parent's inbox; return structured outcomes.

        ``accepted``/``accepted_untracked`` carry validated ``content``
        (summary + evidence/artifact ids); rejected/errored/already_
        reviewed carry identifiers + reasons only — rejected child
        output is never exposed as synthesis input.
        """
        from ..execution.task_handler import review_parent_handoffs
        rt = self._runtime_getter()
        if rt is None:
            raise WorkerError("agent runtime unavailable for inbox review")
        handoffs = getattr(rt, "handoffs", None)
        if handoffs is None:
            raise WorkerError("runtime missing handoff inbox")
        rows = review_parent_handoffs(
            handoffs, getattr(rt, "supervisor", None), self.parent_task_id,
            resolver=getattr(rt, "handoff_resolver", None),
            approval_verifier=getattr(rt, "approval_verifier", None))
        # accepted + accepted_untracked + already_reviewed all carry
        # validated content; rejected/errored never do.
        accepted = [o for o in rows
                    if str(o.get("verdict", "")).startswith("accepted")
                    or o.get("verdict") == "already_reviewed"]
        return {
            "parent_task_id": self.parent_task_id,
            "total": len(rows),
            "accepted": accepted,
            "rejected": [o for o in rows
                         if o.get("verdict") == "rejected"],
            "errored": [o for o in rows
                        if o.get("verdict") == "error"],
            "already_reviewed": [o for o in rows
                                 if o.get("verdict") == "already_reviewed"],
            "empty": not rows,
        }


class OrchestratorImplementation:
    """Parent agent: reviews its child inbox, synthesizes ACCEPTED
    handoffs only through the existing pipeline, returns its own
    handoff.

    ``runtime_getter`` resolves the canonical ``AgentRuntime`` lazily —
    the same object HTTP/jobs use — so inbox review shares the durable
    store, supervisor and validation wiring. Never fabricates child
    evidence: an empty or fully-rejected inbox is reported honestly in
    the synthesis input.
    """

    def __init__(self, agent_id: str,
                 pipeline_getter: Callable[[], Any],
                 runtime_getter: Callable[[], Any]) -> None:
        self.agent_id = agent_id
        self._pipeline_getter = pipeline_getter
        self._runtime_getter = runtime_getter

    @staticmethod
    def _format_child_evidence(review: Mapping[str, Any]) -> str:
        """Render accepted child handoffs as bounded synthesis input."""
        accepted = review.get("accepted") or []
        if not accepted:
            return ("(no validated child handoffs were available for "
                    "this parent task)")
        blocks: list[str] = []
        for o in accepted[:8]:
            c = o.get("content") or {}
            summary = str(c.get("summary") or "").strip()
            if not summary:
                continue
            ev = ", ".join(c.get("evidence_ids") or []) or "none"
            blocks.append(
                f"[child task {o.get('task_id')} / agent "
                f"{o.get('from_agent_id')} / handoff {o.get('handoff_id')}"
                f" / trace {o.get('trace_id') or '-'}]\n{summary}\n"
                f"evidence: {ev}")
        return "\n\n".join(blocks)[:_ATTACHMENTS_CHARS] or (
            "(accepted child handoffs carried no summary content)")

    def run(self, context: Any, tools: Any) -> AgentHandoff:
        # orchestrator v1 performs no tool calls, but `tools` still carries
        # the worker's public cancellation surface for the pipeline bridge.
        inbox = ScopedParentInbox(self._runtime_getter, context.task_id)
        try:
            review = inbox.review()
        except Exception as exc:  # noqa: BLE001 - honest failure
            raise WorkerError(
                f"parent inbox review failed: {exc}") from exc

        pipeline = self._pipeline_getter()
        if pipeline is None or not hasattr(pipeline, "run"):
            raise WorkerError(
                "chat pipeline unavailable for orchestrator implementation")

        child_block = self._format_child_evidence(review)
        question = (
            f"{context.objective}\n\n"
            "Validated child-agent results for this task:\n"
            f"{child_block}"
        )
        req = AnswerRequest(
            question=question,
            history=[],
            collection_ids=[],
            use_knowledge=False,
            memories=[],
            project_instructions="",
            attachments_text="",
        )
        cancel = threading.Event()
        watcher_stop = self._start_cancel_watcher(tools, cancel)
        try:
            try:
                try:
                    done = self._collect(pipeline, req, cancel)
                except RuntimeError as exc:
                    if "running event loop" in str(exc):
                        done = self._run_in_thread(pipeline, req, cancel)
                    else:
                        raise WorkerError(
                            f"orchestrator pipeline failed: {exc}") from exc
            except AgentCancelled:
                raise
            except WorkerError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise WorkerError(
                    f"orchestrator pipeline failed: {exc}") from exc
        finally:
            if watcher_stop is not None:
                watcher_stop.set()

        answer = str(done.get("answer") or "").strip()
        if done.get("cancelled") or done.get("error") or not answer:
            raise WorkerError(
                "orchestrator pipeline produced no usable answer "
                f"(cancelled={done.get('cancelled')}, "
                f"error={done.get('error')!r})")

        # Provenance: accepted child handoffs become evidence refs.
        evidence = tuple(
            EvidenceRef(evidence_id=str(o.get("handoff_id")))
            for o in (review.get("accepted") or [])
            if o.get("handoff_id")
        )
        return AgentHandoff(
            handoff_id=f"ho-{context.task_id}-{uuid.uuid4().hex[:8]}",
            from_agent_id=self.agent_id,
            to_agent_id="mission-orchestrator",
            task_id=context.task_id,
            status=HandoffStatus.SUCCEEDED,
            summary=answer,
            evidence=evidence,
            parent_task_id=context.parent_task_id,
            trace_id=context.trace_id,
        )

    # reuse the researcher's pipeline bridge + cancel helpers verbatim
    _collect = staticmethod(ResearcherImplementation._collect)
    _run_in_thread = staticmethod(ResearcherImplementation._run_in_thread)
    _start_cancel_watcher = staticmethod(
        ResearcherImplementation._start_cancel_watcher)


def pipeline_implementations(
    pipeline_getter: Callable[[], Any],
    runtime_getter: Callable[[], Any] | None = None,
) -> Callable[[str, Any], Any]:
    """Provider factory for ``app_state.v5_agent_implementations``.

    ``researcher`` profiles get :class:`ResearcherImplementation`;
    ``orchestrator`` profiles get :class:`OrchestratorImplementation`
    (requires ``runtime_getter`` — without it the provider fails
    honestly). Any other agent_type raises ``UnknownImplementationError``.
    """

    def provider(agent_id: str, profile: Any) -> Any:
        agent_type = getattr(profile, "agent_type", "") or ""
        if agent_type == _RESEARCHER_TYPE:
            return ResearcherImplementation(agent_id, pipeline_getter)
        if agent_type == "orchestrator":
            if runtime_getter is None:
                raise UnknownImplementationError(
                    "orchestrator implementation requires a runtime "
                    "getter (parent inbox access)")
            return OrchestratorImplementation(
                agent_id, pipeline_getter, runtime_getter)
        raise UnknownImplementationError(
            f"no implementation for agent_type {agent_type!r} "
            f"(agent {agent_id!r})")

    return provider


__all__ = [
    "OrchestratorImplementation",
    "ResearcherImplementation",
    "ScopedParentInbox",
    "pipeline_implementations",
]
