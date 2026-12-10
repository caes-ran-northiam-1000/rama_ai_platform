"""Research-intelligence service for Sydney Workspace (Phase 3 core).

Endpoints implemented here (all user-scoped, 404-safe):

- ``compare``        — multi-document structured comparison via the shared
                       ``WorkspaceRuntime._generate`` LLM path (``models.complete``).
- ``timeline``       — dated-event extraction heuristic (regex over parsed text).
- ``contradictions`` — cross-document chunk pairs with lexical overlap plus
                       negation/sentiment opposition; reuses the vendored
                       ``ConflictDetector`` for candidate generation.
- ``findings``       — canvas claims (type=claim) joined with evidence links,
                       staleness, and the contradiction pairs above.

Honest limitations (v1, heuristic):

- timeline dates are regex matches on raw text; ``chunk_ref`` is an approximate
  6000-char section index matching ``index_document_chunks`` sectioning, not a
  verified knowledge-index chunk id.
- contradictions detect *candidate* disagreements (shared vocabulary +
  negation XOR / opposing polarity lexicon); they are review aids, not proof
  that either document is wrong.
- compare depends on model output; unparseable output is returned under
  ``raw_analysis`` rather than fabricated into aspects.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any
from collections.abc import Mapping

from ...core_rag.sydney_conflicts import ConflictDetector
from ...core_rag.sydney_retrieval import RetrievedRecord
from ..canvas.service import CanvasService

#: Hard caps — every endpoint stays bounded regardless of project size.
MAX_COMPARE_DOCS = 6
MAX_TIMELINE_DOCS = 10
MAX_CONTRADICTION_DOCS = 8
MAX_SELECT_DOCS = 20          # absolute ceiling on requested document_ids
MAX_CHUNKS_PER_DOC = 60
MAX_CHUNK_TEXT = 1500
MAX_COMPARE_DIGEST = 8000     # chars of chunk text fed to the LLM per doc
MAX_ASPECTS = 8
MAX_EVENTS = 500
MAX_EVENT_LINE = 600
MAX_TIMELINE_SECTIONS = 40    # 40 * 6000 chars = 240k chars/doc scanned
MAX_PAIRS = 50
SECTION_CHARS = 6000          # mirrors index_document_chunks sectioning
MIN_DOCS_COMPARE = 2
MIN_DOCS_ANALYSIS = 2

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# -- date patterns (timeline heuristic) ---------------------------------------

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10,
    "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DAY_MONTH_YEAR_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_ALT})\.?,?\s+(\d{{4}})\b",
    re.IGNORECASE)
_MONTH_DAY_YEAR_RE = re.compile(
    rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
_MIN_YEAR, _MAX_YEAR = 1500, 2100

# -- polarity lexicons (contradictions heuristic) ------------------------------

_NEGATIONS = {"not", "no", "never", "cannot", "can't", "without", "false",
              "neither", "nor", "doesn't", "don't", "isn't", "wasn't",
              "didn't", "won't"}
_POSITIVE = {
    "good", "great", "effective", "successful", "success", "positive",
    "benefit", "benefits", "supports", "supported", "support", "increase",
    "increased", "improved", "improvement", "strong", "higher", "gain",
    "gains", "advantage", "agree", "agrees", "agreement", "ratified",
    "enacted", "adopted", "passed", "allows", "allow", "permits", "protects",
}
_NEGATIVE = {
    "bad", "poor", "ineffective", "negative", "harm", "harms", "harmful",
    "against", "decrease", "decreased", "decline", "failed", "failure",
    "weak", "lower", "loss", "reject", "rejected", "rejection", "oppose",
    "opposes", "opposed", "violation", "violates", "violated", "bans",
    "ban", "prohibits", "prohibited", "denies", "denied", "blocks",
    "blocked", "prevents", "prevented", "restricts", "restricted",
}

_ASPECT_RE = re.compile(r"(?i)^aspect\s*:\s*(.+)$")
_VERDICT_RE = re.compile(r"(?i)^verdict\s*:\s*(.*)$")


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").casefold()))


def _polarity(text: str) -> int:
    """+1/-1/0 from a small lexicon; 0 when no signal."""
    toks = _tokens(text)
    pos = len(toks & _POSITIVE)
    neg = len(toks & _NEGATIVE)
    if pos == neg:
        return 0
    return 1 if pos > neg else -1


def _find_dates(line: str) -> list[tuple[int, str, int]]:
    """All (char_offset, normalized date, year) matches in ``line``.

    A single sentence can carry several dates ("signed in 1998, amended in
    2001"), so every match becomes its own timeline event.
    """
    found: list[tuple[int, int, str, int]] = []  # (start, end, date, year)
    for m in _ISO_DATE_RE.finditer(line):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _MIN_YEAR <= y <= _MAX_YEAR and 1 <= mo <= 12 and 1 <= d <= 31:
            found.append((m.start(), m.end(), f"{y:04d}-{mo:02d}-{d:02d}", y))
    for m in _DAY_MONTH_YEAR_RE.finditer(line):
        d, mon = int(m.group(1)), _MONTHS[m.group(2).casefold()]
        y = int(m.group(3))
        if 1 <= d <= 31 and _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}-{mon:02d}-{d:02d}", y))
    for m in _MONTH_DAY_YEAR_RE.finditer(line):
        mon, d, y = (_MONTHS[m.group(1).casefold()], int(m.group(2)),
                     int(m.group(3)))
        if 1 <= d <= 31 and _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}-{mon:02d}-{d:02d}", y))
    for m in _YEAR_RE.finditer(line):
        y = int(m.group(1))
        found.append((m.start(), m.end(), f"{y:04d}", y))
    # drop matches fully contained in an earlier (fuller) date match, e.g. the
    # bare year inside "14 June 2010" or "2010-06-14"
    found.sort()
    out: list[tuple[int, str, int]] = []
    covered_until = -1
    for start, end, date, year in found:
        if start < covered_until:
            continue
        covered_until = max(covered_until, end)
        out.append((start, date, year))
    return out


class IntelService:
    """Research-intelligence operations bound to a WorkspaceRuntime."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws
        self._canvas: CanvasService | None = None

    # -- shared helpers ---------------------------------------------------------

    def _canvas_service(self) -> CanvasService:
        """Same lazy CanvasService instance the canvas router uses."""
        if self._canvas is None:
            self._canvas = CanvasService(self.ws.projects.path, self.ws.projects)
        return self._canvas

    def _parsed(self, document_id: str, user_id: str) -> dict | None:
        try:
            return self.ws._load_parsed(document_id, user_id)  # noqa: SLF001
        except Exception:  # noqa: BLE001 - unparsed/foreign docs are skipped
            return None

    def _select_documents(
        self, project_id: str, user_id: str,
        document_ids: list[str] | None, cap: int,
    ) -> tuple[list[tuple[dict, dict]], list[str]]:
        """Resolve (project doc row, parsed payload) pairs, user-scoped.

        Explicit ``document_ids`` are filtered to project membership + parsed
        content; ids that fail are reported in ``skipped`` (never 404-leak).
        ``None`` selects every project document with parsed content.
        """
        rows = {d["document_id"]: d
                for d in self.ws.projects.list_documents(project_id, user_id)}
        if document_ids is None:
            wanted = list(rows)
        else:
            seen: list[str] = []
            for raw in document_ids[:MAX_SELECT_DOCS]:
                did = str(raw or "").strip()
                if did and did not in seen:
                    seen.append(did)
            wanted = seen
        selected: list[tuple[dict, dict]] = []
        skipped: list[str] = []
        for did in wanted[:cap]:
            row = rows.get(did)
            parsed = self._parsed(did, user_id) if row else None
            if row is not None and parsed is not None:
                selected.append((row, parsed))
            else:
                skipped.append(did)
        return selected, skipped

    def _doc_chunks(self, document_id: str, user_id: str,
                    parsed: Mapping[str, Any],
                    limit: int = MAX_CHUNKS_PER_DOC) -> list[dict]:
        """Indexed chunks when available, else parsed-text blocks.

        Indexed chunks come from ``WorkspaceRuntime.document_chunks`` (knowledge
        index, ``project:<id>`` collection). Unindexed documents fall back to
        fixed-size blocks of the parsed text so heuristics still work.
        """
        chunks: list[dict] = []
        try:
            for c in self.ws.document_chunks(document_id, user_id,
                                             limit=limit):
                text = str(c.get("text") or "").strip()
                if text:
                    chunks.append({"chunk_id": c.get("chunk_id"),
                                   "text": text[:MAX_CHUNK_TEXT]})
        except Exception:  # noqa: BLE001 - fall back to parsed blocks
            chunks = []
        if not chunks:
            text = str(parsed.get("text") or "")
            for i in range(0, min(len(text), limit * MAX_CHUNK_TEXT),
                           MAX_CHUNK_TEXT):
                block = text[i:i + MAX_CHUNK_TEXT].strip()
                if block:
                    chunks.append({"chunk_id": None, "text": block})
        return chunks[:limit]

    # -- compare ---------------------------------------------------------------

    def compare(self, project_id: str, user_id: str,
                document_ids: list[str] | None,
                aspect: str | None) -> dict:
        """Structured multi-document comparison via the shared LLM path."""
        docs, skipped = self._select_documents(
            project_id, user_id, document_ids, MAX_COMPARE_DOCS)
        if len(docs) < MIN_DOCS_COMPARE:
            raise ValueError(
                "compare requires at least two parsed project documents")
        digests: dict[str, str] = {}
        sources: list[dict] = []
        for row, parsed in docs:
            did = row["document_id"]
            chunks = self._doc_chunks(did, user_id, parsed)
            digest = "\n".join(c["text"] for c in chunks)[:MAX_COMPARE_DIGEST]
            digests[did] = digest
            sources.append({"document_id": did,
                            "filename": row.get("filename")
                            or parsed.get("filename"),
                            "chunks": len(chunks)})
        focus = (aspect or "").strip()
        focus_clause = (f"Focus the comparison on: {focus}.\n"
                        if focus else "")
        doc_blocks = "\n\n".join(
            f"[{did}] {(row.get('filename') or parsed.get('filename') or did)}:\n"
            f"{digests[did]}"
            for row, parsed in docs for did in [row["document_id"]])
        prompt = (
            "Compare the following project documents. Identify 3-6 aspects "
            "(themes, claims, methods, conclusions, or limitations — choose "
            "what is salient) on which the documents agree or differ.\n"
            f"{focus_clause}"
            "For EACH aspect output exactly this block, one block per aspect:\n"
            "ASPECT: <short aspect name>\n"
            "<DOCUMENT_ID>: <what this document says about the aspect>\n"
            "VERDICT: <how the documents compare on this aspect>\n\n"
            "Use the bracketed document ids exactly as given. Do not invent "
            "facts not present in the supplied text.\n\n"
            f"DOCUMENTS:\n{doc_blocks}")
        raw = asyncio.run(self.ws._generate(prompt, max_tokens=2000))  # noqa: SLF001
        aspects = self._parse_comparison(raw, digests)
        out = {"project_id": project_id, "aspect": focus or None,
               "aspects": aspects, "sources": sources,
               "documents": len(docs), "skipped": skipped,
               "disclaimer": "Machine-generated comparison; verify against "
                             "the source documents."}
        if not aspects:
            out["raw_analysis"] = (raw or "")[:4000]
        return out

    def _parse_comparison(self, text: str,
                          digests: Mapping[str, str]) -> list[dict]:
        """Leniently parse ASPECT/DOC/VERDICT blocks; [] when unparseable."""
        doc_ids = list(digests)
        aspects: list[dict] = []
        cur: dict | None = None
        for raw_line in (text or "").splitlines():
            line = raw_line.strip().strip("*_")
            if not line:
                continue
            m = _ASPECT_RE.match(line)
            if m:
                name = m.group(1).strip().strip("*_").strip()
                # ignore placeholder/echo artifacts like "<short aspect name>"
                if not name or "<" in name or ">" in name:
                    cur = None
                    continue
                cur = {"name": name[:120], "per_doc": {}, "verdict": ""}
                aspects.append(cur)
                continue
            if cur is None:
                continue
            m = _VERDICT_RE.match(line)
            if m:
                cur["verdict"] = (cur["verdict"] + " " + m.group(1)).strip()[:2000]
                continue
            for did in doc_ids:
                if line.startswith(did):
                    rest = line[len(did):].lstrip(":").strip()
                    if rest:
                        cur["per_doc"][did] = (
                            cur["per_doc"].get(did, "") + " " + rest).strip()[:2000]
                    break
                if line.startswith(f"[{did}]"):
                    rest = line[len(did) + 2:].lstrip(":").strip()
                    if rest:
                        cur["per_doc"][did] = (
                            cur["per_doc"].get(did, "") + " " + rest).strip()[:2000]
                    break
        return [a for a in aspects
                if a["per_doc"] or a["verdict"]][:MAX_ASPECTS]

    # -- timeline ---------------------------------------------------------------

    def timeline(self, project_id: str, user_id: str,
                 document_ids: list[str] | None,
                 query: str | None) -> dict:
        """Extract dated lines from parsed docs; cluster order by year."""
        docs, skipped = self._select_documents(
            project_id, user_id, document_ids, MAX_TIMELINE_DOCS)
        q_tokens = _tokens(query or "")
        events: list[dict] = []
        for row, parsed in docs:
            did = row["document_id"]
            text = str(parsed.get("text") or "")[:MAX_TIMELINE_SECTIONS * SECTION_CHARS]
            for si, start in enumerate(range(0, len(text), SECTION_CHARS)):
                section = text[start:start + SECTION_CHARS]
                for line in section.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    # long paragraph-lines are scanned (dates may sit anywhere)
                    # but event text is capped; absurd lines are truncated first
                    scan = line[:5000]
                    for _off, date, year in _find_dates(scan):
                        if q_tokens and not (q_tokens & _tokens(scan)):
                            break
                        events.append({
                            "date": date,
                            "year": year,
                            "text": line[:MAX_EVENT_LINE],
                            "document_id": did,
                            "chunk_ref": f"{did}#s{si}",
                        })
                        if len(events) >= MAX_EVENTS:
                            break
                    if len(events) >= MAX_EVENTS:
                        break
                if len(events) >= MAX_EVENTS:
                    break
            if len(events) >= MAX_EVENTS:
                break
        events.sort(key=lambda e: (e["year"], e["date"], e["document_id"]))
        return {"project_id": project_id, "events": events,
                "count": len(events), "documents": len(docs),
                "skipped": skipped,
                "method": "heuristic",
                "note": "Dates are regex matches on document text; chunk_ref "
                        "is an approximate section index, not a verified "
                        "index chunk id."}

    # -- contradictions ----------------------------------------------------------

    def contradictions(self, project_id: str, user_id: str,
                       document_ids: list[str] | None) -> dict:
        """Candidate cross-document disagreements (heuristic review aid)."""
        docs, skipped = self._select_documents(
            project_id, user_id, document_ids, MAX_CONTRADICTION_DOCS)
        if len(docs) < MIN_DOCS_ANALYSIS:
            return {"project_id": project_id, "pairs": [], "count": 0,
                    "documents": len(docs), "skipped": skipped,
                    "method": "heuristic",
                    "note": "Needs at least two parsed project documents."}
        records: list[RetrievedRecord] = []
        record_doc: dict[str, str] = {}
        record_text: dict[str, str] = {}
        for row, parsed in docs:
            did = row["document_id"]
            for i, ch in enumerate(
                    self._doc_chunks(did, user_id, parsed,
                                     limit=MAX_CHUNKS_PER_DOC)):
                rid = f"{did}:{ch['chunk_id'] or i}"
                records.append(RetrievedRecord(id=rid, text=ch["text"]))
                record_doc[rid] = did
                record_text[rid] = ch["text"]
        # Reuse the vendored ConflictDetector for candidate generation; a
        # wider candidate pool than the chat-shadow default so cross-doc
        # pairs survive the same-doc noise filter below.
        detector = ConflictDetector(min_overlap_tokens=6, max_pairs=2000)
        candidates = detector.detect(records)
        pairs: list[dict] = []
        seen_pairs: set[tuple[str, str]] = set()
        for cand in candidates:
            # record ids are "<doc_id>:<chunk_ref>"; recover docs via lookup
            doc_a = record_doc.get(cand.source_a)
            doc_b = record_doc.get(cand.source_b)
            if not doc_a or not doc_b or doc_a == doc_b:
                continue
            key = tuple(sorted((doc_a, doc_b,
                                cand.source_a, cand.source_b)))
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            text_a = record_text.get(cand.source_a, "")
            text_b = record_text.get(cand.source_b, "")
            neg_xor = bool(cand.disagreement_signal)
            pol_a, pol_b = _polarity(text_a), _polarity(text_b)
            oppose = pol_a != 0 and pol_b != 0 and pol_a != pol_b
            if not (neg_xor or oppose):
                continue
            reasons = []
            if neg_xor:
                reasons.append("negation mismatch")
            if oppose:
                reasons.append("opposing sentiment markers")
            pairs.append({
                "doc_a": doc_a,
                "doc_b": doc_b,
                "text_a": text_a[:500],
                "text_b": text_b[:500],
                "reason": "; ".join(reasons) or "lexical overlap",
                "shared_terms": list(cand.shared_terms)[:10],
                "severity": "review" if (neg_xor or oppose) else "info",
            })
            if len(pairs) >= MAX_PAIRS:
                break
        pairs.sort(key=lambda p: (0 if "negation" in p["reason"] else 1,
                                  -len(p["shared_terms"])))
        return {"project_id": project_id, "pairs": pairs, "count": len(pairs),
                "documents": len(docs), "skipped": skipped,
                "method": "heuristic",
                "note": "Candidate disagreements for human review; lexical "
                        "overlap plus negation/sentiment markers does not "
                        "prove either document is wrong."}

    # -- findings ----------------------------------------------------------------

    def findings(self, project_id: str, user_id: str) -> dict:
        """Research findings: canvas claims + evidence + contradictions."""
        canvas = self._canvas_service().get_canvas(project_id, user_id)
        claims = []
        for item in canvas.get("items") or []:
            if not isinstance(item, dict) or item.get("type") != "claim":
                continue
            links = item.get("evidence") if isinstance(
                item.get("evidence"), list) else []
            claims.append({
                "id": item.get("id"),
                "text": item.get("text") or "",
                "status": item.get("status"),
                "evidence_count": item.get("evidence_count",
                                          len(links)),
                "stale": bool(item.get("stale")),
                "refs": list(item.get("refs") or []),
                "evidence": [
                    {"document_id": l.get("document_id"),
                     "chunk_id": l.get("chunk_id"),
                     "note": l.get("note")}
                    for l in links if isinstance(l, dict)
                ][:MAX_PAIRS],
                "updated_at": item.get("updated_at"),
            })
        contra = self.contradictions(project_id, user_id, None)
        return {
            "project_id": project_id,
            "claims": claims,
            "claim_count": len(claims),
            "stale_claims": sum(1 for c in claims if c["stale"]),
            "unevidenced_claims": sum(
                1 for c in claims if not c["evidence_count"]),
            "contradictions": contra["pairs"],
            "contradiction_count": contra["count"],
            "canvas_updated_at": canvas.get("updated_at"),
        }
