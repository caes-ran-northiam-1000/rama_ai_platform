"""SQLite store for platform features added on top of the legacy account store.

Kept in a separate file (``data/platform.sqlite3``) so the legacy
``users/accounts.sqlite3`` schema stays untouched and backward compatible.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from collections.abc import Iterator

API_KEY_PREFIX = "rk_"
API_SCOPES = frozenset({"chat", "knowledge:read", "knowledge:write", "admin"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    key_id TEXT PRIMARY KEY,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    scopes TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_used_at REAL,
    expires_at REAL,
    revoked INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS api_keys_user_idx ON api_keys(user_id);

CREATE TABLE IF NOT EXISTS provider_credentials (
    user_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    base_url TEXT NOT NULL,
    encrypted_key TEXT NOT NULL,
    key_hint TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY(user_id, provider)
);

CREATE TABLE IF NOT EXISTS github_connections (
    user_id TEXT PRIMARY KEY,
    encrypted_access_token TEXT NOT NULL,
    encrypted_refresh_token TEXT,
    github_user_id TEXT NOT NULL,
    login TEXT NOT NULL,
    avatar_url TEXT,
    html_url TEXT,
    scopes_json TEXT NOT NULL DEFAULT '[]',
    expires_at REAL,
    refresh_expires_at REAL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS github_device_flows (
    attempt_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    encrypted_device_code TEXT NOT NULL,
    user_code TEXT NOT NULL,
    verification_uri TEXT NOT NULL,
    expires_at REAL NOT NULL,
    interval_seconds INTEGER NOT NULL,
    next_poll_at REAL NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS github_device_flows_user_idx ON github_device_flows(user_id);

CREATE TABLE IF NOT EXISTS request_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user_id TEXT,
    kind TEXT NOT NULL,
    model TEXT,
    execution_mode TEXT,
    latency_ms REAL,
    retrieval_ms REAL,
    generation_ms REAL,
    stage_ms TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    records_used INTEGER,
    grounded INTEGER,
    contract_passed INTEGER,
    error TEXT
);
CREATE INDEX IF NOT EXISTS request_metrics_ts_idx ON request_metrics(ts);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user_id TEXT,
    username TEXT,
    via TEXT,
    ip TEXT,
    method TEXT,
    path TEXT,
    category TEXT,
    action TEXT,
    detail TEXT,
    status INTEGER,
    latency_ms REAL,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS activity_log_ts_idx ON activity_log(ts);
CREATE INDEX IF NOT EXISTS activity_log_user_idx ON activity_log(user_id);

CREATE TABLE IF NOT EXISTS eval_runs (
    run_id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    created_by TEXT NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    summary TEXT NOT NULL,
    details TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_profiles (
    profile_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    backend TEXT NOT NULL,
    config TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    owner_id TEXT
);
"""

