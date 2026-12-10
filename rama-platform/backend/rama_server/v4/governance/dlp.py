"""Data-loss-prevention scanning for outbound v4 payloads.

Scans text/payloads for secrets and PII patterns before they leave the
platform — the controls required by
``master_v4/11_SECURITY_PRIVACY_GOVERNANCE`` ("Secret exfiltration — secret
isolation; redaction") and ``additional_resources/04_SECURITY_AND_PRIVACY``
("Redact secrets and irrelevant personal data before model calls where
feasible"; "log and telemetry redaction").

Detection rules cover credential material (private keys, bearer tokens, API
key assignments, AWS access keys, JWTs), financial/identity PII (card
numbers, SSNs) and contact PII (emails, phone numbers). Findings are
persisted to ``v4_dlp_findings`` in the governance DB — *metadata only*
(rule name, severity, span hash, masked preview); raw secret values are
never stored or logged.

Integration points (documented contract — wire at these boundaries)
---------------------------------------------------------------------
1. **Provider search queries** — ``owis.orchestrator`` /
   ``providers.registry``: call :meth:`DataLossPrevention.check_outbound`
   with ``context="provider_search"`` on the query text *before* the
   provider HTTP call. ``action="block"`` → deny via WebPolicy;
   ``"redact"`` → send the redacted text.
2. **Exports** — ``sydney.workspace.export`` / artifact writers: scan the
   export payload with ``context="export"``; restricted findings should
   block or force redaction (see PRIVACY_DATA_CLASSIFICATION export rules).
3. **Logs/telemetry** — ``observability`` record path and
   ``activity_log.detail``/``meta`` writes: use :meth:`scan_log_fields` to
   redact secret-shaped values before persistence.
4. **Model prompts** — generation pipeline request assembly: scan prompt
   text with ``context="model_prompt"``.

Default policy: ``secret``-severity findings block in ``provider_search`` /
``model_prompt`` contexts and redact elsewhere; ``pii`` findings redact.
Policies are per-context and overridable via :class:`DlpPolicy`.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping

from ._common import (
    _GovDB,
    dumps,
    loads,
    utcnow_iso,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_dlp_findings (
    finding_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    context TEXT NOT NULL,
    actor_id TEXT,
    workspace_id TEXT,
    tenant_id TEXT,
    payload_hash TEXT,
    action_taken TEXT NOT NULL,
    finding_count INTEGER NOT NULL DEFAULT 0,
    findings_json TEXT NOT NULL DEFAULT '[]',
    blocked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_v4_dlp_findings_ctx
    ON v4_dlp_findings(context, created_at);
CREATE INDEX IF NOT EXISTS idx_v4_dlp_findings_actor
    ON v4_dlp_findings(actor_id, created_at);
"""

SEVERITY_SECRET = "secret"
SEVERITY_PII = "pii"
SEVERITY_INTERNAL = "internal"

ACTION_ALLOW = "allow"
ACTION_REDACT = "redact"
ACTION_BLOCK = "block"

