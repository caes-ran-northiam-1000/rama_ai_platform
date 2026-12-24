"""Runtime settings.

Precedence: environment variables (``RAMA_*``) > ``config.json`` > defaults.
The legacy ``config.json`` layout (paths/model/generation/communication/
retrieval) is read unchanged; network options live in a new ``server``
section so existing profiles keep working.

When the resolved config file is the project-root ``config.json`` and
``<root>/main_configs/admin/config.json`` exists, the admin file is
deep-merged OVER the root config (admin wins per key) before env overrides
are applied — this matches the documented "admin shadows" intent shared by
``api_rama`` and the RCS client.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
from urllib.parse import urlparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .data_paths import canonical_data_root

log = logging.getLogger("rama.settings")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().casefold() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    project_root: Path
    data_root: Path
    users_root: Path
    feedback_path: Path
    knowledge_paths: list[Path]
    raw: dict[str, Any] = field(default_factory=dict)

    # network / security
    host: str = "127.0.0.1"
    port: int = 8798
    public_url: str = ""                       # e.g. https://rama.example.com
    allowed_hosts: list[str] = field(default_factory=lambda: ["127.0.0.1", "localhost"])
    cors_origins: list[str] = field(default_factory=list)
    trusted_proxies: list[str] = field(default_factory=list)
    tls_certfile: str | None = None
    tls_keyfile: str | None = None
    cookie_secure: bool = False
    registration_open: bool = True
    require_email_verification: bool = False
    guest_chat: bool = False
    max_upload_mb: int = 50
    max_body_mb: int = 8
    login_rate_per_minute: int = 10
    api_rate_per_minute: int = 120
    registration_limit_per_hour: int = 10
    session_idle_seconds: int = 7 * 86400        # idle timeout (OWASP ASVS)
    session_absolute_seconds: int = 30 * 86400   # absolute max lifetime
    generation_concurrency: int = 2
    allowed_model_hosts: list[str] = field(default_factory=lambda: ["127.0.0.1", "localhost"])
    vision_enabled: bool = True
    vision_url: str = "http://127.0.0.1:8080"
    vision_model: str = "local-vision"
    vision_helper_model_id: str | None = None
    vision_model_path: Path | None = None
    vision_projector_path: Path | None = None
    vision_port: int = 8080
    github_client_id: str = ""
    secret_key: str = ""

    @property
    def is_https(self) -> bool:
        return bool(self.tls_certfile) or self.public_url.startswith("https://")

    def section(self, name: str) -> dict[str, Any]:
        value = self.raw.get(name)
        return dict(value) if isinstance(value, dict) else {}


def _resolve(root: Path, value: str | None, default: str) -> Path:
    path = Path(value or default).expanduser()
    return path if path.is_absolute() else (root / path)


def _resolve_data_path(data_root: Path, value: str | None, default: str,
                       legacy: str) -> Path:
    path = Path(value or default).expanduser()
    if path.is_absolute():
        return path
    candidate = data_root / path
    legacy_path = data_root / legacy
    return candidate if candidate.exists() or not legacy_path.exists() else legacy_path


def _legacy_knowledge_path(p: Path) -> Path:
    """Legacy config.json pointed at rama_data_room/knowledge_store/... while the shipped corpus
    lives in rama_data_room/knowledge_source/...; fall back to the sibling when only it exists."""
    if not p.exists() and "knowledge_store" in p.parts:
        alt = Path(*["knowledge_source" if part == "knowledge_store" else part for part in p.parts])
        if alt.exists():
            log.warning("knowledge path %s not found; using %s", p, alt)
            return alt
    return p


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` over ``base`` (override wins).

    Dict values merge key-by-key; any other type (lists, scalars) is
    replaced wholesale by the override value.
    """
    out = dict(base)
    for key, value in override.items():
        existing = out.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            out[key] = _deep_merge(existing, value)
        else:
            out[key] = value
    return out


