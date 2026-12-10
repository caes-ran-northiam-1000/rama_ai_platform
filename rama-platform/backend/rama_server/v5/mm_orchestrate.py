"""Post-answer multimodal orchestrator (Workstream A slice 2).

Deterministic intent pass run after the answer is produced: inspects the
question for explicit artifact/export requests and materializes them
through ``capability_engines`` — the same registry, contracts and
AssetStore as tool-invoked capabilities. No parallel protocol.

v1 intents (all deterministic, no generative model needed):
- export/download/report requests -> ``artifact.file`` (md/txt/csv/json/
  jsonl/svg) built from the answer text and/or retrieved sources
- explicit chart/diagram/file asks already covered upstream by
  ``v5.artifacts`` (>=80% retrieval rule) and producer fences

Generative capabilities stay honestly unavailable until real adapters
land (Workstream C).
"""
from __future__ import annotations

import re
import uuid

_EXPORT_RE = re.compile(
    r"\b(export|download|save|give me|create|generate|produce|make)\b"
    r".{0,40}?\b(csv|tsv|json|jsonl|markdown|md|text|txt|report|file|"
    r"spreadsheet|document|word|pdf|excel|docx|xlsx|"
    r"slides|presentation|deck|pptx)\b", re.I | re.S)
_FMT_MAP = {"csv": "csv", "tsv": "csv", "json": "json",
            "jsonl": "jsonl", "markdown": "md", "md": "md",
            "text": "txt", "txt": "txt", "report": "md",
            "file": "md", "spreadsheet": "xlsx", "document": "docx",
            "word": "docx", "pdf": "pdf", "excel": "xlsx",
            "slides": "pptx", "presentation": "pptx",
            "deck": "pptx", "pptx": "pptx", "xlsx": "xlsx",
            "docx": "docx"}


def _pick_format(question: str) -> str | None:
    m = _EXPORT_RE.search(question or "")
    if not m:
        return None
    word = (m.group(2) or "").lower()
    return _FMT_MAP.get(word)


# Multi-artifact fan-out: when a request names several output formats,
# emit one artifact per format (bounded). Format words are matched
# anywhere in the question — export intent still gates the whole pass.
_FORMAT_WORDS = re.compile(
    r"\b(pdf|docx|xlsx|xls|excel|pptx|slides|presentation|deck|"
    r"csv|tsv|jsonl|json|markdown|md|txt|word|document|spreadsheet)\b",
    re.I)
_WORD_FMT = {"xls": "xlsx", "excel": "xlsx", "spreadsheet": "xlsx",
             "slides": "pptx", "presentation": "pptx", "deck": "pptx",
             "word": "docx", "document": "docx",
             "markdown": "md", "md": "md", "txt": "txt",
             "tsv": "csv"}
_MAX_FORMATS = 4


def _pick_formats(question: str) -> list[str]:
    """All distinct formats named in the question, in order of mention."""
    out: list[str] = []
    for m in _FORMAT_WORDS.finditer(question or ""):
        w = m.group(1).lower()
        fmt = _WORD_FMT.get(w, w)
        if fmt == "json":
            fmt = "jsonl"  # structured export path handles jsonl
        if fmt not in out:
            out.append(fmt)
        if len(out) >= _MAX_FORMATS:
            break
    return out


def _sources_table(sources: list[dict]) -> str:
    """Compact provenance table appended to exported reports."""
    lines = ["record_id,document,relevance"]
    for r in sources or []:
        lines.append(
            f"{r.get('record_id') or ''},"
            f"\"{str(r.get('document_name') or '').replace(chr(34), '')}\","
            f"{r.get('relevance') or ''}")
    return "\n".join(lines)


_PLOT_RE = re.compile(
    r"\b(plot|chart|graph|visualize|visualise|draw|show)\b"
    r".{0,50}\b(data|series|trajectory|measurements?|results?|"
    r"values?|score|scores|function|equation|dataset|graph)\b", re.I | re.S)