#: Built-in rule catalogue: (rule_name, severity, compiled regex).
#: Regexes use a single capture group for the sensitive span when possible.
DLP_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    # --- secrets ---------------------------------------------------------
    ("private_key", SEVERITY_SECRET, re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[A-Za-z0-9+/=\s]+?"
        r"-----END [A-Z ]*PRIVATE KEY-----")),
    ("bearer_token", SEVERITY_SECRET, re.compile(
        r"(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}")),
    ("api_key_assignment", SEVERITY_SECRET, re.compile(
        r"(?i)\b(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|"
        r"secret|password|passwd|pwd|client[_-]?secret)\b"
        r"\s*[:=]\s*['\"]?[^\s'\"]{4,}")),
    ("aws_access_key", SEVERITY_SECRET, re.compile(
        r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")),
    ("github_token", SEVERITY_SECRET, re.compile(
        r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{16,}\b")),
    ("jwt", SEVERITY_SECRET, re.compile(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")),
    ("slack_token", SEVERITY_SECRET, re.compile(
        r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("connection_string", SEVERITY_SECRET, re.compile(
        r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://"
        r"[^\s'\"]+")),
    # --- PII -------------------------------------------------------------
    ("credit_card", SEVERITY_PII, re.compile(
        r"\b(?:\d[ -]?){13,19}\b")),
    ("ssn", SEVERITY_PII, re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("email", SEVERITY_PII, re.compile(
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", SEVERITY_PII, re.compile(
        r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)")),
    ("ip_address", SEVERITY_INTERNAL, re.compile(
        r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}"
        r"(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")),
)

_RULES_BY_NAME = {name: (sev, rx) for name, sev, rx in DLP_RULES}

#: Contexts the integration points use; each maps to a default action per
#: severity. ``None`` severity entry means "allow".
DEFAULT_CONTEXT_ACTIONS: dict[str, dict[str, str]] = {
    "provider_search": {SEVERITY_SECRET: ACTION_BLOCK,
                        SEVERITY_PII: ACTION_REDACT,
                        SEVERITY_INTERNAL: ACTION_REDACT},
    "model_prompt": {SEVERITY_SECRET: ACTION_BLOCK,
                     SEVERITY_PII: ACTION_REDACT,
                     SEVERITY_INTERNAL: ACTION_ALLOW},
    "export": {SEVERITY_SECRET: ACTION_BLOCK,
               SEVERITY_PII: ACTION_REDACT,
               SEVERITY_INTERNAL: ACTION_REDACT},
    "logs": {SEVERITY_SECRET: ACTION_REDACT,
             SEVERITY_PII: ACTION_REDACT,
             SEVERITY_INTERNAL: ACTION_ALLOW},
    "generic": {SEVERITY_SECRET: ACTION_REDACT,
                SEVERITY_PII: ACTION_REDACT,
                SEVERITY_INTERNAL: ACTION_ALLOW},
}

REDACTED = "[dlp-redacted]"


@dataclass(frozen=True)
class DlpFinding:
    """One pattern hit. ``preview`` is masked — never the raw secret."""
    rule: str
    severity: str
    start: int
    end: int
    preview: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "severity": self.severity,
                "start": self.start, "end": self.end,
                "preview": self.preview}


@dataclass(frozen=True)
class DlpPolicy:
    """Per-context action overrides.

    ``actions`` maps ``context -> {severity -> action}``; missing entries
    fall back to :data:`DEFAULT_CONTEXT_ACTIONS`. ``persist=False`` skips
    writing findings to the governance DB (still returns the decision).
    """
    actions: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    persist: bool = True

    def action_for(self, context: str, severity: str) -> str:
        table = self.actions.get(context) or DEFAULT_CONTEXT_ACTIONS.get(
            context) or DEFAULT_CONTEXT_ACTIONS["generic"]
        return table.get(severity, ACTION_ALLOW)


@dataclass(frozen=True)
class DlpDecision:
    """Result of scanning an outbound payload."""
    action: str                       # allow | redact | block
    findings: tuple[DlpFinding, ...]
    redacted_text: str | None = None  # populated when action == 'redact'
    contexts: tuple[str, ...] = ()

    @property
    def blocked(self) -> bool:
        return self.action == ACTION_BLOCK

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "blocked": self.blocked,
            "finding_count": len(self.findings),
            "findings": [f.as_dict() for f in self.findings],
            "contexts": list(self.contexts),
        }


class DataLossPrevention:
    """Scanner + policy gate for outbound payloads.

    Parameters
    ----------
    db_path:
        Governance sqlite file for ``v4_dlp_findings``. Pass ``None`` to run
        stateless (no persistence).
    policy:
        Optional :class:`DlpPolicy` overriding per-context actions.
    extra_rules:
        Additional ``(name, severity, regex)`` rules appended to the builtins.
    """

    def __init__(self, db_path: str | Path | None = None,
                 policy: DlpPolicy | None = None,
                 extra_rules: Iterable[tuple[str, str, re.Pattern[str]]] = ()):
        self.policy = policy or DlpPolicy()
        self.rules = list(DLP_RULES) + [
            (n, s, rx) for n, s, rx in extra_rules
            if n not in _RULES_BY_NAME]
        self._db = _GovDB(db_path) if db_path else None
        if self._db is not None:
            with self._db.tx() as conn:
                conn.executescript(_SCHEMA)

    # ------------------------------------------------------------------
    # scanning
    # ------------------------------------------------------------------
    def scan_text(self, text: str,
                  rules: Iterable[str] | None = None) -> list[DlpFinding]:
        """Scan a single string; returns findings with masked previews."""
        if not text:
            return []
        wanted = set(rules) if rules else None
        findings: list[DlpFinding] = []
        for name, severity, rx in self.rules:
            if wanted is not None and name not in wanted:
                continue
            for m in rx.finditer(text):
                span = m.group(0)
                findings.append(DlpFinding(
                    rule=name, severity=severity,
                    start=m.start(), end=m.end(),
                    preview=_mask(span)))
        return findings

    def scan_payload(self, payload: Any,
                     rules: Iterable[str] | None = None) -> list[DlpFinding]:
        """Recursively scan all string values in a payload (dict/list/str)."""
        findings: list[DlpFinding] = []
        self._scan_node(payload, findings, rules)
        return findings

    def _scan_node(self, node: Any, findings: list[DlpFinding],
                   rules: Iterable[str] | None) -> None:
        if isinstance(node, str):
            findings.extend(self.scan_text(node, rules=rules))
        elif isinstance(node, Mapping):
            for key, value in node.items():
                # scan keys too — secrets sometimes hide in field names is
                # rare, but values are the real risk; scan both cheaply.
                if isinstance(key, str):
                    findings.extend(self.scan_text(key, rules=rules))
                self._scan_node(value, findings, rules)
        elif isinstance(node, (list, tuple)):
            for item in node:
                self._scan_node(item, findings, rules)

    # ------------------------------------------------------------------
    # policy gate
    # ------------------------------------------------------------------
    def check_outbound(self, payload: Any, *, context: str,
                       actor_id: str | None = None,
                       workspace_id: str | None = None,
                       tenant_id: str | None = None,
                       persist: bool | None = None) -> DlpDecision:
        """Scan ``payload`` and decide allow/redact/block for ``context``.

        For string payloads a ``redact`` decision returns the masked text in
        ``redacted_text``; for structured payloads use
        :meth:`redact_payload` to produce the safe copy. Findings are
        persisted (metadata only) unless ``persist=False`` or the service
        was built without a db path.
        """
        findings = self.scan_payload(payload)
        worst = ACTION_ALLOW
        order = {ACTION_ALLOW: 0, ACTION_REDACT: 1, ACTION_BLOCK: 2}
        for f in findings:
            action = self.policy.action_for(context, f.severity)
            if order.get(action, 0) > order.get(worst, 0):
                worst = action
        redacted = None
        if worst == ACTION_REDACT and isinstance(payload, str):
            redacted = self.redact_text(payload)
        decision = DlpDecision(
            action=worst, findings=tuple(findings),
            redacted_text=redacted, contexts=(context,))
        should_persist = self.policy.persist if persist is None else persist
        if should_persist and self._db is not None and findings:
            self._record(context=context, actor_id=actor_id,
                         workspace_id=workspace_id, tenant_id=tenant_id,
                         payload=payload, decision=decision)
        return decision

    def redact_text(self, text: str) -> str:
        """Return ``text`` with every detected span replaced by a marker."""
        if not text:
            return text
        # Collect spans, sort desc by start so replacements don't shift.
        spans = sorted(
            ((f.start, f.end) for f in self.scan_text(text)),
            key=lambda s: s[0], reverse=True)
        out = text
        for start, end in spans:
            out = out[:start] + REDACTED + out[end:]
        return out

    def redact_payload(self, payload: Any) -> Any:
        """Deep-redact a structured payload (strings masked in place)."""
        if isinstance(payload, str):
            return self.redact_text(payload)
        if isinstance(payload, Mapping):
            return {k: self.redact_payload(v) for k, v in payload.items()}
        if isinstance(payload, (list, tuple)):
            return [self.redact_payload(v) for v in payload]
        return payload

    # ------------------------------------------------------------------
    # log helper
    # ------------------------------------------------------------------
    def scan_log_fields(self, fields: Mapping[str, Any],
                        *, context: str = "logs") -> dict[str, Any]:
        """Redact secret/PII values from a log record dict.

        Integration point for ``activity_log.detail``/``meta`` and
        observability extra fields: returns a copy with offending string
        values masked. Non-string values pass through.
        """
        clean: dict[str, Any] = {}
        for key, value in fields.items():
            if isinstance(value, str):
                findings = self.scan_text(value)
                blocking = [f for f in findings
                            if self.policy.action_for(context, f.severity)
                            in (ACTION_REDACT, ACTION_BLOCK)]
                clean[key] = (self.redact_text(value)
                              if blocking else value)
            elif isinstance(value, Mapping):
                clean[key] = self.scan_log_fields(value, context=context)
            elif isinstance(value, (list, tuple)):
                clean[key] = [
                    self.scan_log_fields({"v": v}, context=context)["v"]
                    if isinstance(v, (Mapping, str)) else v
                    for v in value]
            else:
                clean[key] = value
        return clean

    # ------------------------------------------------------------------
    # persistence + reads
    # ------------------------------------------------------------------
    def _record(self, *, context: str, actor_id: str | None,
                workspace_id: str | None, tenant_id: str | None,
                payload: Any, decision: DlpDecision) -> None:
        payload_hash = hashlib.sha256(
            dumps(_safe_for_hash(payload)).encode("utf-8")).hexdigest()
        finding_dicts = [f.as_dict() for f in decision.findings]
        # dedupe by (rule,start) — nested payload scans may repeat spans
        seen = set()
        unique = []
        for f in finding_dicts:
            key = (f["rule"], f["start"])
            if key not in seen:
                seen.add(key)
                unique.append(f)
        with self._db.tx() as conn:  # type: ignore[union-attr]
            conn.execute(
                "INSERT INTO v4_dlp_findings("
                "finding_id, created_at, context, actor_id, workspace_id,"
                " tenant_id, payload_hash, action_taken, finding_count,"
                " findings_json, blocked) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, utcnow_iso(), context,
                 actor_id, workspace_id, tenant_id, payload_hash,
                 decision.action, len(unique), dumps(unique),
                 1 if decision.blocked else 0))

    def findings(self, *, context: str | None = None,
                 actor_id: str | None = None,
                 blocked_only: bool = False,
                 since: Any = None, limit: int = 200) -> list[dict[str, Any]]:
        """Query persisted findings (metadata only, newest first)."""
        if self._db is None:
            return []
        from ._common import normalize_since
        where, args = [], []
        if context:
            where.append("context=?")
            args.append(str(context))
        if actor_id:
            where.append("actor_id=?")
            args.append(str(actor_id))
        if blocked_only:
            where.append("blocked=1")
        since_iso = normalize_since(since)
        if since_iso:
            where.append("created_at >= ?")
            args.append(since_iso)
        sql = "SELECT * FROM v4_dlp_findings"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608
        sql += " ORDER BY created_at DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._db.tx() as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["findings"] = loads(d.pop("findings_json", None), [])
            d["blocked"] = bool(d.get("blocked"))
            out.append(d)
        return out

    def stats(self, *, since: Any = None) -> dict[str, Any]:
        """Aggregate counts by context/action for admin dashboards."""
        rows = self.findings(since=since, limit=1000)
        by_context: dict[str, int] = {}
        by_action: dict[str, int] = {}
        blocked = 0
        for r in rows:
            by_context[r["context"]] = by_context.get(r["context"], 0) + 1
            by_action[r["action_taken"]] = \
                by_action.get(r["action_taken"], 0) + 1
            blocked += int(r.get("blocked", False))
        return {"total": len(rows), "blocked": blocked,
                "by_context": by_context, "by_action": by_action}

    def close(self) -> None:
        if self._db is not None:
            self._db.close()

    def __enter__(self) -> DataLossPrevention:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _mask(span: str) -> str:
    """Masked preview: keep a few leading chars, never the secret body."""
    span = str(span)
    if len(span) <= 8:
        return "*" * len(span)
    return span[:4] + "…" + "*" * min(8, len(span) - 4)


def _safe_for_hash(payload: Any) -> Any:
    """Canonical-ish structure for hashing (strings hashed raw is fine —
    the hash is one-way and never exposes content)."""
    return payload


__all__ = [
    "DataLossPrevention",
    "DlpPolicy",
    "DlpDecision",
    "DlpFinding",
    "DLP_RULES",
    "DEFAULT_CONTEXT_ACTIONS",
    "ACTION_ALLOW",
    "ACTION_REDACT",
    "ACTION_BLOCK",
    "SEVERITY_SECRET",
    "SEVERITY_PII",
    "SEVERITY_INTERNAL",
]
