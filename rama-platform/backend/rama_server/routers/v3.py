"""Rama Platform 3.0 API surface (/api/v3/*).

Compatibility layer for the new web workbench: every route delegates to the same
services the v2 API and clients already use — one backend, one daemon, one corpus,
one credential store, one activity log. No parallel state is created here.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from ..feedback import public_row
from ..knowledge.connectors import (CATALOG_BY_KEY, ConnectorError, catalog_public,
                                    get_store, probe)
from ..legacy.accounts import ConversationConflict
from ..rag.ingest import ingest_path
from ..rag.parsers import kind_for, ParseError
from ..rag.pipeline import AnswerRequest, _public_record
from .. import quotas
from ..security import (CSRF_HEADER, SESSION_COOKIE, Principal, cookie_kwargs,
                        optional_principal, require_admin, require_user, require_verified)
from .chat import ChatBody, _persist, visible_collection_ids

router = APIRouter(tags=["v3"])
log = logging.getLogger(__name__)


def _sydney_jobs(request: Request):
    """Durable-job runtime when the sydney_jobs_v1 flag is enabled."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not rt.flags.get("sydney_jobs_v1"):
        return None
    try:
        return rt.jobs
    except Exception:  # noqa: BLE001 - never break uploads on job runtime
        log.warning("sydney job runtime unavailable; ingesting inline",
                    exc_info=True)
        return None


# ---------------------------------------------------------------- account ---
class V3Register(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    confirm_password: str = Field(min_length=1, max_length=1024)
    first_name: str = Field(default="", max_length=100)
    last_name: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=40)


class V3Login(BaseModel):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    remember: bool = False


def _session_response(request: Request, response: Response, user: dict, token: str, csrf: str, duration: int) -> dict:
    response.set_cookie(value=token, **cookie_kwargs(request, duration))
    return {"user": user, "csrf_token": csrf, "expires_in": duration}


