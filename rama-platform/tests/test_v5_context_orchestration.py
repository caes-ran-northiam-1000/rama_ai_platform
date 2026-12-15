"""Part-5 memory orchestration tests — ``ContextOrchestrator``.

Covers the orchestration contract layered on WP-20's ``ContextService``:
consent gate (``memory_enabled``), scope-binding isolation, item/token
budget caps, and provenance-label preservation through ``prompt_lines``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from rama_server.v5.context import (ContextOrchestrator, ContextService,
                                    ContextSource)
from rama_server.v5.context.orchestration import estimate_tokens


def _actor(uid: str = "u1", **kw) -> dict:
    return {"user_id": uid, "role": kw.pop("role", "editor"),
            "project_id": kw.pop("project_id", None),
            "session_id": kw.pop("session_id", None),
            "conversation_id": kw.pop("conversation_id", None),
            "org_id": None, **kw}


@pytest.fixture
def svc(tmp_path):
    return ContextService(tmp_path / "ctx.sqlite3")


@pytest.fixture
def orch(svc):
    return ContextOrchestrator(svc)


def _pref(svc, actor, content="always cite sources", **kw):
    kw.setdefault("kind", "explicit_preference")
    return svc.create(actor, content, **kw)


def _inferred(svc, actor, content="user prefers terse answers", **kw):
    kw.setdefault("kind", "inferred_pattern")
    kw.setdefault("confidence", 0.8)
    kw.setdefault("evidence", [{"ref": "chat:c1", "note": "repeated"}])
    kw.setdefault("source", "system_inference")
    return svc.create(actor, content, **kw)


# ------------------------------------------------------------------ consent

def test_consent_off_returns_empty(orch, svc):
    _pref(svc, _actor(), "always cite sources")
    res = orch.orchestrate(_actor(), memory_enabled=False)
    assert res["consent"] is False
    assert res["items"] == [] and res["lines"] == [] and res["count"] == 0
    # memory_lines convenience seam honours the same gate
    assert orch.memory_lines(_actor(), memory_enabled=False) == []
    # consent ON → the same item flows through with its label
    res_on = orch.orchestrate(_actor(), memory_enabled=True)
    assert res_on["count"] == 1
    assert "explicit user preference" in res_on["lines"][0]


def test_omitted_consent_defaults_to_no_memory(orch, svc):
    """Regression (MA #2): ``memory_enabled`` defaults to False — a caller
    that forgets the argument gets no context lines, never implicit consent.
    """
    _pref(svc, _actor(), "always cite sources")
    res = orch.orchestrate(_actor())
    assert res["consent"] is False
    assert res["items"] == [] and res["lines"] == [] and res["count"] == 0
    assert orch.memory_lines(_actor()) == []
    # explicit opt-in still works
    assert orch.orchestrate(_actor(), memory_enabled=True)["count"] == 1


def test_zero_budget_returns_empty(orch, svc):
    _pref(svc, _actor(), "fact one")
    assert orch.orchestrate(_actor(), max_items=0, memory_enabled=True)["count"] == 0
    assert orch.orchestrate(_actor(), max_tokens=0, memory_enabled=True)["count"] == 0


# ------------------------------------------------------------- scope binding

def test_scope_isolation_via_orchestrator(orch, svc):
    a = _actor("u1", conversation_id="conv-A")
    b = _actor("u1", conversation_id="conv-B")
    svc.create(a, "draft outline for novel", kind="fact",
               scope="conversation")
    svc.create(_actor("u1", session_id="s1"), "temp note", kind="fact",
               scope="session")
    # conversation binding on the actor is honoured
    res = orch.orchestrate(b, memory_enabled=True)
    assert res["items"] == []
    res_a = orch.orchestrate(a, memory_enabled=True)
    assert [i["content"] for i in res_a["items"]] == [
        "draft outline for novel"]
    # explicit override args win over actor fields: conv-B + s1 matches
    # the session item only — the conv-A item stays isolated
    res_ov = orch.orchestrate(a, conversation_id="conv-B",
                              session_id="s1", memory_enabled=True)
    assert [i["content"] for i in res_ov["items"]] == ["temp note"]
    res_ov2 = orch.orchestrate(_actor("u1"), conversation_id="conv-A", memory_enabled=True)
    assert [i["content"] for i in res_ov2["items"]] == [
        "draft outline for novel"]
    # session-scoped item only surfaces with the matching session id
    res_s = orch.orchestrate(_actor("u1"), session_id="s1", memory_enabled=True)
    assert "temp note" in [i["content"] for i in res_s["items"]]
    assert "draft outline for novel" not in \
        [i["content"] for i in res_s["items"]]


def test_user_scope_still_owner_only(orch, svc):
    _pref(svc, _actor("u1"), "u1 secret pref")
    _pref(svc, _actor("u2"), "u2 secret pref")
    assert [i["content"] for i in
            orch.orchestrate(_actor("u1"), memory_enabled=True)["items"]] == ["u1 secret pref"]
    assert orch.orchestrate(_actor("u3"), memory_enabled=True)["count"] == 0


# ------------------------------------------------------------------ budgets

def test_max_items_budget(orch, svc):
    for i in range(5):
        _pref(svc, _actor(), f"pref number {i}")
    res = orch.orchestrate(_actor(), max_items=2, memory_enabled=True)
    assert res["count"] == 2
    assert res["budget"]["max_items"] == 2
    assert len(res["lines"]) == 2
    assert res["dropped"]["budget_items"] == 3


def test_max_tokens_budget(orch, svc):
    # five long explicit preferences — all same authority; freshness order
    for i in range(5):
        _pref(svc, _actor(),
              f"preference {i}: " + "x" * 200)
    res = orch.orchestrate(_actor(), max_items=50, max_tokens=200, memory_enabled=True)
    assert 0 < res["count"] < 5
    assert res["tokens_estimated"] <= 200
    assert res["dropped"]["budget_tokens"] > 0
    # every emitted line still fits its own rendered cost inside budget
    total = sum(estimate_tokens(ln) for ln in res["lines"])
    assert total == res["tokens_estimated"] <= 200


def test_smaller_items_can_fill_remaining_token_budget(orch, svc):
    # one huge item ranked first + one tiny item: the tiny one should
    # still be admitted when the huge one blows the token budget.
    svc.create(_actor(), "huge " + "y" * 2000, kind="explicit_preference")
    svc.create(_actor(), "tiny fact", kind="fact")
    res = orch.orchestrate(_actor(), max_items=10, max_tokens=40, memory_enabled=True)
    contents = [i["content"] for i in res["items"]]
    assert "tiny fact" in contents
    assert not any(c.startswith("huge ") for c in contents)


# ------------------------------------------------------- labels & provenance

def test_labels_and_provenance_preserved(orch, svc):
    _pref(svc, _actor(), "always cite sources")
    inf = _inferred(svc, _actor(), "user prefers terse answers")
    svc.confirm(_actor(), inf["context_id"])
    res = orch.orchestrate(_actor(), memory_enabled=True)
    assert res["count"] == 2
    joined = "\n".join(res["lines"])
    # explicit first (authority), inferred labelled — never bare content
    assert "explicit user preference" in joined
    assert "inferred pattern" in joined
    assert "not user-stated" in joined
    # raw content never appears without its epistemic label prefix
    for ln in res["lines"]:
        assert ln.startswith("- [")
    # items carry full provenance for downstream audit
    by_content = {i["content"]: i for i in res["items"]}
    assert by_content["user prefers terse answers"]["epistemic"] \
        == "system_inferred"
    assert by_content["user prefers terse answers"]["source"] \
        == ContextSource.SYSTEM_INFERENCE.value


def test_proposed_items_stay_hidden_unless_requested(orch, svc):
    _inferred(svc, _actor(), "unconfirmed guess")
    res = orch.orchestrate(_actor(), memory_enabled=True)
    assert res["count"] == 0
    res2 = orch.orchestrate(_actor(), include_proposed=True, memory_enabled=True)
    assert res2["count"] == 1
    assert "UNCONFIRMED INFERENCE" in res2["lines"][0]


def test_rank_order_respected_under_budget(orch, svc):
    # inferred confirmed + explicit: explicit must win the single slot
    inf = _inferred(svc, _actor(), "guess")
    svc.confirm(_actor(), inf["context_id"])
    _pref(svc, _actor(), "cite sources")
    res = orch.orchestrate(_actor(), max_items=1, memory_enabled=True)
    assert res["items"][0]["kind"] == "explicit_preference"


def test_task_query_filters_candidates(orch, svc):
    _pref(svc, _actor(), "prefers dark mode")
    svc.create(_actor(), "project codename falcon", kind="fact")
    res = orch.orchestrate(_actor(), task="falcon", memory_enabled=True)
    assert [i["content"] for i in res["items"]] == [
        "project codename falcon"]


# ------------------------------------------------------------- estimate util

def test_estimate_tokens_bounds():
    assert estimate_tokens("") == 1
    assert estimate_tokens("a" * 8) == 2
    assert estimate_tokens("a" * 400) == 100


# ------------------------------------------------------- HTTP seam (consent)

def _ctx_settings(tmp_path):
    cfg = {"paths": {"users_store": "users",
                     "feedback_store": "data/feedback/feedback.tsv",
                     "knowledge_store": "corpus"},
           "model": {"backend": "echo", "embedding_model": "echo-hash-64"},
           "server": {"allowed_hosts": ["testserver", "127.0.0.1", "localhost"]},
           "v5": {"context_memory_v1": True, "resource_contracts_v1": True}}
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    from rama_server.settings import load_settings
    return load_settings(tmp_path / "config.json", tmp_path)


def test_context_memory_lines_consent_gate(tmp_path):
    """The chat seam returns [] until memory_enabled consent is granted,
    then labelled lines once it is — flag on throughout."""
    from fastapi.testclient import TestClient
    from conftest import register
    from rama_server.app import create_app
    from rama_server.routers.v5_context import context_memory_lines

    class _Req:
        def __init__(self, app):
            self.app = app

    with TestClient(create_app(_ctx_settings(tmp_path),
                               frontend_dist=tmp_path / "nodist")) as c:
        u = register(c, "orchuser")
        uid = u.data["user_id"]
        req = _Req(c.app)
        # seed a user-scope item via the service directly
        svc = c.app.state.v5_context_service if hasattr(
            c.app.state, "v5_context_service") else None
        if svc is None:
            from rama_server.v5.context import ContextService
            svc = ContextService(Path(c.app.state.settings.data_root)
                                 / "v5_context.sqlite3")
            c.app.state.v5_context_service = svc
        svc.create({"user_id": uid, "role": "editor"},
                   "always cite sources", kind="explicit_preference")

        # consent OFF (default) → empty
        assert context_memory_lines(req, uid) == []
        # grant consent → labelled line flows through
        c.app.state.accounts.update_preferences(
            uid, {"memory_enabled": True})
        lines = context_memory_lines(req, uid)
        assert len(lines) == 1
        assert "explicit user preference" in lines[0]
        assert lines[0].startswith("[")   # bullet stripped for memories
        # revoke → empty again
        c.app.state.accounts.update_preferences(
            uid, {"memory_enabled": False})
        assert context_memory_lines(req, uid) == []


def test_project_shared_context_candidates_are_not_duplicated(svc):
    owner = _actor("owner", project_id="project-1")
    member = _actor("member", project_id="project-1")
    svc.create(owner, "owner project context", kind="fact",
               scope="project", project_id="project-1")
    svc.create(member, "member project context", kind="fact",
               scope="project", project_id="project-1")

    result = svc.retrieve(member, project_id="project-1", limit=20)
    contents = [item["content"] for item in result["items"]]
    assert contents.count("owner project context") == 1
    assert contents.count("member project context") == 1
    assert result["count"] == 2


@pytest.mark.parametrize("limit", [-1, 1.5, True, "10"])
def test_context_retrieval_rejects_invalid_limits(svc, limit):
    with pytest.raises(ValueError, match="limit must be"):
        svc.retrieve(_actor(), limit=limit)


def test_context_retrieval_zero_limit_returns_no_candidates(svc):
    svc.create(_actor(), "a context item", kind="fact")
    result = svc.retrieve(_actor(), limit=0)
    assert result["items"] == []
    assert result["count"] == 0

def test_context_query_ranks_by_term_coverage(svc):
    actor = _actor()
    svc.create(actor, "semantic retrieval uses vector ranking", kind="fact")
    svc.create(actor, "semantic retrieval improves results", kind="fact")
    result = svc.retrieve(actor, query="semantic retrieval vector", limit=10)
    assert result["items"][0]["content"] == "semantic retrieval uses vector ranking"
    assert result["count"] == 2

def test_semantic_ranker_can_rerank_scoped_memory_candidates(tmp_path):
    service = ContextService(
        tmp_path / "semantic.sqlite3",
        semantic_ranker=lambda query, items: {
            item["context_id"]: (0.95 if item["content"].startswith("beta") else 0.1)
            for item in items
        },
    )
    actor = _actor()
    first = service.create(actor, "alpha shared topic", kind="fact")
    second = service.create(actor, "beta shared topic", kind="fact")
    result = service.retrieve(actor, query="shared topic")
    assert result["items"][0]["context_id"] == second["context_id"]
    assert result["retrieval"]["semantic"] is True


def test_semantic_ranker_failure_falls_back_to_lexical_retrieval(tmp_path):
    def broken_ranker(query, items):
        raise RuntimeError("embedding service unavailable")

    service = ContextService(tmp_path / "semantic-fallback.sqlite3",
                             semantic_ranker=broken_ranker)
    actor = _actor()
    service.create(actor, "shared lexical topic", kind="fact")
    result = service.retrieve(actor, query="shared topic")
    assert result["count"] == 1
    assert result["retrieval"]["semantic"] is False
    assert result["retrieval"]["semantic_error"] == "RuntimeError"


def test_consolidate_duplicates_preserves_survivor_and_audit_history(svc):
    actor = _actor()
    older = svc.create(actor, "Prefers concise answers", kind="fact")
    newer = svc.create(actor, "  PREFERS concise answers  ", kind="fact")
    result = svc.consolidate_duplicates(actor)
    assert result["consolidated"] == 1
    assert result["superseded_ids"] == [newer["context_id"]]
    survivor = svc.get(actor, older["context_id"])
    duplicate = svc.get(actor, newer["context_id"], include_all_status=True)
    assert survivor["status"] == "active"
    assert duplicate["status"] == "superseded"
    assert duplicate["superseded_by"] == older["context_id"]

def test_semantic_ranker_recovers_synonym_candidates_without_lexical_overlap(tmp_path):
    service = ContextService(
        tmp_path / "semantic-synonyms.sqlite3",
        semantic_ranker=lambda query, items: {
            item["context_id"]: (0.9 if "automobile" in item["content"] else 0.1)
            for item in items
        },
    )
    actor = _actor()
    service.create(actor, "The automobile requires regular maintenance", kind="fact")
    service.create(actor, "A bicycle has two wheels", kind="fact")
    result = service.retrieve(actor, query="car")
    assert result["count"] == 2
    assert "automobile" in result["items"][0]["content"]
    assert result["retrieval"]["semantic"] is True

def test_async_context_orchestrator_uses_embeddings_for_semantic_ranking(svc):
    orch = ContextOrchestrator(svc)
    actor = _actor()
    car = svc.create(actor, "The automobile needs regular maintenance", kind="fact")
    svc.create(actor, "A bicycle has two wheels", kind="fact")

    async def embedder(texts):
        vectors = []
        for text in texts:
            lowered = text.lower()
            if lowered == "car" or "automobile" in lowered:
                vectors.append([1.0, 0.0])
            else:
                vectors.append([0.0, 1.0])
        return vectors

    result = asyncio.run(orch.orchestrate_async(
        actor, memory_enabled=True, query="car", embedder=embedder,
    ))
    assert result["count"] == 2
    assert result["items"][0]["context_id"] == car["context_id"]
