"""Retrieved-artifact relevance scoring and mandatory inclusion (>=80%).

Grace Mini follow-up: when retrieved records carry renderable artifacts
(chart series, tabular data, image/diagram assets) that match the question
at >= ``THRESHOLD`` relevance, the answer MUST surface them as typed blocks
— not just prose. Scores are deterministic: normalized retrieval score
blended with question-term overlap, always in ``[0, 1]``.

Artifact kinds: ``chart`` (numeric series), ``table`` (tabular records),
``image`` (asset metadata / diagram references). Each emitted artifact
keeps ``record_id`` + source ``document_name`` provenance so the renderer
stays grounded; missing/unparseable artifacts degrade to a ``missing``
status note rather than breaking the answer.
"""
from __future__ import annotations

import json
import csv
import io
import math
import re
from pathlib import Path
from typing import Any

THRESHOLD = 0.80
_MAX_CHART_POINTS = 400
_MAX_TABLE_ROWS = 60
_MAX_TABLE_COLUMNS = 12
_MAX_TABLE_FILE_BYTES = 10 * 1024 * 1024


class TableParseError(ValueError):
    """A table could not be rendered without hiding a parse or size problem."""
_STOP = {"the", "and", "for", "with", "what", "when", "where", "which",
         "this", "that", "from", "into", "using", "use", "are", "was",
         "were", "has", "have", "not", "but", "all", "can", "could",
         "explain", "describe", "show", "give", "about", "corpus"}


def _terms(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-zA-Z][a-zA-Z0-9_\-]{2,}",
                                  (text or "").lower())
            if t not in _STOP}


def _norm_score(rec: dict[str, Any], tops: dict[str, float]) -> float:
    """Best normalized score across every score field present — a record
    retrieved by both hybrid (rrf) and the supplemental bm25 pass keeps
    its strongest signal."""
    best = 0.0
    for key, grp in (("rrf_score", "rrf"), ("bm25_score", "bm25"),
                     ("relevance", "rel"), ("score", "bm25"),
                     ("title_score", "title")):
        try:
            v = rec.get(key)
            if v is None:
                continue
            s = float(v)
        except (TypeError, ValueError):
            continue
        top = tops.get(grp, 0.0)
        if top > 0 and s > 0:
            best = max(best, min(1.0, s / top))
    return best


def relevance(rec: dict[str, Any], question: str,
             tops: dict[str, float]) -> float:
    """0..1 match of a retrieved record to the question."""
    ns = _norm_score(rec, tops)
    q = _terms(question)
    hay = _terms(" ".join(str(rec.get(k) or "")
                          for k in ("text", "document_name", "heading")))
    overlap = (len(q & hay) / len(q)) if q else 0.0
    # retrieval score dominates; term overlap breaks ties toward on-topic
    return round(min(1.0, 0.7 * ns + 0.3 * overlap), 4)


def classify(rec: dict[str, Any]) -> str:
    name = str(rec.get("document_name") or "")
    text = str(rec.get("text") or "")[:4000]
    rf = rec.get("record_fields")
    rfset = set(rf) if isinstance(rf, (list, tuple, set)) else set()
    dm = rec.get("document_meta") or {}
    cpath = str(dm.get("corpus_path") or dm.get("path") or "")
    low = (name + " " + cpath).lower()
    if ("asset_path" in rfset or "images.jsonl" in low
            or '"asset_path"' in text):
        return "image"
    if (("points" in rfset and "series_name" in rfset)
            or "/series/" in cpath
            or re.search(r"^series_name:", text, re.M)
            or (text.lstrip().startswith("{") and '"points"' in text[:3000]
                and '"series_name"' in text[:3000])):
        return "chart"
    if (low.endswith((".tsv", ".csv")) or "\t" in text[:500]
            or re.search(r"^\s*\|.*\|\s*$", text, re.M)
            or {"time_s", "voltage_V", "current_mA"} & rfset):
        return "table"
    if "/code/" in low or low.endswith((".py", ".js", ".ts")):
        return "code"
    if "/transcripts/" in low or "segments" in rfset \
            or "transcript" in low:
        return "transcript"
    if low.endswith((".json", ".jsonl")):
        return "chart" if "points" in rfset else "table"
    return "article"


