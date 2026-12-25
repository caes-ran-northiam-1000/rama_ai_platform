"""Repository Hub primitives: forge adapters, safe Git context, merge previews and release metadata.

The module intentionally exposes bounded read operations. It never runs a shell,
writes to a registered repository, follows forge redirects, or returns credentials.
"""
from __future__ import annotations

import json
import os
import re
import stat
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .provider_vault import InvalidToken, decrypt_provider_key, encrypt_provider_key
from .v5.eng.repo_intel import analyze_repo
from .v5.eng.worktrees import git_out

FORGE_PROVIDERS: dict[str, dict[str, str]] = {
    "gitlab": {"name": "GitLab", "api_base": "https://gitlab.com/api/v4", "auth": "private-token"},
    "bitbucket": {"name": "Bitbucket Cloud", "api_base": "https://api.bitbucket.org/2.0", "auth": "bearer"},
    "gitea": {"name": "Gitea", "api_base": "", "auth": "token"},
    "forgejo": {"name": "Forgejo", "api_base": "", "auth": "token"},
}
REPO_PART_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
MAX_MERGE_BYTES = 1024 * 1024
MAX_MERGE_LINES = 20_000
MAX_API_BYTES = 4 * 1024 * 1024


class RepositoryHubError(ValueError):
    """Safe, user-displayable Repository Hub error."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ForgeConnectionStore:
    """Per-user encrypted forge-token store, independent of the legacy account DB."""

    def __init__(self, path: str | Path, secret_key: str, allowed_hosts: list[str] | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.secret_key = secret_key
        self.allowed_hosts = {str(x).strip().casefold() for x in (allowed_hosts or []) if str(x).strip()}
        self._init()

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self):
        with self._connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS forge_connections (
                user_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                base_url TEXT NOT NULL,
                encrypted_token TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(user_id, provider)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS forge_connections_user_idx ON forge_connections(user_id)")

    @staticmethod
    def validate_token(token: str) -> str:
        """Return a safe, normalized token before it is placed in an HTTP header."""
        if not isinstance(token, str):
            raise RepositoryHubError("The access token must be text.")
        # Check the raw value before trimming: str.strip() removes CR/LF,
        # tabs and other edge controls, which would otherwise turn a malformed
        # header credential into an apparently valid token.
        if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in token):
            raise RepositoryHubError("The access token contains invalid control characters.")
        clean_token = token.strip()
        if (
            not 16 <= len(clean_token) <= 8192
            or any(ord(char) < 33 or ord(char) > 126 for char in clean_token)
        ):
            raise RepositoryHubError("The access token is empty, too long or contains invalid header characters.")
        return clean_token

    def validate_base_url(self, provider: str, base_url: str | None) -> str:
        spec = FORGE_PROVIDERS.get(provider)
        if not spec:
            raise RepositoryHubError("Unsupported forge provider.")
        if provider == "bitbucket":
            if base_url and base_url.rstrip("/") != spec["api_base"]:
                raise RepositoryHubError("Bitbucket Cloud uses its official API endpoint.")
            return spec["api_base"]
        if provider == "gitlab" and not base_url:
            return spec["api_base"]
        raw = (base_url or "").strip().rstrip("/")
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").casefold()
        try:
            port = parsed.port
        except ValueError:
            raise RepositoryHubError("Forge API URL has an invalid port.") from None
        if parsed.scheme not in {"https", "http"} or not host or parsed.username or parsed.password:
            raise RepositoryHubError("Enter a valid forge API URL. Credentials must be supplied in the token field.")
        if parsed.query or parsed.fragment:
            raise RepositoryHubError("Forge API URL cannot contain a query or fragment.")
        local_http = parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local_http:
            raise RepositoryHubError("Self-hosted forge URLs must use HTTPS.")
        if port is not None and not 1 <= port <= 65535:
            raise RepositoryHubError("Forge API URL has an invalid port.")

        # A hostname-only allowlist must not let a user redirect a stored
        # credential to an unrelated service port on that same host. Standard
        # HTTPS accepts a hostname entry; non-standard HTTPS ports require an
        # exact host:port entry from the administrator.
        if not local_http:
            authority = (
                f"[{host}]:{port}" if ":" in host and port is not None
                else f"{host}:{port}" if port is not None
                else host
            ).casefold()
            standard_https = port in {None, 443}
            allowed = (
                (host in self.allowed_hosts or authority in self.allowed_hosts)
                if standard_https else authority in self.allowed_hosts
            )
            if not allowed:
                if standard_https:
                    raise RepositoryHubError(
                        "This self-hosted forge host is not allowlisted by the Rama server administrator."
                    )
                raise RepositoryHubError(
                    "Non-standard HTTPS ports must be explicitly allowlisted as host:port by the Rama server administrator."
                )
        path = parsed.path.rstrip("/")
        if provider == "gitlab":
            if path and not path.endswith("/api/v4"):
                path += "/api/v4"
            elif not path:
                path = "/api/v4"
        elif not path.endswith("/api/v1"):
            path += "/api/v1"
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def save(self, user_id: str, provider: str, token: str, base_url: str | None = None) -> dict:
        if provider not in FORGE_PROVIDERS:
            raise RepositoryHubError("GitHub uses the existing OAuth connection in Settings. Other supported providers are GitLab, Bitbucket, Gitea and Forgejo.")
        clean_token = self.validate_token(token)
        api_base = self.validate_base_url(provider, base_url)
        encrypted = encrypt_provider_key(self.secret_key, clean_token)
        now = time.time()
        with self._connect() as conn:
            conn.execute("""INSERT INTO forge_connections(user_id,provider,base_url,encrypted_token,updated_at)
                VALUES(?,?,?,?,?) ON CONFLICT(user_id,provider) DO UPDATE SET
                base_url=excluded.base_url, encrypted_token=excluded.encrypted_token, updated_at=excluded.updated_at""",
                (user_id, provider, api_base, encrypted, now))
        return {"provider": provider, "base_url": api_base, "updated_at": now, "connected": True}

    def get(self, user_id: str, provider: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM forge_connections WHERE user_id=? AND provider=?",
                               (user_id, provider)).fetchone()
        if not row:
            return None
        try:
            token = decrypt_provider_key(self.secret_key, row["encrypted_token"])
        except (InvalidToken, ValueError, UnicodeError):
            raise RepositoryHubError("Stored forge credentials cannot be decrypted. Reconnect this forge.") from None
        return {"provider": provider, "base_url": row["base_url"], "token": token,
                "updated_at": row["updated_at"], "connected": True}

    def list(self, user_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT provider,base_url,updated_at FROM forge_connections WHERE user_id=? ORDER BY provider",
                                (user_id,)).fetchall()
        return [{"provider": r["provider"], "base_url": r["base_url"],
                 "updated_at": r["updated_at"], "connected": True} for r in rows]

    def delete(self, user_id: str, provider: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM forge_connections WHERE user_id=? AND provider=?",
                               (user_id, provider))
            return cur.rowcount > 0


def _forge_headers(provider: str, token: str) -> dict[str, str]:
    """Build provider auth headers only from a validated token and known adapter."""
    spec = FORGE_PROVIDERS.get(provider)
    if spec is None:
        raise RepositoryHubError("Unsupported forge provider.")
    safe_token = ForgeConnectionStore.validate_token(token)
    auth = spec["auth"]
    header = {"private-token": "PRIVATE-TOKEN", "bearer": "Authorization", "token": "Authorization"}[auth]
    value = safe_token if auth == "private-token" else ("Bearer " if auth == "bearer" else "token ") + safe_token
    return {"Accept": "application/json", "User-Agent": "Rama-Repository-Hub/1",
            "Authorization" if header == "Authorization" else header: value}


def forge_get(connection: dict, provider: str, path: str, query: dict | None = None) -> Any:
    if provider not in FORGE_PROVIDERS or not path.startswith("/") or ".." in path.split("/"):
        raise RepositoryHubError("Invalid forge API request.")
    base = connection["base_url"].rstrip("/")
    url = base + path
    if query:
        url += "?" + urlencode(query, doseq=True)
    req = Request(url, headers=_forge_headers(provider, connection["token"]), method="GET")
    opener = build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=15) as response:
            raw = response.read(MAX_API_BYTES + 1)
            if len(raw) > MAX_API_BYTES:
                raise RepositoryHubError("Forge response exceeded the 4 MB safety limit.")
            return json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise RepositoryHubError("Forge API redirects are blocked for credential safety.") from None
        if exc.code in {401, 403}:
            raise RepositoryHubError("Forge rejected the token or its permissions. Reconnect with the required repository-read scopes.") from None
        if exc.code == 404:
            raise RepositoryHubError("Repository or forge API endpoint was not found.") from None
        if exc.code == 429:
            raise RepositoryHubError("Forge rate limit reached. Try again later.") from None
        raise RepositoryHubError(f"Forge API request failed ({exc.code}).") from None
    except (URLError, TimeoutError, OSError):
        raise RepositoryHubError("Could not reach the forge API. Check the server network and forge URL.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RepositoryHubError("Forge returned an invalid JSON response.") from None


def verify_forge_connection(connection: dict, provider: str) -> dict:
    """Verify a stored-token candidate by reading the authenticated user's profile."""
    if provider not in FORGE_PROVIDERS:
        raise RepositoryHubError("Unsupported forge provider.")
    # Validate even when called outside connect_forge; never put arbitrary
    # caller-supplied token text directly into an Authorization header.
    safe_connection = {
        **connection,
        "token": ForgeConnectionStore.validate_token(connection.get("token")),
    }
    profile = forge_get(safe_connection, provider, "/user")
    if not isinstance(profile, dict):
        raise RepositoryHubError("Forge did not return an authenticated user profile.")
    account = next((
        profile.get(key) for key in (
            "username", "login", "nickname", "account_id", "uuid", "id", "name",
        )
        if isinstance(profile.get(key), (str, int))
        and not isinstance(profile.get(key), bool)
        and str(profile.get(key)).strip()
    ), None)
    if account is None:
        raise RepositoryHubError("Forge did not return a recognizable authenticated account.")
    return {"account": str(account).strip()[:160]}


