"""Local account, session, recovery, and user-scoped conversation storage."""
from __future__ import annotations

import base64
import csv
try:
    import fcntl
except ImportError:  # Windows — msvcrt.locking is the equivalent primitive
    fcntl = None
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, UTC
from pathlib import Path
from collections.abc import Iterator


RECOVERY_FIELDS = (
    "request_id", "timestamp", "lookup_type", "lookup_value", "username",
    "first_name", "last_name", "email", "phone", "user_id", "request_message",
    "request_status", "processed_at", "processed_by",
)
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
CONVERSATION_ID_RE = re.compile(r"^chat_[a-f0-9]{32}$")
SESSION_COOKIE = "rama_session"
SESSION_SECONDS = 12 * 60 * 60
SESSION_ABSOLUTE_SECONDS = int(os.environ.get("RAMA_SESSION_ABSOLUTE", 30 * 86400))


def _flock_ex(handle) -> None:
    """Exclusive advisory lock — fcntl on POSIX, msvcrt on Windows, no-op
    elsewhere (single-process deployments still get atomic-rename safety)."""
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        return
    try:
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
    except (ImportError, OSError):
        pass


def _flock_un(handle) -> None:
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return
    try:
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    except (ImportError, OSError):
        pass
REMEMBER_SESSION_SECONDS = 30 * 24 * 60 * 60
RESET_SECONDS = 60 * 60
VERIFICATION_SECONDS = 15 * 60
EMAIL_OTP_SECONDS = 10 * 60
EMAIL_OTP_RESEND_COOLDOWN_SECONDS = 60
VERIFICATION_MAX_ATTEMPTS = 5
VERIFICATION_REQUEST_LIMIT = 3
VERIFICATION_REQUEST_WINDOW_SECONDS = 60 * 60
RECOVERY_LIMIT = 5
RECOVERY_WINDOW_SECONDS = 60 * 60
MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 15 * 60
PASSWORD_MIN_CHARS = 12
ADMIN_KEY_MIN_CHARS = 16
ADMIN_KEY_MAX_CHARS = 256


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 1 << 15, 8, 1
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
        dklen=64, maxmem=64 * 1024 * 1024,
    )
    return "scrypt${}${}${}${}${}".format(
        n, r, p,
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def _normalize_phone(phone: str) -> str:
    """Strip formatting, keep leading + and digits (A84/A87)."""
    phone = (phone or "").strip()
    digits = re.sub(r"[^0-9+]", "", phone)
    if digits.startswith("+"):
        return "+" + digits[1:]
    return digits


def _verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_value, expected_value = encoded.split("$", 5)
        if algorithm != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_value.encode("ascii"))
        expected = base64.urlsafe_b64decode(expected_value.encode("ascii"))
        # clamp attacker-controlled scrypt params (stored hash could be crafted)
        n_i, r_i, p_i = int(n), int(r), int(p)
        if not (1 <= n_i <= 2**20 and 1 <= r_i <= 32 and 1 <= p_i <= 16):
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=n_i, r=r_i, p=p_i,
            dklen=len(expected), maxmem=64 * 1024 * 1024,
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, UnicodeError):
        return False


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class ConversationConflict(Exception):
    pass


