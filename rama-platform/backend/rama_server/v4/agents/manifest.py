"""AgentManifest — load, validate, lifecycle, persistence for v4 agents.

Merges the scaffold contract (``13_IMPLEMENTATION_SCAFFOLDS/contracts.py``
``AgentManifest``) with the manifest template
(``14_TEMPLATES/AGENT_MANIFEST_TEMPLATE.yaml``) and the lifecycle from
``07_INTELLIGENCE_AND_AGENTS/AGENT_FRAMEWORK.md``:

    draft -> validated -> sandbox_tested -> reviewed -> enabled
          -> monitored -> deprecated

Storage: ``v4_agent_manifests`` sqlite table via :class:`AgentManifestStore`.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ... import dbutil
from ._contracts import utcnow
from .policy import ToolGrant

LIFECYCLE_STATES: tuple[str, ...] = (
    "draft", "validated", "sandbox_tested", "reviewed",
    "enabled", "monitored", "deprecated",
)

# States from which a run may execute (runtime also gates on autonomy level).
RUNNABLE_STATES = frozenset({"enabled", "monitored"})
SANDBOX_RUNNABLE_STATES = frozenset({"sandbox_tested"})

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
                        r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_agent_manifests (
    agent_id TEXT NOT NULL,
    version TEXT NOT NULL,
    state TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, version)
);
CREATE INDEX IF NOT EXISTS idx_v4_agent_manifests_state
    ON v4_agent_manifests(state);
"""


class AgentStateError(ValueError):
    """Raised on invalid lifecycle transitions or runs against bad states."""


def _utcnow_iso() -> str:
    return utcnow().isoformat()


def _as_tuple(value: Any) -> tuple:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(value)


def _as_dict(value: Any) -> dict:
    return dict(value) if isinstance(value, dict) else {}


def _require_jsonable(name: str, value: Any) -> None:
    try:
        json.dumps(value, default=str)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be JSON-serializable: {exc}") from exc


