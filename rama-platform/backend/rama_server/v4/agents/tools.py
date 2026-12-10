"""Pluggable, permission-scoped tool registry for v4 agents.

NO arbitrary code execution: agents may only invoke tools registered here —
each a typed callable ``handler(arguments: dict, ctx: ToolContext) -> Any``.

Builtins are safe/read-mostly; anything side-effecting declares
``side_effecting=True`` + ``requires_approval=True`` and is gated by
``policy.authorize_tool_call`` before invocation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from collections.abc import Callable

from .policy import ToolGrant

Handler = Callable[[dict[str, Any], "ToolContext"], Any]


@dataclass
class ToolContext:
    """Per-call context handed to tool handlers."""
    run_id: str
    agent_id: str
    scopes: frozenset[str] = frozenset()
    services: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolSpec:
    tool_id: str
    handler: Handler
    scopes: frozenset[str] = frozenset()       # scopes this tool may touch
    side_effecting: bool = False
    requires_approval: bool = False
    description: str = ""

    def grant(self) -> ToolGrant:
        return ToolGrant(
            tool_id=self.tool_id,
            scopes=self.scopes,
            side_effecting=self.side_effecting,
            requires_approval=self.requires_approval,
        )


class ToolRegistry:
    """Registry of callable tools. Deny-by-default: unregistered = unusable."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        if not spec.tool_id:
            raise ValueError("tool_id is required")
        self._tools[spec.tool_id] = spec
        return spec

    def register_callable(self, tool_id: str, handler: Handler, **kwargs: Any) -> ToolSpec:
        return self.register(ToolSpec(tool_id=tool_id, handler=handler, **kwargs))

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._tools.get(tool_id)

    def require(self, tool_id: str) -> ToolSpec:
        spec = self.get(tool_id)
        if spec is None:
            raise KeyError(f"tool not registered: {tool_id}")
        return spec

    def ids(self) -> list[str]:
        return sorted(self._tools)

    def specs(self) -> list[ToolSpec]:
        return [self._tools[k] for k in sorted(self._tools)]


# ---------------------------------------------------------------------------
# Builtin tools
# ---------------------------------------------------------------------------

def knowledge_search_tool(search_fn: Callable[..., Any] | None = None,
                          *, default_scopes: tuple[str, ...] = ("knowledge:read",)) -> ToolSpec:
    """Read-only knowledge search.

    ``search_fn`` signature: ``(query, collection_ids, limit) -> list[dict]``.
    Wire it to ``KnowledgeIndex.hybrid``/``AnswerPipeline.retrieve`` or a stub.
    """
    def handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        query = str(args.get("query") or args.get("q") or "")
        if not query:
            raise ValueError("knowledge.search requires 'query'")
        limit = int(args.get("limit") or 5)
        collection_ids = list(args.get("collection_ids") or args.get("collections") or [])
        fn = search_fn if search_fn is not None else ctx.services.get("knowledge_search")
        if fn is None:
            return {"tool": "knowledge.search", "query": query,
                    "results": [], "note": "no knowledge backend configured"}
        results = fn(query, collection_ids, limit)
        return {"tool": "knowledge.search", "query": query,
                "results": list(results or [])[:limit]}

    return ToolSpec(
        tool_id="knowledge.search",
        handler=handler,
        scopes=frozenset(default_scopes),
        side_effecting=False,
        requires_approval=False,
        description="Search the knowledge index (read-only).",
    )


def web_search_tool(search_fn: Callable[..., Any] | None = None) -> ToolSpec:
    """Web search stub — delegates to an orchestrator/provider if wired.

    Without a provider it returns a deterministic stub payload so manifests
    can be exercised in tests without network access.
    """
    def handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        query = str(args.get("query") or args.get("q") or "")
        if not query:
            raise ValueError("web.search requires 'query'")
        limit = int(args.get("limit") or 5)
        fn = search_fn or ctx.services.get("web_search")
        if fn is None:
            return {"tool": "web.search", "query": query, "limit": limit,
                    "results": [], "stub": True,
                    "note": "no web provider configured"}
        return {"tool": "web.search", "query": query,
                "results": list(fn(query, limit) or [])[:limit]}

    return ToolSpec(
        tool_id="web.search",
        handler=handler,
        scopes=frozenset({"web:read"}),
        side_effecting=False,
        requires_approval=False,
        description="Web search via configured provider (stub without one).",
    )


def note_write_tool(store_fn: Callable[..., Any] | None = None) -> ToolSpec:
    """Side-effecting example: append a note via an injected sink.

    Declares ``side_effecting`` + ``requires_approval`` so policy forces an
    approval token before it can run — demonstrates the L1 approval path.
    """
    def handler(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        text = str(args.get("text") or args.get("note") or "")
        if not text:
            raise ValueError("note.write requires 'text'")
        fn = store_fn or ctx.services.get("note_store")
        if fn is None:
            raise RuntimeError("no note_store service configured")
        record = fn({"run_id": ctx.run_id, "agent_id": ctx.agent_id,
                     "text": text, "scope": sorted(ctx.scopes)})
        return {"tool": "note.write", "stored": True, "record": record}

    return ToolSpec(
        tool_id="note.write",
        handler=handler,
        scopes=frozenset({"notes:write"}),
        side_effecting=True,
        requires_approval=True,
        description="Append an agent note (side-effecting; approval required).",
    )


def builtin_registry(*, knowledge_search: Callable[..., Any] | None = None,
                     web_search: Callable[..., Any] | None = None,
                     note_store: Callable[..., Any] | None = None) -> ToolRegistry:
    """Registry preloaded with the safe builtin tools."""
    reg = ToolRegistry()
    reg.register(knowledge_search_tool(knowledge_search))
    reg.register(web_search_tool(web_search))
    reg.register(note_write_tool(note_store))
    return reg