def _repo_parts(owner: str, repo: str, provider: str | None = None) -> tuple[str, str]:
    owner_parts = owner.split("/") if provider == "gitlab" else [owner]
    if (
        len(owner_parts) > 9
        or any(
            part in {"", ".", ".."} or not REPO_PART_RE.fullmatch(part)
            for part in owner_parts
        )
        or not REPO_PART_RE.fullmatch(repo)
    ):
        raise RepositoryHubError("Repository owner and name must use safe forge path segments.")
    return owner, repo


def list_forge_repositories(connection: dict, provider: str,
                             page: int = 1) -> tuple[list[dict], bool]:
    """Return one bounded page of accessible repositories and whether another page exists."""
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 100:
        raise RepositoryHubError("Repository page must be between 1 and 100.")
    per_page = 30
    if provider == "gitlab":
        data = forge_get(
            connection, provider, "/projects",
            {"membership": "true", "per_page": per_page, "page": page,
             "order_by": "last_activity_at"},
        )
        rows = data if isinstance(data, list) else []
        has_more = len(rows) >= per_page
        items = [{
            "id": str(x.get("id", "")), "full_name": x.get("path_with_namespace"),
            "name": x.get("name"), "description": x.get("description"),
            "html_url": x.get("web_url"), "default_branch": x.get("default_branch"),
            "updated_at": x.get("last_activity_at"), "private": x.get("visibility") == "private",
        } for x in rows if isinstance(x, dict)]
        return items, has_more
    if provider == "bitbucket":
        data = forge_get(
            connection, provider, "/repositories",
            {"role": "member", "pagelen": per_page, "page": page},
        )
        rows = data.get("values", []) if isinstance(data, dict) else []
        has_more = bool(data.get("next")) if isinstance(data, dict) else False
        items = [{
            "id": x.get("uuid"), "full_name": x.get("full_name"),
            "name": x.get("name"), "description": x.get("description"),
            "html_url": (x.get("links") or {}).get("html", {}).get("href"),
            "default_branch": ((x.get("mainbranch") or {}).get("name")),
            "updated_at": x.get("updated_on"), "private": bool(x.get("is_private")),
        } for x in rows if isinstance(x, dict)]
        return items, has_more
    if provider not in {"gitea", "forgejo"}:
        raise RepositoryHubError("Unsupported forge provider.")
    data = forge_get(
        connection, provider, "/user/repos",
        {"limit": per_page, "page": page, "sort": "updated"},
    )
    rows = data if isinstance(data, list) else []
    has_more = len(rows) >= per_page
    items = [{
        "id": str(x.get("id", "")), "full_name": x.get("full_name"),
        "name": x.get("name"), "description": x.get("description"),
        "html_url": x.get("html_url"), "default_branch": x.get("default_branch"),
        "updated_at": x.get("updated_at"), "private": bool(x.get("private")),
    } for x in rows if isinstance(x, dict)]
    return items, has_more