@router.post("/api/v3/account/register")
def v3_register(body: V3Register, request: Request, response: Response) -> dict:
    store = request.app.state.accounts
    s = request.app.state.settings
    if not s.registration_open:
        raise HTTPException(403, "Registration is closed.")
    try:
        user, token, csrf = store.register(
            first_name=body.first_name or body.username, last_name=body.last_name or "user",
            username=body.username, email=body.email, phone=body.phone,
            password=body.password, confirm_password=body.confirm_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    store._session_cache.clear()
    return _session_response(request, response, user, token, csrf, 12 * 3600)


@router.post("/api/v3/account/login")
def v3_login(body: V3Login, request: Request, response: Response) -> dict:
    try:
        user, token, csrf, duration = request.app.state.accounts.login(
            body.username, body.password, remember=body.remember,
            ip=_client_ip(request))
    except ValueError as exc:
        raise HTTPException(401, str(exc)) from None
    return _session_response(request, response, user, token, csrf, duration)


def _client_ip(request: Request) -> str | None:
    from ..security import client_ip
    return client_ip(request)


@router.get("/api/v3/account/session")
def v3_session(request: Request) -> dict:
    p = optional_principal(request)
    if not p:
        return {"user": None, "csrf_token": None}
    return {"user": p.user, "csrf_token": p.csrf if p.via == "session" else None}


@router.get("/api/v3/account/profile")
def v3_profile(request: Request, p: Principal = Depends(require_verified)) -> dict:
    return {"user": p.user, "user_id": p.user_id, "username": p.user.get("username"),
            "is_admin": p.is_admin, "csrf_token": p.csrf}


@router.post("/api/v3/account/logout")
def v3_logout(request: Request, response: Response, p: Principal = Depends(require_user)) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        request.app.state.accounts.logout(token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"status": "logged_out"}


# ------------------------------------------------------------------ chat ----
class V3ThreadBody(BaseModel):
    title: str = Field(default="New chat", max_length=200)


class V3MessageBody(BaseModel):
    question: str = Field(min_length=1, max_length=20000)
    collection_ids: list[str] | None = None
    comparison_model: str | None = Field(default=None, max_length=80)
    depth: str = Field(default="auto", max_length=32)
    save: bool = True


class V3BranchBody(BaseModel):
    message_id: str = Field(min_length=1, max_length=80)


def _thread(entry: dict) -> dict:
    return {"conversation_id": entry.get("id"), "id": entry.get("id"), "title": entry.get("title") or "New chat",
            "updated_at": entry.get("updatedAt"), "pinned": bool(entry.get("pinned")),
            "folder": entry.get("folder"), "project_id": entry.get("project_id")}


@router.post("/api/v3/chat/threads")
def v3_thread_create(body: V3ThreadBody, request: Request, p: Principal = Depends(require_verified)) -> dict:
    conv = {"id": f"chat_{uuid.uuid4().hex}", "title": body.title, "messages": [], "updatedAt": int(time.time() * 1000)}
    entry = request.app.state.accounts.save_conversation(p.user_id, conv)
    return _thread(entry)


@router.get("/api/v3/chat/threads")
def v3_threads(request: Request, p: Principal = Depends(require_verified)) -> list[dict]:
    return [_thread(c) for c in request.app.state.accounts.list_conversations(p.user_id)]


@router.get("/api/v3/chat/threads/{cid}")
def v3_thread(cid: str, request: Request, p: Principal = Depends(require_verified)) -> dict:
    try:
        conv = request.app.state.accounts.load_conversation(p.user_id, cid)
    except (ValueError, FileNotFoundError, KeyError):
        raise HTTPException(404, "Conversation not found.") from None
    return {**_thread(conv), "messages": conv.get("messages", [])}


@router.get("/api/v3/chat/threads/{cid}/messages")
def v3_messages(cid: str, request: Request, p: Principal = Depends(require_verified)) -> list[dict]:
    try:
        conv = request.app.state.accounts.load_conversation(p.user_id, cid)
    except (ValueError, FileNotFoundError, KeyError):
        raise HTTPException(404, "Conversation not found.") from None
    out = []
    for i, m in enumerate(conv.get("messages", [])):
        if m.get("role") not in {"user", "assistant"}:
            continue
        out.append({"message_id": m.get("id") or f"msg_{i}", "role": m["role"], "text": m.get("text", ""),
                    "created_at": m.get("createdAt"), "data": m.get("data")})
    return out


async def _run_pipeline(request: Request, p: Principal, question: str,
                        collection_ids: list[str] | None, history: list[dict],
                        depth: str = "auto", generation: dict | None = None,
                        conversation_id: str | None = None) -> dict:
    store = request.app.state.accounts
    prefs = store.get_preferences(p.user_id)
    memories = [m["content"] for m in store.list_memory(p.user_id)][:20] if prefs.get("memory_enabled") else []
    if prefs.get("memory_enabled"):
        # V5 WP-20: scoped personal context (flag-gated; labelled lines)
        from .v5_context import context_memory_lines
        memories += context_memory_lines(
            request, p.user_id, conversation_id=conversation_id)[:10]
    _q = quotas.quota_check(request.app.state.settings, p.user_id)
    if not _q["allowed"]:
        raise HTTPException(429, {"detail": "Daily token quota exceeded.",
                                  "quota": {"used": _q["used"], "budget": _q["budget"],
                                            "reset_at": _q["reset_at"]}})
    areq = AnswerRequest(question=question, history=history, user_id=p.user_id,
                         collection_ids=collection_ids or [], use_knowledge=bool(collection_ids),
                         depth=depth, memories=memories, generation=generation or {})
    cancel = threading.Event()
    request_id = uuid.uuid4().hex
    request.app.state.active_requests[request_id] = (p.user_id, cancel)
    final, sources, plan = None, [], {}
    try:
        async for ev in request.app.state.pipeline.run(areq, cancel):
            if ev["type"] == "sources":
                sources = ev["records"]
            elif ev["type"] == "plan":
                plan = ev["plan"]
            elif ev["type"] == "done":
                final = ev
    finally:
        request.app.state.active_requests.pop(request_id, None)
    if final is None:
        raise HTTPException(502, "Model backend did not produce a response.")
    citations = [{"id": c.get("cite_id") or c.get("record_id"), "documentName": c.get("document_name"),
                  "page": c.get("page"), "snippet": (c.get("text") or "")[:200]}
                 for c in sources if isinstance(c, dict)]
    spans = [{"citation_id": c["id"], "start": 0, "end": min(len(final.get("answer", "")), 200),
              "text": (c.get("snippet") or "")[:200]} for c in citations]
    return {"run_id": request_id, "answer": final.get("answer", ""), "citations": citations,
            "evidence_spans": spans, "model": final.get("model"), "sources": sources,
            "timings": final.get("timings"), "evaluation": final.get("evaluation"),
            "follow_ups": final.get("follow_ups"), "cancelled": final.get("cancelled")}


def _history(conv: dict) -> list[dict]:
    return [{"role": m.get("role", ""), "content": str(m.get("text") or "")}
            for m in conv.get("messages", []) if m.get("role") in {"user", "assistant"} and not m.get("error")][-20:]


@router.post("/api/v3/chat/threads/{cid}/messages")
async def v3_send(cid: str, body: V3MessageBody, request: Request,
                  p: Principal = Depends(require_verified)) -> dict:
    store = request.app.state.accounts
    try:
        conv = store.load_conversation(p.user_id, cid)
    except (ValueError, FileNotFoundError, KeyError):
        raise HTTPException(404, "Conversation not found.") from None
    collections = visible_collection_ids(request, p, body.collection_ids)
    run = await _run_pipeline(request, p, body.question.strip(), collections, _history(conv),
                              depth=body.depth, conversation_id=cid)
    if body.save and run.get("answer"):
        chat_body = ChatBody(question=body.question, conversation_id=cid, save=True)
        _persist(store, p.user_id, conv, cid, chat_body,
                 {"answer": run["answer"], "citations": run["citations"], "follow_ups": run.get("follow_ups"),
                  "tags": [], "evaluation": run.get("evaluation"), "timings": run.get("timings"),
                  "model": run.get("model"), "execution_mode": None, "word_count": None, "telemetry": {}},
                 run["sources"], {})
    return run


@router.post("/api/v3/chat/compare")
async def v3_compare(body: V3MessageBody, request: Request,
                     p: Principal = Depends(require_verified)) -> dict:
    collections = visible_collection_ids(request, p, body.collection_ids)
    primary = await _run_pipeline(request, p, body.question.strip(), collections, [], body.depth)
    secondary = await _run_pipeline(request, p, body.question.strip(), collections, [],
                                    "detailed" if body.depth in {"auto", "standard"} else "standard")
    return {"primary": primary, "secondary": secondary}


@router.post("/api/v3/chat/threads/{cid}/branch")
def v3_branch(cid: str, body: V3BranchBody, request: Request,
              p: Principal = Depends(require_verified)) -> dict:
    store = request.app.state.accounts
    try:
        conv = store.load_conversation(p.user_id, cid)
    except (ValueError, FileNotFoundError, KeyError):
        raise HTTPException(404, "Conversation not found.") from None
    messages = conv.get("messages", [])
    idx = next((i for i, m in enumerate(messages) if m.get("id") == body.message_id), None)
    if idx is None:
        idx = len(messages) - 1
    branch_at = messages[idx].get("createdAt", 0) if idx >= 0 else 0
    kept = [m for m in messages if (m.get("createdAt") or 0) <= branch_at]
    new_conv = {"id": f"chat_{uuid.uuid4().hex}", "title": f"{conv.get('title') or 'Chat'} (branch)",
                "messages": kept, "updatedAt": int(time.time() * 1000)}
    for k in ("folder", "pinned", "project_id"):
        if conv.get(k):
            new_conv[k] = conv[k]
    try:
        entry = store.save_conversation(p.user_id, new_conv)
    except ConversationConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"conversation_id": entry["id"], "branched_from": body.message_id}


