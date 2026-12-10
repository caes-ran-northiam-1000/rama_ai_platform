"""Chat tool-call loop v1 (Grace Mini 2 item 7 — owner-approved thin design).

Contract:
- Every tool has a strict typed schema (``params``: name -> type/required)
  and a ``risk`` level: ``read`` auto-runs; ``write``/``external`` pauses for
  explicit user approval before execution.
- Read tools execute immediately and return a typed ``tool_result``.
- Write/external tools create a pending action; ``decide`` executes on
  approval or returns a denial result. Nothing mutates before approval.
- Pending actions are in-memory with a TTL (single-process dev server —
  same lifetime model as the chat cancel registry). Every call/decision is
  recorded via ``platform.record_metric`` for audit/telemetry.

v1 scope is deliberately thin: no model-driven function calling (local
models can't emit reliable tool calls), no durable job queue, no external
side effects. Tools are invoked explicitly (``/tool <name> <json>``).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Callable

from fastapi import HTTPException, Request

PENDING_TTL_S = 600
_MAX_ARGS_CHARS = 8_000

# ---------------------------------------------------------------- schemas --
# params: name -> {"type": "str"|"int"|"num"|"bool"|"list[str]", "required": bool}
TOOL_SPECS: dict[str, dict[str, Any]] = {
    "knowledge.search": {
        "description": "Search the user's authorized Library collections.",
        "risk": "read",
        "params": {
            "query": {"type": "str", "required": True},
            "limit": {"type": "int", "required": False},
        },
    },
    "collections.list": {
        "description": "List the user's visible knowledge collections.",
        "risk": "read",
        "params": {},
    },
    "memory.remember": {
        "description": "Save a fact/preference to the user's personal memory.",
        "risk": "write",
        "approval": True,
        "params": {
            "content": {"type": "str", "required": True},
        },
    },
}


# Capability engines (v5.capability_engines) merge its typed contracts into
# the same schema language — one tool surface, three decoupled dimensions.
from .capability_engines import CAPABILITIES as _CAPS
for _cid, _cap in _CAPS.items():
    TOOL_SPECS[_cid] = {
        "description": _cap["description"], "risk": _cap["risk"],
        "params": _cap["params"], "capability": _cid,
        "approval": bool(_cap.get("approval"))}


def _pending_store(request: Request) -> dict:
    store = getattr(request.app.state, "chat_tool_pending", None)
    if store is None:
        store = {}
        request.app.state.chat_tool_pending = store
    # opportunistic expiry sweep
    now = time.time()
    for k in [k for k, v in store.items() if now - v["created_at"] > PENDING_TTL_S]:
        store.pop(k, None)
    return store


def validate_args(tool: str, args: Any) -> dict[str, Any]:
    spec = TOOL_SPECS.get(tool)
    if spec is None:
        raise HTTPException(404, f"Unknown tool: {tool}")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise HTTPException(422, "Tool args must be a JSON object.")
    if len(json.dumps(args, default=str)) > _MAX_ARGS_CHARS:
        raise HTTPException(422, "Tool args exceed size limit.")
    params = spec["params"]
    out: dict[str, Any] = {}
    for name, p in params.items():
        val = args.get(name)
        if val is None or (isinstance(val, str) and not val.strip()):
            if p["required"]:
                raise HTTPException(422, f"Tool '{tool}' requires param '{name}'.")
            continue
        t = p["type"]
        if t == "str":
            if not isinstance(val, str):
                raise HTTPException(422, f"Param '{name}' must be a string.")
            out[name] = val.strip()[:4000]
        elif t == "int":
            try:
                out[name] = max(1, min(50, int(val)))
            except (TypeError, ValueError):
                raise HTTPException(422, f"Param '{name}' must be an integer.")
        elif t == "bool":
            out[name] = bool(val)
        elif t == "list[str]":
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                raise HTTPException(422, f"Param '{name}' must be a list of strings.")
            out[name] = [x[:200] for x in val[:50]]
    extra = set(args) - set(params)
    if extra:
        raise HTTPException(422, f"Unknown params for '{tool}': {sorted(extra)}")
    return out


# ------------------------------------------------------------- execution --
def _v5_index_service(request: Request):
    svc = getattr(request.app.state, "v5_index_service", None)
    if svc is None:
        from ..v5.index_service import V5IndexService
        svc = V5IndexService(request.app.state.index)
        request.app.state.v5_index_service = svc
    return svc


def _exec_knowledge_search(request: Request, user_id: str,
                           args: dict[str, Any]) -> dict[str, Any]:
    svc = _v5_index_service(request)
    records, info = svc.retrieve_citations(
        args["query"], user_id,
        limit=args.get("limit", 5), candidates=30)
    return {"tool": "knowledge.search", "ok": True,
            "results": [{"cite_id": r.get("cite_id"),
                         "document_name": r.get("document_name"),
                         "collection_id": r.get("collection_id"),
                         "page": r.get("page"), "heading": r.get("heading"),
                         "text": (r.get("text") or "")[:600]}
                        for r in records],
            "info": {"selected": info.get("selected"),
                     "backend": info.get("backend")}}


def _exec_collections_list(request: Request, user_id: str,
                           args: dict[str, Any]) -> dict[str, Any]:
    cols = request.app.state.index.visible_collections(user_id)
    return {"tool": "collections.list", "ok": True,
            "collections": [{"collection_id": c.get("collection_id"),
                             "name": c.get("name")}
                            for c in cols[:50]]}


def _exec_memory_remember(store, user_id: str,
                          args: dict[str, Any]) -> dict[str, Any]:
    try:
        rec = store.add_memory(user_id, args["content"], provenance="chat_tool")
    except ValueError as exc:
        # consent gate (memory_enabled) and validation surface as typed
        # errors, not 500s
        return {"tool": "memory.remember", "ok": False, "error": str(exc)}
    return {"tool": "memory.remember", "ok": True,
            "memory_id": rec.get("memory_id")}


def _execute(request: Request, store_account, user_id: str,
             tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool == "knowledge.search":
        return _exec_knowledge_search(request, user_id, args)
    if tool == "collections.list":
        return _exec_collections_list(request, user_id, args)
    if tool == "memory.remember":
        return _exec_memory_remember(store_account, user_id, args)
    if tool in _CAPS:
        from . import capability_engines as _capmod
        res = _capmod.execute_capability(
            tool, {"settings": request.app.state.settings,
                   "user_id": user_id}, args)
        res["tool"] = tool
        return res
    raise HTTPException(404, f"No executor for tool: {tool}")


def _audit(request: Request, kind: str, **fields) -> None:
    platform = getattr(request.app.state, "platform", None)
    if platform is not None:
        try:
            platform.record_metric(kind=kind, **fields)
        except Exception:  # noqa: BLE001 — audit must never break the call
            pass


def call_tool(request: Request, principal, body: dict[str, Any]) -> dict[str, Any]:
    """Entry point for ``POST /api/chat/tools/call``."""
    tool = str(body.get("tool") or "").strip()
    args = validate_args(tool, body.get("args"))
    spec = TOOL_SPECS[tool]
    user_id = principal.user_id
    store_account = getattr(request.app.state, "accounts", None)
    if spec.get("approval"):
        pending_id = f"pt_{uuid.uuid4().hex[:16]}"
        _pending_store(request)[pending_id] = {
            "pending_id": pending_id, "tool": tool, "args": args,
            "user_id": user_id, "created_at": time.time(),
            "status": "pending",
        }
        _audit(request, "chat_tool_pending", tool=tool, pending_id=pending_id)
        return {"status": "pending_approval", "pending_id": pending_id,
                "tool": tool, "args": args, "risk": spec["risk"],
                "description": spec["description"]}
    result = _execute(request, store_account, user_id, tool, args)
    _audit(request, "chat_tool_call", tool=tool, ok=result.get("ok"))
    return {"status": "completed" if result.get("ok") else "failed",
            "result": result}


def decide_tool(request: Request, principal, pending_id: str,
                decision: str) -> dict[str, Any]:
    """Entry point for ``POST /api/chat/tools/{pending_id}/decide``."""
    store = _pending_store(request)
    rec = store.get(pending_id)
    if rec is None or rec["user_id"] != principal.user_id:
        raise HTTPException(404, "Pending action not found or expired.")
    if rec["status"] != "pending":
        raise HTTPException(409, f"Action already {rec['status']}.")
    if decision not in ("approve", "deny"):
        raise HTTPException(422, "decision must be 'approve' or 'deny'.")
    if decision == "deny":
        rec["status"] = "denied"
        _audit(request, "chat_tool_decision", tool=rec["tool"],
               pending_id=pending_id, decision="denied")
        return {"status": "denied", "tool": rec["tool"],
                "message": "The action was denied; nothing was changed."}
    # approve: re-validate args and execute NOW (fresh validation, no trust
    # in the stored copy beyond identity binding)
    args = validate_args(rec["tool"], rec["args"])
    result = _execute(request, getattr(request.app.state, "accounts", None),
                      rec["user_id"], rec["tool"], args)
    rec["status"] = "approved"
    rec["result"] = result
    _audit(request, "chat_tool_decision", tool=rec["tool"],
           pending_id=pending_id, decision="approved",
           ok=result.get("ok"))
    return {"status": "completed" if result.get("ok") else "failed",
            "tool": rec["tool"], "result": result}


def tool_listing() -> dict[str, Any]:
    return {"tools": [{"name": n, "description": s["description"],
                       "risk": s["risk"],
                       "approval": bool(s.get("approval")),
                       "params": s["params"]}
                      for n, s in TOOL_SPECS.items()]}
