"""Connector registry for the knowledge surface (/api/v3/knowledge/connectors).

Scope: registration + validation + a lightweight sync planner. This module
describes connector *types* (local folder, single URL, outbound webhook
placeholder), persists user/admin configured connector records under
``data_root/connectors.json``, runs cheap validation ("tests"), and exposes
scan/fetch helpers used by the ``sydney.connector_sync`` job kind. The sync
job itself lives in ``sydney.jobs_runtime`` and enqueues
``sydney.parse_document`` jobs — this module never ingests directly.

Security model:
- ``local_folder`` paths must resolve inside an allowlisted root: ``data_root``
  or one of the configured ``knowledge_paths``. Arbitrary filesystem reads are
  rejected (path traversal / symlink escape via ``Path.resolve()``).
- ``http_url`` accepts only http/https URLs; the probe uses a short timeout and
  does not follow file:// or other schemes.
- ``webhook_out`` is registered in the catalog as a disabled placeholder and
  cannot be instantiated.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..settings import Settings

log = logging.getLogger(__name__)

STORE_FILENAME = "connectors.json"

# Per-data-root ConnectorStore cache (shared_store).
_STORE_CACHE: dict[str, "ConnectorStore"] = {}
_STORE_CACHE_LOCK = threading.Lock()

# content-type -> filename suffix used when the URL/headers give no usable ext.
# Also consumed by v5.intake.safe_fetch for snapshot naming.
_CONTENT_TYPE_EXT = {
    "application/pdf": ".pdf",
    "text/html": ".html",
    "application/xhtml+xml": ".html",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/epub+zip": ".epub",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}

# ------------------------------------------------------- sync scan / fetch ---
# Helpers consumed by the ``sydney.connector_sync`` job handler
# (``sydney/jobs_runtime.py``). They only *plan* work — listing candidate
# files with fingerprints, or fetching a remote document to a temp file.
# Enqueueing ``sydney.parse_document`` jobs is the handler's job.

#: Max candidate files a single local_folder scan will return (config
#: ``max_files`` overrides). The sync job additionally caps enqueues per run.
SCAN_MAX_FILES = 1000
#: Default per-file size cap for local_folder scans (config ``max_mb``).
DEFAULT_MAX_FILE_MB = 25.0
#: Remote fetch limits for http_url connectors.
URL_FETCH_MAX_BYTES = 20 * 1024 * 1024
URL_FETCH_TIMEOUT = 15.0

# ---------------------------------------------------------------- catalog ---
# Built-in connector descriptors. ``status``:
#   "available"  - can be created and enabled
#   "disabled"   - visible in catalog, creation rejected (placeholder)
CATALOG: list[dict[str, Any]] = [
    {
        "key": "local_folder",
        "name": "Local folder",
        "type": "filesystem",
        "status": "available",
        "description": "Watch/register a folder of documents inside the data root or corpus.",
        "docs": "Set config.path to a directory under the platform data root or a configured "
                "knowledge path. Optional config.collection_id is required before the "
                "sydney.connector_sync job can ingest files; config.extensions / "
                "config.max_files / config.max_mb tune the scan.",
        "config_schema": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {"type": "string", "description": "Directory path (relative to data root or absolute inside an allowed root)."},
                "recursive": {"type": "boolean", "default": True},
                "collection_id": {"type": "string", "description": "Knowledge collection that synced documents are ingested into (required at sync time)."},
                "extensions": {"type": "array", "items": {"type": "string"}, "description": "Allowed file extensions (e.g. [\".pdf\", \".txt\"]). Defaults to the parser-supported set."},
                "max_files": {"type": "integer", "description": "Max candidate files scanned per sync run (default 1000)."},
                "max_mb": {"type": "number", "description": "Max per-file size in MB (default 25)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "key": "http_url",
        "name": "HTTP URL",
        "type": "url",
        "status": "available",
        "description": "Register a single web page or PDF for later fetch+ingest.",
        "docs": "Set config.url to an http(s) URL. Optional config.collection_id is required "
                "before the sydney.connector_sync job can fetch+ingest it.",
        "config_schema": {
            "type": "object",
            "required": ["url"],
            "properties": {
                "url": {"type": "string", "description": "http(s) URL of a page or document."},
                "collection_id": {"type": "string", "description": "Knowledge collection that the fetched document is ingested into (required at sync time)."},
            },
            "additionalProperties": False,
        },
    },
    {
        "key": "webhook_out",
        "name": "Outbound webhook (placeholder)",
        "type": "api",
        "status": "disabled",
        "description": "Placeholder for pushing events/documents to an external API.",
        "docs": "Not yet implemented. Registration is rejected until the sync/job layer lands.",
        "config_schema": {
            "type": "object",
            "required": ["url"],
            "properties": {
                "url": {"type": "string"},
                "secret_ref": {"type": "string", "description": "Reference to a stored credential, never the secret itself."},
            },
            "additionalProperties": False,
        },
    },
]

CATALOG_BY_KEY = {entry["key"]: entry for entry in CATALOG}


class ConnectorError(ValueError):
    """Validation failure for connector config (maps to HTTP 400)."""


def catalog_public() -> list[dict[str, Any]]:
    return [{k: v for k, v in entry.items()} for entry in CATALOG]


# ------------------------------------------------------------- validation ---
def _allowed_roots(settings: Settings) -> list[Path]:
    roots = [settings.data_root.resolve()]
    roots.extend(p.resolve() for p in settings.knowledge_paths)
    return list(dict.fromkeys(roots))


def _resolve_folder_path(raw: str, settings: Settings) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = settings.data_root / path
    resolved = path.resolve()
    for root in _allowed_roots(settings):
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise ConnectorError(
        "local_folder path must be inside the platform data root or a configured "
        "knowledge path; arbitrary filesystem paths are not allowed.")


def _validate_url(raw: str) -> str:
    url = (raw or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ConnectorError("url must be an absolute http(s) URL.")
    return url


def validate_config(connector_key: str, config: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """Validate + normalize a connector config for the catalog type. Returns the
    normalized config to persist."""
    entry = CATALOG_BY_KEY.get(connector_key)
    if entry is None:
        raise ConnectorError(f"Unknown connector type '{connector_key}'.")
    if entry["status"] == "disabled":
        raise ConnectorError(f"Connector type '{connector_key}' is disabled: {entry['docs']}")
    if not isinstance(config, dict):
        raise ConnectorError("config must be an object.")
    schema = entry["config_schema"]
    unknown = set(config) - set(schema.get("properties", {}))
    if schema.get("additionalProperties") is False and unknown:
        raise ConnectorError(f"Unknown config keys: {sorted(unknown)}.")
    missing = [k for k in schema.get("required", []) if not config.get(k)]
    if missing:
        raise ConnectorError(f"Missing required config keys: {missing}.")

    if connector_key == "local_folder":
        resolved = _resolve_folder_path(str(config["path"]), settings)
        normalized = {"path": str(resolved),
                      "recursive": bool(config.get("recursive", True))}
        _apply_sync_config(normalized, config)
    elif connector_key == "http_url":
        normalized = {"url": _validate_url(str(config["url"]))}
        _apply_sync_config(normalized, config)
    else:  # pragma: no cover - disabled types are rejected above
        raise ConnectorError(f"Connector type '{connector_key}' cannot be configured.")
    return normalized


def _norm_extensions(raw: Any) -> list[str]:
    if not isinstance(raw, (list, tuple)):
        raise ConnectorError("extensions must be a list of file extensions.")
    out: list[str] = []
    for item in raw:
        ext = str(item).strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        if len(ext) < 2 or "/" in ext or "\\" in ext:
            raise ConnectorError(f"Invalid extension '{item}'.")
        out.append(ext)
    return sorted(set(out))


def _norm_positive(key: str, raw: Any, *, integer: bool) -> int | float:
    try:
        value = int(raw) if integer else float(raw)
    except (TypeError, ValueError):
        raise ConnectorError(f"{key} must be a number.") from None
    if value <= 0:
        raise ConnectorError(f"{key} must be greater than 0.")
    return value


def _apply_sync_config(normalized: dict[str, Any], config: dict[str, Any]) -> None:
    """Copy+validate the optional sync fields shared by syncable connectors."""
    if config.get("collection_id"):
        normalized["collection_id"] = str(config["collection_id"]).strip()
    if config.get("extensions") is not None:
        normalized["extensions"] = _norm_extensions(config["extensions"])
    if config.get("max_files") is not None:
        normalized["max_files"] = int(_norm_positive("max_files", config["max_files"], integer=True))
    if config.get("max_mb") is not None:
        normalized["max_mb"] = float(_norm_positive("max_mb", config["max_mb"], integer=False))


def probe(connector: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """Cheap validation for the ``test`` endpoint. No crawling/ingest."""
    key = connector.get("connector_key") or connector.get("type")
    config = connector.get("config") or {}
    try:
        if key == "local_folder":
            resolved = _resolve_folder_path(str(config.get("path", "")), settings)
            if not resolved.exists():
                return {"ok": False, "detail": f"Path does not exist: {resolved}"}
            if not resolved.is_dir():
                return {"ok": False, "detail": f"Path is not a directory: {resolved}"}
            try:
                count = sum(1 for _ in resolved.iterdir())
            except OSError as exc:
                return {"ok": False, "detail": f"Cannot list directory: {exc}"}
            return {"ok": True, "detail": f"Directory readable ({count} entries)."}
        if key == "http_url":
            url = _validate_url(str(config.get("url", "")))
            return _probe_url(url)
        return {"ok": False, "detail": f"Connector type '{key}' is not testable."}
    except ConnectorError as exc:
        return {"ok": False, "detail": str(exc)}
    except OSError as exc:
        return {"ok": False, "detail": str(exc)}


def _probe_url(url: str, timeout: float = 5.0) -> dict[str, Any]:
    """Reachability check via the hardened safe_fetch probe.

    Same SSRF guarantees as intake fetches: per-hop URL validation,
    connect-time DNS/IP pinning, manual redirect revalidation, byte cap.
    Body is never read.
    """
    try:
        from ..v5.intake import safe_fetch  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "detail": f"safe fetch unavailable: {exc}"}
    # Connector URLs are explicitly registered by an admin, so allow the
    # URL's own port in addition to the default allowlist. DNS/IP pinning
    # and redirect revalidation still apply — the port allowlist is not the
    # SSRF boundary, the resolved-address check is.
    import dataclasses
    parts = urlparse(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        policy = safe_fetch.default_policy()
        policy = dataclasses.replace(
            policy,
            url_policy=dataclasses.replace(
                policy.url_policy,
                allowed_ports=policy.url_policy.allowed_ports | {port}))
    except Exception:  # noqa: BLE001 - fall back to default policy
        policy = None
    res = safe_fetch.probe_url(url, policy=policy)
    code = res.status_code
    if res.status == "fetched" or (code is not None and 200 <= code < 400):
        return {"ok": True, "detail": f"HTTP {code} {res.mime or ''}".strip()}
    detail = res.error or (f"HTTP {code}" if code else res.status)
    return {"ok": False, "detail": detail}


def _default_extensions() -> set[str]:
    """Extensions the ingest pipeline can actually parse."""
    try:
        from ..rag.parsers import SUPPORTED_EXTENSIONS
        return set(SUPPORTED_EXTENSIONS)
    except Exception:  # noqa: BLE001 - keep connector module importable standalone
        return {".txt", ".md", ".pdf", ".docx", ".html", ".csv", ".json"}


def scan_local_folder(config: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """List ingestable files under a local_folder connector path.

    Returns ``{"root", "files", "errors", "truncated"}`` where each file is
    ``{key, path, name, size, mtime_ns}``. ``key`` is the posix path relative
    to the connector root — stable across runs and used as the sync_state
    fingerprint key. Honors ``recursive``, ``extensions``, ``max_files`` and
    ``max_mb`` config filters. Never raises for per-file OSErrors; they are
    collected into ``errors``.
    """
    resolved = _resolve_folder_path(str(config.get("path", "")), settings)
    if not resolved.exists():
        raise ConnectorError(f"Path does not exist: {resolved}")
    if not resolved.is_dir():
        raise ConnectorError(f"Path is not a directory: {resolved}")
    recursive = bool(config.get("recursive", True))
    configured = config.get("extensions")
    allowed = (set(configured) if configured is not None
               else _default_extensions())
    try:
        max_files = int(config.get("max_files") or SCAN_MAX_FILES)
    except (TypeError, ValueError):
        max_files = SCAN_MAX_FILES
    try:
        max_bytes = float(config.get("max_mb") or DEFAULT_MAX_FILE_MB) * 1024 * 1024
    except (TypeError, ValueError):
        max_bytes = DEFAULT_MAX_FILE_MB * 1024 * 1024

    files: list[dict[str, Any]] = []
    errors: list[str] = []
    truncated = False
    iterator = resolved.rglob("*") if recursive else resolved.iterdir()
    try:
        for path in iterator:
            try:
                if not path.is_file():
                    continue
                if path.name.startswith("."):
                    continue
                if path.suffix.lower() not in allowed:
                    continue
                st = path.stat()
                if st.st_size > max_bytes:
                    continue
            except OSError as exc:
                errors.append(f"{path.name}: {exc}")
                continue
            try:
                rel = path.relative_to(resolved).as_posix()
            except ValueError:
                rel = path.name
            files.append({"key": rel, "path": path, "name": path.name,
                          "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns)})
            if len(files) >= max_files:
                truncated = True
                break
    except OSError as exc:  # directory vanished / permission lost mid-scan
        errors.append(str(exc))
    files.sort(key=lambda f: f["key"])
    return {"root": str(resolved), "files": files, "errors": errors,
            "truncated": truncated}


def _safe_filename(name: str) -> str:
    name = Path(name).name.strip() or "document"
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120]


def _response_filename(headers: Any, url: str) -> str:
    """Best-effort filename from Content-Disposition, else the URL path."""
    disposition = ""
    if headers is not None:
        try:
            disposition = headers.get("Content-Disposition", "") or ""
        except Exception:  # noqa: BLE001
            disposition = ""
    name = ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.IGNORECASE)
    if m:
        name = unquote(m.group(1).strip().strip('"'))
    if not name:
        m = re.search(r'filename="?([^";]+)"?', disposition, re.IGNORECASE)
        if m:
            name = m.group(1).strip()
    if not name:
        name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    return _safe_filename(name or "document")


def _content_type_allowed(content_type: str) -> bool:
    """Reject obvious non-document media; everything else is tried by the parser."""
    ct = (content_type or "").split(";")[0].strip().lower()
    if not ct:
        return True  # absent header — filename extension decides downstream
    major = ct.partition("/")[0]
    if major in {"image", "audio", "video", "font"}:
        return False
    if (ct in _CONTENT_TYPE_EXT or major == "text" or ct.endswith("+json")
            or ct.endswith("+xml") or "officedocument" in ct
            or ct in {"application/octet-stream", "application/zip"}):
        return True
    return False




def fetch_url_content(url: str, dest_dir: Path, *,
                      timeout: float = 30.0,
                      max_bytes: int = URL_FETCH_MAX_BYTES) -> dict[str, Any]:
    """Download an http(s) connector URL to ``dest_dir`` for ingestion.

    Routes through ``v5.intake.safe_fetch`` — per-hop URL validation,
    connect-time DNS/IP pinning, manual redirect revalidation, decoded-byte
    cap. Raises :class:`ConnectorError` on any failure.
    """
    url = _validate_url(url)
    try:
        from ..v5.intake import safe_fetch  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise ConnectorError(f"safe fetch unavailable: {exc}") from None
    res = safe_fetch.fetch_url_to_file(url, Path(dest_dir))
    if res.status != "fetched" or res.path is None:
        raise ConnectorError(f"Fetch failed for {url}: {res.error or res.status}")
    content_type = (res.content_type or res.mime or "").split(";")[0].strip().lower()
    if not _content_type_allowed(content_type):
        raise ConnectorError(
            f"Unsupported content type '{content_type or 'unknown'}' for {url}.")
    return {"path": res.path, "filename": res.filename or "download",
            "size": res.size, "sha256": res.sha256 or "",
            "content_type": content_type}

def shared_store(data_root: Path) -> "ConnectorStore":
    """Return the shared ConnectorStore for ``data_root`` (created lazily)."""
    key = str(Path(data_root).resolve())
    with _STORE_CACHE_LOCK:
        store = _STORE_CACHE.get(key)
        if store is None:
            store = ConnectorStore(Path(data_root))
            _STORE_CACHE[key] = store
        return store


class ConnectorStore:
    """JSON-backed registry under ``data_root/connectors.json``.

    Additive and dependency-free: a single JSON document guarded by a lock.
    (PlatformDB was considered but lives outside this module's scope; the JSON
    store keeps the feature self-contained and easy to migrate later.)
    """

    def __init__(self, data_root: Path):
        self.path = Path(data_root) / STORE_FILENAME
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self._data is None:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raw = {}
            records = raw.get("connectors") if isinstance(raw, dict) else None
            self._data = {"connectors": records if isinstance(records, list) else []}
        return self._data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _public_sync_state(state: Any) -> dict[str, Any] | None:
        """Public view of sync_state: counts only, never the full fingerprint map."""
        if not isinstance(state, dict):
            return None
        files = state.get("files")
        return {"tracked_files": len(files) if isinstance(files, dict) else 0,
                "updated_at": state.get("updated_at")}

    @staticmethod
    def _public(record: dict[str, Any]) -> dict[str, Any]:
        entry = CATALOG_BY_KEY.get(record.get("type")) or {}
        return {
            "id": record.get("id"),
            "type": record.get("type"),
            "connector_key": record.get("connector_key"),
            "name": record.get("name"),
            "enabled": bool(record.get("enabled")),
            "config": record.get("config") or {},
            "created_at": record.get("created_at"),
            "created_by": record.get("created_by"),
            "updated_at": record.get("updated_at"),
            "last_test": record.get("last_test"),
            "last_sync": record.get("last_sync"),
            "sync_state": ConnectorStore._public_sync_state(record.get("sync_state")),
            "status": entry.get("status", "unknown"),
            "description": entry.get("description", ""),
        }

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._public(r) for r in self._load()["connectors"]]

    def get(self, connector_id: str) -> dict[str, Any] | None:
        with self._lock:
            for r in self._load()["connectors"]:
                if r.get("id") == connector_id:
                    return self._public(r)
        return None

    def _find(self, connector_id: str) -> dict[str, Any] | None:
        for r in self._load()["connectors"]:
            if r.get("id") == connector_id:
                return r
        return None

    def create(self, connector_key: str, name: str, config: dict[str, Any],
               enabled: bool, user_id: str, settings: Settings) -> dict[str, Any]:
        entry = CATALOG_BY_KEY.get(connector_key)
        if entry is None:
            raise ConnectorError(f"Unknown connector type '{connector_key}'.")
        normalized = validate_config(connector_key, config, settings)
        now = datetime.now(timezone.utc).isoformat()
        record = {
            "id": f"conn_{uuid.uuid4().hex[:16]}",
            "connector_key": connector_key,
            "type": entry["type"],
            "name": (name or entry["name"])[:120],
            "enabled": bool(enabled) and entry["status"] == "available",
            "config": normalized,
            "created_at": now,
            "created_by": user_id,
            "updated_at": now,
            "last_test": None,
            "last_sync": None,
            "sync_state": {"files": {}, "updated_at": None},
        }
        with self._lock:
            self._load()["connectors"].append(record)
            self._save()
        return self._public(record)

    def update(self, connector_id: str, *, name: str | None = None,
               config: dict[str, Any] | None = None, enabled: bool | None = None,
               user_id: str | None = None, settings: Settings | None = None) -> dict[str, Any]:
        with self._lock:
            record = self._find(connector_id)
            if record is None:
                raise KeyError(connector_id)
            entry = CATALOG_BY_KEY.get(record["connector_key"]) or {}
            if name is not None:
                record["name"] = name[:120]
            if enabled is not None:
                record["enabled"] = bool(enabled) and entry.get("status") == "available"
            if config is not None:
                record["config"] = validate_config(record["connector_key"], config, settings)
                record["last_test"] = None  # config changed -> stale test result
            record["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save()
            return self._public(record)

    def delete(self, connector_id: str) -> bool:
        with self._lock:
            data = self._load()
            before = len(data["connectors"])
            data["connectors"] = [r for r in data["connectors"] if r.get("id") != connector_id]
            if len(data["connectors"]) == before:
                return False
            self._save()
            return True

    def record_test(self, connector_id: str, result: dict[str, Any]) -> None:
        with self._lock:
            record = self._find(connector_id)
            if record is None:
                return
            record["last_test"] = {"ok": bool(result.get("ok")),
                                   "detail": str(result.get("detail", ""))[:500],
                                   "at": datetime.now(timezone.utc).isoformat()}
            record["updated_at"] = record["last_test"]["at"]
            self._save()

    # ---- sync state (used by the sydney.connector_sync job) -----------------
    def sync_files(self, connector_id: str) -> dict[str, Any]:
        """Return the raw per-source fingerprint map for a connector.

        Keys are connector-relative source ids (posix relpath for folders, the
        URL for http_url); values are fingerprint dicts (``mtime_ns``+``size``
        for files, ``sha256``+``size`` for remote content).
        """
        with self._lock:
            record = self._find(connector_id)
            if record is None:
                return {}
            state = record.get("sync_state") or {}
            files = state.get("files")
            return dict(files) if isinstance(files, dict) else {}

    def record_sync(self, connector_id: str, files: dict[str, Any],
                    last_sync: dict[str, Any]) -> None:
        """Replace the fingerprint map and store the run summary atomically."""
        with self._lock:
            record = self._find(connector_id)
            if record is None:
                return
            record["sync_state"] = {"files": dict(files),
                                    "updated_at": last_sync.get("at")}
            record["last_sync"] = dict(last_sync)
            self._save()


def get_store(request) -> ConnectorStore:
    """Lazy singleton on app.state so create_app stays untouched."""
    store = getattr(request.app.state, "connector_store", None)
    if store is None:
        store = shared_store(request.app.state.settings.data_root)
        request.app.state.connector_store = store
    return store