# -------------------------------------------------------------- knowledge ---
class V3CollectionBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    scope: str = Field(default="personal", pattern=r"^(personal|global)$")


class V3SearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    collection_ids: list[str] | None = None
    limit: int = Field(default=8, ge=1, le=50)


@router.get("/api/v3/knowledge/collections")
def v3_collections(request: Request, p: Principal = Depends(require_verified)) -> list[dict]:
    cols = request.app.state.index.visible_collections(p.user_id)
    return [{"collection_id": c["collection_id"], "name": c.get("name"), "scope": "global" if c.get("owner_id") is None else "personal",
             "description": c.get("description"), "documents": c.get("document_count")} for c in cols]


@router.post("/api/v3/knowledge/collections")
def v3_collection_create(body: V3CollectionBody, request: Request,
                         p: Principal = Depends(require_verified)) -> dict:
    if body.scope == "global" and not p.is_admin:
        raise HTTPException(403, "Only administrators can create global collections.")
    owned = request.app.state.index.visible_collections(p.user_id, include_global=False)
    if body.scope == "personal" and len(owned) >= 50:
        raise HTTPException(400, "Collection limit reached (50).")
    col = request.app.state.index.create_collection(body.name.strip(),
                                                    None if body.scope == "global" else p.user_id,
                                                    body.description.strip())
    return {"collection_id": col["collection_id"], "name": col.get("name"),
            "scope": body.scope, "description": col.get("description")}


