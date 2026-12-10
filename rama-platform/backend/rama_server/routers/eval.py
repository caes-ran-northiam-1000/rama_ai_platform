"""Evaluation dashboard API: live request metrics, retrieval benchmarks, and answer-quality runs."""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..rag.pipeline import AnswerRequest
from ..security import Principal, require_admin

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


class Case(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    relevant: list[str] = Field(default_factory=list, max_length=50)   # record_ids, chunk_ids, doc names, or text snippets
    expected_answer: str | None = Field(default=None, max_length=20000)


class RetrievalBody(BaseModel):
    name: str = Field(default="Retrieval benchmark", max_length=120)
    collection_ids: list[str] = Field(min_length=1, max_length=50)
    cases: list[Case] | None = Field(default=None, max_length=500)
    auto_cases: int = Field(default=50, ge=1, le=500)   # sample Q&A records when no cases supplied
    k: int = Field(default=5, ge=1, le=50)
    mode: str = Field(default="standard", pattern=r"^(fast|standard|deep)$")


class AnswerBody(BaseModel):
    name: str = Field(default="Answer evaluation", max_length=120)
    collection_ids: list[str] = Field(default_factory=list, max_length=50)
    cases: list[Case] = Field(min_length=1, max_length=100)
    max_new_tokens: int = Field(default=384, ge=16, le=4096)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.casefold()).strip()


def _is_hit(rec: dict, targets: list[str]) -> str | None:
    hay = {rec.get("record_id"), rec.get("chunk_id"), rec.get("document_name"), rec.get("document_id")}
    text = _norm(f"{rec.get('question', '')} {rec.get('text', '')}")
    for t in targets:
        if t in hay or (len(t) >= 12 and _norm(t) in text):
            return t
    return None


def retrieval_metrics(ranked: list[dict], targets: list[str], k: int) -> dict:
    top = ranked[:k]
    hits = [_is_hit(r, targets) for r in top]
    found = {h for h in hits if h}
    first = next((i for i, h in enumerate(hits, start=1) if h), None)
    dcg = sum(1 / math.log2(i + 1) for i, h in enumerate(hits, start=1) if h)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(targets), k) + 1))
    return {"precision": sum(1 for h in hits if h) / k, "recall": len(found) / max(1, len(targets)),
            "mrr": 1 / first if first else 0.0, "hit": 1.0 if first else 0.0, "ndcg": dcg / ideal if ideal else 0.0,
            "first_rank": first}


def _token_f1(pred: str, gold: str) -> float:
    p, g = re.findall(r"\w+", pred.casefold()), re.findall(r"\w+", gold.casefold())
    if not p or not g:
        return 0.0
    common: dict[str, int] = {}
    gc: dict[str, int] = {}
    for t in g:
        gc[t] = gc.get(t, 0) + 1
    overlap = 0
    for t in p:
        if gc.get(t, 0) > common.get(t, 0):
            common[t] = common.get(t, 0) + 1
            overlap += 1
    if not overlap:
        return 0.0
    prec, rec = overlap / len(p), overlap / len(g)
    return 2 * prec * rec / (prec + rec)


def _check_collections(request: Request, ids: list[str]) -> None:
    for cid in ids:
        if not request.app.state.index.get_collection(cid):
            raise HTTPException(404, f"Collection {cid} not found.")


@router.get("/metrics")
def metrics(request: Request, days: int = 7, p: Principal = Depends(require_admin)) -> dict:
    days = max(1, min(days, 365))
    return {"requests": request.app.state.platform.metrics_summary(days * 86400),
            "feedback": request.app.state.feedback.stats(), "knowledge": request.app.state.index.stats(),
            "model": request.app.state.models.status()}


@router.get("/runs")
def runs(request: Request, p: Principal = Depends(require_admin)) -> list[dict]:
    return request.app.state.platform.list_eval_runs()


@router.get("/runs/{run_id}")
def run(run_id: str, request: Request, p: Principal = Depends(require_admin)) -> dict:
    r = request.app.state.platform.get_eval_run(run_id)
    if not r:
        raise HTTPException(404, "Run not found.")
    return r