def forge_write(connection: dict, provider: str, path: str, body: dict) -> Any:
    """Perform a bounded JSON POST to a configured forge without following redirects."""
    if provider not in FORGE_PROVIDERS or not path.startswith("/") or ".." in path.split("/"):
        raise RepositoryHubError("Invalid forge API request.")
    if not isinstance(body, dict):
        raise RepositoryHubError("Forge request body must be a JSON object.")
    base = connection["base_url"].rstrip("/")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    if len(data) > 256 * 1024:
        raise RepositoryHubError("Forge request body exceeds the 256 KB limit.")
    headers = _forge_headers(provider, connection["token"])
    headers["Content-Type"] = "application/json"
    request = Request(base + path, data=data, headers=headers, method="POST")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            raw = response.read(MAX_API_BYTES + 1)
            if len(raw) > MAX_API_BYTES:
                raise RepositoryHubError("Forge response exceeded the 4 MB safety limit.")
            return json.loads(raw.decode("utf-8")) if raw else {}
    except HTTPError as exc:
        if 300 <= exc.code < 400:
            raise RepositoryHubError("Forge API redirects are blocked for credential safety.") from None
        if exc.code in {401, 403}:
            raise RepositoryHubError("Forge rejected the token or its write permissions.") from None
        if exc.code == 404:
            raise RepositoryHubError("Pull request or forge API endpoint was not found.") from None
        if exc.code == 422:
            raise RepositoryHubError("Forge rejected the submitted review. Check the review state and content.") from None
        if exc.code == 429:
            raise RepositoryHubError("Forge rate limit reached. Try again later.") from None
        raise RepositoryHubError(f"Forge write request failed ({exc.code}).") from None
    except (URLError, TimeoutError, OSError):
        raise RepositoryHubError("Could not reach the forge API. Check the server network and forge URL.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RepositoryHubError("Forge returned an invalid JSON response.") from None


def forge_pull_request_detail(connection: dict, provider: str, owner: str,
                              repo: str, number: int) -> dict:
    """Normalize a pull request and its changed files, reviews and comments."""
    owner, repo = _repo_parts(owner, repo, provider)
    if not 1 <= int(number) <= 2_147_483_647:
        raise RepositoryHubError("Pull request number is invalid.")
    number = int(number)
    if provider == "gitlab":
        project = quote(owner + "/" + repo, safe="")
        root = f"/projects/{project}/merge_requests/{number}"
        detail = forge_get(connection, provider, root)
        change_data = forge_get(connection, provider, root + "/changes")
        notes = forge_get(connection, provider, root + "/notes", {"per_page": 50, "sort": "desc"})
        rows = change_data.get("changes", []) if isinstance(change_data, dict) else []
        comments = notes if isinstance(notes, list) else []
        files = [{"filename": x.get("new_path") or x.get("old_path"),
                  "status": ("renamed" if x.get("renamed_file") else
                             "added" if x.get("new_file") else
                             "removed" if x.get("deleted_file") else "modified"),
                  "patch": x.get("diff")} for x in rows]
        return {
            "number": number, "title": detail.get("title"), "body": detail.get("description"),
            "state": detail.get("state"), "url": detail.get("web_url"),
            "author": ((detail.get("author") or {}).get("username")),
            "base_branch": detail.get("target_branch"), "head_branch": detail.get("source_branch"),
            "files": files, "reviews": [], "comments": [
                {"id": x.get("id"), "body": x.get("body"),
                 "author": (x.get("author") or {}).get("username"),
                 "created_at": x.get("created_at"), "url": x.get("url")}
                for x in comments
            ],
        }
    if provider == "bitbucket":
        root = f"/repositories/{owner}/{repo}/pullrequests/{number}"
        detail = forge_get(connection, provider, root)
        diffstat = forge_get(connection, provider, root + "/diffstat", {"pagelen": 100})
        comments_data = forge_get(connection, provider, root + "/comments", {"pagelen": 50})
        values = diffstat.get("values", []) if isinstance(diffstat, dict) else []
        comments = comments_data.get("values", []) if isinstance(comments_data, dict) else []
        return {
            "number": number, "title": detail.get("title"),
            "body": ((detail.get("summary") or {}).get("raw")),
            "state": detail.get("state"), "url": (detail.get("links") or {}).get("html", {}).get("href"),
            "author": ((detail.get("author") or {}).get("display_name")),
            "base_branch": (((detail.get("destination") or {}).get("branch") or {}).get("name")),
            "head_branch": (((detail.get("source") or {}).get("branch") or {}).get("name")),
            "files": [{"filename": ((x.get("new") or x.get("old") or {}).get("path")),
                       "status": x.get("status"),
                       "additions": x.get("lines_added"), "deletions": x.get("lines_removed")}
                      for x in values],
            "reviews": (detail.get("participants") or []),
            "comments": [{"id": x.get("id"),
                          "body": (((x.get("content") or {}).get("raw"))),
                          "author": ((x.get("user") or {}).get("display_name")),
                          "created_at": x.get("created_on")}
                         for x in comments],
        }
    if provider not in {"gitea", "forgejo"}:
        raise RepositoryHubError("Unsupported forge provider.")
    root = f"/repos/{owner}/{repo}/pulls/{number}"
    detail = forge_get(connection, provider, root)
    files = forge_get(connection, provider, root + "/files", {"per_page": 100})
    reviews = forge_get(connection, provider, root + "/reviews", {"per_page": 100})
    comments = forge_get(connection, provider, f"/repos/{owner}/{repo}/issues/{number}/comments",
                          {"per_page": 50})
    inline = forge_get(connection, provider, root + "/comments", {"per_page": 50})
    file_rows = files if isinstance(files, list) else []
    review_rows = reviews if isinstance(reviews, list) else []
    comment_rows = comments if isinstance(comments, list) else []
    inline_rows = inline if isinstance(inline, list) else []
    return {
        "number": number, "title": detail.get("title"), "body": detail.get("body"),
        "state": detail.get("state"), "url": detail.get("html_url") or detail.get("url"),
        "author": ((detail.get("user") or {}).get("login")),
        "base_branch": ((detail.get("base") or {}).get("ref")),
        "head_branch": ((detail.get("head") or {}).get("ref")),
        "files": [{"filename": x.get("filename"), "status": x.get("status"),
                   "additions": x.get("additions"), "deletions": x.get("deletions"),
                   "patch": x.get("patch")} for x in file_rows],
        "reviews": [{"id": x.get("id"), "state": x.get("state"),
                     "body": x.get("body"), "author": ((x.get("user") or {}).get("login")),
                     "submitted_at": x.get("submitted_at")} for x in review_rows],
        "comments": [
            {"id": x.get("id"), "body": x.get("body"),
             "author": ((x.get("user") or {}).get("login")),
             "created_at": x.get("created_at"), "path": x.get("path"),
             "line": x.get("line"), "html_url": x.get("html_url")}
            for x in comment_rows + inline_rows
        ],
    }


def submit_forge_pull_request_review(connection: dict, provider: str, owner: str,
                                     repo: str, number: int, event: str,
                                     body: str) -> dict:
    """Submit a review/comment without granting the app additional forge scope."""
    owner, repo = _repo_parts(owner, repo, provider)
    if event not in {"COMMENT", "APPROVE", "REQUEST_CHANGES"}:
        raise RepositoryHubError("Review event must be COMMENT, APPROVE or REQUEST_CHANGES.")
    body = body.strip()
    if len(body) > 10_000 or (event != "APPROVE" and not body):
        raise RepositoryHubError("Comment and change-request reviews require 1–10,000 characters.")
    number = int(number)
    if provider in {"gitea", "forgejo"}:
        result = forge_write(connection, provider, f"/repos/{owner}/{repo}/pulls/{number}/reviews",
                             {"event": event, "body": body})
        return {"submitted": True, "event": event, "id": result.get("id")}
    if provider == "gitlab":
        root = f"/projects/{quote(owner + '/' + repo, safe='')}/merge_requests/{number}"
        if event == "APPROVE":
            result = forge_write(connection, provider, root + "/approve", {})
            return {"submitted": True, "event": event, "result": result}
        if event == "REQUEST_CHANGES":
            raise RepositoryHubError("GitLab does not expose a native request-changes review event; add a discussion comment instead.")
        result = forge_write(connection, provider, root + "/notes", {"body": body})
        return {"submitted": True, "event": event, "id": result.get("id")}
    if provider == "bitbucket":
        root = f"/repositories/{owner}/{repo}/pullrequests/{number}"
        if event == "APPROVE":
            result = forge_write(connection, provider, root + "/approve", {})
            return {"submitted": True, "event": event, "result": result}
        if event == "REQUEST_CHANGES":
            raise RepositoryHubError("Bitbucket review changes should be requested through the provider UI; Rama supports comments and approvals here.")
        result = forge_write(connection, provider, root + "/comments",
                             {"content": {"raw": body}})
        return {"submitted": True, "event": event, "id": result.get("id")}
    raise RepositoryHubError("Unsupported forge provider.")

def list_forge_pull_requests(connection: dict, provider: str, owner: str, repo: str) -> list[dict]:
    owner, repo = _repo_parts(owner, repo, provider)
    if provider == "gitlab":
        path = "/projects/" + quote(owner + "/" + repo, safe="") + "/merge_requests"
        data = forge_get(connection, provider, path, {"state": "opened", "per_page": 20})
    elif provider == "bitbucket":
        data = forge_get(connection, provider, f"/repositories/{owner}/{repo}/pullrequests",
                         {"state": "OPEN", "pagelen": 20})
        data = data.get("values", []) if isinstance(data, dict) else []
    else:
        data = forge_get(connection, provider, f"/repos/{owner}/{repo}/pulls",
                         {"state": "open", "limit": 20})
    rows = data if isinstance(data, list) else []
    return [{"id": (x.get("iid") or x.get("id")) if provider == "gitlab" else
                   (x.get("id")) if provider == "bitbucket" else
                   (x.get("number") or x.get("index") or x.get("id")),
             "title": x.get("title"), "state": x.get("state") or x.get("status"),
             "url": x.get("html_url") or x.get("web_url") or ((x.get("links") or {}).get("html", {}).get("href")),
             "author": ((x.get("user") or x.get("author") or {}).get("login")
                        or ((x.get("author") or {}).get("display_name"))),
             "updated_at": x.get("updated_at") or x.get("updated_on")}
            for x in rows]


def list_forge_pipelines(connection: dict, provider: str, owner: str, repo: str) -> list[dict]:
    owner, repo = _repo_parts(owner, repo, provider)
    if provider == "gitlab":
        path = "/projects/" + quote(owner + "/" + repo, safe="") + "/pipelines"
        data = forge_get(connection, provider, path, {"per_page": 20})
        rows = data if isinstance(data, list) else []
    elif provider == "bitbucket":
        data = forge_get(connection, provider, f"/repositories/{owner}/{repo}/pipelines/",
                         {"pagelen": 20})
        rows = data.get("values", []) if isinstance(data, dict) else []
        normalized: list[dict] = []
        for item in rows if isinstance(rows, list) else []:
            if not isinstance(item, dict):
                continue
            state = item.get("state") if isinstance(item.get("state"), dict) else {}
            raw_status = str(state.get("name") or "").upper()
            result = state.get("result") if isinstance(state.get("result"), dict) else {}
            raw_conclusion = str(result.get("name") or "").upper()
            status = {
                "PENDING": "queued",
                "IN_PROGRESS": "in_progress",
                "COMPLETED": "completed",
            }.get(raw_status, raw_status.lower() or "unknown")
            conclusion = {
                "SUCCESSFUL": "success",
                "FAILED": "failure",
                "ERROR": "error",
                "STOPPED": "cancelled",
                "HALTED": "cancelled",
            }.get(raw_conclusion, raw_conclusion.lower() or None)
            target = item.get("target") if isinstance(item.get("target"), dict) else {}
            links = item.get("links") if isinstance(item.get("links"), dict) else {}
            html = links.get("html") if isinstance(links.get("html"), dict) else {}
            normalized.append({
                "id": item.get("uuid"),
                "name": str(item.get("name") or item.get("build_number") or "Pipeline"),
                "status": status,
                "conclusion": conclusion,
                "branch": target.get("ref_name") or target.get("ref"),
                "url": html.get("href"),
                "created_at": item.get("created_on"),
            })
        return normalized
    else:
        data = forge_get(connection, provider, f"/repos/{owner}/{repo}/actions/runs",
                         {"limit": 20})
        rows = data.get("workflow_runs", data.get("runs", [])) if isinstance(data, dict) else []
    rows = rows if isinstance(rows, list) else []
    return [{"id": x.get("id"), "name": x.get("name") or x.get("pipeline", {}).get("name"),
             "status": x.get("status") or x.get("state"),
             "conclusion": x.get("conclusion") or x.get("result"),
             "branch": x.get("ref") or x.get("target", {}).get("ref_name"),
             "url": x.get("web_url") or x.get("html_url") or x.get("url"),
             "created_at": x.get("created_at") or x.get("created_on")}
            for x in rows if isinstance(x, dict)]

def git_overview(repo_path: str | Path, *, log_limit: int = 20) -> dict:
    root = Path(repo_path).resolve()
    if not root.is_dir():
        raise RepositoryHubError("Registered repository directory is unavailable.")
    branch = git_out(root, "branch", "--show-current")
    head = git_out(root, "rev-parse", "HEAD")
    status = git_out(root, "status", "--short", "--branch") or ""
    branches = git_out(root, "for-each-ref", "--format=%(refname:short)", "refs/heads") or ""
    commits = git_out(root, "log", f"-{max(1, min(log_limit, 50))}",
                      "--date=iso-strict", "--format=%H%x09%h%x09%ad%x09%s") or ""
    diff_stat = git_out(root, "diff", "--stat", "HEAD") or ""
    return {"branch": branch or None, "head_commit": head or None,
            "dirty": any(line and not line.startswith("##") for line in status.splitlines()),
            "status": status[:12000], "branches": [x for x in branches.splitlines() if x],
            "recent_commits": [line.split("\t", 3) for line in commits.splitlines()],
            "diff_stat": diff_stat[:12000]}


def quality_report(repo_path: str | Path) -> dict:
    """Bounded repository hygiene and static secret-pattern scan; never returns matched values."""
    root = Path(repo_path).resolve()
    intel = analyze_repo(root, max_files=12000, max_tree=4000, max_content=0)
    if "error" in intel:
        raise RepositoryHubError(intel["error"])
    paths = [str(x.get("path", "")) for x in intel.get("file_tree", [])]
    folded = [p.casefold() for p in paths]
    findings: list[dict[str, str]] = []
    secret_paths = (
        r"(^|/)\.env($|\.)", r"(^|/)(id_rsa|id_ed25519)(\.pub)?$",
        r"\.(pem|p12|pfx|key)$", r"(^|/)(credentials|secrets)\.(json|ya?ml)$",
    )
    for path in paths:
        if any(re.search(pattern, path, re.I) for pattern in secret_paths):
            findings.append({
                "severity": "high", "category": "secret-hygiene", "path": path,
                "message": "Potential credential-bearing file is tracked. Verify it is not a real credential and rotate any exposed secret.",
            })

    # Inspect only bounded, regular text files inside the repository. A
    # symlink, device, binary, oversized file or path escape is not opened.
    text_suffixes = {
        ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
        ".json", ".toml", ".yaml", ".yml", ".md", ".sh", ".ps1",
        ".ini", ".cfg", ".conf", ".properties", ".xml",
    }
    credential_patterns = (
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16})\b"),
        re.compile(r"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----"),
        re.compile(
            r"""(?im)\b(?:api[_-]?(?:key|token)|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|password|passwd|credential|secret)\b\s*[:=]\s*["']([^"']{16,})["']"""
        ),
    )
    content_files_scanned = 0
    content_bytes_scanned = 0
    seen_credential_paths: set[str] = set()
    for rel in paths:
        if content_files_scanned >= 2000 or content_bytes_scanned >= 12 * 1024 * 1024:
            break
        candidate = root / rel
        if Path(rel).suffix.casefold() not in text_suffixes:
            continue
        if any(re.search(pattern, rel, re.I) for pattern in secret_paths):
            continue
        try:
            metadata = os.lstat(candidate)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 128 * 1024:
                continue
            resolved = candidate.resolve()
            if resolved != root and root not in resolved.parents:
                continue
            raw = resolved.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw:
            continue
        content_files_scanned += 1
        content_bytes_scanned += len(raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for pattern in credential_patterns:
            match = pattern.search(text)
            if match:
                line = text.count("\n", 0, match.start()) + 1
                if rel not in seen_credential_paths:
                    findings.append({
                        "severity": "high", "category": "possible-hardcoded-credential",
                        "path": rel, "line": str(line),
                        "message": "A credential-like literal was detected. The matched value is deliberately not returned.",
                    })
                    seen_credential_paths.add(rel)
                break

    checks = [
        (any(p.startswith(".github/workflows/") for p in folded), "ci", "medium", "No GitHub Actions workflow was detected."),
        (any("/tests/" in f"/{p}" or p.startswith("tests/") for p in folded), "tests", "medium", "No tests directory was detected."),
        (any(p.endswith(("lock", ".lock", "poetry.lock", "uv.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock")) for p in folded), "dependency-lock", "low", "No dependency lockfile was detected."),
        (any(p.rsplit("/", 1)[-1].startswith("readme") for p in folded), "documentation", "low", "No README file was detected."),
        (any(p.rsplit("/", 1)[-1] in {"license", "license.md", "license.txt"} for p in folded), "license", "low", "No license file was detected."),
        (any(p.endswith("codeowners") for p in folded), "ownership", "low", "No CODEOWNERS file was detected."),
    ]
    for passed, category, severity, message in checks:
        if not passed:
            findings.append({"severity": severity, "category": category, "path": "", "message": message})

    # High-signal workflow hardening checks. Action pinning is a hygiene
    # warning; a write-enabled pull_request_target workflow is a high risk.
    for rel in paths:
        if not rel.casefold().startswith(".github/workflows/") or Path(rel).suffix.casefold() not in {".yml", ".yaml"}:
            continue
        try:
            candidate = root / rel
            metadata = os.lstat(candidate)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 64 * 1024:
                continue
            resolved = candidate.resolve()
            if resolved != root and root not in resolved.parents:
                continue
            workflow = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lowered = workflow.casefold()
        if "pull_request_target" in lowered and (
            re.search(r"(?im)^\s*permissions\s*:\s*(?:write-all|[\s\S]{0,600}contents\s*:\s*write)", workflow)
            or re.search(r"(?im)^\s*uses\s*:\s*actions/checkout@[^\s]+", workflow)
        ):
            findings.append({
                "severity": "high", "category": "workflow-security", "path": rel,
                "message": "A pull_request_target workflow combines privileged context with writable permissions or checkout. Review fork-PR trust boundaries.",
            })
        if re.search(r"(?im)^\s*permissions\s*:\s*write-all", workflow):
            findings.append({
                "severity": "medium", "category": "workflow-permissions", "path": rel,
                "message": "Workflow requests write-all permissions. Prefer the smallest required permission set.",
            })
        if re.search(r"(?im)^\s*uses\s*:\s*[^\s]+@v\d+", workflow):
            findings.append({
                "severity": "low", "category": "action-pinning", "path": rel,
                "message": "One or more GitHub Actions use movable version tags instead of immutable commit pins.",
            })

    overview = git_overview(root)
    if overview["dirty"]:
        findings.append({
            "severity": "low", "category": "working-tree", "path": "",
            "message": "The registered working tree has uncommitted changes. Review before creating or applying a patch.",
        })
    counts = {level: sum(f["severity"] == level for f in findings) for level in ("high", "medium", "low")}
    score = max(0, 100 - counts["high"] * 25 - counts["medium"] * 10 - counts["low"] * 3)
    return {
        "score": score, "counts": counts, "findings": findings,
        "files_scanned": intel.get("files_scanned", 0),
        "content_files_scanned": content_files_scanned,
        "content_bytes_scanned": content_bytes_scanned,
        "generated_at": intel.get("generated_at"),
    }

def copilot_context(repo_path: str | Path, task: str) -> dict:
    """Build a bounded prompt pack with safe source excerpts for Rama chat."""
    task = task.strip()
    if not task or len(task) > 6000:
        raise RepositoryHubError("Describe the repository task in 1–6000 characters.")
    root = Path(repo_path).resolve()
    intel = analyze_repo(root, max_files=12000, max_tree=2500, max_content=0)
    if "error" in intel:
        raise RepositoryHubError(intel["error"])
    overview = git_overview(root, log_limit=12)
    report = quality_report(root)
    safe_tree = []
    for item in intel.get("file_tree", []):
        path = str(item.get("path", ""))
        if not path or re.search(
            r"(^|/)\.env($|\.)|(^|/)(id_rsa|id_ed25519|credentials|secrets)(/|\.|$)|\.(pem|p12|pfx|key)$",
            path, re.I,
        ):
            continue
        safe_tree.append(path)

    # Keep source evidence useful, but never follow symlinks or read large,
    # binary, credential-shaped, or private-key files. Redaction is applied
    # before the content is serialized into the chat prompt.
    allowed_suffixes = {
        ".py", ".pyi", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".json",
        ".toml", ".yaml", ".yml", ".md", ".mdx", ".sh", ".ps1", ".html",
        ".css", ".scss", ".rs", ".go", ".java", ".sql", ".xml", ".cfg",
        ".ini", ".properties", ".env.example",
    }
    priority_names = {
        "readme.md", "pyproject.toml", "package.json", "app.py",
        "main.py", "server.py", "index.ts", "app.tsx", "index.tsx",
        "routes.py", "router.py",
    }
    ranked = sorted(
        safe_tree,
        key=lambda path: (
            0 if Path(path).name.casefold() in priority_names else 1,
            path.count("/"), len(path), path.casefold(),
        ),
    )
    snippets: dict[str, str] = {}
    total_chars = 0
    max_total_chars = 36_000
    max_file_bytes = 12_000
    redactions = (
        (re.compile(r"(?i)(\b(?:api[_-]?(?:key|token)|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|password|passwd|credential|token|secret|authorization)\b\s*[:=]\s*)([\"']?)([^\"'\s,;]+)([\"']?)"),
         r"\1\2[REDACTED]\4"),
        (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer [REDACTED]"),
        (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{12,})\b"),
         "[REDACTED_TOKEN]"),
    )
    for rel in ranked:
        if len(snippets) >= 24 or total_chars >= max_total_chars:
            break
        suffix = Path(rel).suffix.casefold()
        if suffix not in allowed_suffixes:
            continue
        try:
            candidate = root / rel
            metadata = os.lstat(candidate)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > max_file_bytes:
                continue
            resolved = candidate.resolve()
            if resolved != root and root not in resolved.parents:
                continue
            raw = resolved.read_bytes()
            if b"\x00" in raw or b"-----BEGIN" in raw and b"PRIVATE KEY-----" in raw:
                continue
            source = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        for pattern, replacement in redactions:
            source = pattern.sub(replacement, source)
        remaining = max_total_chars - total_chars
        source = source[:min(8000, remaining)]
        if not source.strip():
            continue
        snippets[rel] = source
        total_chars += len(source)

    context = {
        "repository": root.name,
        "branch": overview["branch"],
        "head_commit": overview["head_commit"],
        "dirty": overview["dirty"],
        "languages": intel.get("language_stats", {}),
        "entry_points": intel.get("entry_points", [])[:60],
        "file_paths": safe_tree[:2500],
        "source_snippets": snippets,
        "recent_commits": overview["recent_commits"],
        "diff_stat": overview["diff_stat"],
        "quality": {
            "score": report["score"],
            "findings": [
                {
                    **finding,
                    "path": (
                        "[REDACTED_PATH]"
                        if re.search(
                            r"(^|/)\.env($|\.)|(^|/)(id_rsa|id_ed25519|credentials|secrets)(/|\.|$)|\.(pem|p12|pfx|key)$",
                            str(finding.get("path", "")), re.I,
                        )
                        else finding.get("path", "")
                    ),
                }
                for finding in report["findings"][:80]
            ],
        },
        "source_limits": {
            "files_included": len(snippets),
            "max_file_bytes": max_file_bytes,
            "total_characters": total_chars,
            "credentials_redacted": True,
        },
    }
    prompt = (
        "Act as Rama's repository copilot. Use the repository evidence below, distinguish "
        "observed facts from hypotheses, identify relevant files before proposing changes, "
        "prefer small tested patches, preserve existing architecture and security boundaries, "
        "and never claim to have changed files or run tests unless the tools actually did so. "
        "Do not expose credentials or invent source code that was not provided. Source excerpts "
        "are read-only, size-bounded and redacted; request specific files when more context is needed.\n\n"
        f"User task:\n{task}\n\nRepository evidence:\n"
        + json.dumps(context, ensure_ascii=False, indent=2)
    )
    return {"context": context, "prompt": prompt, "context_version": "rama-repo-context/2"}

def regression_plan(repo_path: str | Path, good_commit: str, bad_commit: str) -> dict:
    if not COMMIT_RE.fullmatch(good_commit) or not COMMIT_RE.fullmatch(bad_commit):
        raise RepositoryHubError("Use full or abbreviated hexadecimal commit IDs for the known-good and regressed revisions.")
    root = Path(repo_path).resolve()
    good = git_out(root, "rev-parse", "--verify", f"{good_commit}^{{commit}}")
    bad = git_out(root, "rev-parse", "--verify", f"{bad_commit}^{{commit}}")
    if not good or not bad:
        raise RepositoryHubError("One or both revisions are not commits in this repository.")
    if good == bad:
        raise RepositoryHubError("Known-good and regressed revisions must be different.")
    if git_out(root, "merge-base", "--is-ancestor", good, bad) is None:
        raise RepositoryHubError("The known-good revision must be an ancestor of the regressed revision.")
    commits = git_out(
        root, "log", "--first-parent", "--ancestry-path", "--reverse",
        "--format=%H%x09%h%x09%s", f"{good}..{bad}",
    ) or ""
    rows = [line.split("\t", 2) for line in commits.splitlines()]
    candidate_count = len(rows)
    truncated = candidate_count > 500
    if truncated:
        rows = rows[:500]
    return {
        "good_commit": good,
        "bad_commit": bad,
        "candidate_commits": rows,
        "candidate_count": candidate_count,
        "candidate_list_count": len(rows),
        "truncated": truncated,
        "guided_bisect_supported": not truncated and bool(rows),
        "bisect_strategy": "first-parent integration path",
        "commands": [
            "git bisect start",
            f"git bisect bad {bad}",
            f"git bisect good {good}",
            "run the smallest deterministic regression test at each checkout",
            "git bisect reset",
        ],
        "execution_mode": "manual-plan-only",
        "safety_note": (
            "Rama does not change the repository's bisect state or execute test commands. "
            "Guided midpoint decisions use the first-parent integration path; this identifies "
            "the first bad integration boundary, not necessarily the original commit on a "
            "merged side branch. Use the included git bisect commands for full DAG analysis. "
            "A range longer than 500 commits requires narrowing before guided mode is available."
        ),
    }


def _line_edits(base_lines: list[str], variant_lines: list[str], side: str) -> list[tuple[int, int, list[str], str]]:
    from difflib import SequenceMatcher

    matcher = SequenceMatcher(a=base_lines, b=variant_lines, autojunk=True)
    return [
        (start, end, variant_lines[replacement_start:replacement_end], side)
        for opcode, start, end, replacement_start, replacement_end in matcher.get_opcodes()
        if opcode != "equal"
    ]


def _apply_line_edits(
    base_lines: list[str], start: int, end: int,
    edits: list[tuple[int, int, list[str], str]],
) -> list[str]:
    result: list[str] = []
    cursor = start
    for edit_start, edit_end, replacement, _side in sorted(edits, key=lambda item: (item[0], item[1])):
        result.extend(base_lines[cursor:edit_start])
        result.extend(replacement)
        cursor = edit_end
    result.extend(base_lines[cursor:end])
    return result


def _terminated(lines: list[str]) -> list[str]:
    if lines and not lines[-1].endswith(("\n", "\r")):
        return [*lines[:-1], lines[-1] + "\n"]
    return lines


def _three_way_text_merge(base: str, ours: str, theirs: str) -> tuple[str, int]:
    """Merge independent line edits and mark only genuinely overlapping edits."""
    base_lines = base.splitlines(keepends=True)
    ours_edits = _line_edits(base_lines, ours.splitlines(keepends=True), "ours")
    theirs_edits = _line_edits(base_lines, theirs.splitlines(keepends=True), "theirs")
    events = sorted([*ours_edits, *theirs_edits], key=lambda item: (item[0], item[1], item[3]))

    groups: list[list[tuple[int, int, list[str], str]]] = []
    for event in events:
        if not groups:
            groups.append([event])
            continue
        current = groups[-1]
        group_start = min(item[0] for item in current)
        group_end = max(item[1] for item in current)
        start, end = event[0], event[1]
        overlaps = (
            start < group_end
            or (start == end and group_start <= start <= group_end)
            or (group_start == group_end and start == group_start)
        )
        if overlaps:
            current.append(event)
        else:
            groups.append([event])

    output: list[str] = []
    cursor = 0
    conflicts = 0
    for group in groups:
        start = min(item[0] for item in group)
        end = max(item[1] for item in group)
        output.extend(base_lines[cursor:start])
        base_segment = base_lines[start:end]
        ours_group = [item for item in group if item[3] == "ours"]
        theirs_group = [item for item in group if item[3] == "theirs"]
        ours_segment = _apply_line_edits(base_lines, start, end, ours_group) if ours_group else base_segment
        theirs_segment = _apply_line_edits(base_lines, start, end, theirs_group) if theirs_group else base_segment

        if not ours_group:
            output.extend(theirs_segment)
        elif not theirs_group or ours_segment == theirs_segment:
            output.extend(ours_segment)
        else:
            conflicts += 1
            output.append("<<<<<<< ours\n")
            output.extend(_terminated(ours_segment))
            output.append("||||||| base\n")
            output.extend(_terminated(base_segment))
            output.append("=======\n")
            output.extend(_terminated(theirs_segment))
            output.append(">>>>>>> theirs\n")
        cursor = end

    output.extend(base_lines[cursor:])
    return "".join(output), conflicts


def merge_preview(base: str, ours: str, theirs: str) -> dict:
    values = {"base": base, "ours": ours, "theirs": theirs}
    if not all(isinstance(value, str) for value in values.values()):
        raise RepositoryHubError("Three-way merge inputs must be text.")
    total = sum(len(value.encode("utf-8")) for value in values.values())
    if total > MAX_MERGE_BYTES * 3:
        raise RepositoryHubError("The three input versions exceed the 3 MB merge-workbench limit.")
    if max(len(value.splitlines()) for value in values.values()) > MAX_MERGE_LINES:
        raise RepositoryHubError("A merge input exceeds the 20,000-line workbench limit.")
    merged, conflict_count = _three_way_text_merge(base, ours, theirs)
    conflicts = conflict_count > 0
    return {
        "clean": not conflicts,
        "has_conflicts": conflicts,
        "merged_text": merged,
        "conflict_count": conflict_count,
        "mode": "preview-only",
        "message": "No conflicts." if not conflicts else "Resolve marked conflict sections before saving.",
    }

def os_devnull() -> str:
    import os
    return os.devnull


def fetch_latest_release(repository: str, channel: str = "stable") -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise RepositoryHubError("Release repository must be in owner/name form.")
    if channel not in {"stable", "beta"}:
        raise RepositoryHubError("Release channel must be stable or beta.")
    url = f"https://api.github.com/repos/{repository}/releases?per_page=20"
    request = Request(url, headers={"Accept": "application/vnd.github+json",
                                   "User-Agent": "Rama-Release-Manager/1"}, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=12) as response:
            raw = response.read(MAX_API_BYTES + 1)
            if len(raw) > MAX_API_BYTES:
                raise RepositoryHubError("Release metadata exceeded the response size limit.")
            releases = json.loads(raw.decode("utf-8")) if raw else []
    except HTTPError as exc:
        raise RepositoryHubError(f"Release service returned HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise RepositoryHubError("Could not reach GitHub Releases.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RepositoryHubError("GitHub returned invalid release metadata.") from None
    if not isinstance(releases, list):
        raise RepositoryHubError("GitHub returned an unexpected releases response.")
    chosen = next((r for r in releases if not r.get("draft") and
                   ((channel == "beta" and r.get("prerelease")) or
                    (channel == "stable" and not r.get("prerelease")))), None)
    if not chosen:
        return {"available": False, "repository": repository, "channel": channel,
                "message": "No published release is available for this channel."}
    assets = [{"name": a.get("name"), "size": a.get("size"),
               "download_url": a.get("browser_download_url"),
               "content_type": a.get("content_type")}
              for a in chosen.get("assets", [])]
    checksum = next((a for a in assets if str(a["name"]).casefold() in {"checksums.txt", "sha256sums.txt"}), None)
    return {"available": True, "repository": repository, "channel": channel,
            "tag": chosen.get("tag_name"), "name": chosen.get("name"),
            "published_at": chosen.get("published_at"), "html_url": chosen.get("html_url"),
            "body": str(chosen.get("body") or "")[:20000], "assets": assets,
            "checksums_asset": checksum,
            "integrity": "checksum-manifest-published" if checksum else "checksum-manifest-missing",
            "automatic_install": False}