@dataclass
class AgentManifest:
    """Versioned, bounded agent capability definition.

    Field names accept both the scaffold contract names
    (``allowed_tools``/``allowed_scopes``/``requires_approval_for``) and the
    manifest template names (``tools``/``data_scopes``/``approval_required_for``).
    """
    agent_id: str
    version: str
    purpose: str
    name: str = ""
    owner: str = ""
    maintainer: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    model_policy: dict[str, Any] = field(default_factory=dict)
    tools: tuple[ToolGrant, ...] = ()
    allowed_tools: tuple[str, ...] = ()
    data_scopes: tuple[str, ...] = ()
    allowed_scopes: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    autonomy_level: int = 1
    approvals: dict[str, Any] = field(default_factory=dict)
    requires_approval_for: tuple[str, ...] = ()
    approval_required_for: tuple[str, ...] = ()
    budgets: dict[str, Any] = field(default_factory=dict)
    max_runtime_seconds: int = 120
    max_tokens: int = 12000
    max_tool_calls: int = 8
    max_steps: int = 16
    max_retries: int = 1
    eval: dict[str, Any] = field(default_factory=dict)
    evaluation: dict[str, Any] = field(default_factory=dict)
    known_limitations: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    changelog: tuple[str, ...] = ()
    rollback_version: str | None = None
    state: str = "draft"
    created_at: str = ""
    updated_at: str = ""

    # -- construction ---------------------------------------------------------
    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentManifest":
        if not isinstance(raw, dict):
            raise ValueError("manifest must be a mapping")
        budgets = _as_dict(raw.get("budgets") or raw.get("limits") or {})
        tools_raw = raw.get("tools") or raw.get("allowed_tools") or ()
        grants: list[ToolGrant] = []
        allowed_names: list[str] = []
        for t in _as_tuple(tools_raw):
            if isinstance(t, ToolGrant):
                grants.append(t)
                allowed_names.append(t.tool_id)
            elif isinstance(t, str):
                allowed_names.append(t)
                grants.append(ToolGrant(tool_id=t))
            elif isinstance(t, dict):
                g = ToolGrant.from_dict(t)
                grants.append(g)
                allowed_names.append(g.tool_id)
            else:
                raise ValueError(f"unsupported tool entry: {t!r}")
        approvals = _as_dict(raw.get("approvals"))
        approval_required = _as_tuple(
            raw.get("approval_required_for")
            or raw.get("requires_approval_for")
            or approvals.get("required_for")
            or ()
        )
        m = cls(
            agent_id=str(raw.get("agent_id") or raw.get("id") or ""),
            version=str(raw.get("version") or ""),
            purpose=str(raw.get("purpose") or ""),
            name=str(raw.get("name") or ""),
            owner=str(raw.get("owner") or ""),
            maintainer=str(raw.get("maintainer") or ""),
            input_schema=_as_dict(raw.get("input_schema")),
            output_schema=_as_dict(raw.get("output_schema")),
            model_policy=_as_dict(raw.get("model_policy")),
            tools=tuple(grants),
            allowed_tools=tuple(allowed_names),
            data_scopes=_as_tuple(raw.get("data_scopes") or raw.get("allowed_scopes") or ()),
            allowed_scopes=_as_tuple(raw.get("allowed_scopes") or raw.get("data_scopes") or ()),
            permissions=_as_tuple(raw.get("permissions") or ()),
            autonomy_level=int(raw.get("autonomy_level", raw.get("autonomy", 1))),
            approvals=approvals,
            requires_approval_for=approval_required,
            approval_required_for=approval_required,
            budgets=budgets,
            max_runtime_seconds=int(budgets.get("max_runtime_seconds",
                                                 raw.get("max_runtime_seconds", 120))),
            max_tokens=int(budgets.get("max_tokens", raw.get("max_tokens", 12000))),
            max_tool_calls=int(budgets.get("max_tool_calls",
                                           raw.get("max_tool_calls", 8))),
            max_steps=int(budgets.get("max_steps", raw.get("max_steps", 16))),
            max_retries=int(budgets.get("max_retries", raw.get("max_retries", 1))),
            eval=_as_dict(raw.get("eval") or raw.get("evaluation")),
            evaluation=_as_dict(raw.get("evaluation") or raw.get("eval")),
            known_limitations=_as_tuple(raw.get("known_limitations")
                                        or raw.get("limitations") or ()),
            limitations=_as_tuple(raw.get("limitations") or raw.get("known_limitations") or ()),
            changelog=_as_tuple(raw.get("changelog") or ()),
            rollback_version=(str(raw["rollback_version"])
                              if raw.get("rollback_version") is not None else None),
            state=str(raw.get("state") or raw.get("lifecycle_state") or "draft"),
            created_at=str(raw.get("created_at") or ""),
            updated_at=str(raw.get("updated_at") or ""),
        )
        m.validate()
        return m

    @classmethod
    def from_yaml(cls, text: str) -> "AgentManifest":
        try:
            import yaml  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise ValueError("PyYAML is required to load YAML manifests") from exc
        return cls.from_dict(yaml.safe_load(text) or {})

    @classmethod
    def from_json(cls, text: str) -> "AgentManifest":
        return cls.from_dict(json.loads(text))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["tools"] = [
            {"tool_id": g.tool_id, "scopes": sorted(g.scopes),
             "side_effecting": g.side_effecting,
             "requires_approval": g.requires_approval}
            for g in self.tools
        ]
        d["tools"].extend(t for t in self.allowed_tools
                          if t not in {g.tool_id for g in self.tools})
        for k in ("tools",):
            d[k] = list(d[k])
        for k in ("data_scopes", "allowed_scopes", "permissions",
                  "requires_approval_for", "approval_required_for",
                  "known_limitations", "limitations", "changelog"):
            d[k] = list(d[k])
        return d

    # -- validation -----------------------------------------------------------
    def validate(self) -> None:
        """Structural + limit validation (scaffold ``validate_limits`` superset)."""
        if not self.agent_id or not self.version or not self.purpose:
            raise ValueError("agent identity, version and purpose are required")
        if not _SEMVER_RE.match(self.version):
            raise ValueError(f"version must be semantic (x.y.z), got {self.version!r}")
        if self.state not in LIFECYCLE_STATES:
            raise ValueError(f"unknown lifecycle state {self.state!r}")
        if not 1 <= self.max_runtime_seconds <= 3600:
            raise ValueError("runtime must be between 1 and 3600 seconds")
        if not 1 <= self.max_tokens <= 10_000_000:
            raise ValueError("token budget must be between 1 and 10,000,000")
        if not 0 <= self.max_tool_calls <= 100:
            raise ValueError("tool-call budget must be between 0 and 100")
        if not 0 <= self.max_steps <= 1000:
            raise ValueError("step budget out of range")
        if self.autonomy_level not in range(5):
            raise ValueError("autonomy level must be L0-L4")
        _require_jsonable("input_schema", self.input_schema)
        _require_jsonable("output_schema", self.output_schema)
        # grants referenced in requires_approval_for must exist as tools
        known = {g.tool_id for g in self.tools} | set(self.allowed_tools)
        for t in self.requires_approval_for:
            if t not in known:
                raise ValueError(f"approval-required tool {t!r} is not in tools")

    # -- lifecycle ------------------------------------------------------------
    def transition(self, target: str) -> "AgentManifest":
        """Move forward through the lifecycle. ``deprecated`` is terminal."""
        if target not in LIFECYCLE_STATES:
            raise AgentStateError(f"unknown state {target!r}")
        cur = LIFECYCLE_STATES.index(self.state)
        tgt = LIFECYCLE_STATES.index(target)
        if self.state == "deprecated":
            raise AgentStateError("deprecated manifests cannot transition")
        if target == "deprecated":
            if self.state == "draft":
                raise AgentStateError("draft manifests cannot be deprecated directly")
        elif tgt <= cur:
            raise AgentStateError(
                f"cannot transition {self.state} -> {target} (forward only)")
        self.state = target
        self.updated_at = _utcnow_iso()
        return self

    def mark(self, state: str) -> "AgentManifest":
        """Alias for :meth:`transition` matching lifecycle verb naming."""
        return self.transition(state)

    # -- grants ---------------------------------------------------------------
    def grants(self) -> tuple[ToolGrant, ...]:
        """Effective tool grants (explicit grants + bare allowed_tools names)."""
        by_id = {g.tool_id: g for g in self.tools}
        for name in self.allowed_tools:
            by_id.setdefault(name, ToolGrant(tool_id=name))
        # requires_approval_for elevates matching grants
        out = []
        for gid, g in by_id.items():
            if gid in self.requires_approval_for and not g.requires_approval:
                g = ToolGrant(g.tool_id, g.scopes, g.side_effecting, True)
            out.append(g)
        return tuple(out)

    @property
    def effective_scopes(self) -> tuple[str, ...]:
        return self.data_scopes or self.allowed_scopes


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