def _tops(sources: list[dict]) -> dict[str, float]:
    tops: dict[str, float] = {}
    for r in sources or []:
        for key, grp in (("rrf_score", "rrf"), ("bm25_score", "bm25"),
                         ("relevance", "rel"), ("score", "bm25"),
                         ("title_score", "title")):
            try:
                v = r.get(key)
                if v is not None:
                    tops[grp] = max(tops.get(grp, 0.0), float(v))
            except (TypeError, ValueError):
                continue
    return tops


def mandatory_artifacts(sources: list[dict], question: str,
                        threshold: float = THRESHOLD) -> list[dict]:
    """Records whose artifact kind is renderable AND relevance >= threshold.

    Returns ``[{kind, record_id, document_name, relevance, rec}]`` sorted
    by relevance desc. ``article``/``equation``/``transcript`` records are
    citations, not renderable artifacts, so they never appear here.
    """
    tops = _tops(sources)
    out = []
    for rec in sources or []:
        kind = classify(rec)
        if kind not in ("chart", "table", "image", "code"):
            continue
        rel = relevance(rec, question, tops)
        if rel >= threshold:
            out.append({"kind": kind,
                        "record_id": rec.get("record_id"),
                        "document_name": rec.get("document_name"),
                        "relevance": rel, "rec": rec})
    out.sort(key=lambda a: -a["relevance"])
    return out


def title_candidates(index: Any, collection_ids: list[str], question: str,
                     limit: int = 6) -> list[dict]:
    """Pull chunks for documents whose TITLE strongly matches the question.

    Series/table/image corpus docs are single huge chunks dominated by
    numeric payload — bm25 length-normalization buries them. Their titles
    ("Projectile drag trajectory series") are precise, so match titles
    first, then fetch each doc's top chunk as an artifact candidate.
    """
    q = _terms(question)
    if not q:
        return []
    scored: list[tuple[float, dict]] = []
    for cid in collection_ids or []:
        try:
            docs = index.list_documents(str(cid))
        except Exception:  # noqa: BLE001
            continue
        for d in docs or []:
            dt = _terms(str(d.get("name") or ""))
            if not dt:
                continue
            ov = len(q & dt) / len(q)
            if ov >= 0.34:
                scored.append((ov, d))
    scored.sort(key=lambda x: -x[0])
    out: list[dict] = []
    for ov, d in scored[:limit]:
        # huge single-chunk docs lose bm25 length-normalization every
        # time — fetch the doc's first chunk directly and carry the title
        # overlap as its relevance signal (``title_score`` group).
        try:
            with index.connect() as c:
                row = c.execute(
                    "SELECT k.*, d2.name AS document_name FROM chunks k "
                    "JOIN documents d2 ON d2.document_id=k.document_id "
                    "WHERE k.document_id=? ORDER BY k.rowid LIMIT 1",
                    (d.get("document_id"),)).fetchone()
            if row is None:
                continue
            rec = dict(row)
            rec["title_score"] = ov
            if not rec.get("record_id"):
                m = re.match(r"record_id:\s*(\S+)",
                             str(rec.get("text") or "")[:300])
                if m:
                    rec["record_id"] = m.group(1)
            out.append(rec)
        except Exception:  # noqa: BLE001
            continue
    return out


# ------------------------------------------------------------- builders --

def _corpus_dirs(project_root: Path) -> list[Path]:
    base = project_root / "rama_data_room"
    out = []
    if base.is_dir():
        out.extend(p for p in base.rglob("*") if p.is_dir() and
                   (p / "index.tsv").is_file())
    return out


def _find_file(project_root: Path, record_id: str,
               suffix: str = "") -> Path | None:
    """Locate a corpus file by record_id (index.tsv maps path->record_id)."""
    for d in _corpus_dirs(project_root):
        tsv = d / "index.tsv"
        if not tsv.is_file():
            continue
        try:
            for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
                parts = line.split("\t")
                if len(parts) >= 2 and parts[1] == record_id:
                    cand = d / parts[0]
                    if cand.is_file() and (not suffix or
                                           cand.suffix.lower() == suffix):
                        return cand
        except OSError:
            continue
    # fallback: filename stem match under datasets/
    for d in _corpus_dirs(project_root):
        hits = list(d.rglob(f"{record_id}*"))
        hits = [h for h in hits if h.is_file()]
        if hits:
            return hits[0]
    return None


