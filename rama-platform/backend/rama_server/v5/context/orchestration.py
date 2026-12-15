"""V5 context orchestration — Part-5 memory orchestration (post-WP-20).

``ContextOrchestrator`` is the single seam between the scoped context
store (``ContextService.retrieve``) and prompt assembly: given a
task/mission context (actor + scope bindings + optional task text) it
selects the relevant items, applies the caller's consent and budget, and
returns ready-to-inject lines via ``model.prompt_lines`` — so epistemic
provenance labels are preserved end-to-end and inferred material can
never silently become an instruction (Phase-8 blueprint §3.3/§5.2).

Contract:

- **Consent**: ``memory_enabled`` defaults to ``False`` — an omitted
  argument can never enable memory. Callers must opt in explicitly
  (``memory_enabled=True``) after verifying account preference; the chat
  seam does this via ``_memory_consent`` and re-checks itself, so a
  caller that forgets the gate still cannot leak context.
- **Scope bindings**: non-user scopes are honoured only when the caller
  supplies the matching ``session_id``/``conversation_id``/``project_id``;
  explicit arguments override whatever the actor mapping carries.
- **Budget**: ``max_items`` caps the count and ``max_tokens`` caps the
  approximate token cost of the rendered lines (chars/4 heuristic —
  deterministic, no tokenizer dependency). Selection walks items in
  ``retrieve`` rank order (kind-authority → scope-specificity → freshness
  → confidence) and skips any item that would overflow the remaining
  budget, so lower-ranked small items can still fit.
- **Labels**: lines are rendered by ``prompt_lines`` on the FINAL
  selection — every line carries its epistemic label
  (``[explicit user preference, scope=user]``, ``[UNCONFIRMED
  INFERENCE …]``, …) exactly as retrieval produced them.
"""
from __future__ import annotations

import math
import inspect
from typing import Any
from collections.abc import Awaitable, Callable, Mapping, Sequence

from .model import SCHEMA_VERSION, prompt_lines
from .service import ContextService

