"""Temporal expression extraction — candidate facts for TemporalStore.

Regex approach adapted from the Sydney intel timeline heuristic
(``rama_server.sydney.workspace.intel.service`` ``_find_dates``): ISO dates,
"14 June 2010", "June 14, 2010", bare years — plus OWIS-oriented relative
expressions ("last week", "Q1 2024", "yesterday") resolved against a
reference date.

``extract_temporal_expressions`` returns every dated span with char offset
and normalized ISO date(s). ``extract_candidate_facts`` turns text into
``add_fact``-ready dicts: each dated sentence becomes a candidate with
``valid_from`` set to the extracted date and ``source_ref`` preserved.
Extraction is a *candidate* generator — humans/review or downstream NER
confirm subject/predicate/object before persisting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

# -- absolute date patterns (same families as sydney intel timeline) ----------

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10,
    "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_ISO_MONTH_RE = re.compile(r"\b(\d{4})-(\d{1,2})\b(?!-)")  # YYYY-MM
_DAY_MONTH_YEAR_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_ALT})\.?,?\s+(\d{{4}})\b",
    re.IGNORECASE)
_MONTH_DAY_YEAR_RE = re.compile(
    rf"\b({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b",
    re.IGNORECASE)
_MONTH_YEAR_RE = re.compile(
    rf"\b({_MONTH_ALT})\.?,?\s+(\d{{4}})\b", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(1[5-9]\d{2}|20\d{2})\b")
_MIN_YEAR, _MAX_YEAR = 1500, 2100

# -- relative / fiscal expressions --------------------------------------------

_QUARTER_RE = re.compile(r"\bQ([1-4])\s*(?:FY)?\s*(\d{4})\b|\b(FY)?\s*(\d{4})\s*Q([1-4])\b",
                         re.IGNORECASE)
_RELATIVE_RE = re.compile(
    r"\b(yesterday|today|tomorrow|last\s+week|this\s+week|next\s+week|"
    r"last\s+month|this\s+month|next\s+month|last\s+year|this\s+year|"
    r"next\s+year|\d+\s+days?\s+ago|\d+\s+weeks?\s+ago|\d+\s+months?\s+ago)\b",
    re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass
class TemporalExpression:
    """One extracted temporal mention."""
    text: str                    # matched surface form
    kind: str                    # iso_date|dmy|mdy|month_year|year|quarter|
                                 # relative|month_day (precision varies)
    start: int                   # char offset in source text
    end: int
    date: str | None             # normalized ISO date (YYYY-MM-DD) or year
    precision: str               # day|month|year|quarter|relative
    resolved: bool = True        # False when relative expr needs context


@dataclass
class CandidateFact:
    """An ``add_fact``-ready candidate derived from text."""
    subject: str | None
    predicate: str
    object: str
    valid_from: str | None
    valid_to: str | None
    evidence: str                # sentence/span the candidate came from
    source_ref: str | None
    confidence: float
    extra: dict[str, Any] = field(default_factory=dict)

    def to_add_fact_kwargs(self) -> dict[str, Any]:
        return {
            "subject": self.subject or "unknown",
            "predicate": self.predicate,
            "object": self.object,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "source_ref": self.source_ref,
            "confidence": self.confidence,
            "extra": dict(self.extra),
        }


# -- low-level date finding (ported from sydney intel _find_dates) -------------

def _find_absolute_dates(line: str) -> list[tuple[int, int, str, str]]:
    """(start, end, normalized, precision) for absolute date mentions."""
    found: list[tuple[int, int, str, str]] = []
    for m in _ISO_DATE_RE.finditer(line):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _MIN_YEAR <= y <= _MAX_YEAR and 1 <= mo <= 12 and 1 <= d <= 31:
            found.append((m.start(), m.end(), f"{y:04d}-{mo:02d}-{d:02d}", "day"))
    for m in _ISO_MONTH_RE.finditer(line):
        y, mo = int(m.group(1)), int(m.group(2))
        if _MIN_YEAR <= y <= _MAX_YEAR and 1 <= mo <= 12:
            found.append((m.start(), m.end(), f"{y:04d}-{mo:02d}", "month"))
    for m in _DAY_MONTH_YEAR_RE.finditer(line):
        d, mon, y = (int(m.group(1)), _MONTHS[m.group(2).casefold()],
                     int(m.group(3)))
        if 1 <= d <= 31 and _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}-{mon:02d}-{d:02d}", "day"))
    for m in _MONTH_DAY_YEAR_RE.finditer(line):
        mon, d, y = (_MONTHS[m.group(1).casefold()], int(m.group(2)),
                     int(m.group(3)))
        if 1 <= d <= 31 and _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}-{mon:02d}-{d:02d}", "day"))
    for m in _MONTH_YEAR_RE.finditer(line):
        mon, y = (_MONTHS[m.group(1).casefold()], int(m.group(2)))
        if _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}-{mon:02d}", "month"))
    for m in _YEAR_RE.finditer(line):
        y = int(m.group(1))
        if _MIN_YEAR <= y <= _MAX_YEAR:
            found.append((m.start(), m.end(), f"{y:04d}", "year"))
    # drop matches fully contained in an earlier (fuller) date match
    found.sort()
    out: list[tuple[int, int, str, str]] = []
    covered_until = -1
    for start, end, date_s, prec in found:
        if start < covered_until:
            continue
        covered_until = max(covered_until, end)
        out.append((start, end, date_s, prec))
    return out


def _kind_for(precision: str, normalized: str) -> str:
    if precision == "day":
        return "iso_date" if "-" in normalized and normalized.count("-") == 2 \
            else ("month_day" if len(normalized) == 7 else "iso_date")
    if precision == "month":
        return "month_year"
    return "year"


def _resolve_relative(text: str, ref: date) -> tuple[str | None, str]:
    """Resolve a relative expression against ``ref`` -> (ISO date|None, precision)."""
    t = " ".join(text.casefold().split())
    if t == "today":
        return ref.isoformat(), "day"
    if t == "yesterday":
        return (ref - timedelta(days=1)).isoformat(), "day"
    if t == "tomorrow":
        return (ref + timedelta(days=1)).isoformat(), "day"
    if t in ("last week", "this week", "next week"):
        delta = {"last week": -7, "this week": 0, "next week": 7}[t]
        d = ref + timedelta(days=delta)
        return d.isoformat(), "day"
    if t in ("last month", "this month", "next month"):
        delta = {"last month": -31, "this month": 0, "next month": 31}[t]
        d = ref + timedelta(days=delta)
        return d.isoformat(), "day"
    if t in ("last year", "this year", "next year"):
        delta = {"last year": -365, "this year": 0, "next year": 365}[t]
        d = ref + timedelta(days=delta)
        return d.isoformat(), "day"
    m = re.match(r"(\d+)\s+(days?|weeks?|months?)\s+ago", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = n if unit.startswith("day") else \
            n * (7 if unit.startswith("week") else 30)
        return (ref - timedelta(days=days)).isoformat(), "day"
    return None, "relative"


def _quarter_to_date(q: int, year: int) -> tuple[str, str]:
    start_month = (q - 1) * 3 + 1
    return (f"{year:04d}-{start_month:02d}-01",
            f"{year:04d}-{start_month + 2:02d}-28")  # end clamped loosely


# -- public API ----------------------------------------------------------------

def extract_temporal_expressions(
        text: str,
        *, reference_date: date | datetime | str | None = None,
        include_relative: bool = True) -> list[TemporalExpression]:
    """Extract every temporal mention from ``text``.

    ``reference_date`` resolves relative expressions ("last week");
    defaults to today (UTC). Returns expressions in text order.
    """
    if not text:
        return []
    ref: date
    if reference_date is None:
        ref = datetime.now(timezone.utc).date()
    elif isinstance(reference_date, datetime):
        ref = reference_date.date()
    elif isinstance(reference_date, date):
        ref = reference_date
    else:
        ref = datetime.fromisoformat(
            str(reference_date).replace("Z", "+00:00")).date()

    exprs: list[TemporalExpression] = []
    base = 0
    for segment in re.split(r"(?<=\n)", text):
        seg_len = len(segment)
        for start, end, normalized, precision in _find_absolute_dates(segment):
            exprs.append(TemporalExpression(
                text=segment[start:end], kind=_kind_for(precision, normalized),
                start=base + start, end=base + end, date=normalized,
                precision=precision))
        if include_relative:
            for m in _RELATIVE_RE.finditer(segment):
                iso, prec = _resolve_relative(m.group(0), ref)
                exprs.append(TemporalExpression(
                    text=m.group(0), kind="relative",
                    start=base + m.start(), end=base + m.end(),
                    date=iso, precision=prec, resolved=iso is not None))
            for m in _QUARTER_RE.finditer(segment):
                if m.group(1):  # "Q1 2024"
                    q, y = int(m.group(1)), int(m.group(2))
                else:           # "FY2024 Q1" / "2024 Q1"
                    y = int(m.group(4))
                    q = int(m.group(5))
                if 1 <= q <= 4 and _MIN_YEAR <= y <= _MAX_YEAR:
                    start_iso, _ = _quarter_to_date(q, y)
                    exprs.append(TemporalExpression(
                        text=m.group(0), kind="quarter",
                        start=base + m.start(), end=base + m.end(),
                        date=start_iso, precision="quarter"))
        base += seg_len
    exprs.sort(key=lambda e: e.start)
    # drop expressions fully contained in an earlier (fuller) one — e.g. the
    # bare year inside "Q1 2024" or "FY2024"
    deduped: list[TemporalExpression] = []
    covered_until = -1
    for e in exprs:
        if e.start < covered_until:
            continue
        covered_until = max(covered_until, e.end)
        deduped.append(e)
    return deduped


def _sentence_at(text: str, offset: int) -> str:
    """Return the sentence/line containing ``offset`` (evidence span)."""
    start = 0
    for m in _SENTENCE_SPLIT_RE.finditer(text):
        if m.start() <= offset:
            start = m.end()
        else:
            break
    end_candidates = [m.start() for m in _SENTENCE_SPLIT_RE.finditer(text)
                      if m.start() > offset]
    end = end_candidates[0] if end_candidates else len(text)
    return text[start:end].strip()


def extract_candidate_facts(
        text: str,
        *, source_ref: str | None = None,
        subject: str | None = None,
        predicate: str = "mentions",
        reference_date: date | datetime | str | None = None,
        data_class: str | None = None,
        workspace_id: str | None = None,
        confidence: float = 0.4) -> list[CandidateFact]:
    """Turn dated text into ``TemporalStore.add_fact`` candidates.

    Each temporal expression yields one candidate whose ``valid_from`` is
    the extracted date (day-precision) or None for year/month precision
    (kept in ``extra`` — don't fabricate precision we don't have).
    ``subject`` defaults to None → store persists "unknown"; callers should
    fill real subject/predicate via NER or review.
    """
    exprs = extract_temporal_expressions(text,
                                         reference_date=reference_date)
    out: list[CandidateFact] = []
    for e in exprs:
        evidence = _sentence_at(text, e.start)
        valid_from = e.date if e.precision == "day" and e.date \
            and len(e.date) == 10 else None
        valid_to = None
        if e.kind == "quarter" and valid_from:
            try:
                y, mth = int(valid_from[:4]), int(valid_from[5:7])
                # quarter end ≈ last day of third month (approx; day-28 safe)
                end_m = mth + 2
                valid_to = f"{y:04d}-{end_m:02d}-28T00:00:00+00:00" \
                    if end_m <= 12 else None
            except (ValueError, IndexError):
                valid_to = None
        out.append(CandidateFact(
            subject=subject, predicate=predicate, object=evidence[:500],
            valid_from=(valid_from + "T00:00:00+00:00") if valid_from else None,
            valid_to=valid_to,
            evidence=evidence, source_ref=source_ref,
            confidence=confidence,
            extra={"temporal_text": e.text, "temporal_kind": e.kind,
                   "temporal_precision": e.precision,
                   "normalized_date": e.date,
                   "data_class": data_class,
                   "workspace_id": workspace_id}))
    return out


def candidate_to_record_kwargs(c: CandidateFact) -> dict[str, Any]:
    """Flatten a CandidateFact for ``TemporalStore.add_fact``."""
    kw = c.to_add_fact_kwargs()
    extra = kw.pop("extra", {})
    kw.update({
        "data_class": extra.pop("data_class", None),
        "workspace_id": extra.pop("workspace_id", None),
        "extra": extra,
    })
    return kw