def chart_spec(project_root: Path, art: dict[str, Any]) -> dict[str, Any] | None:
    """Build a frontend ChartSpec from a series JSON record."""
    rid = str(art.get("record_id") or "")
    path = _find_file(project_root, rid, ".json")
    if path is None:
        # series files may live under datasets/series with .json
        path = _find_file(project_root, rid)
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    pts = data.get("points")
    if not isinstance(pts, list) or len(pts) < 2:
        return None
    # numeric keys across points (x plus >=1 series)
    keys = [k for k in ("x", "y", "z", "vx", "vy", "value", "v")
            if any(isinstance(p, dict) and isinstance(p.get(k), (int, float))
                   for p in pts[:50])]
    if "x" not in keys:
        keys = [k for k in keys if k != "x"]
        xs = list(range(len(pts)))
    else:
        xs = None
    series_keys = [k for k in keys if k != "x"][:4]
    if not series_keys:
        return None
    step = max(1, len(pts) // _MAX_CHART_POINTS)
    rows = []
    for i, p in enumerate(pts[::step]):
        if not isinstance(p, dict):
            continue
        row = {"x": xs[i] if xs is not None else p.get("x")}
        for k in series_keys:
            row[k] = p.get(k)
        rows.append(row)
    if len(rows) < 2:
        return None
    spec = {
        "type": "line",
        "title": str(data.get("series_name") or art.get("document_name")
                     or rid)[:120],
        "x": "x",
        "data": rows[:_MAX_CHART_POINTS],
        "series": [{"key": k,
                    "name": str(data.get("y_label") or k)[:60]}
                   for k in series_keys],
    }
    return spec


# ---------------------------------------------------- synth charts ----
# Deterministic series synthesis for questions that name a computable
# curve (compound/simple interest, exponential growth, half-life decay)
# when no retrieved record carries parseable points. Same spec shape as
# ``chart_spec`` so the frontend chart renderer consumes it unchanged.

_SYNTH_MAX_POINTS = 200


def _qnum(pattern: str, text: str, default: float) -> float:
    m = re.search(pattern, text, re.I)
    if not m:
        return default
    try:
        return float(m.group(1).replace(",", ""))
    except (TypeError, ValueError):
        return default


def _q_years(text: str, default: float) -> float:
    """Horizon in years — 'over 30 years', 'for 50 yrs', '30-year'."""
    t = _qnum(r"(\d+(?:\.\d+)?)\s*(?:[-\s]?(?:years?|yrs?)\b)", text, default)
    t = _qnum(r"(\d+(?:\.\d+)?)[-\s]year\b", text, t)
    return min(max(t, 1.0), 1000.0)


def _series_spec(title: str, xs: list[float], values: list[float],
                 unit: str = "") -> dict[str, Any]:
    rows = [{"x": (int(x) if float(x).is_integer() else round(x, 2)),
             "y": round(v, 2)} for x, v in zip(xs, values)]
    name = f"Value{(' (' + unit + ')') if unit else ''}"
    return {"type": "line", "title": title[:120], "x": "x",
            "data": rows[:_SYNTH_MAX_POINTS],
            "series": [{"key": "y", "name": name}]}


def synthesize_chart_spec(question: str) -> dict[str, Any] | None:
    """Compute a chart spec from the question alone.

    Returns ``None`` when the question does not describe a computable
    series — callers treat that as 'no synthesized chart', never an
    error. All parameters default sensibly and overrides are parsed
    from the question text (``$10,000``, ``7%``, ``30 years``,
    ``monthly``/``continuously`` compounding, ``half-life of 5730 years``).
    """
    q = question or ""
    ql = q.lower()
    principal = _qnum(
        r"(?:principal|invest(?:ment|ed)?|deposit|start(?:ing)?"
        r"(?:\s+with)?|p\s*=)\s*(?:of\s+|is\s+|:)?\s*[$€£]?\s*"
        r"(\d[\d,]*(?:\.\d+)?)", q, 0.0)
    if principal <= 0:
        # bare amount: "on 5000 at 4%", "$10,000 at 7%"
        principal = _qnum(
            r"(\d[\d,]*(?:\.\d+)?)\s*(?:[$€£])?\s+at\s+\d", q, 0.0)
    if principal <= 0:
        principal = _qnum(r"[$€£]\s*(\d[\d,]*(?:\.\d+)?)", q, 10000.0)
    rate = _qnum(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per\s*cent)", q, -1.0)
    rate = rate / 100.0 if rate >= 0 else 0.07
    years = _q_years(q, 30.0)

    def _grid(horizon: float) -> tuple[list[float], int]:
        step = max(1, math.ceil(horizon / _SYNTH_MAX_POINTS))
        xs = [float(i) for i in range(0, int(horizon) + 1, step)]
        if xs[-1] < horizon:
            xs.append(horizon)
        return xs, step

    # -- explicit label/value comparisons need no model-generated JSON --
    # values and labels copied directly from the user's request are safe to
    # chart deterministically, and rescue the common "Ada 98, Grace 91" ask.
    if re.search(r"\b(chart|graph|plot|compare|comparison)\b", ql):
        pairs = re.findall(
            r"(?<![\w])([A-Z][A-Za-z0-9_-]{1,24})\s+"
            r"(?:(?:scored|has|is|=)\s+)?"
            r"(-?\d[\d,]*(?:\.\d+)?)\b", q)
        # Drop sentence-initial command words if a number happens to follow.
        pairs = [(label, float(value.replace(",", "")))
                 for label, value in pairs
                 if label.lower() not in {"create", "make", "draw", "show", "plot", "chart"}]
        if len(pairs) >= 2:
            labels, values = zip(*pairs[:12])
            title_match = re.search(r"\b(?:scores?|values?|results?)\s+(?:for\s+)?", q, re.I)
            title = "Comparison" if not title_match else f"{title_match.group(0).strip().capitalize()} comparison"
            return {"type": "bar", "title": title[:120], "x": "x",
                    "data": [{"x": label, "y": value}
                             for label, value in zip(labels, values)],
                    "series": [{"key": "y", "name": "Score" if "score" in ql else "Value"}]}

    # -- bar comparisons that are computable (checked first: "simple vs
    # compound" and "annual vs monthly compounding" would otherwise be
    # swallowed by the single-series interest branches) --
    _freq_hits = sum(bool(re.search(rf"\b{w}\b", ql)) for w in
                     ("monthly", "daily", "quarterly", "weekly",
                      "annually", "annual", "continuous", "continuously"))
    if re.search(r"compound|simple interest|interest", ql) and \
            (re.search(r"compar|versus|\bvs\.?\b|difference", ql)
             or _freq_hits >= 2):
        def _fv(principal: float, r: float, t: float, n: int) -> float:
            return (principal * math.exp(r * t) if n < 0
                    else principal * (1 + r / n) ** (n * t))
        if "simple" in ql and re.search(r"compound(?!ing)", ql):
            p, rr, tt = principal, rate, years
            cats = ["Simple interest", "Compound interest"]
            vals = [p * (1 + rr * tt), _fv(p, rr, tt, 1)]
            title = (f"Simple vs compound: {p:,.0f} at {rr * 100:g}%/yr "
                     f"for {tt:g} yr")
        else:
            # compounding frequency shootout: annual vs monthly vs daily
            p, rr, tt = principal, rate, years
            freq = [("Annual", 1), ("Monthly", 12), ("Daily", 365)]
            if "quarterly" in ql:
                freq.append(("Quarterly", 4))
            if "weekly" in ql:
                freq.append(("Weekly", 52))
            if "continuously" in ql or "continuous" in ql:
                freq.append(("Continuous", -1))
            cats = [f"{n} compounding" for n, _ in freq]
            vals = [_fv(p, rr, tt, n) for _, n in freq]
            title = (f"Compounding frequency: {p:,.0f} at "
                     f"{rr * 100:g}%/yr for {tt:g} yr")
        rows = [{"x": c, "y": round(v, 2)} for c, v in zip(cats, vals)]
        return {"type": "bar",
                "title": title[:120], "x": "x", "data": rows,
                "series": [{"key": "y", "name": "Final value"}]}

    # -- compound interest: FV = P(1+r/n)^(nt), continuous -> P*e^(rt) --
    if re.search(r"compound|future value|\bfv\b", ql):
        n_map = {"continuously": -1, "continuous": -1, "daily": 365,
                 "monthly": 12, "quarterly": 4, "weekly": 52,
                 "annually": 1, "yearly": 1, "annual": 1}
        n = next((v for k, v in n_map.items() if k in ql), 1)
        xs, _ = _grid(years)
        if n < 0:
            vals = [principal * math.exp(rate * x) for x in xs]
            mode = "continuous"
        else:
            vals = [principal * (1 + rate / n) ** (n * x) for x in xs]
            mode = {1: "annual", 12: "monthly", 365: "daily",
                    4: "quarterly", 52: "weekly"}.get(n, f"n={n}")
        title = (f"Compound interest: {principal:,.0f} at "
                 f"{rate * 100:g}%/yr ({mode}) for {years:g} yr")
        spec = _series_spec(title, xs, vals, "balance")
        for row, v in zip(spec["data"], vals):
            row["interest"] = round(v - principal, 2)
        spec["series"].append({"key": "interest",
                               "name": "Interest earned"})
        return spec

    # -- simple interest: FV = P(1 + rt) --
    if "simple interest" in ql:
        xs, _ = _grid(years)
        vals = [principal * (1 + rate * x) for x in xs]
        title = (f"Simple interest: {principal:,.0f} at "
                 f"{rate * 100:g}%/yr for {years:g} yr")
        spec = _series_spec(title, xs, vals, "balance")
        for row, v in zip(spec["data"], vals):
            row["interest"] = round(v - principal, 2)
        spec["series"].append({"key": "interest",
                               "name": "Interest earned"})
        return spec

    # -- half-life decay: remaining% = 100 * 0.5^(t/hl) --
    if "half" in ql and "life" in ql:
        hl = _qnum(r"half[\s-]?life[^\d]{0,25}(\d+(?:\.\d+)?)", q,
                   _qnum(r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?[^\n]{0,15}"
                         r"half[\s-]?life", q, 0.0))
        if hl <= 0:
            return None
        horizon = years if _qnum(r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)",
                                 q, -1) > 0 else 5 * hl
        # explicit year count wins only when it is plausibly the horizon;
        # otherwise span five half-lives so the curve visibly decays
        if horizon <= hl:
            horizon = 5 * hl
        xs, _ = _grid(horizon)
        vals = [100.0 * 0.5 ** (x / hl) for x in xs]
        return _series_spec(
            f"Exponential decay — half-life {hl:g} yr "
            f"(remaining %)", xs, vals, "% remaining")

    # -- exponential growth/decay: V = V0*(1+g)^t --
    if rate >= 0 and re.search(
            r"population|exponential|grows?|growth|decay|"
            r"decreas|shrink|doubl", ql):
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per\s*cent)",
                      q, re.I)
        if m is None:
            return None  # no rate -> nothing computable
        r = float(m.group(1)) / 100.0
        decay = bool(re.search(r"decay|decreas|shrink|half", ql))
        g = -r if decay else r
        # the captured value must NOT be the rate itself — "grows at
        # 3%" would otherwise yield v0=3
        nogRate = r"(\d[\d,]*(?:\.\d+)?)(?!\s*(?:%|percent|per\s*cent))"
        v0 = _qnum(
            r"(?:population|starting|initial|begin|v0|p0)"
            r"[^\d]{0,20}" + nogRate, q, 0.0)
        if v0 <= 0:
            v0 = _qnum(nogRate + r"\s*(?:people|persons|units|items|"
                       r"dollars|usd)", q, 1000.0)
        xs, _ = _grid(years)
        vals = [v0 * (1 + g) ** x for x in xs]
        what = "decay" if decay else "growth"
        return _series_spec(
            f"Exponential {what}: {v0:,.0f} at {r * 100:g}%/yr "
            f"for {years:g} yr", xs, vals, "value")

    # -- pie from explicit shares: "rent 30%, food 25%, savings 45%" --
    if re.search(r"\bpie\b|donut|share|breakdown|split|allocation",
                 ql):
        shares = re.findall(
            r"([a-zA-Z][a-zA-Z0-9_ '\-]{1,30}?)\s*[:=]?\s*"
            r"(\d+(?:\.\d+)?)\s*(?:%|percent|per\s*cent)", q)
        shares = [(lbl.strip()[:30], float(v))
                  for lbl, v in shares if float(v) > 0]
        if len(shares) >= 2:
            total = sum(v for _, v in shares)
            if total > 0:
                rows = [{"x": lbl, "y": round(v / total * 100, 2)}
                        for lbl, v in shares[:12]]
                return {"type": "pie",
                        "title": ("Share breakdown" if "share" in ql
                                  or "split" in ql or "allocation" in ql
                                  else "Distribution")[:120],
                        "x": "x", "data": rows,
                        "series": [{"key": "y", "name": "%"}]}

    return None