class AccountStore:
    def __init__(self, users_root: str | Path, *,
                 registration_limit_per_hour: int | None = None):
        self.registration_limit_per_hour = (
            self.REGISTER_LIMIT if registration_limit_per_hour is None
            else max(1, int(registration_limit_per_hour)))
        self.users_root = Path(users_root).expanduser().resolve()
        self.users_root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.users_root, 0o700)
        user_data = self.users_root / "user_data"
        for sub in ("guest_users", "users", "admin"):
            (user_data / sub).mkdir(parents=True, exist_ok=True)
            os.chmod(user_data / sub, 0o700)
        guest_readme = user_data / "guest_users" / "README.md"
        if not guest_readme.exists():
            guest_readme.write_text(
                "Guest sessions are not tracked server-side.\n"
                "Guest conversations live in the browser's localStorage only.\n",
                encoding="utf-8",
            )
        self.database_path = self.users_root / "accounts.sqlite3"
        self.recovery_path = self.users_root.parent / "user_requests" / "master_key_request.tsv"
        self._session_cache = {}   # token_hash -> (cached_at, expires_at, user, csrf)
        self._session_cache_lock = __import__("threading").Lock()
        self._last_session_sweep = 0.0
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path, timeout=10, factory=_ClosingConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = DELETE")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    email TEXT UNIQUE COLLATE NOCASE,
                    phone TEXT,
                    email_verified INTEGER NOT NULL DEFAULT 0,
                    phone_verified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    account_status TEXT NOT NULL,
                    is_admin INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    session_id TEXT UNIQUE,
                    csrf_token TEXT NOT NULL,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions(user_id);
                CREATE TABLE IF NOT EXISTS login_attempts (
                    lookup_hash TEXT PRIMARY KEY,
                    attempts INTEGER NOT NULL,
                    window_started REAL NOT NULL,
                    blocked_until REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS login_attempts_window_idx ON login_attempts(window_started);
                CREATE TABLE IF NOT EXISTS reset_tokens (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL
                );
                CREATE TABLE IF NOT EXISTS recovery_requests (
                    request_id TEXT PRIMARY KEY,
                    user_id TEXT,
                    timestamp TEXT NOT NULL,
                    request_status TEXT NOT NULL,
                    processed_at TEXT,
                    processed_by TEXT,
                    contact_verified INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS recovery_challenges (
                    challenge_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL REFERENCES recovery_requests(request_id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    channel TEXT NOT NULL CHECK(channel IN ('email', 'phone')),
                    destination TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL,
                    attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS verification_codes (
                    challenge_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                    channel TEXT NOT NULL CHECK(channel IN ('email', 'phone')),
                    destination TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    used_at REAL,
                    attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS verification_user_idx ON verification_codes(user_id, channel);
                CREATE TABLE IF NOT EXISTS recovery_limits (
                    lookup_hash TEXT PRIMARY KEY,
                    attempts INTEGER NOT NULL,
                    window_started REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admin_audit (
                    audit_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    admin_user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    request_id TEXT,
                    subject_user_id TEXT
                );
                CREATE INDEX IF NOT EXISTS admin_audit_time_idx ON admin_audit(timestamp);
                CREATE TABLE IF NOT EXISTS admin_keys (
                    key_id INTEGER PRIMARY KEY CHECK(key_id = 1),
                    master_key_hash TEXT NOT NULL,
                    access_key_hash TEXT NOT NULL,
                    configured_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_counters (
                    subject TEXT NOT NULL,
                    day TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    tokens INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (subject, day)
                );
                CREATE TABLE IF NOT EXISTS feedback_links (
                    feedback_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS feedback_links_user_idx ON feedback_links(user_id);
            """)
            user_columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)")}
            for name in ("email_verified", "phone_verified", "email_verification_required"):
                if name not in user_columns:
                    connection.execute(f"ALTER TABLE users ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
            recovery_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(recovery_requests)")
            }
            if "contact_verified" not in recovery_columns:
                connection.execute(
                    "ALTER TABLE recovery_requests ADD COLUMN contact_verified INTEGER NOT NULL DEFAULT 0"
                )
            session_columns = {row["name"] for row in connection.execute("PRAGMA table_info(sessions)")}
            for col in ("last_seen_at", "absolute_expires_at"):
                if col not in session_columns:
                    connection.execute(f"ALTER TABLE sessions ADD COLUMN {col} REAL")
            if "session_id" not in session_columns:
                connection.execute("ALTER TABLE sessions ADD COLUMN session_id TEXT")
            for row in connection.execute("SELECT token_hash FROM sessions WHERE session_id IS NULL"):
                connection.execute(
                    "UPDATE sessions SET session_id=? WHERE token_hash=?",
                    (uuid.uuid4().hex, row["token_hash"]),
                )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS sessions_session_id_idx ON sessions(session_id)"
            )
        os.chmod(self.database_path, 0o600)
        self.recovery_path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.recovery_path.parent, 0o700)
        if not self.recovery_path.exists():
            with self.recovery_path.open("w", encoding="utf-8", newline="") as handle:
                csv.writer(handle, delimiter="\t", lineterminator="\n").writerow(RECOVERY_FIELDS)
        os.chmod(self.recovery_path, 0o600)
        os.chmod(self.recovery_path, 0o600)

    @contextmanager
    def _recovery_lock(self) -> Iterator[None]:
        lock_path = self.recovery_path.with_name(f".{self.recovery_path.name}.lock")
        with lock_path.open("a+", encoding="utf-8") as handle:
            os.chmod(lock_path, 0o600)
            _flock_ex(handle)
            try:
                yield
            finally:
                _flock_un(handle)

    def _user_role_dir(self, user_id: str) -> str:
        """Server-side role lookup used only for brand-new user dirs."""
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT is_admin FROM users WHERE user_id=?", (user_id,),
                ).fetchone()
            return "admin" if row and row["is_admin"] else "users"
        except Exception:
            return "users"

    def _user_directory(self, user_id: str, role: str | None = None) -> Path:
        if not re.fullmatch(r"usr_[a-f0-9]{32}", user_id):
            raise ValueError("Invalid user identifier.")
        user_data = self.users_root / "user_data"
        # Existence-first: data lives wherever it was placed (admin/, users/,
        # or the legacy flat dir). This keeps reads working across role
        # changes and the migration fallback without DB hits per request.
        for sub in ("admin", "users"):
            candidate = (user_data / sub / user_id).resolve()
            if candidate.parent != (user_data / sub).resolve():
                raise ValueError("Invalid user storage path.")
            if candidate.exists():
                return candidate
        legacy = (self.users_root / user_id).resolve()
        if legacy.parent != self.users_root:
            raise ValueError("Invalid user storage path.")
        if legacy.exists():
            return legacy
        # Brand-new user: place under the role-appropriate subdir.
        role_dir = (user_data / (role if role in {"admin", "users"} else self._user_role_dir(user_id))).resolve()
        fresh = (role_dir / user_id).resolve()
        if fresh.parent != role_dir:
            raise ValueError("Invalid user storage path.")
        return fresh

    # -- unified per-user config.json -------------------------------------
    _CONFIG_SECTIONS = ("profile", "auth", "preferences", "app")

    def _config_path(self, user_id: str) -> Path:
        return self._user_directory(user_id) / "config.json"

    def _read_legacy(self, directory: Path, name: str) -> dict:
        try:
            data = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def load_user_config(self, user_id: str) -> dict:
        """Merged view: config.json wins, legacy profile/auth/preferences fill gaps."""
        directory = self._user_directory(user_id)
        merged = {"profile": {}, "auth": {}, "preferences": {}}
        for name in self._CONFIG_SECTIONS:
            merged[name] = self._read_legacy(directory, name)
        cfg_path = directory / "config.json"
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(cfg, dict):
                    for name in self._CONFIG_SECTIONS:
                        sec = cfg.get(name)
                        if isinstance(sec, dict):
                            merged[name].update(sec)
            except (OSError, json.JSONDecodeError) as exc:
                import sys
                print(f"[accounts] corrupt config.json for {directory}: {exc}", file=sys.stderr)
            except Exception:
                pass
        return merged

    def save_user_config(self, user_id: str, section: str, values: dict) -> None:
        """Write one section into config.json and remove the legacy file."""
        if section not in self._CONFIG_SECTIONS:
            raise ValueError("Invalid config section.")
        directory = self._user_directory(user_id)
        directory.mkdir(parents=True, exist_ok=True)
        cfg_path = directory / "config.json"
        cfg = {}
        if cfg_path.is_file():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                cfg = {}
        if not isinstance(cfg, dict):
            cfg = {}
        sec = cfg.get(section)
        if not isinstance(sec, dict):
            sec = {}
        sec.update(values)
        cfg[section] = sec
        _write_json(cfg_path, cfg)
        legacy = directory / f"{section}.json"
        try:
            legacy.unlink(missing_ok=True)
        except OSError:
            pass

    def migrate_user_config(self, user_id: str) -> bool:
        """One-time: fold legacy files into config.json. Returns True if migrated."""
        directory = self._user_directory(user_id)
        if (directory / "config.json").is_file():
            return False
        data = {name: self._read_legacy(directory, name) for name in self._CONFIG_SECTIONS}
        if not any(data.values()):
            return False
        _write_json(directory / "config.json", data)
        for name in self._CONFIG_SECTIONS:
            try:
                (directory / f"{name}.json").unlink(missing_ok=True)
            except OSError:
                pass
        return True

    def _public_user(self, row: sqlite3.Row) -> dict:
        # single config read for avatar + profile fields (was two full reads)
        profile: dict = {}
        try:
            profile = self.load_user_config(row["user_id"]).get("profile") or {}
        except Exception:
            pass
        avatar = profile.get("avatar") or None
        value = {
            "user_id": row["user_id"],
            "username": row["username"],
            "email": row["email"],
            "phone": row["phone"],
            "email_verified": bool(row["email_verified"]) if "email_verified" in row.keys() else False,
            "phone_verified": bool(row["phone_verified"]) if "phone_verified" in row.keys() else False,
            "email_verification_required": bool(row["email_verification_required"]) if "email_verification_required" in row.keys() else False,
            "verification_required": bool(
                (row["email_verification_required"] if "email_verification_required" in row.keys() else 0)
                and not ((row["email_verified"] if "email_verified" in row.keys() else 0)
                         or (row["phone_verified"] if "phone_verified" in row.keys() else 0))
            ),
            "created_at": row["created_at"],
            "account_status": row["account_status"],
            "is_admin": bool(row["is_admin"]),
        }
        verified = not value["verification_required"]
        value["tier"] = "full" if verified else "basic"
        value["access_level"] = "Full Access" if verified else "Basic Access"
        permissions = ["chat", "account"]
        if verified:
            permissions += ["models", "settings", "conversations", "data", "observability"]
        if value["is_admin"]:
            permissions.append("admin")
        value["permissions"] = permissions
        value.update({
            "first_name": profile.get("first_name", ""),
            "last_name": profile.get("last_name", ""),
            "avatar": avatar,
        })
        return value

    def register(
        self,
        *,
        first_name: str,
        last_name: str,
        username: str,
        email: str,
        phone: str,
        password: str,
        confirm_password: str,
    ) -> tuple[dict, str, str]:
        values = (first_name, last_name, username, email, phone, password, confirm_password)
        if any(not isinstance(value, str) for value in values):
            raise ValueError("Registration fields must be text.")
        first_name, last_name = first_name.strip(), last_name.strip()
        username = username.strip()
        email, phone = email.strip(), phone.strip()
        if not first_name or len(first_name) > 100 or not last_name or len(last_name) > 100:
            raise ValueError("Enter a valid first and last name.")
        if not USERNAME_RE.fullmatch(username):
            raise ValueError("Username must be 3 to 32 characters and use letters, numbers, dots, underscores, or hyphens.")
        email = email.strip().lower()
        if not email or len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Enter a valid email address.")
        phone = _normalize_phone(phone)
        if phone and not re.fullmatch(r"\+?[0-9 ()-]{7,32}", phone):
            raise ValueError("Enter a valid phone number.")
        if len(password) < PASSWORD_MIN_CHARS or len(password) > 1024:
            raise ValueError(f"Password must be at least {PASSWORD_MIN_CHARS} characters.")
        if password != confirm_password:
            raise ValueError("Password and confirmation do not match.")

        user_id = f"usr_{uuid.uuid4().hex}"
        created_at = _utc_now()
        # New accounts always land in user_data/users/ — admin/ is only used
        # when _user_role_dir resolves an existing admin whose dir is missing.
        # DB is_admin (computed under BEGIN IMMEDIATE below) is authoritative.
        directory = self._user_directory(user_id)
        staging = self.users_root / f".register_{uuid.uuid4().hex}"
        profile = {
            "user_id": user_id, "first_name": first_name, "last_name": last_name,
            "username": username, "email": email or None, "phone": phone or None,
            "created_at": created_at, "account_status": "active",
        }
        password_hash = _hash_password(password)
        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = time.time()
        try:
            staging.mkdir(mode=0o700)
            _write_json(staging / "config.json", {
                "profile": profile,
                "auth": {"password_hash": password_hash,
                         "password_updated_at": created_at,
                         "failed_login_attempts": 0},
                "preferences": {"language": "en", "theme": "dark", "timezone": "UTC",
                                "streaming_enabled": True, "memory_enabled": False},
            })
            (staging / "conversations").mkdir(mode=0o700)
            (staging / "memory").mkdir(mode=0o700)
            (staging / "files").mkdir(mode=0o700)
            _write_json(staging / "conversations" / "conversations_index.json", {"conversations": []})
            _write_json(staging / "memory" / "memory_metadata.json", {"enabled": False})
            os.replace(staging, directory)
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                is_admin = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
                connection.execute(
                    "INSERT INTO users(user_id, username, email, phone, created_at, account_status, is_admin, email_verification_required) "
                    "VALUES (?, ?, ?, ?, ?, 'active', ?, 1)",
                    (user_id, username, email, phone or None, created_at, int(is_admin)),
                )
                connection.execute(
                    "INSERT INTO sessions(token_hash, session_id, csrf_token, user_id, created_at, expires_at, last_seen_at, absolute_expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (hashlib.sha256(session_token.encode()).hexdigest(), uuid.uuid4().hex, csrf_token, user_id,
                     now, now + SESSION_SECONDS, now, now + SESSION_ABSOLUTE_SECONDS),
                )
                connection.commit()
        except sqlite3.IntegrityError as exc:
            if directory.exists():
                import shutil
                shutil.rmtree(directory)
            raise ValueError("Username or email is already in use.") from exc
        except Exception:
            if staging.exists():
                import shutil
                shutil.rmtree(staging)
            if directory.exists():
                import shutil
                shutil.rmtree(directory)
            raise
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return self._public_user(row), session_token, csrf_token

    REGISTER_LIMIT = 10
    REGISTER_WINDOW_SECONDS = 60 * 60

    def register_rate_limited(self, ip: str | None) -> bool:
        """True when this IP exceeded the hourly registration cap."""
        if ip:
            try:
                if ipaddress.ip_address(ip).is_loopback:
                    return False
            except ValueError:
                pass
        if not ip:
            return False
        lookup_hash = hashlib.sha256(f"register:ip:{ip}".encode()).hexdigest()
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts, window_started, blocked_until FROM login_attempts WHERE lookup_hash=?",
                (lookup_hash,),
            ).fetchone()
            if row and row["blocked_until"] > now:
                return True
            if row and now - row["window_started"] < self.REGISTER_WINDOW_SECONDS:
                attempts, started = row["attempts"], row["window_started"]
            else:
                attempts, started = 0, now
            if attempts >= self.registration_limit_per_hour:
                connection.execute(
                    "UPDATE login_attempts SET blocked_until=? WHERE lookup_hash=?",
                    (now + self.REGISTER_WINDOW_SECONDS, lookup_hash),
                )
                connection.commit()
                return True
            connection.execute(
                "INSERT INTO login_attempts(lookup_hash, attempts, window_started, blocked_until) "
                "VALUES (?, ?, ?, 0) ON CONFLICT(lookup_hash) DO UPDATE SET "
                "attempts=excluded.attempts, window_started=excluded.window_started",
                (lookup_hash, attempts + 1, started),
            )
            connection.commit()
        return False

    def clear_register_attempts(self, ip: str | None) -> None:
        if not ip:
            return
        lookup_hash = hashlib.sha256(f"register:ip:{ip}".encode()).hexdigest()
        try:
            with self._connect() as connection:
                connection.execute("DELETE FROM login_attempts WHERE lookup_hash=?", (lookup_hash,))
        except Exception:
            pass

    def _record_failed_login(self, lookup: str) -> None:
        lookup_hash = hashlib.sha256(lookup.casefold().encode("utf-8")).hexdigest()
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts, window_started FROM login_attempts WHERE lookup_hash = ?",
                (lookup_hash,),
            ).fetchone()
            attempts = row["attempts"] + 1 if row and now - row["window_started"] < LOGIN_WINDOW_SECONDS else 1
            window_started = row["window_started"] if row and attempts > 1 else now
            blocked_until = now + LOGIN_WINDOW_SECONDS if attempts >= MAX_LOGIN_ATTEMPTS else 0
            connection.execute(
                "DELETE FROM login_attempts WHERE window_started < ?",
                (now - LOGIN_WINDOW_SECONDS,),
            )
            connection.execute(
                "INSERT INTO login_attempts(lookup_hash, attempts, window_started, blocked_until) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(lookup_hash) DO UPDATE SET attempts=excluded.attempts, "
                "window_started=excluded.window_started, blocked_until=excluded.blocked_until",
                (lookup_hash, attempts, window_started, blocked_until),
            )
            connection.commit()

    def login(self, username: str, password: str, remember: bool = False, ip: str | None = None) -> tuple[dict, str, str, int]:
        if not isinstance(username, str) or not isinstance(password, str) or not isinstance(remember, bool):
            raise ValueError("Invalid login request.")
        username = username.strip()
        lookup_hash = hashlib.sha256(username.casefold().encode("utf-8")).hexdigest()
        # No IP-based throttle: the server is loopback-bound so every client
        # shares 127.0.0.1 — an IP bucket would let 5 bad logins for ANY
        # username lock out the whole app. Per-username throttling remains.
        ip_lookup = None
        ip_hash = None
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")  # atomic throttle-check + lookup
            hashes = [h for h in (lookup_hash, ip_hash) if h]
            marks = ",".join("?" for _ in hashes)
            attempt = connection.execute(
                f"SELECT blocked_until FROM login_attempts WHERE lookup_hash IN ({marks})",
                hashes,
            ).fetchall()
            loopback = False
            if ip:
                try:
                    loopback = ipaddress.ip_address(ip).is_loopback
                except ValueError:
                    loopback = False
            if not loopback and any(a["blocked_until"] > now for a in attempt):
                raise ValueError("Username or password is incorrect, or sign-in is temporarily unavailable.")
            row = connection.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
        if not row or row["account_status"] != "active":
            self._record_failed_login(username)
            raise ValueError("Username or password is incorrect, or sign-in is temporarily unavailable.")
        try:
            auth = self.load_user_config(row["user_id"])["auth"]
            if not auth:
                raise ValueError("empty")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise RuntimeError("Account credentials are unavailable; contact the administrator.") from exc
        if not _verify_password(password, str(auth.get("password_hash") or "")):
            self._record_failed_login(username)
            raise ValueError("Username or password is incorrect, or sign-in is temporarily unavailable.")
        with self._connect() as connection:
            connection.execute("DELETE FROM login_attempts WHERE lookup_hash = ?", (lookup_hash,))
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        duration = REMEMBER_SESSION_SECONDS if remember else SESSION_SECONDS
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # opportunistic sweep: expired rows otherwise accumulate forever
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            for table, col in (("verification_codes", "expires_at"),
                               ("recovery_challenges", "expires_at"),
                               ("reset_tokens", "expires_at")):
                try:
                    connection.execute(f"DELETE FROM {table} WHERE {col} <= ?", (now,))
                except Exception:
                    pass  # table may not exist on older schemas
            connection.execute(
                "INSERT INTO sessions(token_hash, session_id, csrf_token, user_id, created_at, expires_at, last_seen_at, absolute_expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (hashlib.sha256(token.encode()).hexdigest(), uuid.uuid4().hex, csrf, row["user_id"], now, now + duration,
                 now, now + SESSION_ABSOLUTE_SECONDS),
            )
            connection.commit()
        self._session_cache.clear()  # new session may change lookup results
        return self._public_user(row), token, csrf, duration

    def dev_session(self, user_id: str | None = None) -> tuple[dict, str, str, int]:
        """Passwordless session for local development (loopback-only route).

        Picks the first active admin (or first active user) when ``user_id``
        is not given. Sessions are real — same cookie/CSRF semantics as login.
        """
        now = time.time()
        with self._connect() as connection:
            if user_id:
                row = connection.execute(
                    "SELECT * FROM users WHERE user_id=? AND account_status='active'",
                    (user_id,)).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM users WHERE account_status='active' "
                    "ORDER BY is_admin DESC, created_at ASC LIMIT 1").fetchone()
        if not row:
            raise ValueError("No active account exists.")
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        duration = REMEMBER_SESSION_SECONDS
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            connection.execute(
                "INSERT INTO sessions(token_hash, session_id, csrf_token, user_id, created_at, expires_at, last_seen_at, absolute_expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (hashlib.sha256(token.encode()).hexdigest(), uuid.uuid4().hex, csrf, row["user_id"], now,
                 now + duration, now, now + SESSION_ABSOLUTE_SECONDS),
            )
            connection.commit()
        self._session_cache.clear()
        return self._public_user(row), token, csrf, duration

    def current_user(self, token: str | None) -> tuple[dict | None, str | None]:
        if not token:
            return None, None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        # TTL cache: every API call pays this; 5s staleness is acceptable
        # because mutations clear the cache explicitly.
        with self._session_cache_lock:
            hit = self._session_cache.get(token_hash)
            if hit and hit[1] > now + 1 and now - hit[0] < 5.0:
                return hit[2], hit[3]
        # periodic sweep (~hourly) so expired rows don't accumulate
        if now - self._last_session_sweep > 3600:
            self._last_session_sweep = now
            try:
                with self._connect() as connection:
                    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            except Exception:
                pass
        now = time.time()
        idle = float(os.environ.get("RAMA_SESSION_IDLE", 7 * 86400))
        absolute = float(os.environ.get("RAMA_SESSION_ABSOLUTE", 30 * 86400))
        with self._connect() as connection:
            row = connection.execute(
                "SELECT users.*, sessions.csrf_token, sessions.expires_at, sessions.created_at AS sess_created, "
                "sessions.last_seen_at, sessions.absolute_expires_at FROM sessions "
                "JOIN users USING(user_id) WHERE sessions.token_hash = ?",
                (token_hash,),
            ).fetchone()
            if not row:
                return None, None
            last_seen = row["last_seen_at"] if row["last_seen_at"] is not None else row["sess_created"]
            abs_exp = row["absolute_expires_at"] if row["absolute_expires_at"] is not None else row["sess_created"] + absolute
            if (row["expires_at"] <= now or row["account_status"] != "active"
                    or (last_seen is not None and now - last_seen > idle)
                    or abs_exp <= now):
                connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                with self._session_cache_lock:
                    self._session_cache.pop(token_hash, None)
                return None, None
            # idle-timeout heartbeat, throttled to one write per minute per session
            if last_seen is None or now - last_seen > 60:
                connection.execute(
                    "UPDATE sessions SET last_seen_at=? WHERE token_hash=?", (now, token_hash))
            user, csrf = self._public_user(row), row["csrf_token"]
        with self._session_cache_lock:
            if len(self._session_cache) > 512:
                self._session_cache.clear()
            self._session_cache[token_hash] = (now, row["expires_at"], user, csrf)
        return user, csrf

    def verify_admin_password(self, admin_user_id: str, password: str) -> None:
        self._require_admin(admin_user_id)
        if not isinstance(password, str) or not password:
            raise PermissionError("Enter your administrator password to authorize this action.")
        lookup = f"admin-reauth:{admin_user_id}"
        lookup_hash = hashlib.sha256(lookup.casefold().encode("utf-8")).hexdigest()
        now = time.time()
        with self._connect() as connection:
            attempt = connection.execute(
                "SELECT blocked_until FROM login_attempts WHERE lookup_hash = ?",
                (lookup_hash,),
            ).fetchone()
        if attempt and attempt["blocked_until"] > now:
            raise PermissionError(
                "Administrator password verification is temporarily unavailable."
            )
        try:
            auth = self.load_user_config(admin_user_id)["auth"]
            if not auth:
                raise ValueError("empty")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            raise RuntimeError(
                "Administrator credentials are unavailable; contact the system operator."
            ) from exc
        if not _verify_password(password, str(auth.get("password_hash") or "")):
            self._record_failed_login(lookup)
            raise PermissionError("Administrator password verification failed.")
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM login_attempts WHERE lookup_hash = ?", (lookup_hash,),
            )

    def admin_keys_status(self, admin_user_id: str) -> dict:
        self._require_admin(admin_user_id)
        with self._connect() as connection:
            configured = connection.execute(
                "SELECT 1 FROM admin_keys WHERE key_id=1",
            ).fetchone() is not None
            first_user = connection.execute(
                "SELECT user_id FROM users ORDER BY rowid LIMIT 1",
            ).fetchone()
        return {
            "configured": configured,
            "can_bootstrap": bool(first_user and first_user["user_id"] == admin_user_id),
        }

    def configure_admin_keys(
        self,
        admin_user_id: str,
        master_key: str,
        access_key: str,
        *,
        bootstrap_password: str = "",
        current_master_key: str = "",
    ) -> None:
        self._require_admin(admin_user_id)
        if (
            not isinstance(master_key, str)
            or not isinstance(access_key, str)
            or not ADMIN_KEY_MIN_CHARS <= len(master_key) <= ADMIN_KEY_MAX_CHARS
            or not ADMIN_KEY_MIN_CHARS <= len(access_key) <= ADMIN_KEY_MAX_CHARS
        ):
            raise ValueError(
                f"Master and access keys must each be {ADMIN_KEY_MIN_CHARS}-"
                f"{ADMIN_KEY_MAX_CHARS} characters."
            )
        if hmac.compare_digest(master_key, access_key):
            raise ValueError("Master and access keys must be different.")

        rotation_lookup = f"admin-key-rotation:{admin_user_id}"
        rotation_lookup_hash = hashlib.sha256(rotation_lookup.casefold().encode("utf-8")).hexdigest()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rotation_attempt = connection.execute(
                "SELECT blocked_until FROM login_attempts WHERE lookup_hash=?",
                (rotation_lookup_hash,),
            ).fetchone()
            if rotation_attempt and rotation_attempt["blocked_until"] > time.time():
                raise PermissionError("Administrator key rotation is temporarily unavailable.")
            existing = connection.execute(
                "SELECT master_key_hash FROM admin_keys WHERE key_id=1",
            ).fetchone()
            if existing is None:
                first_user = connection.execute(
                    "SELECT user_id FROM users ORDER BY rowid LIMIT 1",
                ).fetchone()
                if not first_user or first_user["user_id"] != admin_user_id:
                    raise PermissionError("Only the first account administrator can initialize admin keys.")
                connection.rollback()
                self.verify_admin_password(admin_user_id, bootstrap_password)
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute(
                    "SELECT 1 FROM admin_keys WHERE key_id=1",
                ).fetchone():
                    raise PermissionError("Admin keys were initialized by another request; use the master key to rotate them.")
                configured_at = _utc_now()
                connection.execute(
                    "INSERT INTO admin_keys(key_id, master_key_hash, access_key_hash, configured_at, updated_at) "
                    "VALUES (1, ?, ?, ?, ?)",
                    (_hash_password(master_key), _hash_password(access_key), configured_at, configured_at),
                )
                self._add_admin_audit(connection, admin_user_id, "admin_keys_initialized")
            else:
                if not isinstance(current_master_key, str) or not current_master_key:
                    raise PermissionError("The current master key is required to rotate administrator keys.")
                if not _verify_password(current_master_key, existing["master_key_hash"]):
                    connection.rollback()
                    self._record_failed_login(f"admin-key-rotation:{admin_user_id}")
                    raise PermissionError("Master key verification failed.")
                connection.execute(
                    "DELETE FROM login_attempts WHERE lookup_hash=?",
                    (rotation_lookup_hash,),
                )
                connection.execute(
                    "UPDATE admin_keys SET master_key_hash=?, access_key_hash=?, updated_at=? WHERE key_id=1",
                    (_hash_password(master_key), _hash_password(access_key), _utc_now()),
                )
                self._add_admin_audit(connection, admin_user_id, "admin_keys_rotated")
            connection.commit()

    def verify_admin_access_key(self, admin_user_id: str, key: str, action: str) -> str:
        self._require_admin(admin_user_id)
        if not isinstance(key, str) or not key:
            raise PermissionError("An administrator access key is required.")
        if not isinstance(action, str) or not re.fullmatch(r"[a-z0-9_/-]{1,80}", action):
            raise ValueError("Invalid administrator access action.")

        lookup = f"admin-access-key:{admin_user_id}"
        lookup_hash = hashlib.sha256(lookup.casefold().encode("utf-8")).hexdigest()
        now = time.time()
        with self._connect() as connection:
            attempt = connection.execute(
                "SELECT blocked_until FROM login_attempts WHERE lookup_hash=?",
                (lookup_hash,),
            ).fetchone()
            if attempt and attempt["blocked_until"] > now:
                raise PermissionError("Administrator key verification is temporarily unavailable.")
            keys = connection.execute(
                "SELECT master_key_hash, access_key_hash FROM admin_keys WHERE key_id=1",
            ).fetchone()
        if not keys:
            raise PermissionError("Administrator keys are not configured. Initialize them in the webapp admin settings.")

        key_type = ""
        if _verify_password(key, keys["access_key_hash"]):
            key_type = "access"
        elif _verify_password(key, keys["master_key_hash"]):
            key_type = "master"
        if not key_type:
            self._record_failed_login(lookup)
            raise PermissionError("Administrator key verification failed.")

        with self._connect() as connection:
            connection.execute("DELETE FROM login_attempts WHERE lookup_hash=?", (lookup_hash,))
            self._add_admin_audit(
                connection, admin_user_id,
                f"admin_sensitive_access_{key_type}", request_id=action,
            )
        return key_type

    def logout(self, token: str | None) -> None:
        if not token:
            return
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self._connect() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        with self._session_cache_lock:
            self._session_cache.pop(token_hash, None)

    def invalidate_user_sessions(self, user_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        with self._session_cache_lock:
            self._session_cache.clear()  # cheap: sessions are few per user

    def list_active_sessions(self, user_id: str, current_token: str | None = None) -> list[dict]:
        now = time.time()
        current_hash = hashlib.sha256(current_token.encode()).hexdigest() if current_token else None
        with self._connect() as connection:
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            rows = connection.execute(
                "SELECT session_id, created_at, expires_at, token_hash FROM sessions "
                "WHERE user_id=? AND expires_at>? ORDER BY created_at DESC",
                (user_id, now),
            ).fetchall()
        return [
            {
                "session_id": row["session_id"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "current": row["token_hash"] == current_hash,
            }
            for row in rows
        ]

    def list_sessions(self, user_id: str, current_token: str | None = None) -> list[dict]:
        # alias kept: /api/sessions and tests use both names
        return self.list_active_sessions(user_id, current_token)

    def revoke_other_sessions(self, user_id: str, keep_token: str | None) -> int:
        """Revoke every session except the caller's — used after sensitive account changes."""
        keep_hash = hashlib.sha256(keep_token.encode()).hexdigest() if keep_token else None
        with self._connect() as connection:
            if keep_hash:
                cur = connection.execute(
                    "DELETE FROM sessions WHERE user_id=? AND token_hash != ?", (user_id, keep_hash))
            else:
                cur = connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        with self._session_cache_lock:
            self._session_cache.clear()
        return cur.rowcount

    def revoke_session(self, user_id: str, session_id: str) -> None:
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("Session was not found.")
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM sessions WHERE user_id=? AND session_id=?",
                (user_id, session_id),
            )
        if cursor.rowcount != 1:
            raise ValueError("Session was not found.")
        with self._session_cache_lock:
            self._session_cache.clear()  # revoked session must die immediately

    def set_password(self, user_id: str, password: str, confirmation: str) -> None:
        if not isinstance(password, str) or not isinstance(confirmation, str):
            raise ValueError("Password fields must be text.")
        if len(password) < PASSWORD_MIN_CHARS or len(password) > 1024:
            raise ValueError(f"Password must be at least {PASSWORD_MIN_CHARS} characters.")
        if password != confirmation:
            raise ValueError("Password and confirmation do not match.")
        auth = self.load_user_config(user_id)["auth"]
        auth.update({"password_hash": _hash_password(password), "password_updated_at": _utc_now(), "failed_login_attempts": 0})
        self.save_user_config(user_id, "auth", auth)
        self.invalidate_user_sessions(user_id)

    def get_preferences(self, user_id: str) -> dict:
        defaults = {
            "language": "en", "theme": "dark", "timezone": "UTC",
            "streaming_enabled": True, "memory_enabled": False,
        }
        return {**defaults, **self.load_user_config(user_id)["preferences"]}

    def update_preferences(self, user_id: str, values: dict) -> dict:
        if not isinstance(values, dict):
            raise ValueError("Preferences must be an object.")
        allowed = {"language", "theme", "timezone", "streaming_enabled", "memory_enabled", "font", "color_filter", "filter_brightness", "filter_contrast", "filter_saturation", "density", "flag_attachments_v2", "flag_voice_dictation", "flag_turn_tree", "flag_concept_map_viz",
                   # UI appearance/layout prefs synced from the web app
                   "dark", "sidebar_open", "right_open", "right_width", "canvas_open",
                   "sidebar_width", "text_size", "typeface", "reduced_motion",
                   "high_contrast", "dyslexia_font", "onboarding_done"}
        if set(values) - allowed:
            raise ValueError("Unsupported preference fields.")
        for field in ("language", "theme", "timezone"):
            if field in values and (
                not isinstance(values[field], str) or not values[field].strip() or len(values[field]) > 100
            ):
                raise ValueError(f"{field} must be non-empty text of at most 100 characters.")
        for field in ("streaming_enabled", "memory_enabled",
                      "dark", "sidebar_open", "right_open", "canvas_open",
                      "reduced_motion", "high_contrast", "dyslexia_font", "onboarding_done"):
            if field in values and not isinstance(values[field], bool):
                raise ValueError(f"{field} must be a boolean.")
        for field in ("right_width", "sidebar_width"):
            if field in values:
                v = values[field]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not (200 <= v <= 2000):
                    raise ValueError(f"{field} must be a number between 200 and 2000.")
        # A81: appearance numerics must be real numbers in range — strings or
        # NaN/inf silently break CSS filters downstream
        for field in ("filter_brightness", "filter_contrast", "filter_saturation"):
            if field in values:
                v = values[field]
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 <= v <= 200):
                    raise ValueError(f"{field} must be a number between 0 and 200.")
        for field in ("font", "color_filter", "density", "text_size", "typeface"):
            if field in values and (not isinstance(values[field], str) or len(values[field]) > 50):
                raise ValueError(f"{field} must be text of at most 50 characters.")
        current = self.get_preferences(user_id)
        current.update(values)
        self.save_user_config(user_id, "preferences", dict(current))
        with self._session_cache_lock:
            self._session_cache.clear()
        if "memory_enabled" in values:
            metadata = self._user_directory(user_id) / "memory" / "memory_metadata.json"
            metadata.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            _write_json(
                metadata, {"enabled": current["memory_enabled"]},
            )
        return current

    def update_profile(self, user_id: str, values: dict) -> dict:
        allowed = {"first_name", "last_name", "username", "email", "phone", "avatar"}
        if not isinstance(values, dict) or set(values) - allowed:
            raise ValueError("Unsupported profile fields.")
        directory = self._user_directory(user_id)
        profile = self.load_user_config(user_id)["profile"]
        updated = {**profile, **values}
        for field in ("first_name", "last_name", "username", "email", "phone"):
            value = updated.get(field, "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise ValueError(f"{field} must be text.")
            updated[field] = value.strip()
        updated["phone"] = _normalize_phone(updated.get("phone") or "")
        if updated["phone"] and not re.fullmatch(r"\+?[0-9 ()-]{7,32}", updated["phone"]):
            raise ValueError("Enter a valid phone number.")
        if not updated["first_name"] or not updated["last_name"]:
            raise ValueError("First and last names are required.")
        if len(updated["first_name"]) > 100 or len(updated["last_name"]) > 100 or len(updated["phone"]) > 32:
            raise ValueError("Profile fields exceed their maximum length.")
        if not USERNAME_RE.fullmatch(updated["username"]):
            raise ValueError("Username must be 3 to 32 characters and use letters, numbers, dots, underscores, or hyphens.")
        if updated["email"] and (
            len(updated["email"]) > 254
            or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", updated["email"])
        ):
            raise ValueError("Enter a valid email address.")
        # A53: can't remove the last contact while verification is required
        if not updated["email"] and not updated.get("phone"):
            try:
                row = self._connect().execute(
                    "SELECT email_verification_required FROM users WHERE user_id=?",
                    (user_id,)).fetchone()
                if row and row["email_verification_required"]:
                    raise ValueError("Keep at least one contact method while verification is required.")
            except ValueError:
                raise
            except Exception:
                pass
        avatar = updated.get("avatar")
        if avatar:
            if not isinstance(avatar, str) or not avatar.startswith("data:image/") or len(avatar) > 400_000:
                raise ValueError("Avatar must be an image data URL under 400 KB.")
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT email, phone FROM users WHERE user_id=?", (user_id,),
            ).fetchone()
        if not existing:
            raise ValueError("User account was not found.")
        email_changed = (existing["email"] or "").casefold() != updated["email"].casefold()
        phone_changed = (existing["phone"] or "") != updated["phone"]
        with self._session_cache_lock:
            self._session_cache.clear()  # profile/name/avatar changed
        with self._connect() as connection:
            try:
                connection.execute(
                    "UPDATE users SET username=?, email=?, phone=?, "
                    "email_verified=CASE WHEN ? THEN 0 ELSE email_verified END, "
                    "phone_verified=CASE WHEN ? THEN 0 ELSE phone_verified END, "
                    "email_verification_required=? "
                    "WHERE user_id=?",
                    (updated["username"], updated["email"] or None, updated["phone"] or None,
                     int(email_changed), int(phone_changed), int(bool(updated["email"])), user_id),
                )
                if email_changed:
                    connection.execute(
                        "UPDATE verification_codes SET used_at=? WHERE user_id=? AND channel='email' AND used_at IS NULL",
                        (time.time(), user_id),
                    )
                if phone_changed:
                    connection.execute(
                        "UPDATE verification_codes SET used_at=? WHERE user_id=? AND channel='phone' AND used_at IS NULL",
                        (time.time(), user_id),
                    )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Username or email is already in use.") from exc
        updated["email"] = updated["email"] or None
        updated["phone"] = updated["phone"] or None
        self.save_user_config(user_id, "profile", updated)
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        return {**self._public_user(row), "first_name": updated["first_name"], "last_name": updated["last_name"]}

    def _request_contact_verification(self, user_id: str, channel: str) -> dict:
        if channel not in {"email", "phone"}:
            raise ValueError("Unsupported verification channel.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                f"SELECT {channel} FROM users WHERE user_id=?", (user_id,),
            ).fetchone()
            if not row or not row[channel]:
                raise ValueError(f"Add an {channel} address or number before verifying it.")
            destination = str(row[channel])
            now = time.time()
            recent_requests = connection.execute(
                "SELECT COUNT(*) FROM verification_codes WHERE user_id=? AND channel=? AND created_at>=?",
                (user_id, channel, now - VERIFICATION_REQUEST_WINDOW_SECONDS),
            ).fetchone()[0]
            if recent_requests >= VERIFICATION_REQUEST_LIMIT:
                raise ValueError("Too many verification codes were requested. Try again later.")
            if channel == "email":
                latest = connection.execute(
                    "SELECT MAX(created_at) FROM verification_codes WHERE user_id=? AND channel=? AND used_at IS NULL",
                    (user_id, channel),
                ).fetchone()[0]
                if latest and now - latest < EMAIL_OTP_RESEND_COOLDOWN_SECONDS:
                    raise ValueError("Please wait before requesting another verification code.")
            connection.execute(
                "UPDATE verification_codes SET used_at=? WHERE user_id=? AND channel=? AND used_at IS NULL",
                (now, user_id, channel),
            )
            code = f"{secrets.randbelow(1_000_000):06d}"
            challenge_id = uuid.uuid4().hex
            connection.execute(
                "INSERT INTO verification_codes(challenge_id, user_id, channel, destination, token_hash, "
                "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (challenge_id, user_id, channel, destination,
                 hashlib.sha256(code.encode("ascii")).hexdigest(), now,
                 now + (EMAIL_OTP_SECONDS if channel == "email" else VERIFICATION_SECONDS)),
            )
            connection.commit()
        return {
            "challenge_id": challenge_id,
            "code": code,
            "expires_at": now + (EMAIL_OTP_SECONDS if channel == "email" else VERIFICATION_SECONDS),
        }

    def request_email_verification(self, user_id: str) -> dict:
        return self._request_contact_verification(user_id, "email")

    def discard_verification_code(self, user_id: str, challenge_id: str) -> None:
        """Invalidate a just-issued code (e.g. delivery failed)."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE verification_codes SET used_at=? WHERE user_id=? AND challenge_id=? AND used_at IS NULL",
                (time.time(), user_id, challenge_id),
            )

    def request_phone_verification(self, user_id: str) -> dict:
        return self._request_contact_verification(user_id, "phone")

    def _verify_contact(self, user_id: str, channel: str, code: str) -> bool:
        if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
            raise ValueError("Verification code is invalid or expired.")
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            challenge = connection.execute(
                "SELECT * FROM verification_codes WHERE user_id=? AND channel=? AND used_at IS NULL "
                "AND expires_at>? AND attempts<? ORDER BY created_at DESC LIMIT 1",
                (user_id, channel, now, VERIFICATION_MAX_ATTEMPTS),
            ).fetchone()
            if not challenge:
                raise ValueError("Verification code is invalid or expired.")
            actual_hash = hashlib.sha256(code.encode("ascii")).hexdigest()
            if not hmac.compare_digest(actual_hash, challenge["token_hash"]):
                attempts = challenge["attempts"] + 1
                connection.execute(
                    "UPDATE verification_codes SET attempts=?, used_at=CASE WHEN ?>=? THEN ? ELSE used_at END "
                    "WHERE challenge_id=?",
                    (attempts, attempts, VERIFICATION_MAX_ATTEMPTS, now, challenge["challenge_id"]),
                )
                connection.commit()
                raise ValueError("Verification code is invalid or expired.")
            user = connection.execute(
                f"SELECT {channel} FROM users WHERE user_id=?", (user_id,),
            ).fetchone()
            if not user or user[channel] != challenge["destination"]:
                connection.execute(
                    "UPDATE verification_codes SET used_at=? WHERE challenge_id=?",
                    (now, challenge["challenge_id"]),
                )
                raise ValueError("Verification code is invalid or expired.")
            connection.execute(
                "UPDATE verification_codes SET used_at=? WHERE challenge_id=?",
                (now, challenge["challenge_id"]),
            )
            connection.execute(
                f"UPDATE users SET {channel}_verified=1 WHERE user_id=?",
                (user_id,),
            )
        with self._session_cache_lock:
            self._session_cache.clear()  # verified flag must show immediately
        return True

    def verify_email(self, user_id: str, code: str) -> bool:
        return self._verify_contact(user_id, "email", code)

    def verify_phone(self, user_id: str, code: str) -> bool:
        return self._verify_contact(user_id, "phone", code)

    def cancel_verification(self, user_id: str, challenge_id: str) -> None:
        if not isinstance(challenge_id, str) or not re.fullmatch(r"[a-f0-9]{32}", challenge_id):
            return
        with self._connect() as connection:
            connection.execute(
                "UPDATE verification_codes SET used_at=? "
                "WHERE challenge_id=? AND user_id=? AND used_at IS NULL",
                (time.time(), challenge_id, user_id),
            )

    def list_users(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM users ORDER BY created_at").fetchall()
        return [self._public_user(row) for row in rows]

    def set_user_status(self, user_id: str, account_status: str, acting_admin_id: str) -> None:
        if account_status not in {"active", "disabled"}:
            raise ValueError("Account status must be active or disabled.")
        self._require_admin(acting_admin_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            user = connection.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
            if not user:
                raise ValueError("User account was not found.")
            if user_id == acting_admin_id and account_status != "active":
                raise ValueError("An administrator cannot disable their own account.")
            if user["is_admin"] and account_status != "active":
                other_admin = connection.execute(
                    "SELECT COUNT(*) FROM users WHERE is_admin=1 AND account_status='active' AND user_id!=?",
                    (user_id,),
                ).fetchone()[0]
                if not other_admin:
                    raise ValueError("The last active administrator cannot be disabled.")
            connection.execute("UPDATE users SET account_status=? WHERE user_id=?", (account_status, user_id))
            if account_status != "active":
                connection.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self._add_admin_audit(
                connection, acting_admin_id, f"account_{account_status}", subject_user_id=user_id,
            )
        with self._session_cache_lock:
            self._session_cache.clear()

    def export_user_data(self, user_id: str) -> dict:
        directory = self._user_directory(user_id)
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            raise ValueError("User account was not found.")
        profile = {
            **self.load_user_config(user_id)["profile"],
            **self._public_user(row),
        }
        preferences = self.get_preferences(user_id)
        conversations = [
            self.load_conversation(user_id, item["id"])
            for item in self.list_conversations(user_id)
        ]
        memory_directory = directory / "memory"
        memory_file = memory_directory / "memory.jsonl"
        memory = []
        if memory_file.exists():
            with memory_file.open("r", encoding="utf-8") as handle:
                memory = [json.loads(line) for line in handle if line.strip()]
        # projects (B-8)
        projects = []
        projects_file = directory / "projects.json"
        if projects_file.exists():
            try:
                projects = list(json.loads(projects_file.read_text(encoding="utf-8")).get("projects", []))
            except (OSError, json.JSONDecodeError):
                projects = []
        # canvas documents (C-17)
        canvas = []
        canvas_dir = directory / "canvas"
        if canvas_dir.is_dir():
            for f in sorted(canvas_dir.glob("*.json")):
                try:
                    canvas.append(json.loads(f.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError):
                    continue
        # attachments + knowledge live in the app user tree. Use the same
        # resolver as _user_app_dir: user_data/<role>/<uid>/ after migration,
        # falling back to the legacy flat dir for unmigrated users.
        try:
            app_dir = self._user_directory(user_id)
        except (ValueError, OSError):
            app_dir = self.users_root / user_id
        attachments = []
        att_root = app_dir / "attachments"
        if att_root.is_dir():
            for adir in sorted(att_root.iterdir()):
                if not adir.is_dir():
                    continue
                meta_file = adir / "meta.json"
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
                except (OSError, json.JSONDecodeError):
                    meta = {}
                entry = {"attachment_id": adir.name, "meta": meta}
                original = adir / "original.bin"
                if original.is_file() and not original.is_symlink():
                    entry["original_base64"] = base64.b64encode(
                        original.read_bytes()).decode("ascii")
                extracted = adir / "extracted.txt"
                if extracted.exists():
                    try:
                        entry["extracted_text"] = extracted.read_text(encoding="utf-8")[:2_000_000]
                    except OSError:
                        pass
                attachments.append(entry)
        # knowledge collections: collection.json meta + raw docs/*.txt|md|...
        knowledge = []
        kbase = app_dir / "knowledge"
        if kbase.is_dir():
            for cdir in sorted(kbase.iterdir()):
                if not cdir.is_dir():
                    continue
                meta_file = cdir / "collection.json"
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
                except (OSError, json.JSONDecodeError):
                    meta = {}
                docs = []
                docs_dir = cdir / "docs"
                if docs_dir.is_dir():
                    for df in sorted(docs_dir.iterdir()):
                        if not df.is_file():
                            continue
                        try:
                            docs.append({"record_id": df.stem,
                                         "text": df.read_text(encoding="utf-8", errors="replace")[:50000]})
                        except OSError:
                            continue
                knowledge.append({"collection_id": cdir.name, "meta": meta, "documents": docs})
        # activity feed (A40 — was omitted from export)
        activity = []
        activity_file = directory / "activity.jsonl"
        if activity_file.exists():
            try:
                activity = [json.loads(line) for line in
                            activity_file.read_text(encoding="utf-8", errors="replace").splitlines()
                            if line.strip()][:5000]
            except (OSError, json.JSONDecodeError):
                activity = []
        return {
            "profile": profile, "preferences": preferences,
            "conversations": conversations, "memory": memory,
            "projects": projects, "canvas": canvas,
            "attachments": attachments, "knowledge_collections": knowledge,
            "activity": activity,
            "feedback_ids": self.feedback_ids_for_user(user_id),
        }

    def _remove_recovery_data(self, request_ids: set[str]) -> None:
        if not request_ids:
            return
        with self._recovery_lock():
            with self.recovery_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle, delimiter="\t")
                if reader.fieldnames != list(RECOVERY_FIELDS):
                    raise ValueError("Master-key request file has an invalid header.")
                rows = [
                    dict(row) for row in reader
                    if row.get("request_id") not in request_ids
                ]
            temporary = self.recovery_path.with_name(
                f".{self.recovery_path.name}.{uuid.uuid4().hex}.tmp",
            )
            try:
                with temporary.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(
                        handle, fieldnames=RECOVERY_FIELDS, delimiter="\t",
                        lineterminator="\n",
                    )
                    writer.writeheader()
                    writer.writerows(rows)
                os.chmod(temporary, 0o600)
                temporary.replace(self.recovery_path)
            finally:
                temporary.unlink(missing_ok=True)

    def delete_account(self, user_id: str, password: str, confirmation: str) -> None:
        if not isinstance(password, str) or not isinstance(confirmation, str):
            raise ValueError("Account confirmation fields must be text.")
        directory = self._user_directory(user_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
            if not row:
                raise ValueError("User account was not found.")
            auth = self.load_user_config(user_id)["auth"]
            if confirmation != row["username"] or not _verify_password(password, auth.get("password_hash", "")):
                raise ValueError("Account confirmation failed.")
            if row["is_admin"]:
                other_admins = connection.execute(
                    "SELECT COUNT(*) FROM users WHERE is_admin=1 AND account_status='active' AND user_id!=?",
                    (user_id,),
                ).fetchone()[0]
                if other_admins == 0 and connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 1:
                    raise ValueError("Transfer administrator access before deleting this account.")
            request_ids = {
                item["request_id"] for item in connection.execute(
                    "SELECT request_id FROM recovery_requests WHERE user_id=?",
                    (user_id,),
                )
            }
            tombstone = self.users_root / f".deleted_{uuid.uuid4().hex}"
            import shutil
            os.replace(directory, tombstone)
            # also remove the legacy flat app tree (users_root/<uid>) which
            # holds knowledge/, attachments/, activity.jsonl — account data
            # alone leaving this behind is a privacy leak on deletion
            legacy_tree = self.users_root / user_id
            legacy_tombstone = None
            try:
                if legacy_tree.is_dir() and legacy_tree.resolve() != directory.resolve():
                    legacy_tombstone = self.users_root / f".deleted_{uuid.uuid4().hex}_app"
                    os.replace(legacy_tree, legacy_tombstone)
            except OSError:
                legacy_tombstone = None
            try:
                connection.execute("DELETE FROM recovery_requests WHERE user_id=?", (user_id,))
                self._remove_feedback_links(connection, user_id)
                connection.execute("DELETE FROM users WHERE user_id=?", (user_id,))
                connection.commit()
            except Exception:
                os.replace(tombstone, directory)
                if legacy_tombstone is not None:
                    try:
                        os.replace(legacy_tombstone, legacy_tree)
                    except OSError:
                        pass
                raise
        try:
            self._remove_recovery_data(request_ids)
        finally:
            shutil.rmtree(tombstone, ignore_errors=True)
            if legacy_tombstone is not None:
                shutil.rmtree(legacy_tombstone, ignore_errors=True)
        with self._session_cache_lock:
            self._session_cache.clear()

    @contextmanager
    def _memory_lock(self, directory: Path) -> Iterator[None]:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock_path = directory / ".memory.lock"
        with lock_path.open("a+", encoding="utf-8") as handle:
            os.chmod(lock_path, 0o600)
            _flock_ex(handle)
            try:
                yield
            finally:
                _flock_un(handle)

    def _memory_path(self, user_id: str) -> Path:
        directory = self._user_directory(user_id)
        with self._connect() as connection:
            exists = connection.execute(
                "SELECT 1 FROM users WHERE user_id=?", (user_id,),
            ).fetchone()
        if not exists or not directory.is_dir():
            raise ValueError("User account was not found.")
        return directory / "memory"

    def add_memory(self, user_id: str, content: str, provenance: str = "user_entry") -> dict:
        if (
            not isinstance(content, str) or not content.strip() or len(content) > 20_000
            or not isinstance(provenance, str) or not provenance.strip() or len(provenance) > 200
        ):
            raise ValueError("Memory content and provenance must be non-empty text of permitted length.")
        preferences = self.get_preferences(user_id)
        if not preferences.get("memory_enabled", False):
            raise ValueError("Enable personal memory before saving a memory.")
        directory = self._memory_path(user_id)
        entry = {
            "memory_id": uuid.uuid4().hex,
            "content": content.strip(),
            "provenance": provenance.strip(),
            "created_at": _utc_now(),
        }
        with self._memory_lock(directory):
            memory_file = directory / "memory.jsonl"
            with memory_file.open("a", encoding="utf-8") as handle:
                os.chmod(memory_file, 0o600)
                handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
        return entry

    def list_memory(self, user_id: str) -> list[dict]:
        directory = self._memory_path(user_id)
        memory_file = directory / "memory.jsonl"
        if not memory_file.exists():
            return []
        with self._memory_lock(directory), memory_file.open("r", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def delete_memory(self, user_id: str, memory_id: str) -> None:
        if not isinstance(memory_id, str) or not re.fullmatch(r"[a-f0-9]{32}", memory_id):
            raise ValueError("Memory entry was not found.")
        directory = self._memory_path(user_id)
        with self._memory_lock(directory):
            memory_file = directory / "memory.jsonl"
            try:
                with memory_file.open("r", encoding="utf-8") as handle:
                    entries = [json.loads(line) for line in handle if line.strip()]
            except FileNotFoundError as exc:
                raise ValueError("Memory entry was not found.") from exc
            remaining = [entry for entry in entries if entry.get("memory_id") != memory_id]
            if len(remaining) == len(entries):
                raise ValueError("Memory entry was not found.")
            temporary = directory / f".memory.{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("w", encoding="utf-8") as handle:
                    for entry in remaining:
                        handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
                os.chmod(temporary, 0o600)
                temporary.replace(memory_file)
            finally:
                temporary.unlink(missing_ok=True)

    def clear_memory(self, user_id: str) -> None:
        directory = self._memory_path(user_id)
        with self._memory_lock(directory):
            (directory / "memory.jsonl").unlink(missing_ok=True)

    def add_personal_memory(self, user_id: str, content: str, provenance: str = "user_entry") -> dict:
        return self.add_memory(user_id, content, provenance)

    def get_personal_memories(self, user_id: str) -> list[dict]:
        # Respect the memory_enabled consent flag: memories saved while
        # enabled must not keep flowing into prompts after the user opts out.
        try:
            if not self.get_preferences(user_id).get("memory_enabled", False):
                return []
        except Exception:
            return []
        return self.list_memory(user_id)

    def delete_personal_memory(self, user_id: str, memory_id: str) -> None:
        self.delete_memory(user_id, memory_id)

    # A52: PII columns in the recovery TSV are Fernet-encrypted at rest.
    # The key lives in a dedicated 0600 key file NEXT TO the TSV — keeping it
    # in accounts.sqlite3 meta meant a DB dump/backup silently carried the
    # decryption key for every encrypted recovery row.
    _RECOVERY_PII_FIELDS = ("lookup_value", "username", "first_name", "last_name",
                            "email", "phone", "request_message")

    def _recovery_key_path(self) -> Path:
        return self.recovery_path.with_name(f".{self.recovery_path.name}.key")

    def _recovery_fernet(self):
        from cryptography.fernet import Fernet
        key_path = self._recovery_key_path()
        try:
            raw = key_path.read_text(encoding="utf-8").strip()
            if raw:
                return Fernet(raw.encode())
        except OSError:
            pass
        key = Fernet.generate_key()
        key_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = key_path.with_name(f".{key_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(key.decode(), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(key_path)
        finally:
            tmp.unlink(missing_ok=True)
        return Fernet(key)

    def _enc_recovery_pii(self, row: dict) -> dict:
        f = self._recovery_fernet()
        out = dict(row)
        for k in self._RECOVERY_PII_FIELDS:
            v = out.get(k)
            if isinstance(v, str) and v and not v.startswith("enc:"):
                out[k] = "enc:" + f.encrypt(v.encode()).decode()
        return out

    def _dec_recovery_pii(self, row: dict) -> dict:
        out = dict(row)
        encs = {k: out.get(k) for k in self._RECOVERY_PII_FIELDS
                if isinstance(out.get(k), str) and out[k].startswith("enc:")}
        if not encs:
            return out
        try:
            f = self._recovery_fernet()
            for k, v in encs.items():
                try:
                    out[k] = f.decrypt(v[4:].encode()).decode()
                except Exception:
                    pass  # leave ciphertext if undecryptable
        except Exception:
            pass
        return out

    def _append_recovery_row(self, row: dict[str, str]) -> None:
        # NOTE: the TSV is the authoritative request-row store (all reads go
        # through _read_recovery_rows/_update_recovery_row); the sqlite
        # recovery_requests table only tracks contact_verified + FK targets
        # for recovery_challenges. Not a duplicate store — a split design.
        with self._recovery_lock():
            new_file = not self.recovery_path.exists() or self.recovery_path.stat().st_size == 0
            with self.recovery_path.open("a", encoding="utf-8", newline="") as handle:
                os.chmod(self.recovery_path, 0o600)
                writer = csv.DictWriter(handle, fieldnames=RECOVERY_FIELDS, delimiter="\t", lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerow(self._enc_recovery_pii(row))

    def _require_admin(self, admin_user_id: str) -> None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT is_admin, account_status FROM users WHERE user_id=?",
                (admin_user_id,),
            ).fetchone()
        if not row or not row["is_admin"] or row["account_status"] != "active":
            raise ValueError("Administrator access is required.")

    @staticmethod
    def _add_admin_audit(
        connection: sqlite3.Connection, admin_user_id: str, action: str,
        request_id: str | None = None, subject_user_id: str | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO admin_audit(audit_id, timestamp, admin_user_id, action, request_id, subject_user_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (uuid.uuid4().hex, _utc_now(), admin_user_id, action, request_id, subject_user_id),
        )
        # keep the table bounded: drop audit rows older than 180 days
        cutoff = (datetime.now(UTC) - timedelta(days=180)).isoformat(timespec="seconds").replace("+00:00", "Z")
        connection.execute("DELETE FROM admin_audit WHERE timestamp < ?", (cutoff,))

    def record_admin_audit(self, admin_user_id: str, action: str,
                           request_id: str | None = None,
                           subject_user_id: str | None = None) -> None:
        with self._connect() as connection:
            self._add_admin_audit(connection, admin_user_id, action, request_id, subject_user_id)

    def list_admin_audit_history(self, admin_user_id: str) -> list[dict]:
        self._require_admin(admin_user_id)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT audit_id, timestamp, admin_user_id, action, request_id, subject_user_id "
                "FROM admin_audit ORDER BY timestamp DESC, audit_id DESC LIMIT 500",
            ).fetchall()
        return [dict(row) for row in rows]

    def admit_usage(self, subject: str, day: str, max_requests: int) -> bool:
        """Atomically check+increment today's request counter.

        Returns True when the request fits under ``max_requests`` (and counts
        it), False when the daily quota is exhausted. Persisted in SQLite so
        quotas survive restarts — the old in-memory dict reset daily anyway
        but also forgot mid-day restarts.
        """
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # bound the table: drop counters older than 40 days (guest subjects
            # churn a new hash per session, so rows would otherwise grow forever)
            connection.execute(
                "DELETE FROM usage_counters WHERE day < ?",
                ((datetime.now(UTC) - timedelta(days=40)).strftime("%Y-%m-%d"),))
            row = connection.execute(
                "SELECT requests FROM usage_counters WHERE subject=? AND day=?",
                (subject, day),
            ).fetchone()
            used = int(row["requests"]) if row else 0
            if used >= max_requests:
                connection.commit()
                return False
            connection.execute(
                "INSERT INTO usage_counters(subject, day, requests, tokens) VALUES (?, ?, 1, 0) "
                "ON CONFLICT(subject, day) DO UPDATE SET requests=requests+1",
                (subject, day),
            )
            connection.commit()
        return True

    def add_usage_tokens(self, subject: str, day: str, tokens: int) -> None:
        if tokens <= 0:
            return
        try:
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO usage_counters(subject, day, requests, tokens) VALUES (?, ?, 0, ?) "
                    "ON CONFLICT(subject, day) DO UPDATE SET tokens=tokens+excluded.tokens",
                    (subject, day, int(tokens)),
                )
                connection.commit()
        except Exception:
            pass

    def usage_today(self, subject: str, day: str) -> tuple[int, int]:
        """(requests, tokens) used today for quota reporting."""
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT requests, tokens FROM usage_counters WHERE subject=? AND day=?",
                    (subject, day),
                ).fetchone()
            return (int(row["requests"]), int(row["tokens"])) if row else (0, 0)
        except Exception:
            return (0, 0)

    def link_feedback(self, user_id: str, feedback_id: str) -> None:
        """Associate a feedback TSV record with its author so account
        export/deletion covers it (the TSV itself has no user column)."""
        if not user_id or not feedback_id:
            return
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO feedback_links(feedback_id, user_id, created_at) VALUES (?, ?, ?)",
                (str(feedback_id), str(user_id), time.time()),
            )

    def feedback_ids_for_user(self, user_id: str) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT feedback_id FROM feedback_links WHERE user_id=?", (user_id,)
            ).fetchall()
        return [r["feedback_id"] for r in rows]

    def _remove_feedback_links(self, connection: sqlite3.Connection, user_id: str) -> None:
        connection.execute("DELETE FROM feedback_links WHERE user_id=?", (user_id,))

    def record_feedback_trust_action(
        self, admin_user_id: str, feedback_id: str, master_rating: int | None,
    ) -> None:
        if not isinstance(feedback_id, str) or not feedback_id.strip():
            raise ValueError("Feedback record identifier is required.")
        if master_rating not in (None, 0, 1) or isinstance(master_rating, bool):
            raise ValueError("Feedback trust value must be 0, 1, or null.")
        self._require_admin(admin_user_id)
        action = {
            1: "feedback_trusted",
            0: "feedback_excluded",
            None: "feedback_unverified",
        }[master_rating]
        with self._connect() as connection:
            self._add_admin_audit(
                connection, admin_user_id, action, request_id=feedback_id,
            )

    def list_recovery_audit(self, admin_user_id: str) -> list[dict]:
        return self.list_admin_audit_history(admin_user_id)

    def request_recovery(self, lookup_value: str, message: str = "") -> dict:
        if not isinstance(lookup_value, str) or not isinstance(message, str):
            raise ValueError("Recovery request fields must be text.")
        lookup_value = lookup_value.strip()
        if not lookup_value or len(lookup_value) > 254 or len(message) > 2000:
            raise ValueError("Enter a valid account identifier and optional short message.")
        lookup_type = "email" if "@" in lookup_value else "phone" if re.fullmatch(r"[+0-9() .-]{7,32}", lookup_value) else "username"
        rate_key = (
            re.sub(r"\D", "", lookup_value)
            if lookup_type == "phone"
            else lookup_value.casefold()
        )
        now = time.time()
        lookup_hash = hashlib.sha256(rate_key.encode("utf-8")).hexdigest()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM recovery_limits WHERE window_started < ?",
                (now - RECOVERY_WINDOW_SECONDS,),
            )
            rate = connection.execute(
                "SELECT attempts, window_started FROM recovery_limits WHERE lookup_hash=?",
                (lookup_hash,),
            ).fetchone()
            if rate and now - rate["window_started"] < RECOVERY_WINDOW_SECONDS:
                attempts = rate["attempts"]
                started = rate["window_started"]
            else:
                attempts, started = 0, now
            if attempts >= RECOVERY_LIMIT:
                raise ValueError("Recovery requests are temporarily unavailable. Try again later.")
            connection.execute(
                "INSERT INTO recovery_limits(lookup_hash, attempts, window_started) VALUES (?, ?, ?) "
                "ON CONFLICT(lookup_hash) DO UPDATE SET attempts=excluded.attempts, "
                "window_started=excluded.window_started",
                (lookup_hash, attempts + 1, started),
            )
            connection.commit()
        with self._connect() as connection:
            if lookup_type == "email":
                user = connection.execute("SELECT * FROM users WHERE email = ? COLLATE NOCASE", (lookup_value,)).fetchone()
            elif lookup_type == "phone":
                user = connection.execute("SELECT * FROM users WHERE phone = ?", (lookup_value,)).fetchone()
            else:
                user = connection.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (lookup_value,)).fetchone()
        request_id = f"REQ_{uuid.uuid4().hex}"
        timestamp = _utc_now()
        profile = {}
        if user:
            try:
                profile = self.load_user_config(user["user_id"])["profile"]
            except (OSError, json.JSONDecodeError):
                profile = {}
        row = {
            "request_id": request_id, "timestamp": timestamp, "lookup_type": lookup_type,
            "lookup_value": lookup_value, "username": str(user["username"]) if user else "",
            "first_name": str(profile.get("first_name") or ""), "last_name": str(profile.get("last_name") or ""),
            "email": str(user["email"] or "") if user else "", "phone": str(user["phone"] or "") if user else "",
            "user_id": str(user["user_id"]) if user else "", "request_message": message,
            "request_status": "pending", "processed_at": "", "processed_by": "",
        }
        # Only persist a row when the account exists — requests for unknown
        # lookups still return the same accepted response (no enumeration) but
        # no longer grow the recovery TSV/DB without bound.
        if user:
            self._append_recovery_row(row)
            with self._connect() as connection:
                connection.execute(
                    "INSERT INTO recovery_requests(request_id, user_id, timestamp, request_status) VALUES (?, ?, ?, 'pending')",
                    (request_id, row["user_id"], timestamp),
                )
        return {"accepted": True, "request_id": request_id}

    def request_recovery_verification(self, request_id: str, channel: str) -> dict:
        if (
            not isinstance(request_id, str)
            or not re.fullmatch(r"REQ_[a-f0-9]{32}", request_id)
            or not isinstance(channel, str)
            or channel not in {"email", "phone"}
        ):
            raise ValueError("Recovery verification is unavailable.")
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            request = connection.execute(
                "SELECT rr.user_id, rr.request_status, u.email, u.phone, "
                "u.email_verified, u.phone_verified "
                "FROM recovery_requests rr LEFT JOIN users u ON u.user_id=rr.user_id "
                "WHERE rr.request_id=?",
                (request_id,),
            ).fetchone()
            if (
                not request
                or not request["user_id"]
                or request["request_status"] != "pending"
                or not request[f"{channel}_verified"]
                or not request[channel]
            ):
                raise ValueError("Recovery verification is unavailable.")
            user_id = str(request["user_id"])
            recent = connection.execute(
                "SELECT COUNT(*) FROM recovery_challenges "
                "WHERE user_id=? AND channel=? AND created_at>=?",
                (user_id, channel, now - VERIFICATION_REQUEST_WINDOW_SECONDS),
            ).fetchone()[0]
            if recent >= VERIFICATION_REQUEST_LIMIT:
                raise ValueError("Too many verification codes were requested. Try again later.")
            destination = str(request[channel])
            code = f"{secrets.randbelow(1_000_000):06d}"
            challenge_id = uuid.uuid4().hex
            connection.execute(
                "UPDATE recovery_challenges SET used_at=? "
                "WHERE request_id=? AND channel=? AND used_at IS NULL",
                (now, request_id, channel),
            )
            connection.execute(
                "INSERT INTO recovery_challenges("
                "challenge_id, request_id, user_id, channel, destination, token_hash, created_at, expires_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    challenge_id, request_id, user_id, channel, destination,
                    hashlib.sha256(code.encode("ascii")).hexdigest(),
                    now, now + VERIFICATION_SECONDS,
                ),
            )
            connection.commit()
        return {
            "challenge_id": challenge_id,
            "channel": channel,
            "destination": destination,
            "code": code,
            "expires_at": now + VERIFICATION_SECONDS,
        }

    def cancel_recovery_verification(self, request_id: str, challenge_id: str) -> None:
        if (
            not isinstance(request_id, str)
            or not isinstance(challenge_id, str)
            or not re.fullmatch(r"REQ_[a-f0-9]{32}", request_id)
            or not re.fullmatch(r"[a-f0-9]{32}", challenge_id)
        ):
            return
        with self._connect() as connection:
            connection.execute(
                "UPDATE recovery_challenges SET used_at=? "
                "WHERE request_id=? AND challenge_id=? AND used_at IS NULL",
                (time.time(), request_id, challenge_id),
            )

    def verify_recovery_request(self, request_id: str, code: str) -> bool:
        if (
            not isinstance(request_id, str)
            or not re.fullmatch(r"REQ_[a-f0-9]{32}", request_id)
            or not isinstance(code, str)
            or not re.fullmatch(r"\d{6}", code)
        ):
            raise ValueError("Recovery verification code is invalid or expired.")
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            challenge = connection.execute(
                "SELECT * FROM recovery_challenges WHERE request_id=? AND used_at IS NULL "
                "AND expires_at>? AND attempts<? ORDER BY created_at DESC LIMIT 1",
                (request_id, now, VERIFICATION_MAX_ATTEMPTS),
            ).fetchone()
            if not challenge:
                raise ValueError("Recovery verification code is invalid or expired.")
            actual_hash = hashlib.sha256(code.encode("ascii")).hexdigest()
            if not hmac.compare_digest(actual_hash, challenge["token_hash"]):
                attempts = challenge["attempts"] + 1
                connection.execute(
                    "UPDATE recovery_challenges SET attempts=?, "
                    "used_at=CASE WHEN ?>=? THEN ? ELSE used_at END WHERE challenge_id=?",
                    (
                        attempts, attempts, VERIFICATION_MAX_ATTEMPTS, now,
                        challenge["challenge_id"],
                    ),
                )
                connection.commit()
                raise ValueError("Recovery verification code is invalid or expired.")
            user = connection.execute(
                f"SELECT {challenge['channel']}, {challenge['channel']}_verified "
                "FROM users WHERE user_id=?",
                (challenge["user_id"],),
            ).fetchone()
            if (
                not user
                or not user[f"{challenge['channel']}_verified"]
                or user[challenge["channel"]] != challenge["destination"]
            ):
                connection.execute(
                    "UPDATE recovery_challenges SET used_at=? WHERE challenge_id=?",
                    (now, challenge["challenge_id"]),
                )
                connection.commit()
                raise ValueError("Recovery verification code is invalid or expired.")
            connection.execute(
                "UPDATE recovery_challenges SET used_at=? WHERE challenge_id=?",
                (now, challenge["challenge_id"]),
            )
            connection.execute(
                "UPDATE recovery_requests SET contact_verified=1 "
                "WHERE request_id=? AND request_status='pending'",
                (request_id,),
            )
            connection.commit()
        return True

    def _read_recovery_rows(self) -> list[dict[str, str]]:
        with self._recovery_lock(), self.recovery_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            if reader.fieldnames != list(RECOVERY_FIELDS):
                raise ValueError("Master-key request file has an invalid header.")
            return [self._dec_recovery_pii(dict(row)) for row in reader]

    def _update_recovery_row(self, request_id: str, status: str, processed_by: str) -> dict[str, str]:
        with self._recovery_lock():
            with self.recovery_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle, delimiter="\t")
                if reader.fieldnames != list(RECOVERY_FIELDS):
                    raise ValueError("Master-key request file has an invalid header.")
                rows = [dict(row) for row in reader]
            row = next((item for item in rows if item["request_id"] == request_id), None)
            if row is None:
                raise ValueError("Recovery request was not found.")
            dec_row = self._dec_recovery_pii(row)
            dec_row["request_status"] = status
            dec_row["processed_at"] = _utc_now()
            dec_row["processed_by"] = processed_by
            # write back encrypted; non-PII fields pass through plaintext
            row["request_status"] = status
            row["processed_at"] = dec_row["processed_at"]
            row["processed_by"] = processed_by
            temporary = self.recovery_path.with_suffix(".tsv.tmp")
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=RECOVERY_FIELDS, delimiter="\t", lineterminator="\n")
                writer.writeheader()
                writer.writerows([self._enc_recovery_pii(r) for r in rows])
            os.chmod(temporary, 0o600)
            temporary.replace(self.recovery_path)
            return dec_row

    def list_recovery_requests(self) -> list[dict[str, str]]:
        requests = self._read_recovery_rows()
        with self._connect() as connection:
            verification = {
                row["request_id"]: bool(row["contact_verified"])
                for row in connection.execute(
                    "SELECT request_id, contact_verified FROM recovery_requests",
                )
            }
        return [
            {**row, "contact_verified": verification.get(row["request_id"], False)}
            for row in requests
        ]

    def approve_recovery(self, request_id: str, admin_user_id: str) -> str:
        self._require_admin(admin_user_id)
        row = next((item for item in self._read_recovery_rows() if item["request_id"] == request_id), None)
        if not row or row["request_status"] != "pending" or not row["user_id"]:
            raise ValueError("Recovery request cannot be approved.")
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            request = connection.execute(
                "SELECT rr.contact_verified, u.email_verified, u.phone_verified "
                "FROM recovery_requests rr JOIN users u ON u.user_id=rr.user_id "
                "WHERE rr.request_id=? AND rr.request_status='pending'",
                (request_id,),
            ).fetchone()
            if not request:
                raise ValueError("Recovery request cannot be approved.")
            has_verified_contact = bool(request["email_verified"] or request["phone_verified"])
            if has_verified_contact and not request["contact_verified"]:
                raise ValueError("Verify ownership through a verified email or phone before approval.")
            connection.execute("UPDATE reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (now, row["user_id"]))
            connection.execute(
                "INSERT INTO reset_tokens(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (hashlib.sha256(token.encode()).hexdigest(), row["user_id"], now, now + RESET_SECONDS),
            )
            connection.execute(
                "UPDATE recovery_requests SET request_status='verified', processed_at=?, processed_by=? WHERE request_id=?",
                (_utc_now(), admin_user_id, request_id),
            )
            self._add_admin_audit(connection, admin_user_id, "recovery_approved", request_id, row["user_id"])
            connection.commit()
        self._update_recovery_row(request_id, "verified", admin_user_id)
        return token

    def reject_recovery(self, request_id: str, admin_user_id: str) -> None:
        self._require_admin(admin_user_id)
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE recovery_requests SET request_status='rejected', processed_at=?, processed_by=? "
                "WHERE request_id=? AND request_status='pending'",
                (_utc_now(), admin_user_id, request_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("Recovery request cannot be rejected.")
            request = connection.execute(
                "SELECT user_id FROM recovery_requests WHERE request_id=?", (request_id,),
            ).fetchone()
            self._add_admin_audit(
                connection, admin_user_id, "recovery_rejected", request_id,
                request["user_id"] if request else None,
            )
        self._update_recovery_row(request_id, "rejected", admin_user_id)

    def request_self_service_reset(self, username: str, old_password: str) -> str:
        """Verify credentials and issue a short-lived reset token.

        Local-first app: the token is returned to the caller directly (there is
        no outbound email); it is stored only as a SHA-256 hash.
        """
        if not isinstance(username, str) or not isinstance(old_password, str):
            raise ValueError("Username and current password are required.")
        username = username.strip()
        lookup_hash = hashlib.sha256(username.casefold().encode("utf-8")).hexdigest()
        with self._connect() as connection:
            attempt = connection.execute(
                "SELECT blocked_until FROM login_attempts WHERE lookup_hash = ?", (lookup_hash,),
            ).fetchone()
            if attempt and attempt["blocked_until"] > time.time():
                raise ValueError("Too many attempts. Try again later.")
            row = connection.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,),
            ).fetchone()
        if not row or row["account_status"] != "active":
            self._record_failed_login(username)
            # identical message for unknown/inactive accounts and wrong
            # passwords — distinct errors allow username enumeration
            raise ValueError("Username or password is incorrect.")
        try:
            auth = self.load_user_config(row["user_id"])["auth"]
            if not isinstance(auth, dict):
                auth = json.loads(auth)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError("Account credentials are unavailable.") from exc
        if not _verify_password(old_password, str(auth.get("password_hash") or "")):
            self._record_failed_login(username)
            raise ValueError("Username or password is incorrect.")
        with self._connect() as connection:
            connection.execute("DELETE FROM login_attempts WHERE lookup_hash = ?", (lookup_hash,))
        token = secrets.token_urlsafe(24)
        now = time.time()
        with self._connect() as connection:
            connection.execute(
                "UPDATE reset_tokens SET used_at=? WHERE user_id=? AND used_at IS NULL",
                (now, row["user_id"]),
            )
            connection.execute(
                "INSERT INTO reset_tokens(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (hashlib.sha256(token.encode()).hexdigest(), row["user_id"], now, now + 900),
            )
        return token

    def reset_with_token(self, token: str, password: str, confirmation: str) -> None:
        if not isinstance(token, str) or not token:
            raise ValueError("Reset token is invalid or expired.")
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = time.time()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM reset_tokens WHERE token_hash=? AND used_at IS NULL AND expires_at>?",
                (token_hash, now),
            ).fetchone()
        if not row:
            raise ValueError("Reset token is invalid or expired.")
        with self._connect() as connection:
            cur = connection.execute(
                "UPDATE reset_tokens SET used_at=? WHERE token_hash=? AND used_at IS NULL",
                (now, token_hash))
            if cur.rowcount == 0:
                raise ValueError("Reset token is invalid or expired.")
        self.set_password(row["user_id"], password, confirmation)
        with self._connect() as connection:
            connection.execute("UPDATE recovery_requests SET request_status='completed' WHERE user_id=? AND request_status='verified'", (row["user_id"],))

    def _conversation_directory(self, user_id: str) -> Path:
        directory = self._user_directory(user_id) / "conversations"
        if not directory.is_dir():
            raise ValueError("User conversation storage is unavailable.")
        return directory

    @contextmanager
    def _conversation_lock(self, directory: Path) -> Iterator[None]:
        lock_path = directory / ".conversations.lock"
        with lock_path.open("a+", encoding="utf-8") as handle:
            _flock_ex(handle)
            try:
                yield
            finally:
                _flock_un(handle)

    def list_conversations(self, user_id: str) -> list[dict]:
        directory = self._conversation_directory(user_id)
        index_path = directory / "conversations_index.json"
        with self._conversation_lock(directory):
            try:
                index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                index = {"conversations": []}
            return list(index.get("conversations", []))

    # ---- Phase 5: turn-tree schema v2 -------------------------------------
    def _migrate_messages_v2(self, messages: list) -> tuple[list, str | None]:
        """Assign id/parent_id/schema_v; convert versions[] to sibling assistant msgs.
        Returns (all_messages, active_leaf_id). Idempotent — skips if all have schema_v.
        A44: single pass, stable ids (existing m["id"] preserved so client-held
        branch ids survive re-migration), one consistent versions rule."""
        if not messages:
            return [], None
        if all(isinstance(m, dict) and m.get("schema_v") == 2 for m in messages):
            return messages, None
        final = []
        chain_parent = None
        for m in messages:
            if not isinstance(m, dict):
                continue
            # stable id: reuse existing, else mint once
            mid = m.get("id") or f"msg_{uuid.uuid4().hex[:16]}"
            base = {k: v for k, v in m.items()
                    if k not in ("versions", "versionIdx", "id", "parent_id", "schema_v")}
            cur = {**base, "id": mid, "parent_id": chain_parent, "schema_v": 2}
            final.append(cur)
            chain_parent = mid
            # versions[] -> sibling assistant messages under the SAME parent.
            # One rule: every version string != current text becomes a sibling.
            vers = m.get("versions")
            cur_text = m.get("text") or ""
            if m.get("role") == "assistant" and isinstance(vers, list):
                for v in vers:
                    if isinstance(v, str) and v != cur_text:
                        final.append({**base, "id": f"msg_{uuid.uuid4().hex[:16]}",
                                      "parent_id": cur["parent_id"],
                                      "role": "assistant", "text": v, "schema_v": 2})
        child_parents = {m["parent_id"] for m in final if m.get("parent_id")}
        leaves = [m["id"] for m in final if m["id"] not in child_parents]
        active_leaf = leaves[-1] if leaves else (final[-1]["id"] if final else None)
        return final, active_leaf

    def _active_path(self, messages: list, active_leaf_id: str | None) -> list:
        """Walk parent_id from leaf to root, return reversed active path."""
        if not messages:
            return []
        by_id = {m.get("id"): m for m in messages if isinstance(m, dict)}
        if not active_leaf_id or active_leaf_id not in by_id:
            # fallback: linear order
            return [m for m in messages]
        path, cur, seen = [], active_leaf_id, set()
        while cur and cur in by_id and cur not in seen:
            seen.add(cur)
            m = by_id[cur]
            path.append(m)
            cur = m.get("parent_id")
        path.reverse()
        return path

    def _write_conversation_file(self, directory: Path, conversation_id: str, messages: list) -> None:
        temporary = directory / f".{conversation_id}.{uuid.uuid4().hex}.tmp"
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                for message in messages:
                    handle.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            os.chmod(temporary, 0o600)
            temporary.replace(directory / f"{conversation_id}.jsonl")
        finally:
            temporary.unlink(missing_ok=True)

    def load_conversation(self, user_id: str, conversation_id: str, with_tree: bool = False) -> dict:
        if not CONVERSATION_ID_RE.fullmatch(conversation_id):
            raise ValueError("Invalid conversation identifier.")
        directory = self._conversation_directory(user_id)
        with self._conversation_lock(directory):
            index = json.loads((directory / "conversations_index.json").read_text(encoding="utf-8"))
            entry = next((item for item in index["conversations"] if item["id"] == conversation_id), None)
            if not entry:
                raise ValueError("Conversation was not found.")
            path = directory / f"{conversation_id}.jsonl"
            with path.open("r", encoding="utf-8") as handle:
                raw = [json.loads(line) for line in handle if line.strip()]
            # Phase 5: lazy migration to schema v2 (id/parent_id) — detect from contents
            needs_migrate = any(not (isinstance(m, dict) and m.get("schema_v") == 2) for m in raw)
            active_leaf = entry.get("active_leaf_id")
            if needs_migrate:
                try:
                    migrated, leaf = self._migrate_messages_v2(raw)
                    if migrated:
                        self._write_conversation_file(directory, conversation_id, migrated)
                        raw = migrated
                        active_leaf = leaf or active_leaf
                        entry["schema_v"] = 2
                        if leaf: entry["active_leaf_id"] = leaf
                        # update index entry
                        entries = [i for i in index["conversations"] if i.get("id") != conversation_id]
                        entries.append(entry)
                        _write_json(directory / "conversations_index.json", {"conversations": entries})
                except Exception:
                    # migration failed — serve linear read-only
                    return {**entry, "messages": raw, "migration_failed": True}
            result = {**entry, "messages": raw, "active_leaf_id": active_leaf}
            if not with_tree:
                # legacy shape: active path only, strip v2 fields
                path_msgs = self._active_path(raw, active_leaf)
                result["messages"] = [
                    {k: m.get(k) for k in ("role","text","question","data","error","createdAt")}
                    for m in path_msgs
                ]
            return result

    def save_conversation(self, user_id: str, value: dict) -> dict:
        if not isinstance(value, dict):
            raise ValueError("Conversation must be an object.")
        # P-01 hardening: optimistic concurrency — the base_updated_at check
        # runs INSIDE _conversation_lock below (it previously read the index
        # unlocked and swallowed every error, so conflicts raced silently)
        base = value.get("base_updated_at")
        conversation_id = str(value.get("id") or f"chat_{uuid.uuid4().hex}")
        if not CONVERSATION_ID_RE.fullmatch(conversation_id):
            raise ValueError("Invalid conversation identifier.")
        title = str(value.get("title") or "New conversation").strip()[:200]
        messages = value.get("messages", [])
        # reject mixed-schema lists: a v2 message would mark the whole
        # conversation v2 and fabricate parent chains for legacy messages
        _v2_flags = {bool(m.get("schema_v") == 2) for m in messages if isinstance(m, dict)}
        if len(_v2_flags) > 1:
            raise ValueError("Conversation mixes schema versions; migrate first.")
        is_v2 = (_v2_flags.pop() if _v2_flags else False) or value.get("schema_v") == 2
        cap = 5000 if is_v2 else 1000
        if not isinstance(messages, list) or len(messages) > cap:
            raise ValueError(f"Conversation messages must be a list of at most {cap:,} items.")
        normalized = []
        total_chars = 0
        for message in messages:
            if not isinstance(message, dict) or message.get("role") not in {"user", "assistant", "error"}:
                raise ValueError("Conversation contains an invalid message.")
            text = message.get("text")
            if not isinstance(text, str) or len(text) > 1_000_000:
                raise ValueError("Conversation message text is invalid or too long.")
            total_chars += len(text)
            if total_chars > 20_000_000:
                raise ValueError("Conversation is too large to save.")
            node = {
                "role": message["role"], "text": text,
                "question": str(message.get("question") or ""),
                "data": message.get("data") if isinstance(message.get("data"), dict) else None,
                "error": bool(message.get("error", False)),
                "createdAt": int(message.get("createdAt") or int(time.time() * 1000)),
            }
            # Phase 5: preserve v2 fields
            if is_v2:
                node["id"] = str(message.get("id") or f"msg_{uuid.uuid4().hex[:16]}")[:40]
                node["parent_id"] = str(message.get("parent_id") or "")[:40] or None
                node["schema_v"] = 2
            normalized.append(node)
        updated_at = int(value.get("updatedAt") or int(time.time() * 1000))
        entry = {"id": conversation_id, "title": title, "updatedAt": updated_at, "message_count": len(normalized)}
        folder = str(value.get("folder") or "").strip()[:100]
        if folder:
            entry["folder"] = folder
        if value.get("pinned"):
            entry["pinned"] = True
        # projects + branching metadata (B-8/B-6)
        project_id = str(value.get("project_id") or "").strip()[:64]
        if project_id:
            entry["project_id"] = project_id
        branched_from = str(value.get("branched_from") or "").strip()[:64]
        if branched_from:
            entry["branched_from"] = branched_from
        if is_v2 or value.get("schema_v") == 2:
            entry["schema_v"] = 2
            leaf = str(value.get("active_leaf_id") or "")[:40]
            if leaf:
                entry["active_leaf_id"] = leaf
        directory = self._conversation_directory(user_id)
        with self._conversation_lock(directory):
            index_path = directory / "conversations_index.json"
            try:
                index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                index = {"conversations": []}
            entries = index.get("conversations", []) if isinstance(index, dict) else []
            if base is not None:
                current_entry = next((i for i in entries if i.get("id") == conversation_id), None)
                current = int((current_entry or {}).get("updatedAt") or 0)
                if int(base) != current:
                    raise ConversationConflict("Conversation was modified elsewhere.")
            temporary = directory / f".{conversation_id}.{uuid.uuid4().hex}.tmp"
            try:
                with temporary.open("w", encoding="utf-8") as handle:
                    for message in normalized:
                        handle.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
                os.chmod(temporary, 0o600)
                temporary.replace(directory / f"{conversation_id}.jsonl")
            finally:
                temporary.unlink(missing_ok=True)
            entries = [item for item in entries if item.get("id") != conversation_id]
            entries.append(entry)
            entries.sort(key=lambda item: int(item.get("updatedAt") or 0), reverse=True)
            _write_json(index_path, {"conversations": entries})
        return entry

    # ---- projects (B-8) ----
    def _projects_path(self, user_id: str) -> Path:
        return self._user_directory(user_id) / "projects.json"

    def list_projects(self, user_id: str) -> list[dict]:
        try:
            with self._conversation_lock(self._user_directory(user_id)):
                data = json.loads(self._projects_path(user_id).read_text(encoding="utf-8"))
            return list(data.get("projects", []))
        except (OSError, json.JSONDecodeError):
            return []

    def save_project(self, user_id: str, value: dict) -> dict:
        pid = str(value.get("id") or f"proj_{uuid.uuid4().hex[:12]}")
        name = str(value.get("name") or "").strip()[:100]
        if not name:
            raise ValueError("Project name is required.")
        project = {
            "id": pid, "name": name,
            "description": str(value.get("description") or "")[:500],
            "system_prompt": str(value.get("system_prompt") or "")[:8000],
            "default_model": str(value.get("default_model") or "")[:300],
            "collection_id": str(value.get("collection_id") or "")[:100],
            "createdAt": int(value.get("createdAt") or time.time() * 1000),
            "updatedAt": int(time.time() * 1000),
        }
        path = self._projects_path(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # read-modify-write under the user-dir lock — concurrent saves used to
        # lose each other's projects
        with self._conversation_lock(path.parent):
            projects = [p for p in self.list_projects(user_id) if p.get("id") != pid]
            projects.append(project)
            _write_json(path, {"projects": projects})
        return project

    def delete_project(self, user_id: str, project_id: str) -> None:
        path = self._projects_path(user_id)
        with self._conversation_lock(path.parent):
            projects = [p for p in self.list_projects(user_id) if p.get("id") != project_id]
            _write_json(path, {"projects": projects})
        # unassign chats: scrub project_id from index entries immediately
        conv_dir = self._conversation_directory(user_id)
        index_path = conv_dir / "conversations_index.json"
        with self._conversation_lock(conv_dir):
            try:
                index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return
            changed = False
            for entry in index.get("conversations", []):
                if entry.get("project_id") == project_id:
                    entry["project_id"] = None
                    changed = True
            if changed:
                _write_json(index_path, index)

    # ---- canvas (C-17) ----
    def _canvas_dir(self, user_id: str) -> Path:
        d = self._user_directory(user_id) / "canvas"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def list_canvas(self, user_id: str) -> list[dict]:
        out = []
        for f in sorted(self._canvas_dir(user_id).glob("*.json")):
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def save_canvas(self, user_id: str, value: dict) -> dict:
        cid = str(value.get("id") or f"cv_{uuid.uuid4().hex[:12]}")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid):
            raise ValueError("Invalid canvas id.")
        doc = {
            "id": cid, "title": str(value.get("title") or "Untitled")[:200],
            "content": str(value.get("content") or "")[:200_000],
            "updatedAt": int(time.time() * 1000),
        }
        _write_json(self._canvas_dir(user_id) / f"{cid}.json", doc)
        return doc

    def delete_canvas(self, user_id: str, canvas_id: str) -> None:
        (self._canvas_dir(user_id) / f"{canvas_id}.json").unlink(missing_ok=True)

    def search_conversations(self, user_id: str, query: str, limit: int = 20) -> list[dict]:
        """Full-text search across a user's saved conversation messages."""
        query = (query or "").strip().casefold()
        if not query:
            return []
        results = []
        directory = self._conversation_directory(user_id)
        try:
            files = sorted(directory.glob("*.jsonl"))
        except OSError:
            return []
        for path in files:
            if path.name == "conversations_index.json":
                continue
            try:
                # skip oversized files — a single huge conversation shouldn't
                # stall every keystroke-debounced search (A49)
                if path.stat().st_size > 5 * 1024 * 1024:
                    continue
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            title = ""
            snippet = ""
            updated = 0
            for line in lines:
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = str(message.get("text") or "")
                updated = max(updated, int(message.get("createdAt") or 0))
                if not title and message.get("role") == "user":
                    title = text[:80]
                if not snippet and query in text.casefold():
                    idx = text.casefold().find(query)
                    snippet = ("…" + text[max(0, idx - 40): idx + 80].replace("\n", " ") + "…")
            if snippet:
                results.append({
                    "id": path.stem,
                    "title": title or path.stem,
                    "updatedAt": updated,
                    "snippet": snippet,
                })
            # do NOT break at `limit` here — filename order != recency, so the
            # first 20 matches would hide newer conversations entirely
        results.sort(key=lambda item: item.get("updatedAt") or 0, reverse=True)
        return results[:limit]

    def _conversation_path(self, directory: Path, conversation_id: str) -> Path:
        if not CONVERSATION_ID_RE.fullmatch(str(conversation_id)):
            raise ValueError("Invalid conversation identifier.")
        path = directory / f"{conversation_id}.jsonl"
        if not path.is_file():
            raise ValueError("Conversation was not found.")
        return path

    def truncate_conversation(self, user_id: str, conversation_id: str, keep: int) -> dict:
        """Keep the first `keep` messages of a conversation (edit/regenerate support)."""
        directory = self._conversation_directory(user_id)
        path = self._conversation_path(directory, conversation_id)
        with self._conversation_lock(directory):
            lines = path.read_text(encoding="utf-8").splitlines()
            messages = []
            for line in lines:
                try:
                    messages.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            index_path = directory / "conversations_index.json"
            try:
                index = json.loads(index_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                index = {"conversations": []}
            entries = index.get("conversations", []) if isinstance(index, dict) else []
            entry = next((e for e in entries if e.get("id") == conversation_id), None)
            is_v2 = bool(entry and entry.get("schema_v") == 2) or any(
                isinstance(m, dict) and m.get("schema_v") == 2 for m in messages)
            if is_v2:
                # branch-aware: `keep` counts messages on the ACTIVE path, not
                # raw JSONL lines — off-path siblings must not shift the cut
                active_leaf = (entry or {}).get("active_leaf_id")
                path_msgs = self._active_path(messages, active_leaf)
                keep = max(0, min(int(keep), len(path_msgs)))
                kept_ids = {m.get("id") for m in path_msgs[:keep]}
                kept = [m for m in messages
                        if isinstance(m, dict) and m.get("id") in kept_ids]
                new_leaf = path_msgs[keep - 1].get("id") if keep else None
            else:
                keep = max(0, min(int(keep), len(messages)))
                kept = messages[:keep]
                new_leaf = None
            temp = path.with_name(f"{path.stem}.{uuid.uuid4().hex}.tmp")
            with temp.open("w", encoding="utf-8") as handle:
                for message in kept:
                    handle.write(json.dumps(message, ensure_ascii=False) + "\n")
            os.replace(temp, path)
            found = False
            for entry in entries:
                if entry.get("id") == conversation_id:
                    # preserve a custom title — only backfill when absent
                    if not str(entry.get("title") or "").strip():
                        entry["title"] = next(
                            (str(m.get("text") or "")[:80] for m in kept if m.get("role") == "user"),
                            entry.get("title", ""))
                    entry["message_count"] = len(kept)
                    entry["updatedAt"] = int(time.time() * 1000)
                    if is_v2:
                        entry["schema_v"] = 2
                        if new_leaf:
                            entry["active_leaf_id"] = new_leaf
                        elif "active_leaf_id" in entry:
                            del entry["active_leaf_id"]
                    found = True
            if not found:
                raise ValueError("Conversation was not found.")
            _write_json(index_path, {"conversations": entries})
        return {"id": conversation_id, "kept": len(kept)}

    def delete_conversation(self, user_id: str, conversation_id: str) -> None:
        if not CONVERSATION_ID_RE.fullmatch(conversation_id):
            raise ValueError("Invalid conversation identifier.")
        directory = self._conversation_directory(user_id)
        with self._conversation_lock(directory):
            index_path = directory / "conversations_index.json"
            index = json.loads(index_path.read_text(encoding="utf-8"))
            entries = [item for item in index.get("conversations", []) if item.get("id") != conversation_id]
            if len(entries) == len(index.get("conversations", [])):
                raise ValueError("Conversation was not found.")
            (directory / f"{conversation_id}.jsonl").unlink(missing_ok=True)
            _write_json(index_path, {"conversations": entries})