_MATH_PLOT_RE = re.compile(
    r"\b(plot|graph|draw)\b.{0,60}(?:\by\s*=|\bfunction\b|"
    r"\bequation\b|\bquadratic\b|\bparabola\b)", re.I | re.S)


def _mathplot_block(question: str) -> dict | None:
    """Build a safe mathplot artifact from an explicit function request."""
    if not _MATH_PLOT_RE.search(question or ""):
        return None
    q = question or ""
    equation = re.search(
        r"\by\s*=\s*(.+?)(?=\s+for\s+x\b|\s+x\s+from\b|[,;]|$)",
        q, re.I)
    function = (equation.group(1).strip() if equation else "")
    if not function and re.search(r"\bquadratic\b|\bparabola\b", q, re.I):
        function = "x^2"
    if not function or len(function) > 200 or not re.fullmatch(
            r"[0-9xX+*/^().,\sA-Za-z-]+", function):
        return None

    def _range(axis: str, default: tuple[float, float]) -> list[float]:
        num = r"(-?\d+(?:\.\d+)?)"
        explicit = re.search(
            rf"\b{axis}range\s*[:=]\s*\[\s*{num}\s*,\s*{num}\s*\]",
            q, re.I)
        natural = re.search(
            rf"\b{axis}\s+from\s*{num}\s+(?:to|through)\s*{num}", q, re.I)
        match = explicit or natural
        if not match:
            return [default[0], default[1]]
        low, high = float(match.group(1)), float(match.group(2))
        return [low, high] if low < high else [default[0], default[1]]

    title_match = re.search(r"\b(?:plot|graph)\s+(?:of\s+)?(.{1,50}?)"
                            r"(?:\s+for\s+x\b|\s+x\s+from\b|,|$)", q, re.I)
    title = (title_match.group(1).strip(" .") if title_match else "Function plot")
    title = (title or "Function plot")[:120]
    payload = {
        "type": "mathplot", "id": f"mathplot-{uuid.uuid4().hex[:12]}",
        "version": "1.0",
        "title": title, "summary": f"y = {function}",
        "spec": {"fn": function, "xrange": _range("x", (-10.0, 10.0)),
                 "yrange": _range("y", (-5.0, 5.0))},
    }
    import json
    return {"type": "markdown",
            "text": "```artifact\n" + json.dumps(payload) + "\n```",
            "data": {"title": title},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "artifact.mathplot",
                           "synthesized": True}}


def prefetch_plot(question: str, sources: list[dict], ctx: dict,
                  project_root) -> object | None:
    """Start artifact.plot on a worker thread as soon as sources exist —
    parallel production while the answer still streams. Returns a
    concurrent.futures.Future resolving to the image block dict|None."""
    if not _PLOT_RE.search(question or "") or project_root is None:
        return None
    import concurrent.futures
    pool = getattr(_PLOT_POOL, "pool", None)
    if pool is None:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        _PLOT_POOL.pool = pool
    return pool.submit(_plot_block, question, sources or [], ctx,
                       project_root)


class _PlotPool:
    pool = None


_PLOT_POOL = _PlotPool()