class AgentManifestStore:
    """SQLite store for manifests (``v4_agent_manifests`` table)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as c:
            c.executescript(_SCHEMA)
            dbutil.stamp_schema_version(c, "v4.agents.manifest", 1)
            c.commit()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = dbutil.connect(self.path, timeout=10, wal=True,
                              row_factory=sqlite3.Row)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, manifest: AgentManifest) -> AgentManifest:
        manifest.validate()
        now = _utcnow_iso()
        manifest.updated_at = now or manifest.updated_at
        if not manifest.created_at:
            manifest.created_at = now
        payload = json.dumps(manifest.to_dict(), sort_keys=True, default=str)
        with self._lock, self._connect() as c:
            c.execute(
                """INSERT INTO v4_agent_manifests
                   (agent_id, version, state, manifest_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(agent_id, version) DO UPDATE SET
                     state=excluded.state,
                     manifest_json=excluded.manifest_json,
                     updated_at=excluded.updated_at""",
                (manifest.agent_id, manifest.version, manifest.state,
                 payload, manifest.created_at, manifest.updated_at),
            )
        return manifest

    def get(self, agent_id: str, version: str | None = None) -> AgentManifest | None:
        with self._lock, self._connect() as c:
            if version:
                row = c.execute(
                    "SELECT manifest_json FROM v4_agent_manifests "
                    "WHERE agent_id=? AND version=?", (agent_id, version)).fetchone()
            else:
                row = c.execute(
                    "SELECT manifest_json FROM v4_agent_manifests "
                    "WHERE agent_id=? ORDER BY created_at DESC, version DESC LIMIT 1",
                    (agent_id,)).fetchone()
        if row is None:
            return None
        return AgentManifest.from_dict(json.loads(row["manifest_json"]))

    def list(self, state: str | None = None) -> list[AgentManifest]:
        q = "SELECT manifest_json FROM v4_agent_manifests"
        args: tuple = ()
        if state:
            q += " WHERE state=?"
            args = (state,)
        q += " ORDER BY agent_id, version"
        with self._lock, self._connect() as c:
            rows = c.execute(q, args).fetchall()
        return [AgentManifest.from_dict(json.loads(r["manifest_json"])) for r in rows]

    def transition(self, agent_id: str, version: str, target: str) -> AgentManifest:
        m = self.get(agent_id, version)
        if m is None:
            raise KeyError(f"no manifest {agent_id}@{version}")
        m.transition(target)
        return self.save(m)


def load_manifest(source: str | Path | dict[str, Any] | AgentManifest) -> AgentManifest:
    """Load a manifest from a dict, YAML/JSON file path, or YAML/JSON string."""
    if isinstance(source, AgentManifest):
        source.validate()
        return source
    if isinstance(source, dict):
        return AgentManifest.from_dict(source)
    text = Path(source).read_text() if isinstance(source, (str, Path)) and Path(str(source)).is_file() else str(source)
    stripped = text.lstrip()
    if stripped.startswith("{"):
        return AgentManifest.from_json(text)
    return AgentManifest.from_yaml(text)