def _admin_config_overlay(root: Path, cfg_file: Path) -> dict[str, Any] | None:
    """Return the ``main_configs/admin/config.json`` overlay, if applicable.

    Only applies when ``cfg_file`` IS the project-root ``config.json``
    (i.e. the default resolution, not an explicit ``RAMA_CONFIG``/arg
    override pointing elsewhere) and the admin file exists.
    """
    # Variant overlays: config_v4.json -> main_configs/admin/v4/config.json,
    # config_v5.json -> main_configs/admin/v5/config.json; the legacy flat
    # admin/config.json still applies to the default config.json only.
    variant = cfg_file.stem[len("config_"):] if cfg_file.stem.startswith("config_") else ""
    config_root = cfg_file.parent if cfg_file.parent.name == "config" else root
    if variant and cfg_file.name != "config.json":
        variant_cfg = config_root / "main_configs" / "admin" / variant / "config.json"
        if variant_cfg.is_file():
            admin_cfg = variant_cfg
            try:
                data = json.loads(admin_cfg.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                log.warning("could not parse %s; ignoring admin config overlay",
                            admin_cfg)
                return None
            if not isinstance(data, dict):
                return None
            log.info("merged admin config overlay %s over %s", admin_cfg, cfg_file)
            return data
    try:
        if cfg_file.resolve() != (config_root / "config.json").resolve():
            return None
    except OSError:
        return None
    admin_cfg = config_root / "main_configs" / "admin" / "config.json"
    if not admin_cfg.is_file():
        return None
    try:
        data = json.loads(admin_cfg.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("could not parse %s; ignoring admin config overlay",
                    admin_cfg)
        return None
    if not isinstance(data, dict):
        return None
    log.info("merged admin config overlay %s over %s", admin_cfg, cfg_file)
    return data


def load_settings(config_path: str | Path | None = None, project_root: str | Path | None = None) -> Settings:
    root = Path(project_root or os.environ.get("RAMA_PROJECT_ROOT") or Path.cwd()).resolve()
    canonical_cfg = root / "config" / "config.json"
    legacy_cfg = root / "config.json"
    default_cfg = canonical_cfg if canonical_cfg.is_file() or not legacy_cfg.is_file() else legacy_cfg
    cfg_file = Path(config_path or os.environ.get("RAMA_CONFIG") or default_cfg)
    raw: dict[str, Any] = {}
    if cfg_file.is_file():
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    overlay = _admin_config_overlay(root, cfg_file)
    if overlay:
        raw = _deep_merge(raw, overlay)
    paths = raw.get("paths", {}) if isinstance(raw.get("paths"), dict) else {}
    server = raw.get("server", {}) if isinstance(raw.get("server"), dict) else {}

    enforce_data_root = bool(server.get("enforce_canonical_data_root", False))
    canonical_root = canonical_data_root(root)
    requested_root = os.environ.get("RAMA_DATA_ROOT") or server.get("data_root")
    if enforce_data_root:
        if os.environ.get("RAMA_DATA_ROOT"):
            override = Path(os.environ["RAMA_DATA_ROOT"]).expanduser().resolve()
            if override != canonical_root:
                raise ValueError(
                    "RAMA_DATA_ROOT conflicts with the enforced canonical data root "
                    f"({canonical_root}); remove the override.")
        data_root = canonical_root
    else:
        data_root = _resolve(root, requested_root, str(canonical_root))
    users_override = os.environ.get("RAMA_USERS_ROOT")
    if enforce_data_root and users_override:
        override = Path(users_override).expanduser().resolve()
        canonical_users = (data_root / "platform" / "users").resolve()
        if override != canonical_users:
            raise ValueError(
                "RAMA_USERS_ROOT conflicts with the enforced local account store "
                f"({canonical_users}); remove the override.")
    if enforce_data_root:
        users_root = data_root / "platform" / "users"
        feedback_path = data_root / "platform" / "feedback" / "feedback.jsonl"
        configured_knowledge = paths.get("knowledge_store") or "knowledge_store"
        knowledge_values = configured_knowledge if isinstance(configured_knowledge, list) \
            else [configured_knowledge]
        knowledge_paths = []
        for value in knowledge_values:
            candidate = Path(value).expanduser()
            resolved = (candidate if candidate.is_absolute() else data_root / candidate).resolve()
            if not resolved.is_relative_to(data_root.resolve()):
                raise ValueError("Configured knowledge inputs must remain inside the canonical data root.")
            knowledge_paths.append(resolved)
    else:
        users_root = (_resolve(root, users_override, "users") if users_override else
                      _resolve_data_path(data_root, paths.get("users_store"), "users", "users"))
        feedback_path = _resolve_data_path(
            data_root, paths.get("feedback_store"), "feedback/feedback.jsonl",
            "feedback/feedback.jsonl")
        knowledge = paths.get("knowledge_store") or "data/knowledge_store"
        knowledge_list = knowledge if isinstance(knowledge, list) else [knowledge]
        knowledge_paths = list(dict.fromkeys(
            _legacy_knowledge_path(_resolve(root, k, k)) for k in knowledge_list))
    s = Settings(
        project_root=root,
        data_root=data_root,
        users_root=users_root,
        feedback_path=feedback_path,
        knowledge_paths=knowledge_paths,
        raw=raw,
    )
    s.host = os.environ.get("RAMA_HOST", server.get("host", s.host))
    s.port = int(os.environ.get("RAMA_PORT", server.get("port", s.port)))
    s.public_url = os.environ.get("RAMA_PUBLIC_URL", server.get("public_url", "")).rstrip("/")
    vision = raw.get("vision") if isinstance(raw.get("vision"), dict) else {}
    vision_helper = vision.get("helper") if isinstance(vision.get("helper"), dict) else {}
    s.vision_enabled = _env_bool("RAMA_VISION_ENABLED", bool(vision.get("enabled", True)))
    s.vision_url = os.environ.get("RAMA_VISION_URL", str(vision_helper.get("url", vision.get("url", "http://127.0.0.1:8080")))).rstrip("/")
    s.vision_model = os.environ.get("RAMA_VISION_MODEL", str(vision_helper.get("model", vision.get("model", "local-vision"))))
    s.vision_helper_model_id = str(vision.get("helper_model_id") or "") or None
    s.vision_port = int(os.environ.get("RAMA_VISION_PORT", str(vision.get("port") or urlparse(s.vision_url).port or 8080)))
    default_vision = root / "default_vision"
    s.vision_model_path = _resolve(root, os.environ.get("RAMA_VISION_MODEL_PATH") or vision_helper.get("model_path") or vision.get("model_path"), str(default_vision / "default.gguf"))
    s.vision_projector_path = _resolve(root, os.environ.get("RAMA_VISION_PROJECTOR_PATH") or vision_helper.get("projector_path") or vision.get("projector_path"), str(default_vision / "default.mmproj"))
    s.allowed_hosts = _env_list("RAMA_ALLOWED_HOSTS", server.get("allowed_hosts", s.allowed_hosts))
    s.cors_origins = _env_list("RAMA_CORS_ORIGINS", server.get("cors_origins", []))
    s.trusted_proxies = _env_list("RAMA_TRUSTED_PROXIES", server.get("trusted_proxies", []))
    s.tls_certfile = os.environ.get("RAMA_TLS_CERT", server.get("tls_certfile"))
    s.tls_keyfile = os.environ.get("RAMA_TLS_KEY", server.get("tls_keyfile"))
    s.registration_open = _env_bool("RAMA_REGISTRATION_OPEN", server.get("registration_open", True))
    s.require_email_verification = _env_bool(
        "RAMA_REQUIRE_EMAIL_VERIFICATION", server.get("require_email_verification", False))
    s.guest_chat = _env_bool("RAMA_GUEST_CHAT", server.get("guest_chat", False))
    s.max_upload_mb = int(os.environ.get("RAMA_MAX_UPLOAD_MB", server.get("max_upload_mb", 50)))
    s.max_body_mb = int(os.environ.get("RAMA_MAX_BODY_MB", server.get("max_body_mb", 8)))
    s.login_rate_per_minute = int(os.environ.get("RAMA_LOGIN_RATE", server.get("login_rate_per_minute", 10)))
    s.api_rate_per_minute = int(os.environ.get("RAMA_API_RATE", server.get("api_rate_per_minute", 120)))
    s.registration_limit_per_hour = int(server.get("registration_limit_per_hour", 10))
    if s.registration_limit_per_hour < 1:
        raise ValueError("server.registration_limit_per_hour must be at least 1")
    s.session_idle_seconds = int(os.environ.get("RAMA_SESSION_IDLE", server.get("session_idle_seconds", 7 * 86400)))
    s.session_absolute_seconds = int(os.environ.get("RAMA_SESSION_ABSOLUTE", server.get("session_absolute_seconds", 30 * 86400)))
    s.generation_concurrency = int(os.environ.get(
        "RAMA_GENERATION_CONCURRENCY", server.get("generation_concurrency", 2)))
    s.allowed_model_hosts = _env_list(
        "RAMA_ALLOWED_MODEL_HOSTS", server.get("allowed_model_hosts", s.allowed_model_hosts))
    s.cookie_secure = _env_bool("RAMA_COOKIE_SECURE", server.get("cookie_secure", s.is_https))
    if s.public_url:
        host = urlparse(s.public_url).hostname
        if host and host not in s.allowed_hosts:
            s.allowed_hosts.append(host)
    s.data_root.mkdir(parents=True, exist_ok=True)
    integrations = raw.get("integrations") if isinstance(raw.get("integrations"), dict) else {}
    github_integration = integrations.get("github") if isinstance(integrations.get("github"), dict) else {}
    s.github_client_id = str(
        os.environ.get("RAMA_GITHUB_CLIENT_ID")
        or github_integration.get("client_id")
        or server.get("github_client_id")
        or ""
    ).strip()
    s.secret_key = os.environ.get("RAMA_SECRET_KEY") or _persistent_secret(s.data_root)
    return s


def _persistent_secret(data_root: Path) -> str:
    path = data_root / ".secret_key"
    if path.is_file():
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return value