def _plot_block(question: str, sources: list[dict], ctx: dict,
                project_root, prefetched=None, force=False) -> dict | None:
    """chart/plot intent -> artifact.plot -> typed image block.

    Resolves a real series spec from retrieved records (same path as the
    >=80% artifact rule) so the PNG is grounded, not fabricated.
    """
    if not force and not _PLOT_RE.search(question or ""):
        return None
    mathplot = _mathplot_block(question)
    if mathplot:
        return mathplot
    from . import artifacts as _arts
    from . import capability_engines as ce
    if prefetched is not None:
        try:
            r = prefetched.result(timeout=120)
            if r is not None:
                return r
        except Exception:  # noqa: BLE001
            pass
    arts = _arts.mandatory_artifacts(sources or [], question or "")
    spec = None
    synthesized = False
    for a in arts:
        if a["kind"] == "chart":
            spec = _arts.chart_spec(project_root, a)
            if spec:
                break
    if spec is None:
        # no parseable corpus series — compute one when the question
        # names a computable curve (compound interest, growth, decay).
        # Emitted as an interactive chart block, not a static PNG.
        spec = _arts.synthesize_chart_spec(question or "")
        synthesized = spec is not None
    if spec is None:
        return None
    if synthesized:
        return {"type": "chart",
                "text": __import__("json").dumps(spec),
                "data": {"title": str(spec.get("title") or "chart")},
                "provenance": {"engine": "mm_orchestrator",
                               "capability": "artifacts.synthesize",
                               "synthesized": True}}
    res = ce.execute_capability("artifact.plot", ctx,
                                {"spec_json": __import__("json").dumps(spec)})
    if not res.get("ok"):
        return {"type": "callout",
                "data": {"kind": "warning",
                         "text": f"Plot unavailable: {res.get('error')}"},
                "provenance": {"engine": "mm_orchestrator"}}
    return {"type": "image",
            "data": {"items": [{
                "src": res["download_url"],
                "alt": str(spec.get("title") or "chart"),
                "caption": str(spec.get("title") or "chart"),
                "artifact_id": res.get("artifact_id"),
                "engine": res.get("engine")}]},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "artifact.plot",
                           "records": [a["record_id"] for a in arts[:3]]}}


_IMG_RE = re.compile(
    r"\b(generate|create|make|draw|paint|illustrate|imagine)\b"
    r".{0,60}\b(image|picture|photo|illustration|art|poster|logo)\b"
    r"|\b(image|picture)\s+of\b", re.I | re.S)


def _img_prompt(question: str) -> str:
    q = re.sub(r"^(please\s+)?(can you\s+|could you\s+)?"
               r"(generate|create|make|draw|paint|illustrate)\s+"
               r"(an?\s+|the\s+|some\s+)?(image|picture|photo|"
               r"illustration|art|poster|logo)?\s*(of\s+|showing\s+|"
               r"depicting\s+)?", "", question or "", flags=re.I)
    return q.strip()[:500] or (question or "")[:500]


def _image_block(question: str, ctx: dict, prefetched=None,
                 force=False, prompt_override: str = "") -> dict | None:
    if not force and not _IMG_RE.search(question or ""):
        return None
    from . import capability_engines as ce
    prompt = (prompt_override or "").strip()[:500] or _img_prompt(question)
    if prefetched is not None:
        try:
            return prefetched.result(timeout=300)
        except Exception:  # noqa: BLE001
            return {"type": "callout",
                    "data": {"kind": "warning",
                             "text": "Image generation failed."},
                    "provenance": {"engine": "mm_orchestrator"}}
    res = ce.execute_capability("image.generate", ctx, {"prompt": prompt})
    if not res.get("ok"):
        return {"type": "callout",
                "data": {"kind": "warning",
                         "code": res.get("code") or "engine",
                         "text": f"Image generation unavailable: "
                                 f"{res.get('error')}"},
                "provenance": {"engine": "mm_orchestrator"}}
    return {"type": "image",
            "data": {"items": [{
                "src": res["download_url"],
                "alt": prompt[:120],
                "caption": prompt[:120],
                "artifact_id": res.get("artifact_id"),
                "engine": res.get("engine")}]},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "image.generate"}}


def prefetch_image(question: str, ctx: dict):
    """Dispatch SD-Turbo on a worker thread at question time — image gen
    is the slowest engine (~60-90s cold), so start it immediately."""
    if not _IMG_RE.search(question or ""):
        return None
    import concurrent.futures
    pool = getattr(_PLOT_POOL, "pool", None)
    if pool is None:
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        _PLOT_POOL.pool = pool
    return pool.submit(_image_block, question, ctx)


_TTS_RE = re.compile(
    r"\b(read aloud|narrate|narration|speak|text.to.speech|tts|"
    r"voice|audio version|spoken)\b", re.I)