# V4 additive schema — adapted from
# docs/v4/packages/master_v4/13_IMPLEMENTATION_SCAFFOLDS/schema_v4_direction.sql
# plus OWIS (web search/source registry/claim links) and agent manifest/run
# tables. Purely additive: CREATE TABLE/INDEX IF NOT EXISTS only, no data
# migration, no changes to existing tables.
_V4_SCHEMA = """
CREATE TABLE IF NOT EXISTS v4_missions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    project_id TEXT,
    owner_id TEXT NOT NULL,
    title TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    version INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_missions_workspace ON v4_missions(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_missions_owner ON v4_missions(owner_id);
CREATE INDEX IF NOT EXISTS idx_v4_missions_status ON v4_missions(status);
CREATE INDEX IF NOT EXISTS idx_v4_missions_created ON v4_missions(created_at);
CREATE INDEX IF NOT EXISTS idx_v4_missions_tenant_updated
    ON v4_missions(tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS v4_sources (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    canonical_uri TEXT,
    title TEXT,
    source_type TEXT NOT NULL,
    language TEXT,
    license_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_sources_tenant ON v4_sources(tenant_id);
CREATE INDEX IF NOT EXISTS idx_v4_sources_type ON v4_sources(source_type);
CREATE INDEX IF NOT EXISTS idx_v4_sources_created ON v4_sources(created_at);

CREATE TABLE IF NOT EXISTS v4_source_versions (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES v4_sources(id),
    content_hash TEXT,
    captured_at TEXT NOT NULL,
    published_at TEXT,
    version_label TEXT,
    storage_ref TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_v4_source_versions_source
    ON v4_source_versions(source_id);
CREATE INDEX IF NOT EXISTS idx_v4_source_versions_hash
    ON v4_source_versions(content_hash);
CREATE INDEX IF NOT EXISTS idx_v4_source_versions_captured
    ON v4_source_versions(captured_at);

CREATE TABLE IF NOT EXISTS v4_claims (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    claim_text TEXT NOT NULL,
    claim_type TEXT NOT NULL,
    epistemic_status TEXT NOT NULL,
    extraction_confidence REAL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_claims_workspace ON v4_claims(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_claims_epistemic
    ON v4_claims(epistemic_status);
CREATE INDEX IF NOT EXISTS idx_v4_claims_review ON v4_claims(review_status);
CREATE INDEX IF NOT EXISTS idx_v4_claims_created ON v4_claims(created_at);
CREATE INDEX IF NOT EXISTS idx_v4_claims_tenant ON v4_claims(tenant_id);

CREATE TABLE IF NOT EXISTS v4_evidence_links (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES v4_claims(id),
    source_version_id TEXT NOT NULL REFERENCES v4_source_versions(id),
    relation TEXT NOT NULL,
    locator_json TEXT NOT NULL,
    quote_text TEXT,
    extraction_method TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_claim ON v4_evidence_links(claim_id);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_version
    ON v4_evidence_links(source_version_id);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_review
    ON v4_evidence_links(review_status);
CREATE INDEX IF NOT EXISTS idx_v4_evidence_created
    ON v4_evidence_links(created_at);

CREATE TABLE IF NOT EXISTS v4_approvals (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    action_type TEXT NOT NULL,
    action_payload_hash TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    consequence TEXT NOT NULL,
    reversible INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    expires_at TEXT,
    decided_by TEXT,
    decided_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_tenant ON v4_approvals(tenant_id);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_requester
    ON v4_approvals(requested_by);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_status ON v4_approvals(status);
CREATE INDEX IF NOT EXISTS idx_v4_approvals_created ON v4_approvals(created_at);

CREATE TABLE IF NOT EXISTS v4_domain_events (
    event_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_version INTEGER NOT NULL,
    occurred_at TEXT NOT NULL,
    actor_json TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    idempotency_key TEXT,
    payload_json TEXT NOT NULL,
    published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_events_object
    ON v4_domain_events(tenant_id, object_type, object_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_v4_events_tenant_type
    ON v4_domain_events(tenant_id, event_type, occurred_at);
CREATE INDEX IF NOT EXISTS idx_v4_events_correlation
    ON v4_domain_events(correlation_id);
CREATE INDEX IF NOT EXISTS idx_v4_events_idempotency
    ON v4_domain_events(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_v4_events_occurred
    ON v4_domain_events(occurred_at);

CREATE TABLE IF NOT EXISTS v4_agent_manifests (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT '1.0.0',
    description TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    tools_json TEXT NOT NULL DEFAULT '[]',
    model_config_json TEXT,
    policy_json TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_agent_manifests_tenant
    ON v4_agent_manifests(tenant_id);
CREATE INDEX IF NOT EXISTS idx_v4_agent_manifests_status
    ON v4_agent_manifests(status);
CREATE INDEX IF NOT EXISTS idx_v4_agent_manifests_created
    ON v4_agent_manifests(created_at);

CREATE TABLE IF NOT EXISTS v4_agent_runs (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    mission_id TEXT,
    agent_manifest_id TEXT REFERENCES v4_agent_manifests(id),
    owner_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    input_json TEXT,
    result_json TEXT,
    error TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_workspace
    ON v4_agent_runs(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_owner ON v4_agent_runs(owner_id);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_status ON v4_agent_runs(status);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_mission
    ON v4_agent_runs(mission_id);
CREATE INDEX IF NOT EXISTS idx_v4_agent_runs_created
    ON v4_agent_runs(created_at);

CREATE TABLE IF NOT EXISTS v4_web_searches (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    owner_id TEXT NOT NULL,
    query TEXT NOT NULL,
    provider TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    result_count INTEGER,
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_v4_web_searches_workspace
    ON v4_web_searches(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_searches_owner ON v4_web_searches(owner_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_searches_status ON v4_web_searches(status);
CREATE INDEX IF NOT EXISTS idx_v4_web_searches_provider
    ON v4_web_searches(provider);
CREATE INDEX IF NOT EXISTS idx_v4_web_searches_created
    ON v4_web_searches(created_at);

CREATE TABLE IF NOT EXISTS v4_web_sources (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    workspace_id TEXT,
    canonical_url TEXT NOT NULL,
    source_type TEXT NOT NULL,
    title TEXT,
    fetch_status TEXT NOT NULL DEFAULT 'pending',
    http_status INTEGER,
    fetched_at TEXT,
    content_hash TEXT,
    lineage_group_id TEXT,
    lifecycle TEXT NOT NULL DEFAULT 'active',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_workspace
    ON v4_web_sources(workspace_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_fetch_status
    ON v4_web_sources(fetch_status);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_lifecycle
    ON v4_web_sources(lifecycle);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_lineage
    ON v4_web_sources(lineage_group_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_hash ON v4_web_sources(content_hash);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_canonical
    ON v4_web_sources(tenant_id, canonical_url);
CREATE INDEX IF NOT EXISTS idx_v4_web_sources_created
    ON v4_web_sources(created_at);

CREATE TABLE IF NOT EXISTS v4_web_claim_links (
    id TEXT PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES v4_claims(id),
    web_source_id TEXT NOT NULL REFERENCES v4_web_sources(id),
    web_search_id TEXT REFERENCES v4_web_searches(id),
    relation TEXT NOT NULL,
    rank INTEGER,
    snippet TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_claim
    ON v4_web_claim_links(claim_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_source
    ON v4_web_claim_links(web_source_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_search
    ON v4_web_claim_links(web_search_id);
CREATE INDEX IF NOT EXISTS idx_v4_web_claim_links_created
    ON v4_web_claim_links(created_at);
"""


class PlatformDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)
            # additive V4 schema (missions/sources/claims/approvals/events/agents/OWIS)
            c.executescript(_V4_SCHEMA)
            # additive migration: per-stage latency breakdown (JSON) on metrics
            cols = {r[1] for r in c.execute("PRAGMA table_info(request_metrics)")}
            if "stage_ms" not in cols:
                c.execute("ALTER TABLE request_metrics ADD COLUMN stage_ms TEXT")
            profile_cols = {r[1] for r in c.execute("PRAGMA table_info(model_profiles)")}
            if "owner_id" not in profile_cols:
                c.execute("ALTER TABLE model_profiles ADD COLUMN owner_id TEXT")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=10000")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---- API keys -----------------------------------------------------------
    @staticmethod
    def _hash(key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    def create_api_key(self, user_id: str, name: str, scopes: list[str],
                       expires_days: int | None = None) -> tuple[dict, str]:
        name = (name or "").strip()[:80]
        if not name:
            raise ValueError("API key name is required.")
        clean = sorted(set(scopes or ["chat"]))
        if not clean or any(s not in API_SCOPES for s in clean):
            raise ValueError(f"Scopes must be a subset of {sorted(API_SCOPES)}.")
        with self.connect() as c:
            active = c.execute("SELECT COUNT(*) FROM api_keys WHERE user_id=? AND revoked=0",
                               (user_id,)).fetchone()[0]
            if active >= 25:
                raise ValueError("Maximum of 25 active API keys per account.")
            raw = API_KEY_PREFIX + secrets.token_urlsafe(32)
            now = time.time()
            row = {
                "key_id": uuid.uuid4().hex, "prefix": raw[:10], "user_id": user_id, "name": name,
                "scopes": clean, "created_at": now, "last_used_at": None,
                "expires_at": now + expires_days * 86400 if expires_days else None, "revoked": False,
            }
            c.execute(
                "INSERT INTO api_keys(key_id,key_hash,prefix,user_id,name,scopes,created_at,expires_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (row["key_id"], self._hash(raw), row["prefix"], user_id, name,
                 json.dumps(clean), now, row["expires_at"]))
        return row, raw

    def resolve_api_key(self, raw: str) -> dict | None:
        if not raw or not raw.startswith(API_KEY_PREFIX) or len(raw) > 200:
            return None
        now = time.time()
        with self.connect() as c:
            row = c.execute("SELECT * FROM api_keys WHERE key_hash=?", (self._hash(raw),)).fetchone()
            if not row or row["revoked"] or (row["expires_at"] and row["expires_at"] < now):
                return None
            c.execute("UPDATE api_keys SET last_used_at=? WHERE key_id=?", (now, row["key_id"]))
        return self._key_public(row)

    def list_api_keys(self, user_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("SELECT * FROM api_keys WHERE user_id=? ORDER BY created_at DESC",
                             (user_id,)).fetchall()
        return [self._key_public(r) for r in rows]

    def revoke_api_key(self, user_id: str, key_id: str) -> bool:
        with self.connect() as c:
            cur = c.execute("UPDATE api_keys SET revoked=1 WHERE key_id=? AND user_id=?", (key_id, user_id))
            return cur.rowcount > 0

    def revoke_all_for_user(self, user_id: str) -> None:
        with self.connect() as c:
            c.execute("UPDATE api_keys SET revoked=1 WHERE user_id=?", (user_id,))

    # ---- encrypted provider credentials -----------------------------------
    def save_provider_credential(self, user_id: str, provider: str, base_url: str,
                                 encrypted_key: str, key_hint: str) -> dict:
        now = time.time()
        with self.connect() as c:
            c.execute("""INSERT INTO provider_credentials
                (user_id,provider,base_url,encrypted_key,key_hint,updated_at)
                VALUES (?,?,?,?,?,?) ON CONFLICT(user_id,provider) DO UPDATE SET
                base_url=excluded.base_url, encrypted_key=excluded.encrypted_key,
                key_hint=excluded.key_hint, updated_at=excluded.updated_at""",
                (user_id, provider, base_url, encrypted_key, key_hint, now))
        return {"provider": provider, "base_url": base_url, "key_hint": key_hint,
                "updated_at": now, "saved": True}

    def get_provider_credential(self, user_id: str, provider: str) -> dict | None:
        with self.connect() as c:
            row = c.execute("SELECT * FROM provider_credentials WHERE user_id=? AND provider=?",
                             (user_id, provider)).fetchone()
        return dict(row) if row else None

    def list_provider_credentials(self, user_id: str) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("SELECT provider,base_url,key_hint,updated_at FROM provider_credentials "
                             "WHERE user_id=? ORDER BY provider", (user_id,)).fetchall()
        return [{**dict(row), "saved": True} for row in rows]

    def delete_provider_credential(self, user_id: str, provider: str) -> bool:
        with self.connect() as c:
            cur = c.execute("DELETE FROM provider_credentials WHERE user_id=? AND provider=?",
                             (user_id, provider))
        return cur.rowcount > 0

    # ---- GitHub OAuth device flows and encrypted user connections ----------
    def save_github_connection(self, user_id: str, *, encrypted_access_token: str,
                               encrypted_refresh_token: str | None, github_user_id: str,
                               login: str, avatar_url: str | None, html_url: str | None,
                               scopes: list[str], expires_at: float | None,
                               refresh_expires_at: float | None) -> dict:
        now = time.time()
        with self.connect() as c:
            c.execute("""INSERT INTO github_connections
                (user_id,encrypted_access_token,encrypted_refresh_token,github_user_id,
                 login,avatar_url,html_url,scopes_json,expires_at,refresh_expires_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                encrypted_access_token=excluded.encrypted_access_token,
                encrypted_refresh_token=excluded.encrypted_refresh_token,
                github_user_id=excluded.github_user_id, login=excluded.login,
                avatar_url=excluded.avatar_url, html_url=excluded.html_url,
                scopes_json=excluded.scopes_json, expires_at=excluded.expires_at,
                refresh_expires_at=excluded.refresh_expires_at,
                updated_at=excluded.updated_at""",
                (user_id, encrypted_access_token, encrypted_refresh_token, github_user_id,
                 login, avatar_url, html_url, json.dumps(sorted(set(scopes))),
                 expires_at, refresh_expires_at, now))
        return {"connected": True, "login": login, "github_user_id": github_user_id,
                "scopes": sorted(set(scopes)), "expires_at": expires_at, "updated_at": now}

    def get_github_connection(self, user_id: str) -> dict | None:
        with self.connect() as c:
            row = c.execute("SELECT * FROM github_connections WHERE user_id=?",
                            (user_id,)).fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            result["scopes"] = json.loads(result.pop("scopes_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            result["scopes"] = []
            result.pop("scopes_json", None)
        return result

    def delete_github_connection(self, user_id: str) -> bool:
        with self.connect() as c:
            cur = c.execute("DELETE FROM github_connections WHERE user_id=?", (user_id,))
        return cur.rowcount > 0

    def create_github_device_flow(self, *, attempt_id: str, user_id: str,
                                  encrypted_device_code: str, user_code: str,
                                  verification_uri: str, expires_at: float,
                                  interval_seconds: int) -> None:
        now = time.time()
        with self.connect() as c:
            c.execute("DELETE FROM github_device_flows WHERE expires_at<=?", (now,))
            c.execute("DELETE FROM github_device_flows WHERE user_id=?", (user_id,))
            c.execute("""INSERT INTO github_device_flows
                (attempt_id,user_id,encrypted_device_code,user_code,verification_uri,
                 expires_at,interval_seconds,next_poll_at,created_at)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (attempt_id, user_id, encrypted_device_code, user_code, verification_uri,
                 expires_at, interval_seconds, now + interval_seconds, now))

    def reserve_github_device_poll(self, attempt_id: str, user_id: str,
                                  now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("""SELECT * FROM github_device_flows
                WHERE attempt_id=? AND user_id=?""", (attempt_id, user_id)).fetchone()
            if not row:
                return None
            flow = dict(row)
            if flow["expires_at"] <= now:
                c.execute("DELETE FROM github_device_flows WHERE attempt_id=?", (attempt_id,))
                return {"expired": True}
            if flow["next_poll_at"] > now:
                return {"too_early": True,
                        "wait_seconds": max(1, int(flow["next_poll_at"] - now + 0.999)),
                        "interval_seconds": flow["interval_seconds"]}
            c.execute("UPDATE github_device_flows SET next_poll_at=? WHERE attempt_id=?",
                      (now + flow["interval_seconds"], attempt_id))
            return flow

    def slow_down_github_device_flow(self, attempt_id: str,
                                    now: float | None = None) -> int | None:
        now = time.time() if now is None else now
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT interval_seconds,next_poll_at FROM github_device_flows "
                            "WHERE attempt_id=?", (attempt_id,)).fetchone()
            if not row:
                return None
            interval = min(120, int(row["interval_seconds"]) + 5)
            next_poll = max(float(row["next_poll_at"]), now + interval)
            c.execute("UPDATE github_device_flows SET interval_seconds=?,next_poll_at=? "
                      "WHERE attempt_id=?", (interval, next_poll, attempt_id))
            return interval

    def delete_github_device_flow(self, attempt_id: str, user_id: str | None = None) -> bool:
        with self.connect() as c:
            if user_id is None:
                cur = c.execute("DELETE FROM github_device_flows WHERE attempt_id=?", (attempt_id,))
            else:
                cur = c.execute("DELETE FROM github_device_flows WHERE attempt_id=? AND user_id=?",
                                (attempt_id, user_id))
        return cur.rowcount > 0

    @staticmethod
    def _key_public(row: sqlite3.Row) -> dict:
        return {
            "key_id": row["key_id"], "prefix": row["prefix"], "user_id": row["user_id"],
            "name": row["name"], "scopes": json.loads(row["scopes"]),
            "created_at": row["created_at"], "last_used_at": row["last_used_at"],
            "expires_at": row["expires_at"], "revoked": bool(row["revoked"]),
        }

    # ---- metrics ------------------------------------------------------------
    def record_metric(self, **values: Any) -> None:
        cols = ("ts", "user_id", "kind", "model", "execution_mode", "latency_ms", "retrieval_ms",
                "generation_ms", "stage_ms", "prompt_tokens", "completion_tokens", "records_used",
                "grounded", "contract_passed", "error")
        values.setdefault("ts", time.time())
        data = [values.get(k) for k in cols]
        with self.connect() as c:
            c.execute(f"INSERT INTO request_metrics({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", data)  # noqa: S608 - fixed column names

    def metrics_summary(self, since_seconds: int = 7 * 86400) -> dict:
        since = time.time() - since_seconds
        with self.connect() as c:
            agg = c.execute(
                "SELECT COUNT(*) n, AVG(latency_ms) avg_latency, AVG(retrieval_ms) avg_retrieval, "
                "AVG(generation_ms) avg_generation, SUM(COALESCE(completion_tokens,0)) tokens, "
                "AVG(grounded) grounded_rate, AVG(contract_passed) contract_rate, "
                "COUNT(grounded) grounded_samples, COUNT(contract_passed) contract_samples, "
                "SUM(CASE WHEN grounded=1 THEN 1 ELSE 0 END) grounded_passes, "
                "SUM(CASE WHEN grounded=0 THEN 1 ELSE 0 END) grounded_failures, "
                "SUM(CASE WHEN contract_passed=1 THEN 1 ELSE 0 END) contract_passes, "
                "SUM(CASE WHEN contract_passed=0 THEN 1 ELSE 0 END) contract_failures, "
                "SUM(CASE WHEN error IS NOT NULL THEN 1 ELSE 0 END) errors "
                "FROM request_metrics WHERE ts>=?", (since,)).fetchone()
            latencies = [r[0] for r in c.execute(
                "SELECT latency_ms FROM request_metrics WHERE ts>=? AND latency_ms IS NOT NULL "
                "ORDER BY latency_ms", (since,))]
            daily = [dict(r) for r in c.execute(
                "SELECT date(ts,'unixepoch') day, COUNT(*) requests, AVG(latency_ms) avg_latency, "
                "AVG(grounded) grounded_rate, SUM(CASE WHEN error IS NOT NULL THEN 1 ELSE 0 END) errors "
                "FROM request_metrics WHERE ts>=? GROUP BY day ORDER BY day", (since,))]
            by_mode = [dict(r) for r in c.execute(
                "SELECT COALESCE(execution_mode,'n/a') mode, COUNT(*) requests, AVG(latency_ms) avg_latency "
                "FROM request_metrics WHERE ts>=? GROUP BY mode", (since,))]
            by_model = [dict(r) for r in c.execute(
                "SELECT COALESCE(model,'n/a') model, COUNT(*) requests, AVG(latency_ms) avg_latency "
                "FROM request_metrics WHERE ts>=? GROUP BY model ORDER BY requests DESC LIMIT 10", (since,))]

        def pct(p: float) -> float | None:
            if not latencies:
                return None
            return latencies[min(len(latencies) - 1, int(p * len(latencies)))]

        out = dict(agg)
        out.update({"p50_latency": pct(0.5), "p95_latency": pct(0.95),
                    "daily": daily, "by_mode": by_mode, "by_model": by_model})
        return out

    # ---- eval runs ----------------------------------------------------------
    def save_eval_run(self, created_by: str, kind: str, name: str, summary: dict, details: dict) -> dict:
        run = {"run_id": uuid.uuid4().hex, "created_at": time.time(), "created_by": created_by,
               "kind": kind, "name": name[:120], "summary": summary}
        with self.connect() as c:
            c.execute("INSERT INTO eval_runs VALUES (?,?,?,?,?,?,?)",
                      (run["run_id"], run["created_at"], created_by, kind, run["name"],
                       json.dumps(summary), json.dumps(details)))
        return run

    def list_eval_runs(self, limit: int = 50) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("SELECT run_id,created_at,created_by,kind,name,summary FROM eval_runs "
                             "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "summary": json.loads(r["summary"])} for r in rows]

    def get_eval_run(self, run_id: str) -> dict | None:
        with self.connect() as c:
            r = c.execute("SELECT * FROM eval_runs WHERE run_id=?", (run_id,)).fetchone()
        if not r:
            return None
        return {**dict(r), "summary": json.loads(r["summary"]), "details": json.loads(r["details"])}

    # ---- model profiles -----------------------------------------------------
    def list_profiles(self) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("SELECT * FROM model_profiles ORDER BY created_at").fetchall()
        return [{**dict(r), "config": json.loads(r["config"]), "is_default": bool(r["is_default"])} for r in rows]

    def save_profile(self, name: str, backend: str, config: dict, is_default: bool = False,
                     profile_id: str | None = None, owner_id: str | None = None) -> dict:
        pid = profile_id or uuid.uuid4().hex
        with self.connect() as c:
            if is_default:
                c.execute("UPDATE model_profiles SET is_default=0")
            c.execute(
                "INSERT INTO model_profiles(profile_id,name,backend,config,is_default,created_at,owner_id) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(profile_id) DO UPDATE SET name=excluded.name, "
                "backend=excluded.backend, config=excluded.config, is_default=excluded.is_default, "
                "owner_id=excluded.owner_id",
                (pid, name[:80], backend, json.dumps(config), int(is_default), time.time(), owner_id))
        return next(p for p in self.list_profiles() if p["profile_id"] == pid)

    def delete_profile(self, profile_id: str) -> None:
        with self.connect() as c:
            c.execute("DELETE FROM model_profiles WHERE profile_id=?", (profile_id,))

    # ---- admin monitor ------------------------------------------------------
    def recent_metrics(self, limit: int = 100) -> list[dict]:
        with self.connect() as c:
            rows = c.execute(
                "SELECT * FROM request_metrics ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 1000)),)).fetchall()
        return [dict(r) for r in rows]

    def all_api_keys(self) -> list[dict]:
        with self.connect() as c:
            rows = c.execute("SELECT * FROM api_keys ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            k = self._key_public(r)
            k["user_id"] = r["user_id"]
            out.append(k)
        return out

    # ---- activity log -------------------------------------------------------
    def record_activity(self, *, ts: float, user_id: str | None = None,
                        username: str | None = None, via: str | None = None,
                        ip: str | None = None, method: str | None = None,
                        path: str | None = None, category: str | None = None,
                        action: str | None = None, detail: str | None = None,
                        status: int | None = None, latency_ms: float | None = None,
                        meta: dict | None = None) -> None:
        with self.connect() as c:
            c.execute(
                "INSERT INTO activity_log(ts,user_id,username,via,ip,method,path,"
                "category,action,detail,status,latency_ms,meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, user_id, username, via, ip, method, path, category, action,
                 detail, status, latency_ms, json.dumps(meta) if meta else None))

    def query_activity(self, *, admin: bool = False, user_id: str | None = None,
                       q: str = "", category: str = "", status: str = "",
                       before: float | None = None, limit: int = 100,
                       since: float | None = None) -> list[dict]:
        where, args = [], []
        if not admin and user_id:
            where.append("user_id=?")
            args.append(user_id)
        if q:
            where.append("(path LIKE ? OR action LIKE ? OR detail LIKE ? OR username LIKE ?)")
            args += [f"%{q}%"] * 4
        if category:
            where.append("category=?")
            args.append(category)
        if status == "ok":
            where.append("status BETWEEN 200 AND 399")
        elif status == "error":
            where.append("status >= 400")
        elif status == "event":
            where.append("status IS NULL")
        if before is not None:
            where.append("ts < ?")
            args.append(before)
        if since is not None:
            where.append("ts >= ?")
            args.append(since)
        sql = "SELECT * FROM activity_log"
        if where:
            sql += " WHERE " + " AND ".join(where)  # noqa: S608
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        with self.connect() as c:
            rows = c.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if d.get("meta"):
                try:
                    d["meta"] = json.loads(d["meta"])
                except Exception:
                    pass
            out.append(d)
        return out

    def activity_facets(self, *, admin: bool = False, user_id: str | None = None,
                        since: float | None = None) -> dict:
        where, args = [], []
        if not admin and user_id:
            where.append("user_id=?")
            args.append(user_id)
        if since is not None:
            where.append("ts >= ?")
            args.append(since)
        sql = "SELECT category, status FROM activity_log"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self.connect() as c:
            rows = c.execute(sql, args).fetchall()
        cats: dict[str, int] = {}
        statuses = {"ok": 0, "error": 0, "event": 0}
        for r in rows:
            cats[r["category"] or "?"] = cats.get(r["category"] or "?", 0) + 1
            s = r["status"]
            if s is None:
                statuses["event"] += 1
            elif 200 <= s < 400:
                statuses["ok"] += 1
            else:
                statuses["error"] += 1
        users = []
        if admin:
            with self.connect() as c:
                users = [dict(r) for r in c.execute(
                    "SELECT DISTINCT user_id, username FROM activity_log "
                    "WHERE user_id IS NOT NULL ORDER BY username")]
        return {"categories": cats, "statuses": statuses, "users": users}

    def activity_summary(self, *, admin: bool = False, user_id: str | None = None,
                         window_seconds: float = 86400) -> dict:
        since = time.time() - window_seconds
        where, args = ["ts >= ?"], [since]
        if not admin and user_id:
            where.append("user_id=?")
            args.append(user_id)
        with self.connect() as c:
            total = c.execute(
                f"SELECT COUNT(*) FROM activity_log WHERE {' AND '.join(where)}",  # noqa: S608
                args).fetchone()[0]
            errors = c.execute(
                f"SELECT COUNT(*) FROM activity_log WHERE {' AND '.join(where)} "  # noqa: S608
                "AND status >= 400", args).fetchone()[0]
        return {"window_s": window_seconds, "total": total, "errors": errors}

    def purge_activity(self, *, admin: bool = False, user_id: str | None = None,
                       older_than: float | None = None) -> int:
        where, args = [], []
        if not admin and user_id:
            where.append("user_id=?")
            args.append(user_id)
        if older_than is not None:
            where.append("ts < ?")
            args.append(older_than)
        sql = "DELETE FROM activity_log"
        if where:
            sql += " WHERE " + " AND ".join(where)
        with self.connect() as c:
            cur = c.execute(sql, args)  # noqa: S608
            return cur.rowcount

    def activity_since(self, *, admin: bool = False, user_id: str | None = None,
                       after_id: int = 0, limit: int = 200) -> list[dict]:
        where, args = ["id > ?"], [after_id]
        if not admin and user_id:
            where.append("user_id=?")
            args.append(user_id)
        with self.connect() as c:
            rows = c.execute(
                f"SELECT * FROM activity_log WHERE {' AND '.join(where)} "  # noqa: S608
                "ORDER BY id ASC LIMIT ?", args + [max(1, min(int(limit), 500))]).fetchall()
        return [dict(r) for r in rows]