@router.post("/retrieval")
async def retrieval(body: RetrievalBody, request: Request, p: Principal = Depends(require_admin)) -> dict:
    _check_collections(request, body.collection_ids)
    index, pipeline = request.app.state.index, request.app.state.pipeline
    cases = body.cases
    if not cases:  # self-retrieval benchmark over structured Q&A records
        marks = ",".join("?" * len(body.collection_ids))
        with index.connect() as c:
            rows = c.execute(f"SELECT k.question,rk.record_id FROM chunks k "  # noqa: S608
                             "JOIN ragplus_legacy_chunk_map m ON m.legacy_chunk_id=k.chunk_id "
                             "JOIN ragplus_chunks rk ON rk.chunk_id=m.ragplus_chunk_id "
                             f"WHERE k.collection_id IN ({marks}) AND k.question IS NOT NULL AND k.question != '' "
                             "ORDER BY random() LIMIT ?",
                             (*body.collection_ids, body.auto_cases)).fetchall()
        if not rows:
            raise HTTPException(400, "No cases supplied and the collections contain no Q&A records to sample.")
        cases = [Case(question=r["question"], relevant=[r["record_id"]]) for r in rows]
    t0 = time.perf_counter()
    details, agg = [], {"precision": 0.0, "recall": 0.0, "mrr": 0.0, "hit": 0.0, "ndcg": 0.0}
    for case in cases:
        records, info = await pipeline.retrieve(case.question, body.collection_ids, body.mode)
        m = retrieval_metrics(records, case.relevant, body.k)
        for key in agg:
            agg[key] += m[key]
        details.append({"question": case.question, "relevant": case.relevant, **m,
                        "backend": info.get("backend"),
                        "top": [{"rank": rank, "record_id": r.get("record_id"),
                                 "document_name": r.get("document_name"),
                                 "score": r.get("score", r.get("relevance",
                                      r.get("rrf_score", r.get("vector_score", r.get("similarity"))))),
                                 "target_match": _is_hit(r, case.relevant),
                                 "snippet": r.get("text", "")[:4000]}
                                for rank, r in enumerate(records[: body.k], start=1)]})
    n = len(cases)
    summary: dict[str, Any] = {f"{k}@{body.k}" if k in {"precision", "ndcg"} else k: round(v / n, 4)
                               for k, v in agg.items()}
    summary.update({"cases": n, "k": body.k, "mode": body.mode,
                    "avg_ms": round((time.perf_counter() - t0) * 1000 / n, 1)})
    return request.app.state.platform.save_eval_run(p.user_id, "retrieval", body.name, summary, {"cases": details})


@router.post("/answers")
async def answers(body: AnswerBody, request: Request, p: Principal = Depends(require_admin)) -> dict:
    _check_collections(request, body.collection_ids)
    pipeline = request.app.state.pipeline
    details = []
    for case in body.cases:
        req = AnswerRequest(question=case.question, collection_ids=body.collection_ids,
                            use_knowledge=bool(body.collection_ids), generation={"max_new_tokens": body.max_new_tokens})
        final: dict = {}
        sources: list = []
        async for ev in pipeline.run(req, threading.Event()):
            if ev["type"] == "done":
                final = ev
            elif ev["type"] == "sources":
                sources = ev["records"]
        row = {"question": case.question, "expected_answer": case.expected_answer,
               "answer": final.get("answer", "")[:20000], "error": final.get("error"),
               "latency_ms": final.get("timings", {}).get("total_ms"), "words": final.get("word_count"),
               "citations": len(final.get("citations") or []), "invalid_citations": len(final.get("invalid_citations") or []),
               "contract_passed": bool((final.get("evaluation") or {}).get("passed")), "sources": len(sources),
               "grounding": (((final.get("grounding") or {}).get("metrics") or {}).get("grounding") or {}).get("score")}
        if case.expected_answer:
            row["f1"] = round(_token_f1(final.get("answer", ""), case.expected_answer), 4)
        if case.relevant:
            row["source_hit"] = any(_is_hit(s, case.relevant) for s in sources)
        details.append(row)

    def avg(key: str) -> float | None:
        vals = [float(d[key]) for d in details if d.get(key) is not None]
        return round(sum(vals) / len(vals), 4) if vals else None

    summary = {"cases": len(details), "avg_latency_ms": avg("latency_ms"), "contract_pass_rate": avg("contract_passed"),
               "citation_rate": round(sum(1 for d in details if d["citations"]) / len(details), 4),
               "invalid_citation_rate": round(sum(1 for d in details if d["invalid_citations"]) / len(details), 4),
               "error_rate": round(sum(1 for d in details if d["error"]) / len(details), 4),
               "avg_f1": avg("f1"), "source_hit_rate": avg("source_hit"), "avg_grounding": avg("grounding"),
               "model": request.app.state.models.status().get("model")}
    return request.app.state.platform.save_eval_run(p.user_id, "answers", body.name, summary, {"cases": details})