#: Defaults mirror the chat seam's historical posture (≤10 lines).
DEFAULT_MAX_ITEMS = 10
DEFAULT_MAX_TOKENS = 1200
#: Rough chars-per-token heuristic for budget accounting. Deliberately
#: conservative-simple: orchestration budgets are prompt-space guards,
#: not billing — exact tokenization happens downstream.
CHARS_PER_TOKEN = 4
#: Candidate pool fetched from ``retrieve`` before budget selection. The
#: service caps at 200 anyway; fetching the full ranked pool lets the
#: token budget skip oversized top items instead of starving the prompt.
CANDIDATE_FETCH_LIMIT = 200


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (ceil(chars / 4), min 1)."""
    return max(1, math.ceil(len(text or "") / CHARS_PER_TOKEN))


def _empty(*, consent: bool, budget: Mapping[str, int],
           scope: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "consent": consent,
        "items": [],
        "lines": [],
        "count": 0,
        "dropped": {"budget_items": 0, "budget_tokens": 0,
                    "duplicates": 0},
        "budget": dict(budget),
        "scope": dict(scope),
    }


class ContextOrchestrator:
    """Select + package scoped context for a task/mission prompt.

    Wraps one ``ContextService``; stateless otherwise — safe to share.
    """

    def __init__(self, service: ContextService):
        self.service = service

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _binding(actor: Mapping[str, Any], key: str,
                 override: str | None) -> str | None:
        """Effective scope binding: explicit arg wins, else actor field."""
        if override is not None:
            return override
        val = (actor or {}).get(key)
        return val if isinstance(val, str) and val else None

    @staticmethod
    def _norm_content(item: Mapping[str, Any]) -> str:
        return " ".join(str(item.get("content") or "").split()).lower()

    # ------------------------------------------------------------ orchestrate
    def orchestrate(self, actor: Mapping[str, Any], *,
                    memory_enabled: bool = False,
                    session_id: str | None = None,
                    conversation_id: str | None = None,
                    project_id: str | None = None,
                    query: str | None = None,
                    task: str | None = None,
                    max_items: int = DEFAULT_MAX_ITEMS,
                    max_tokens: int = DEFAULT_MAX_TOKENS,
                    max_line_chars: int = 500,
                    include_proposed: bool = False,
                    include_disputed: bool = False,
                    candidate_limit: int = CANDIDATE_FETCH_LIMIT,
                    semantic_ranker: Callable[[str, list[dict[str, Any]]], Mapping[str, float]] | None = None,
                    ) -> dict[str, Any]:
        """Select relevant context for a task and render labelled lines.

        ``actor`` carries ``user_id`` (+ optional ``role``) — the service
        enforces ownership/scope authz; the orchestrator only adds the
        task-level bindings. ``task``/``query`` is the task or mission
        text used for relevance filtering inside ``retrieve``.
        """
        try:
            max_items = max(0, int(max_items))
        except (TypeError, ValueError):
            max_items = DEFAULT_MAX_ITEMS
        try:
            max_tokens = max(0, int(max_tokens))
        except (TypeError, ValueError):
            max_tokens = DEFAULT_MAX_TOKENS
        budget = {"max_items": max_items, "max_tokens": max_tokens}
        sid = self._binding(actor, "session_id", session_id)
        cid = self._binding(actor, "conversation_id", conversation_id)
        pid = self._binding(actor, "project_id", project_id)
        scope = {"session_id": sid, "conversation_id": cid,
                 "project_id": pid}
        consent = bool(memory_enabled)
        if not consent or max_items <= 0 or max_tokens <= 0:
            return _empty(consent=consent, budget=budget, scope=scope)

        # Bind the actor to the effective scope so the service's
        # _scope_matches_actor checks see the same ids retrieve uses.
        bound = dict(actor or {})
        bound["session_id"] = sid
        bound["conversation_id"] = cid
        bound["project_id"] = pid
        q = (query if query is not None else task) or None
        res = self.service.retrieve(
            bound, session_id=sid, conversation_id=cid, project_id=pid,
            include_proposed=include_proposed,
            include_disputed=include_disputed, query=q,
            limit=max(1, min(int(candidate_limit or CANDIDATE_FETCH_LIMIT),
                             200)),
            semantic_ranker=semantic_ranker)
        candidates = res.get("items") or []

        selected: list[dict[str, Any]] = []
        seen: set[str] = set()
        used_tokens = 0
        dropped_budget_items = 0
        dropped_budget_tokens = 0
        dropped_dupes = 0
        for it in candidates:
            if len(selected) >= max_items:
                dropped_budget_items += 1
                continue
            key = self._norm_content(it)
            if key and key in seen:
                dropped_dupes += 1
                continue
            line = prompt_lines([it], max_chars=max_line_chars)
            if not line:
                continue
            cost = estimate_tokens(line[0])
            if used_tokens + cost > max_tokens:
                dropped_budget_tokens += 1
                continue
            seen.add(key)
            selected.append(it)
            used_tokens += cost

        lines = prompt_lines(selected, max_chars=max_line_chars)
        dropped = dict(res.get("dropped") or {})
        dropped.update({"budget_items": dropped_budget_items,
                        "budget_tokens": dropped_budget_tokens,
                        "duplicates": dropped_dupes})
        return {
            "schema_version": SCHEMA_VERSION,
            "consent": consent,
            "items": selected,
            "lines": lines,
            "count": len(selected),
            "tokens_estimated": used_tokens,
            "dropped": dropped,
            "budget": budget,
            "scope": scope,
        }

    async def orchestrate_async(
        self, actor: Mapping[str, Any], *,
        embedder: Callable[[list[str]], Awaitable[Sequence[Sequence[float]] | None]] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Run semantic retrieval with the configured async embedding backend.

        Embeddings are computed for the query and the authorized candidate
        memories, then cosine scores are passed back through the same scoped
        retrieval, authority, lifecycle and prompt-budget gates as lexical
        retrieval. Any embedding failure falls back to deterministic lexical
        retrieval without changing consent or scope behavior.
        """
        query = (kwargs.get("query") if kwargs.get("query") is not None
                 else kwargs.get("task")) or ""
        if (not kwargs.get("memory_enabled") or not str(query).strip()
                or embedder is None):
            return self.orchestrate(actor, **kwargs)
        sid = self._binding(actor, "session_id", kwargs.get("session_id"))
        cid = self._binding(actor, "conversation_id", kwargs.get("conversation_id"))
        pid = self._binding(actor, "project_id", kwargs.get("project_id"))
        bound = dict(actor or {})
        bound.update({"session_id": sid, "conversation_id": cid, "project_id": pid})
        try:
            candidates = self.service.retrieve(
                bound, session_id=sid, conversation_id=cid, project_id=pid,
                include_proposed=bool(kwargs.get("include_proposed", False)),
                include_disputed=bool(kwargs.get("include_disputed", False)),
                query=None,
                limit=max(1, min(int(kwargs.get("candidate_limit") or CANDIDATE_FETCH_LIMIT), 200)),
            ).get("items") or []
            if not candidates:
                return self.orchestrate(actor, **kwargs)
            texts = [str(query)] + [str(item.get("content") or "") for item in candidates]
            vectors = await embedder(texts)
            if vectors is None or len(vectors) != len(texts):
                return self.orchestrate(actor, **kwargs)
            query_vector = [float(value) for value in vectors[0]]
            qnorm = math.sqrt(sum(value * value for value in query_vector))
            if not query_vector or not math.isfinite(qnorm) or qnorm <= 0:
                return self.orchestrate(actor, **kwargs)
            scores: dict[str, float] = {}
            for item, raw_vector in zip(candidates, vectors[1:]):
                vector = [float(value) for value in raw_vector]
                if len(vector) != len(query_vector):
                    continue
                norm = math.sqrt(sum(value * value for value in vector))
                if norm <= 0 or not math.isfinite(norm):
                    continue
                score = sum(a * b for a, b in zip(query_vector, vector)) / (qnorm * norm)
                if math.isfinite(score):
                    scores[str(item.get("context_id") or item.get("id") or "")] = score
            if not scores:
                return self.orchestrate(actor, **kwargs)
            return self.orchestrate(
                actor,
                semantic_ranker=lambda _query, items: {
                    str(item.get("context_id") or item.get("id") or ""):
                    scores[str(item.get("context_id") or item.get("id") or "")]
                    for item in items
                    if str(item.get("context_id") or item.get("id") or "") in scores
                },
                **kwargs,
            )
        except Exception:  # embedding is an enhancement, never a hard dependency
            return self.orchestrate(actor, **kwargs)

    def memory_lines(self, actor: Mapping[str, Any], **kwargs
                     ) -> list[str]:
        """Convenience: just the prompt lines (chat-seam shape)."""
        return list(self.orchestrate(actor, **kwargs).get("lines") or [])
