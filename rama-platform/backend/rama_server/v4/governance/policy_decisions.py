"""Durable policy-decision log for v4 governance.

Persists two decision families into ``v4_policy_decisions`` (default
``data/v4_gov.sqlite3``):

- **OWIS web-policy decisions** — ``owis.policy.WebPolicy`` /
  ``owis.contracts.PolicyDecision`` outcomes (allow/deny, data category,
  provider names, rules evaluated). Metadata only — the query payload is
  never stored (REMOTE_DATA_AND_APPROVAL_POLICY.md).
- **Agent tool decisions** — ``agents.policy.evaluate_tool_call``
  ``PolicyDecision`` outcomes (allowed/reason/tool_id/scope, approval
  requirement, optional payload hash — never the payload itself).

The log doubles as a drop-in ``PolicyDecisionStore`` for
``owis.policy.WebPolicy`` (``record``/``get`` protocol), so wiring
``WebPolicy(store=PolicyDecisionLog(path))`` makes every web-policy
decision durable and queryable.

Design notes
------------
- ``decision_id`` is the primary key; ``source`` distinguishes the family.
- ``payload_hash`` binds an agent decision to the action payload hash
  (``agents.policy.payload_hash``) without storing the payload.
- ``provider_names`` / ``rules_evaluated`` are stored as JSON arrays.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ._common import (
    GovernanceError,
    _GovDB,
    dumps,
    loads,
    normalize_since,
    table_exists,
    utcnow_iso,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_policy_decisions (
    decision_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    data_category TEXT,
    actor_id TEXT,
    workspace_id TEXT,
    tenant_id TEXT,
    provider_names TEXT NOT NULL DEFAULT '[]',
    rules_evaluated TEXT NOT NULL DEFAULT '[]',
    tool_id TEXT,
    scope TEXT,
    required_approval INTEGER NOT NULL DEFAULT 0,
    payload_hash TEXT,
    decided_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_policy_dec_source
    ON v4_policy_decisions(source, decided_at);
CREATE INDEX IF NOT EXISTS idx_v4_policy_dec_outcome
    ON v4_policy_decisions(outcome, decided_at);
CREATE INDEX IF NOT EXISTS idx_v4_policy_dec_actor
    ON v4_policy_decisions(actor_id, decided_at);
CREATE INDEX IF NOT EXISTS idx_v4_policy_dec_workspace
    ON v4_policy_decisions(workspace_id, decided_at);
CREATE INDEX IF NOT EXISTS idx_v4_policy_dec_tool
    ON v4_policy_decisions(tool_id, decided_at);
"""

#: source values
SOURCE_OWIS = "owis_web"
SOURCE_AGENT_TOOL = "agent_tool"
SOURCE_CUSTOM = "custom"

_OUTCOME_ALLOW = "allow"
_OUTCOME_DENY = "deny"


def _iso(value: Any) -> str:
    """Normalize datetime/ISO/epoch -> ISO string (decided_at storage)."""
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    text = str(value or "").strip()
    return text or utcnow_iso()