def _tts_block(question: str, answer: str, ctx: dict,
               force=False) -> dict | None:
    """'read aloud/narrate' intent -> audio.tts -> typed audio block."""
    if not (answer or "").strip() or (
            not force and not _TTS_RE.search(question or "")):
        return None
    from . import capability_engines as ce
    text = answer.strip()[:4000]
    res = ce.execute_capability("audio.tts", ctx,
                                {"text": text,
                                 "caption": "Narrated answer"})
    if not res.get("ok"):
        return {"type": "callout",
                "data": {"kind": "warning",
                         "text": f"Speech unavailable: {res.get('error')}"},
                "provenance": {"engine": "mm_orchestrator"}}
    return {"type": "audio",
            "data": {"src": res["download_url"],
                     "title": "Narrated answer",
                     "artifact_id": res.get("artifact_id"),
                     "engine": res.get("engine"),
                     "bytes": res.get("bytes")},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "audio.tts"}}


_MELODY_RE = re.compile(
    r"\b(melody|tune|song|scale|chord|riff|lullaby|anthem)\b", re.I)
_MELODY_DO_RE = re.compile(
    r"\b(demonstrat|play|perform|hear|listen|generate|create|make|"
    r"produce|compose|audio|sound)\b", re.I)
_MELODY_NAME_RE = re.compile(
    r"\b(twinkle|happy birthday|ode to joy|ode|major scale|"
    r"minor scale|scale)\b", re.I)


def _melody_block(question: str, ctx: dict, force=False) -> dict | None:
    """'demonstrate/play a melody' intent -> audio.melody -> audio block."""
    if not (question or "").strip():
        return None
    if not force and not (_MELODY_RE.search(question)
                          and _MELODY_DO_RE.search(question)):
        return None
    from . import capability_engines as ce
    nm = _MELODY_NAME_RE.search(question or "")
    res = ce.execute_capability(
        "audio.melody", ctx,
        {"melody": (nm.group(1).lower() if nm else "twinkle"),
         "caption": "Melody demonstration"})
    if not res.get("ok"):
        return {"type": "callout",
                "data": {"kind": "warning",
                         "text": f"Melody synthesis unavailable: "
                                 f"{res.get('error')}"},
                "provenance": {"engine": "mm_orchestrator"}}
    return {"type": "audio",
            "data": {"src": res["download_url"],
                     "title": "Melody demonstration",
                     "artifact_id": res.get("artifact_id"),
                     "engine": res.get("engine"),
                     "bytes": res.get("bytes")},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "audio.melody"}}