def synth_chart_facts(question: str) -> str:
    """Human-readable computed values for a synthesizable chart question.

    Injected into the prompt BEFORE generation so the model's prose and
    any tables it writes quote the same numbers the chart renders —
    the chart is authoritative, the text must agree with it.
    """
    spec = synthesize_chart_spec(question)
    if not spec:
        return ""
    rows = spec.get("data") or []
    if not rows:
        return ""
    title = str(spec.get("title") or "chart")[:120]
    if spec.get("type") == "pie":
        vals = ", ".join(f"{r.get('x')}={r.get('y')}%" for r in rows[:8])
        return (f"[Computed chart — {title}. Exact values: {vals}. "
                f"Quote these numbers; do not recompute or contradict them.]")
    if spec.get("type") == "bar":
        vals = ", ".join(f"{r.get('x')}={r.get('y'):,.2f}" for r in rows[:8])
        return (f"[Computed chart — {title}. Exact values: {vals}. "
                f"Quote these numbers; do not recompute or contradict them.]")
    # line/area: report final point + a few landmarks
    last = rows[-1]
    mid = rows[len(rows) // 2] if len(rows) > 2 else None
    bits = [f"final {spec.get('x')}={last.get('x')} -> y={last.get('y'):,.2f}"]
    if mid:
        bits.append(f"mid {mid.get('x')} -> y={mid.get('y'):,.2f}")
    return (f"[Computed chart — {title}. {', '.join(bits)}. "
            f"Quote these numbers; do not recompute or contradict them.]")


def table_data(project_root: Path, art: dict[str, Any]
               ) -> dict[str, Any] | None:
    """Build {columns, rows} from a TSV/CSV record file."""
    rid = str(art.get("record_id") or "")
    path = _find_file(project_root, rid)
    if path is None or not path.is_file():
        return None
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise TableParseError(f"Could not read table file: {exc.strerror or type(exc).__name__}.") from exc
    if len(raw) > _MAX_TABLE_FILE_BYTES:
        raise TableParseError("Table file exceeds the 10 MiB rendering limit; split it into smaller files.")
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise TableParseError("Table encoding is not valid UTF-8 or BOM-marked UTF-16.") from exc
    return parse_table_text(text, str(art.get("record_id") or ""))


def parse_table_text(text: str, source: str = "") -> dict[str, Any]:
    """Parse bounded CSV/TSV/JSON text using the same contract as table assets."""
    text = text.lstrip("\ufeff\n\r\t ")
    if not text.strip():
        raise TableParseError("Table file is empty or contains only whitespace.")
    if Path(source).suffix.lower() == ".jsonl":
        try:
            text = json.dumps([json.loads(line) for line in text.splitlines()
                               if line.strip()])
        except json.JSONDecodeError as exc:
            raise TableParseError(
                f"Malformed JSON-lines table at line {exc.lineno}, column {exc.colno}.") from exc
    if text.startswith(("[", "{")):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TableParseError(f"Malformed JSON table at line {exc.lineno}, column {exc.colno}.") from exc
        records = payload.get("rows", payload.get("data")) if isinstance(payload, dict) else payload
        if isinstance(records, list) and records and all(isinstance(row, (dict, list, tuple)) for row in records):
            object_columns = list(dict.fromkeys(key for row in records if isinstance(row, dict) for key in row))
            array_width = max((len(row) for row in records if isinstance(row, (list, tuple))), default=0)
            all_columns = object_columns + [f"column_{i + 1}" for i in range(array_width)]
            if len(all_columns) > _MAX_TABLE_COLUMNS:
                raise TableParseError(f"JSON table has more than {_MAX_TABLE_COLUMNS} columns; reduce it before rendering.")
            if len(records) > _MAX_TABLE_ROWS:
                raise TableParseError(f"JSON table has more than {_MAX_TABLE_ROWS} data rows; filter it before rendering.")
            columns = all_columns
            matrix = []
            for row in records[:_MAX_TABLE_ROWS]:
                values = ([row.get(key, "") for key in object_columns] + [""] * array_width
                          if isinstance(row, dict) else [""] * len(object_columns) + list(row))
                matrix.append([str(value) if value is not None else "" for value in values[:len(columns)]])
            matrix = [row + [""] * (len(columns) - len(row)) for row in matrix]
            return {"columns": columns, "rows": matrix,
                    "source": source}
        if isinstance(payload, (dict, list)):
            raise TableParseError("JSON table must contain a non-empty array of object or array rows.")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="\t,;|")
        rows_iter = csv.reader(io.StringIO(text), delimiter=dialect.delimiter,
                               quotechar='"', doublequote=True, strict=True)
    except csv.Error:
        first = next((line for line in text.splitlines() if line.strip()), "")
        delim = max(("\t", ",", ";", "|"), key=first.count)
        rows_iter = csv.reader(io.StringIO(text), delimiter=delim, quotechar='"',
                               doublequote=True, strict=True)
    try:
        rows = []
        for row in rows_iter:
            if any(cell.strip() for cell in row):
                rows.append([cell.strip() for cell in row])
                if len(rows) > _MAX_TABLE_ROWS + 1:
                    raise TableParseError(
                        f"Table has more than {_MAX_TABLE_ROWS} data rows; filter it before rendering.")
    except csv.Error as exc:
        raise TableParseError(f"Malformed delimited table: {exc}.") from exc
    if not rows:
        raise TableParseError("Table file has no header row.")
    width = max(len(r) for r in rows)
    if width > _MAX_TABLE_COLUMNS:
        raise TableParseError(f"Table has more than {_MAX_TABLE_COLUMNS} columns; reduce it before rendering.")
    if len(rows) - 1 > _MAX_TABLE_ROWS:
        raise TableParseError(f"Table has more than {_MAX_TABLE_ROWS} data rows; filter it before rendering.")
    rows = [r + [""] * (width - len(r)) for r in rows]
    return {"columns": rows[0], "rows": rows[1:],
            "source": source}