class PolicyDecisionLog:
    """Append/query store for policy decisions in ``v4_gov.sqlite3``.

    Parameters
    ----------
    db_path:
        SQLite file path (created if needed). Conventionally
        ``data/v4_gov.sqlite3``.
    """

    def __init__(self, db_path: str | Path):
        self._db = _GovDB(db_path)
        with self._db.tx() as conn:
            conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------
    # write paths
    # ------------------------------------------------------------------
    def record(self, decision: Any) -> dict[str, Any]:
        """Protocol-compatible recorder (owis ``PolicyDecisionStore``).

        Dispatches on shape:
        - owis ``PolicyDecision`` (has ``policy_decision_id`` /
          ``outcome`` / ``data_category``) -> ``source='owis_web'``.
        - agents ``PolicyDecision`` (has ``allowed`` / ``tool_id`` /
          ``scope``) -> ``source='agent_tool'``.
        - plain mapping -> ``source`` taken from ``source``/``kind`` key,
          default ``custom``.
        """
        if isinstance(decision, Mapping) or hasattr(decision, "__dict__"):
            data = _as_mapping(decision)
        else:
            data = {}

        if "policy_decision_id" in data or "data_category" in data:
            return self.record_owis(data)
        if "tool_id" in data and ("allowed" in data or "scope" in data):
            return self.record_tool(data)
        return self.record_custom(data)

    def record_owis(self, decision: Any, *, tenant_id: str | None = None,
                    source: str = SOURCE_OWIS) -> dict[str, Any]:
        """Persist an OWIS ``PolicyDecision`` (model, dataclass or dict)."""
        data = _as_mapping(decision)
        outcome = _norm_outcome(data.get("outcome", data.get("decision")))
        decided_at = _iso(data.get("decided_at") or data.get("created_at"))
        decision_id = str(
            data.get("policy_decision_id") or data.get("decision_id")
            or uuid.uuid4().hex)
        row = {
            "decision_id": decision_id,
            "source": source,
            "outcome": outcome,
            "reason": str(data.get("reason") or "")[:2000],
            "data_category": _opt_str(data.get("data_category")),
            "actor_id": _opt_str(data.get("actor_id")),
            "workspace_id": _opt_str(data.get("workspace_id")),
            "tenant_id": _opt_str(tenant_id or data.get("tenant_id")),
            "provider_names": dumps(data.get("provider_names") or []),
            "rules_evaluated": dumps(data.get("rules_evaluated") or []),
            "tool_id": None,
            "scope": None,
            "required_approval": 0,
            "payload_hash": _opt_str(data.get("payload_hash")),
            "decided_at": decided_at,
            "created_at": utcnow_iso(),
        }
        self._insert(row)
        return self.get(decision_id) or row

    def record_tool(self, decision: Any, *, actor_id: str | None = None,
                    workspace_id: str | None = None,
                    tenant_id: str | None = None,
                    payload_hash: str | None = None,
                    source: str = SOURCE_AGENT_TOOL) -> dict[str, Any]:
        """Persist an agent tool ``PolicyDecision``.

        Accepts ``agents.policy.PolicyDecision`` (``allowed``/``reason``/
        ``tool_id``/``scope``/``required_approval``) or a mapping with the
        same keys. ``payload_hash`` may be supplied explicitly or via
        ``agents.policy.payload_hash(payload)`` computed by the caller —
        the raw payload is never stored.
        """
        data = _as_mapping(decision)
        allowed = data.get("allowed")
        if allowed is None:
            outcome = _norm_outcome(data.get("outcome"))
        else:
            outcome = _OUTCOME_ALLOW if bool(allowed) else _OUTCOME_DENY
        decision_id = str(
            data.get("decision_id") or data.get("policy_decision_id")
            or uuid.uuid4().hex)
        row = {
            "decision_id": decision_id,
            "source": source,
            "outcome": outcome,
            "reason": str(data.get("reason") or "")[:2000],
            "data_category": _opt_str(data.get("data_category")),
            "actor_id": _opt_str(actor_id if actor_id is not None
                                 else data.get("actor_id")),
            "workspace_id": _opt_str(workspace_id if workspace_id is not None
                                     else data.get("workspace_id")),
            "tenant_id": _opt_str(tenant_id or data.get("tenant_id")),
            "provider_names": dumps(data.get("provider_names") or []),
            "rules_evaluated": dumps(data.get("rules_evaluated") or []),
            "tool_id": _opt_str(data.get("tool_id")),
            "scope": _opt_str(data.get("scope")),
            "required_approval": 1 if data.get("required_approval") else 0,
            "payload_hash": _opt_str(
                payload_hash if payload_hash is not None
                else data.get("payload_hash")),
            "decided_at": _iso(data.get("decided_at") or data.get("created_at")),
            "created_at": utcnow_iso(),
        }
        self._insert(row)
        return self.get(decision_id) or row

    def record_custom(self, data: Mapping[str, Any], *,
                      source: str = SOURCE_CUSTOM) -> dict[str, Any]:
        """Generic recorder for ad-hoc governance decisions."""
        outcome = _norm_outcome(data.get("outcome"))
        decision_id = str(data.get("decision_id") or uuid.uuid4().hex)
        row = {
            "decision_id": decision_id,
            "source": str(data.get("source") or source),
            "outcome": outcome,
            "reason": str(data.get("reason") or "")[:2000],
            "data_category": _opt_str(data.get("data_category")),
            "actor_id": _opt_str(data.get("actor_id")),
            "workspace_id": _opt_str(data.get("workspace_id")),
            "tenant_id": _opt_str(data.get("tenant_id")),
            "provider_names": dumps(data.get("provider_names") or []),
            "rules_evaluated": dumps(data.get("rules_evaluated") or []),
            "tool_id": _opt_str(data.get("tool_id")),
            "scope": _opt_str(data.get("scope")),
            "required_approval": 1 if data.get("required_approval") else 0,
            "payload_hash": _opt_str(data.get("payload_hash")),
            "decided_at": _iso(data.get("decided_at") or data.get("created_at")),
            "created_at": utcnow_iso(),
        }
        self._insert(row)
        return self.get(decision_id) or row

    def _insert(self, row: Mapping[str, Any]) -> None:
        cols = tuple(row.keys())
        sql = (
            f"INSERT OR REPLACE INTO v4_policy_decisions({','.join(cols)}) "  # noqa: S608
            f"VALUES ({','.join('?' * len(cols))})")
        with self._db.tx() as conn:
            conn.execute(sql, [row[k] for k in cols])

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    def get(self, decision_id: str) -> dict[str, Any] | None:
        """Fetch one decision by id (``PolicyDecisionStore`` protocol)."""
        with self._db.tx() as conn:
            if not table_exists(conn, "v4_policy_decisions"):
                return None
            row = conn.execute(
                "SELECT * FROM v4_policy_decisions WHERE decision_id=?",
                (str(decision_id),)).fetchone()
        return self._decode(row) if row else None

    def query(self, *, source: str | None = None,
              outcome: str | None = None,
              actor_id: str | None = None,
              workspace_id: str | None = None,
              tenant_id: str | None = None,
              tool_id: str | None = None,
              provider: str | None = None,
              since: Any = None, until: Any = None,
              limit: int = 200) -> list[dict[str, Any]]:
        """Filter decisions by source/outcome/actor/workspace/tool/provider/time."""
        where, args = [], []
        if source:
            where.append("source=?")
            args.append(str(source))
        if outcome:
            where.append("outcome=?")
            args.append(str(outcome).lower())
        if actor_id:
            where.append("actor_id=?")
            args.append(str(actor_id))
        if workspace_id:
            where.append("workspace_id=?")
            args.append(str(workspace_id))
        if tenant_id:
            where.append("tenant_id=?")
            args.append(str(tenant_id))
        if tool_id:
            where.append("tool_id=?")
            args.append(str(tool_id))
        if provider:
            where.append("provider_names LIKE ?")
            args.append(f'%"{provider}"%')
        since_iso = normalize_since(since)
        if since_iso:
            where.append("decided_at >= ?")
            args.append(since_iso)
        until_iso = normalize_since(until)
        if until_iso:
            where.append("decided_at <= ?")
            args.append(until_iso)

        sql = "SELECT * FROM v4_policy_decisions"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608 - fixed fragments
        sql += " ORDER BY decided_at DESC, rowid DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._db.tx() as conn:
            if not table_exists(conn, "v4_policy_decisions"):
                return []
            rows = conn.execute(sql, args).fetchall()
        return [self._decode(r) for r in rows]

    def count(self, *, outcome: str | None = None,
              source: str | None = None,
              since: Any = None) -> int:
        where, args = [], []
        if outcome:
            where.append("outcome=?")
            args.append(str(outcome).lower())
        if source:
            where.append("source=?")
            args.append(str(source))
        since_iso = normalize_since(since)
        if since_iso:
            where.append("decided_at >= ?")
            args.append(since_iso)
        sql = "SELECT COUNT(*) FROM v4_policy_decisions"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608
        with self._db.tx() as conn:
            if not table_exists(conn, "v4_policy_decisions"):
                return 0
            return int(conn.execute(sql, args).fetchone()[0])

    def outcome_counts(self, *, since: Any = None) -> dict[str, int]:
        rows = self.query(since=since, limit=1000)
        counts: dict[str, int] = {}
        for r in rows:
            key = f"{r.get('source', '?')}:{r.get('outcome', '?')}"
            counts[key] = counts.get(key, 0) + 1
        return counts

    # ------------------------------------------------------------------
    @staticmethod
    def _decode(row: Any) -> dict[str, Any]:
        d = dict(row)
        for key in ("provider_names", "rules_evaluated"):
            d[key] = loads(d.get(key), [])
        d["required_approval"] = bool(d.get("required_approval"))
        d["allowed"] = d.get("outcome") == _OUTCOME_ALLOW
        return d

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> "PolicyDecisionLog":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _as_mapping(value: Any) -> dict[str, Any]:
    """Best-effort conversion of pydantic/dataclass/namespace -> dict."""
    if isinstance(value, Mapping):
        return dict(value)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except TypeError:
            return dump()
    if hasattr(value, "dict") and callable(getattr(value, "dict")):
        try:
            return value.dict()
        except Exception:  # noqa: BLE001
            pass
    if hasattr(value, "__dataclass_fields__"):
        import dataclasses
        return dataclasses.asdict(value)
    if hasattr(value, "_asdict"):
        return dict(value._asdict())
    if hasattr(value, "__dict__"):
        return {k: v for k, v in vars(value).items() if not k.startswith("_")}
    raise GovernanceError(f"cannot interpret decision of type {type(value).__name__}")


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _norm_outcome(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in {_OUTCOME_ALLOW, "allowed", "permit", "granted", "true", "1"}:
        return _OUTCOME_ALLOW
    if text in {_OUTCOME_DENY, "denied", "deny", "block", "blocked", "false", "0"}:
        return _OUTCOME_DENY
    # Enum instances (owis PolicyOutcome) stringify as 'PolicyOutcome.ALLOW'
    # in some paths — check the .value attribute first via str() of value.
    val = getattr(value, "value", None)
    if val is not None:
        return _norm_outcome(val)
    return _OUTCOME_DENY


__all__ = [
    "PolicyDecisionLog",
    "SOURCE_OWIS",
    "SOURCE_AGENT_TOOL",
    "SOURCE_CUSTOM",
]
