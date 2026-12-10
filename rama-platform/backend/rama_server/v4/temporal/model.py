"""Temporal knowledge v1 — bitemporal record model (master_v4).

Time dimensions (``docs/v4/packages/master_v4/05_DATA_AND_KNOWLEDGE/
TEMPORAL_KNOWLEDGE_AND_DEPENDENCIES.md``)::

    event time      — when something happened in the world
    publication     — when a source was published (kept on source_ref / provenance)
    record time     — when Rama recorded the fact (system_from / recorded_at)
    validity time   — when a claim or policy applies (valid_from / valid_to)

``TemporalRecord`` is a plain dataclass the store row-maps into; it is
intentionally framework-free so OWIS claims, knowledge chunks and intel
events can all carry the same bitemporal shape.

Half-open intervals everywhere: ``valid_from <= t < valid_to`` and
``system_from <= t < system_to``. ``NULL`` means open-ended.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping

# Canonical ISO-8601 UTC form used on the wire and in sqlite TEXT columns.
# Naive datetimes are treated as UTC; timezone-aware inputs are converted.
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | str | None) -> str | None:
    """Normalize a datetime/ISO string to canonical UTC ISO-8601, or None."""
    if dt is None:
        return None
    if isinstance(dt, str):
        text = dt.strip()
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"invalid ISO-8601 timestamp: {dt!r}") from exc
    if not isinstance(dt, datetime):
        raise TypeError(f"timestamp must be datetime or ISO str, got {type(dt)!r}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def parse_ts(value: datetime | str | None) -> datetime | None:
    """Parse an ISO-8601 string or datetime into an aware UTC datetime."""
    iso = _iso(value)
    if iso is None:
        return None
    return datetime.fromisoformat(iso)


# -- interval helpers ---------------------------------------------------------

def _ts_le(a: datetime | str | None, b: datetime | str | None) -> bool:
    """a <= b with None == -inf on the left and +inf handled by callers."""
    if a is None:
        return True
    if b is None:
        return False
    return parse_ts(a) <= parse_ts(b)


def _ts_lt(a: datetime | str | None, b: datetime | str | None) -> bool:
    """a < b; None on the right means +inf (always true), None on left is -inf."""
    if a is None:
        return True
    if b is None:
        return True
    return parse_ts(a) < parse_ts(b)


def contains(interval_start: str | None, interval_end: str | None,
             t: datetime | str | None) -> bool:
    """Half-open ``[start, end)`` membership test for one time dimension."""
    if t is None:
        return False
    pt = parse_ts(t)
    return _ts_le(interval_start, pt) and _ts_lt(pt, interval_end)


@dataclass
class TemporalRecord:
    """One version of a bitemporal fact.

    World time (when the fact was true)::

        valid_from / valid_to      — validity window in the world

    System time (when Rama knew it)::

        system_from / system_to    — record window in the knowledge base
        recorded_at                — convenience copy of system_from

    Corrections never delete: a superseded record keeps its row with
    ``system_to`` set; ``supersedes_id`` / ``superseded_by`` link the chain.
    """

    subject: str
    predicate: str
    object: Any = None
    id: str | None = None               # row id (unique per version)
    fact_id: str | None = None          # stable id shared across versions
    version: int = 1
    valid_from: str | None = None       # ISO-8601 UTC or None (unknown start)
    valid_to: str | None = None         # ISO-8601 UTC or None (still valid)
    system_from: str | None = None      # ISO-8601 UTC
    system_to: str | None = None        # ISO-8601 UTC when superseded/retracted
    recorded_at: str | None = None
    source_ref: str | None = None
    confidence: float | None = None
    data_class: str | None = None       # OWIS freshness class, if any
    workspace_id: str | None = None     # tenant/workspace scope
    supersedes_id: str | None = None    # row id this version replaces
    superseded_by: str | None = None
    status: str = "active"              # active | superseded | retracted
    extra: dict[str, Any] = field(default_factory=dict)

    # -- bitemporal visibility ------------------------------------------------
    def visible_at(self, world_time: datetime | str | None = None,
                   system_time: datetime | str | None = None) -> bool:
        """True when this record version is current at the given times.

        ``world_time=None`` skips the validity check; ``system_time=None``
        means "as the system knows it now".
        """
        if world_time is not None and not contains(
                self.valid_from, self.valid_to, world_time):
            return False
        sys_t = system_time if system_time is not None else utcnow()
        return contains(self.system_from, self.system_to, sys_t)

    def is_current(self, system_time: datetime | str | None = None) -> bool:
        """Current system-time view (latest belief)."""
        return self.visible_at(world_time=None,
                               system_time=system_time or utcnow())

    def valid_during(self, t: datetime | str) -> bool:
        return contains(self.valid_from, self.valid_to, t)

    def to_dict(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "subject": self.subject,
            "predicate": self.predicate,
            "object": self.object,
            "fact_id": self.fact_id,
            "version": self.version,
            "valid_from": self.valid_from,
            "valid_to": self.valid_to,
            "system_from": self.system_from,
            "system_to": self.system_to,
            "recorded_at": self.recorded_at,
            "source_ref": self.source_ref,
            "confidence": self.confidence,
            "data_class": self.data_class,
            "workspace_id": self.workspace_id,
            "supersedes_id": self.supersedes_id,
            "superseded_by": self.superseded_by,
            "status": self.status,
        }
        if self.extra:
            out["extra"] = dict(self.extra)
        return out

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "TemporalRecord":
        if not isinstance(row, Mapping):
            # sqlite3.Row supports keys()+getitem but isn't a Mapping
            row = {k: row[k] for k in row.keys()}
        extra: dict[str, Any] = {}
        try:
            import json
            raw = row.get("extra_json")
            if raw:
                extra = json.loads(raw)
        except Exception:
            extra = {}
        return cls(
            id=row.get("id"),
            subject=row["subject"],
            predicate=row["predicate"],
            object=row.get("object"),
            fact_id=row.get("fact_id"),
            version=int(row.get("version") or 1),
            valid_from=row.get("valid_from"),
            valid_to=row.get("valid_to"),
            system_from=row.get("system_from"),
            system_to=row.get("system_to"),
            recorded_at=row.get("recorded_at"),
            source_ref=row.get("source_ref"),
            confidence=(None if row.get("confidence") is None
                        else float(row["confidence"])),
            data_class=row.get("data_class"),
            workspace_id=row.get("workspace_id"),
            supersedes_id=row.get("supersedes_id"),
            superseded_by=row.get("superseded_by"),
            status=row.get("status") or "active",
            extra=extra,
        )