def orchestrate(question: str, answer: str, sources: list[dict],
                ctx: dict, project_root=None, plot_future=None,
                image_future=None, marker_kinds=None) -> list[dict]:
    """Return ``[{type, data, text?, provenance}]`` block descriptors for
    capabilities the answer should carry. Empty list = nothing to add."""
    out: list[dict] = []
    mk = (dict(marker_kinds)
          if isinstance(marker_kinds, dict)
          else {k: "" for k in (marker_kinds or ())})
    # markers embedded in the answer text itself (model-emitted late,
    # or injected post-stream by the pipeline's artifact rescue) count
    # too — the token-stream position tracker can't see them
    import re as _re
    for _k, _a in _re.findall(
            r"\[\[artifact:(plot|image|diagram|document|audio)"
            r"(?::([^\]\n]{1,200}))?\]\]", answer or ""):
        mk.setdefault(_k, (_a or "").strip())
    ib = _image_block(question, ctx, prefetched=image_future,
                      force="image" in mk,
                      prompt_override=str(mk.get("image") or ""))
    if ib:
        out.append(ib)
    mb = _melody_block(question, ctx,
                       force="audio" in mk and bool(_MELODY_RE.search(
                           question or "")))
    if mb:
        out.append(mb)
    tb = _tts_block(question, answer, ctx, force="audio" in mk)
    if tb:
        out.append(tb)
    if project_root is not None:
        pb = _plot_block(question, sources, ctx, project_root,
                         prefetched=plot_future, force="plot" in mk)
        if pb:
            out.append(pb)
    # Multi-artifact fan-out: explicit per-format markers win, else every
    # format named in an export-intent question. Single-format requests
    # behave exactly as before.
    marker_fmt = str(mk.get("document") or "").lower()
    formats = []
    if marker_fmt in ("pdf", "docx", "xlsx", "pptx", "md", "csv", "json"):
        formats = [marker_fmt]
    elif "document" in mk:
        formats = ["pdf"]
    elif _EXPORT_RE.search(question or ""):
        formats = _pick_formats(question) or ([_pick_format(question)]
                                             if _pick_format(question) else [])
    if not formats or not (answer or "").strip():
        return out
    from . import capability_engines as ce

    body = answer.strip()
    sources_rows = [{"record_id": r.get("record_id") or "",
                     "document": r.get("document_name") or "",
                     "relevance": r.get("relevance") or "",
                     "text": (r.get("text") or "")[:500]}
                    for r in (sources or [])[:500]]

    for fmt in formats:
        if fmt == "xlsx":
            if not sources_rows:
                continue
            res = ce.execute_capability("artifact.xlsx", ctx, {
                "rows_json": __import__("json").dumps(sources_rows),
                "filename": "rama-export",
                "caption": "Exported spreadsheet"})
            if res.get("ok"):
                out.append({"type": "artifact",
                            "data": {"title": "rama-export.xlsx",
                                     "artifact_id": res["artifact_id"],
                                     "format": "xlsx", "bytes": res["bytes"],
                                     "download_url": res["download_url"],
                                     "engine": res["engine"]},
                            "provenance": {"engine": "mm_orchestrator",
                                           "capability": "artifact.xlsx"}})
            continue
        if fmt in ("docx", "pdf", "pptx"):
            cap = {"docx": "artifact.docx", "pdf": "artifact.pdf",
                   "pptx": "artifact.pptx"}[fmt]
            res = ce.execute_capability(cap, ctx, {
                "content": f"# Rama report\n\n{body}",
                "filename": "rama-report",
                "caption": f"Exported {fmt.upper()} report"})
            if res.get("ok"):
                out.append({"type": "artifact",
                            "data": {"title": res.get("filename")
                                     or f"rama-report.{fmt}",
                                     "artifact_id": res["artifact_id"],
                                     "format": fmt, "bytes": res["bytes"],
                                     "download_url": res["download_url"],
                                     "engine": res["engine"]},
                            "provenance": {"engine": "mm_orchestrator",
                                           "capability": cap}})
            continue
        if fmt in ("csv", "jsonl"):
            # structured export: provenance rows, not prose
            content = (_sources_table(sources) if fmt == "csv"
                       else "\n".join(
                           '{"record_id": "%s", "document": "%s"}' % (
                               str(r.get("record_id") or ""),
                               str(r.get("document_name") or "")
                               .replace('"', ""))
                           for r in (sources or [])[:50]))
            if not (sources or []):
                continue
        else:
            prov = ""
            if sources:
                ids = ", ".join(str(r.get("record_id"))
                                for r in sources[:8] if r.get("record_id"))
                prov = f"\n\n---\n*Sources: {ids}*"
            content = f"# Rama report\n\n{body}{prov}"
        res = ce.execute_capability("artifact.file", ctx, {
            "format": fmt, "filename": f"rama-report.{fmt}",
            "content": content[:_MAX_CONTENT],
            "caption": f"Exported {fmt.upper()} report"})
        if not res.get("ok"):
            continue
        out.append({
            "type": "artifact",
            "data": {"title": res.get("filename") or f"rama-report.{fmt}",
                     "artifact_id": res.get("artifact_id"),
                     "format": fmt, "bytes": res.get("bytes"),
                     "download_url": res.get("download_url"),
                     "engine": res.get("engine")},
            "provenance": {"engine": "mm_orchestrator",
                           "capability": "artifact.file",
                           "records": [r.get("record_id")
                                       for r in (sources or [])[:5]]},
        })
    return out


_MAX_CONTENT = 1_500_000