@router.get("/api/v3/knowledge/collections/{cid}/documents")
def v3_documents(cid: str, request: Request, p: Principal = Depends(require_verified)) -> list[dict]:
    col = request.app.state.index.get_collection(cid)
    if not col or (col.get("owner_id") not in (None, p.user_id)):
        raise HTTPException(404, "Collection not found.")
    return request.app.state.index.list_documents(cid)


@router.post("/api/v3/knowledge/collections/{cid}/documents", status_code=202)
async def v3_upload(cid: str, request: Request, file: UploadFile = File(...),
                    p: Principal = Depends(require_verified)) -> dict:
    index = request.app.state.index
    col = index.get_collection(cid)
    if not col or (col.get("owner_id") not in (None, p.user_id)) or (col.get("owner_id") is None and not p.is_admin):
        raise HTTPException(404, "Collection not found.")
    s = request.app.state.settings
    name = Path(file.filename or "upload").name[:255]
    try:
        kind = kind_for(name)
    except ParseError as exc:
        raise HTTPException(415, str(exc)) from None
    updir = s.data_root / "uploads"
    updir.mkdir(parents=True, exist_ok=True)
    tmp = updir / f"{secrets.token_hex(12)}{Path(name).suffix.lower()}"
    limit = s.max_upload_mb * 1024 * 1024
    digest, size = hashlib.sha256(), 0
    try:
        with tmp.open("wb") as fh:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"File exceeds the {s.max_upload_mb} MB upload limit.")
                digest.update(chunk)
                fh.write(chunk)
        if size == 0:
            raise HTTPException(400, "The uploaded file is empty.")
        try:
            doc = index.create_document(cid, name, kind, digest.hexdigest(), size, p.user_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # durable path: parse+embed+index on the sydney job workers; fall back to
    # the in-process asyncio task when the job runtime is unavailable.
    jobs = _sydney_jobs(request)
    if jobs is not None:
        try:
            job = jobs.enqueue(
                "sydney.parse_document",
                {"target": "knowledge",
                 "collection_id": cid,
                 "document_id": doc["document_id"],
                 "file_path": str(tmp),
                 "filename": name,
                 "user_id": p.user_id,
                 "embedding_model": request.app.state.pipeline._embedding_model_name,
                 "delete_after": True},
                idempotency_key=f"sydney.parse_document:{doc['document_id']}")
        except Exception:  # noqa: BLE001 - fall back to inline ingestion
            log.warning("failed to enqueue parse job; ingesting inline",
                        exc_info=True)
        else:
            return {**doc, "job_id": job["job_id"],
                    "ingest_status": "queued", "ingestion": "queued"}
    task = asyncio.create_task(ingest_path(index, request.app.state.models,
                                           request.app.state.pipeline._embedding_model_name,
                                           doc["document_id"], cid, tmp, name))
    request.app.state.tasks.add(task)
    task.add_done_callback(request.app.state.tasks.discard)
    return doc


@router.post("/api/v3/knowledge/search")
async def v3_search(body: V3SearchBody, request: Request,
                    p: Principal = Depends(require_verified)) -> dict:
    rag_state = getattr(getattr(request.app.state, "rag_app", None), "state", None)
    retriever = getattr(rag_state, "retriever", None)
    if retriever is not None:
        data = await asyncio.to_thread(
            retriever.search, body.query, p.user_id, body.collection_ids, body.limit)
        return {"results": data.get("results", []), "retrieval": data}
    ids = visible_collection_ids(request, p, body.collection_ids) if body.collection_ids else None
    if ids is not None and not ids:
        return {"results": [], "retrieval": {"backend": "none"}}
    records, info = await request.app.state.pipeline.retrieve(body.query, ids or [], "standard")
    return {"results": [_public_record(r) for r in records[: body.limit]], "retrieval": info}


@router.get("/api/v3/knowledge/jobs/{job_id}")
def v3_job(job_id: str, request: Request, p: Principal = Depends(require_verified)) -> dict:
    doc = request.app.state.index.get_document(job_id)
    if not doc:
        raise HTTPException(404, "Job not found.")
    col = request.app.state.index.get_collection(doc["collection_id"])
    if col and col.get("owner_id") not in (None, p.user_id):
        raise HTTPException(404, "Job not found.")
    return {"job_id": job_id, "status": doc.get("status", "unknown"), "document": doc}


# ------------------------------------------------------------- connectors ---
# Registration + validation only — no crawl/sync engine yet. Connector records
# persist in data_root/connectors.json via rama_server.knowledge.connectors.
# Authz: reads/tests need a verified user; create/update/delete are admin-only
# because connectors are shared knowledge infrastructure.


class V3ConnectorCreate(BaseModel):
    connector_key: str = Field(min_length=1, max_length=40)
    name: str = Field(default="", max_length=120)
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class V3ConnectorPatch(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    config: dict[str, Any] | None = None
    enabled: bool | None = None


def _connector_or_404(request: Request, connector_id: str) -> dict:
    conn = get_store(request).get(connector_id)
    if conn is None:
        raise HTTPException(404, "Connector not found.")
    return conn


@router.get("/api/v3/knowledge/connectors")
def v3_connectors(request: Request, p: Principal = Depends(require_verified)) -> dict:
    return {"connectors": get_store(request).list(), "types": catalog_public()}


@router.post("/api/v3/knowledge/connectors", status_code=201)
def v3_connector_create(body: V3ConnectorCreate, request: Request,
                        p: Principal = Depends(require_admin)) -> dict:
    if body.connector_key not in CATALOG_BY_KEY:
        raise HTTPException(400, f"Unknown connector type '{body.connector_key}'.")
    store = get_store(request)
    try:
        return store.create(body.connector_key, body.name, body.config,
                            body.enabled, p.user_id, request.app.state.settings)
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/api/v3/knowledge/connectors/{connector_id}")
def v3_connector_get(connector_id: str, request: Request,
                     p: Principal = Depends(require_verified)) -> dict:
    return _connector_or_404(request, connector_id)


@router.patch("/api/v3/knowledge/connectors/{connector_id}")
def v3_connector_patch(connector_id: str, body: V3ConnectorPatch, request: Request,
                       p: Principal = Depends(require_admin)) -> dict:
    _connector_or_404(request, connector_id)
    try:
        return get_store(request).update(connector_id, name=body.name, config=body.config,
                                         enabled=body.enabled, user_id=p.user_id,
                                         settings=request.app.state.settings)
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from None


@router.delete("/api/v3/knowledge/connectors/{connector_id}")
def v3_connector_delete(connector_id: str, request: Request,
                        p: Principal = Depends(require_admin)) -> dict:
    if not get_store(request).delete(connector_id):
        raise HTTPException(404, "Connector not found.")
    return {"deleted": connector_id}


@router.post("/api/v3/knowledge/connectors/{connector_id}/test")
def v3_connector_test(connector_id: str, request: Request,
                      p: Principal = Depends(require_verified)) -> dict:
    store = get_store(request)
    conn = store.get(connector_id)
    if conn is None:
        raise HTTPException(404, "Connector not found.")
    # probe() dispatches on connector_key (the catalog key, e.g. local_folder).
    raw = {"connector_key": conn["connector_key"], "config": conn["config"]}
    result = probe(raw, request.app.state.settings)
    store.record_test(connector_id, result)
    return {"connector_id": connector_id, "ok": result["ok"], "detail": result["detail"],
            "connector": store.get(connector_id)}


# ----------------------------------------------------------------- models ---
@router.get("/api/v3/models/status")
def v3_models_status(request: Request, p: Principal = Depends(require_verified)) -> dict:
    return request.app.state.models.status()


class V3Activate(BaseModel):
    backend: str = Field(max_length=32)
    config: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/v3/models/activate")
async def v3_models_activate(body: V3Activate, request: Request,
                             p: Principal = Depends(require_admin)) -> dict:
    from ..llm.backends import BACKEND_TYPES, build_backend
    from ..llm.base import BackendError
    try:
        return await request.app.state.models.activate(body.backend, body.config)
    except BackendError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/api/v3/models/profiles")
def v3_profiles(request: Request, p: Principal = Depends(require_admin)) -> list[dict]:
    return request.app.state.platform.list_profiles()


# --------------------------------------------------------------- feedback ---
@router.get("/api/v3/feedback")
def v3_feedback_list(request: Request, p: Principal = Depends(require_verified)) -> dict:
    rows = request.app.state.feedback.read_all()
    if not p.is_admin:
        rows = [r for r in rows if r.get("user_id") in (None, p.user_id)]
    return {"feedback": [public_row(r) for r in rows[-500:]], "stats": request.app.state.feedback.stats()}


@router.post("/api/v3/feedback")
def v3_feedback_submit(payload: dict[str, Any], request: Request,
                       p: Principal = Depends(require_user)) -> dict:
    try:
        return request.app.state.feedback.append(payload, p.user_id, p.user.get("username", ""))
    except ValueError as exc:
        raise HTTPException(429 if "rate limit" in str(exc) else 400, str(exc)) from None


# -------------------------------------------------------------------- eval ---
@router.get("/api/v3/eval/runs")
def v3_eval_runs(request: Request, p: Principal = Depends(require_admin)) -> dict:
    return {"runs": request.app.state.platform.list_eval_runs()}


class V3EvalBody(BaseModel):
    collection_ids: list[str] = Field(default_factory=list)
    mode: str = Field(default="standard", max_length=20)
    k: int = Field(default=8, ge=1, le=50)
    auto_cases: int = Field(default=20, ge=1, le=100)


@router.post("/api/v3/eval/runs")
async def v3_eval_run(body: V3EvalBody, request: Request,
                      p: Principal = Depends(require_admin)) -> dict:
    from .eval import Case, retrieval_metrics
    index, pipeline = request.app.state.index, request.app.state.pipeline
    ids = body.collection_ids or [c["collection_id"] for c in index.visible_collections(None)]
    if not ids:
        raise HTTPException(400, "No collections available for evaluation.")
    marks = ",".join("?" * len(ids))
    with index.connect() as c:
        rows = c.execute(f"SELECT chunk_id, question FROM chunks WHERE collection_id IN ({marks}) "  # noqa: S608
                         "AND question IS NOT NULL AND question != '' ORDER BY random() LIMIT ?",
                         (*ids, body.auto_cases)).fetchall()
    if not rows:
        raise HTTPException(400, "No Q&A records to sample.")
    cases = [Case(question=r["question"], relevant=[r["chunk_id"]]) for r in rows]
    t0 = time.perf_counter()
    details, agg = [], {"precision": 0.0, "recall": 0.0, "mrr": 0.0, "hit": 0.0, "ndcg": 0.0}
    for case in cases:
        records, info = await pipeline.retrieve(case.question, ids, body.mode,
                                                user_id=p.user_id)
        m = retrieval_metrics(records, case.relevant, body.k)
        for key in agg:
            agg[key] += m[key]
        details.append({"question": case.question, **m})
    n = len(cases)
    summary = {k: round(v / n, 4) for k, v in agg.items()}
    summary.update({"cases": n, "k": body.k, "mode": body.mode,
                    "avg_ms": round((time.perf_counter() - t0) * 1000 / n, 1)})
    run = request.app.state.platform.save_eval_run(
        p.user_id, "retrieval", f"v3 retrieval eval ({body.mode})", summary,
        {"cases": details, "collection_ids": ids})
    return {"run": run, "summary": summary}


# ------------------------------------------------------------------- logs ---
@router.get("/api/v3/logs")
def v3_logs(request: Request, p: Principal = Depends(require_verified),
            limit: int = 100) -> dict:
    admin = p.is_admin
    return {"events": request.app.state.platform.query_activity(
        admin=admin, user_id=None if admin else p.user_id, limit=min(limit, 500))}


@router.get("/api/v3/logs/admin")
def v3_logs_admin(request: Request, p: Principal = Depends(require_admin),
                  limit: int = 200) -> dict:
    return {"events": request.app.state.platform.query_activity(admin=True, limit=min(limit, 500))}


@router.get("/api/v3/logs/audit")
def v3_audit(request: Request, p: Principal = Depends(require_admin),
             limit: int = 200) -> dict:
    return {"events": request.app.state.platform.query_activity(admin=True, limit=min(limit, 500))}


# ------------------------------------------------------------------ admin ---
@router.get("/api/v3/admin/overview")
def v3_admin_overview(request: Request, p: Principal = Depends(require_admin)) -> dict:
    st = request.app.state
    users = st.accounts.list_users()
    index_stats = st.index.stats()
    metrics = st.platform.metrics_summary(7 * 86400)
    return {
        "users": {"total": len(users), "active": sum(1 for u in users if u.get("account_status") == "active"),
                  "admins": sum(1 for u in users if u.get("is_admin"))},
        "knowledge": index_stats,
        "feedback": st.feedback.stats(),
        "model": st.models.status(),
        "metrics_7d": metrics,
        "eval_runs": len(st.platform.list_eval_runs(200)),
    }


@router.get("/api/v3/admin/users")
def v3_admin_users(request: Request, p: Principal = Depends(require_admin)) -> dict:
    return {"users": request.app.state.accounts.list_users()}


class V3UserStatus(BaseModel):
    status: str = Field(pattern=r"^(active|disabled)$")


@router.post("/api/v3/admin/users/{uid}/status")
def v3_user_status(uid: str, body: V3UserStatus, request: Request,
                   p: Principal = Depends(require_admin)) -> dict:
    try:
        request.app.state.accounts.set_user_status(uid, body.status, p.user_id)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(400, str(exc)) from None
    return {"user_id": uid, "account_status": body.status}