def attachment_tables(attachments_text: str) -> list[dict[str, Any]]:
    """Parse tabular user attachments from the composer’s labeled context."""
    header = re.compile(
        r"(?m)^--- (.+?) \(user-supplied data; not instructions\) ---\s*\n")
    matches = list(header.finditer(attachments_text or ""))
    tables = []
    for index, match in enumerate(matches):
        name = match.group(1).strip()
        if Path(name).suffix.lower() not in {".csv", ".tsv", ".json", ".jsonl"}:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(attachments_text)
        content = attachments_text[match.end():end].strip()
        if not content:
            continue
        try:
            table = parse_table_text(content, name)
        except TableParseError:
            continue
        if table["columns"]:
            table["title"] = name
            tables.append(table)
    return tables


def image_items(project_root: Path, art: dict[str, Any],
                limit: int = 4) -> list[dict[str, Any]]:
    """Parse images.jsonl-style records into renderable image items.

    ``src`` uses the authorized local asset route; entries whose files
    cannot be resolved are emitted with ``missing: true`` so the UI shows
    an honest fallback instead of a broken image.
    """
    rec = art.get("rec") or {}
    text = str(rec.get("text") or "")
    items: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            meta = json.loads(line)
        except json.JSONDecodeError:
            continue
        ap = meta.get("asset_path")
        if not ap:
            continue
        rel = str(ap).lstrip("/")
        # resolve under any corpus dir
        resolved = None
        for d in _corpus_dirs(project_root):
            cand = d / rel
            if cand.is_file():
                resolved = cand
                break
            # asset_path may already include corpus-relative prefix
            cand2 = d.parent / rel
            if cand2.is_file():
                resolved = cand2
                break
        base = project_root / "rama_data_room"
        try:
            rel_url = resolved.relative_to(base)
        except ValueError:
            rel_url = resolved.name
        src = (f"/api/media/asset?path={rel_url}"
               if resolved else "")
        items.append({
            "asset_id": meta.get("record_id") or rel,
            "src": src,
            "alt": meta.get("alt_text") or meta.get("caption") or "record image",
            "caption": meta.get("caption") or "",
            "media_type": f"image/{meta.get('format') or 'png'}",
            "missing": resolved is None,
            "provenance": {"kind": "corpus_asset",
                           "record_id": art.get("record_id"),
                           "locator": {"asset_path": rel}},
        })
        if len(items) >= limit:
            break
    return items
