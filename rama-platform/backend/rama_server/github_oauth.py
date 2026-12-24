"""GitHub OAuth device-flow and API helpers for the Rama integration.

All secrets remain server-side. Device codes and access/refresh tokens are
encrypted before persistence with the platform's existing secret key.
"""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, unquote
from urllib.request import Request, urlopen
from typing import Any

GITHUB_OAUTH_BASE = "https://github.com/login/oauth"
GITHUB_API_BASE = "https://api.github.com"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class GitHubOAuthError(RuntimeError):
    """A safe, non-secret-bearing error from the GitHub integration."""

    def __init__(self, message: str, *, status_code: int = 502,
                 payload: dict[str, Any] | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload or {}


def _read_json(response) -> dict[str, Any] | list[Any]:
    raw = response.read()
    if not raw:
        return {}
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GitHubOAuthError("GitHub returned an unreadable response.") from None
    if not isinstance(value, (dict, list)):
        raise GitHubOAuthError("GitHub returned an unexpected response.")
    return value


def _request_json(method: str, url: str, *, form: dict[str, str] | None = None,
                  token: str | None = None,
                  body: dict[str, Any] | None = None) -> tuple[Any, dict[str, str], int]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "Rama-GitHub-Integration",
    }
    data = None
    if form is not None:
        data = urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    req = Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=20) as response:
            return _read_json(response), dict(response.headers.items()), response.status
    except HTTPError as exc:
        try:
            payload = _read_json(exc)
        except GitHubOAuthError:
            payload = {}
        if isinstance(payload, list):
            payload = {"items": payload}
        message = str(payload.get("error_description") or payload.get("message")
                      or payload.get("error") or "GitHub rejected the request.")
        status = 401 if exc.code == 401 else 403 if exc.code == 403 else 502
        raise GitHubOAuthError(message[:240], status_code=status,
                               payload=payload) from None
    except (URLError, TimeoutError, OSError):
        raise GitHubOAuthError("Could not reach GitHub. Check the server's network connection.") from None


def request_device_code(client_id: str, scope: str) -> dict[str, Any]:
    payload, _, _ = _request_json(
        "POST", GITHUB_OAUTH_BASE + "/device/code",
        form={"client_id": client_id, "scope": scope},
    )
    if not isinstance(payload, dict):
        raise GitHubOAuthError("GitHub returned an invalid device authorization response.")
    return payload


def poll_device_token(client_id: str, device_code: str) -> dict[str, Any]:
    payload, _, _ = _request_json(
        "POST", GITHUB_OAUTH_BASE + "/access_token",
        form={"client_id": client_id, "device_code": device_code,
              "grant_type": DEVICE_GRANT},
    )
    if not isinstance(payload, dict):
        raise GitHubOAuthError("GitHub returned an invalid device authorization response.")
    return payload


def refresh_device_token(client_id: str, refresh_token: str) -> dict[str, Any]:
    payload, _, _ = _request_json(
        "POST", GITHUB_OAUTH_BASE + "/access_token",
        form={"client_id": client_id, "grant_type": "refresh_token",
              "refresh_token": refresh_token},
    )
    if not isinstance(payload, dict):
        raise GitHubOAuthError("GitHub returned an invalid token refresh response.")
    return payload


def github_user(access_token: str) -> dict[str, Any]:
    payload, _, _ = _request_json("GET", GITHUB_API_BASE + "/user", token=access_token)
    if not isinstance(payload, dict) or not payload.get("id") or not payload.get("login"):
        raise GitHubOAuthError("GitHub did not return a valid account profile.")
    return payload


def _validated_repo_path(api_path: str) -> str:
    if not isinstance(api_path, str) or len(api_path) > 1800:
        raise GitHubOAuthError("A valid repository API path is required.", status_code=400)
    parts = urlsplit(api_path)
    if parts.scheme or parts.netloc or parts.query or parts.fragment or not parts.path.startswith("/repos/"):
        raise GitHubOAuthError("Only GitHub repository API paths are allowed.", status_code=400)
    decoded = unquote(parts.path)
    segments = decoded.split("/")
    import re
    if (len(segments) < 4 or segments[1] != "repos"
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", segments[2])
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", segments[3])
            or any(part in {".", ".."} for part in segments)
            or "\\" in decoded or any(ord(ch) < 32 for ch in decoded)):
        raise GitHubOAuthError("The repository API path is invalid.", status_code=400)
    return parts.path


def github_repository_request(access_token: str, method: str, api_path: str,
                              query: dict[str, Any] | None = None,
                              body: dict[str, Any] | None = None) -> tuple[Any, int, dict[str, str]]:
    method = str(method or "").upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise GitHubOAuthError("Unsupported GitHub API method.", status_code=400)
    path = _validated_repo_path(api_path)
    if method == "DELETE" and len(path.rstrip("/").split("/")) == 4:
        raise GitHubOAuthError("Deleting repositories through the Rama integration is disabled.", status_code=403)
    if method in {"POST", "PUT", "PATCH"} and body is not None and not isinstance(body, dict):
        raise GitHubOAuthError("The GitHub API request body must be a JSON object.", status_code=400)
    query_values: dict[str, str] = {}
    for key, value in (query or {}).items():
        if not isinstance(key, str) or not key or isinstance(value, (dict, list)):
            raise GitHubOAuthError("GitHub API query parameters must be simple values.", status_code=400)
        if value is not None:
            query_values[key] = str(value).lower() if isinstance(value, bool) else str(value)
    url = GITHUB_API_BASE + path
    if query_values:
        url += "?" + urlencode(query_values)
    payload, headers, status = _request_json(
        method, url, token=access_token,
        body=body if method in {"POST", "PUT", "PATCH"} else None,
    )
    return payload, status, headers


def list_user_repositories(access_token: str, page: int = 1) -> tuple[list[dict[str, Any]], bool]:
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= 100:
        raise GitHubOAuthError("Repository page must be between 1 and 100.")
    url = GITHUB_API_BASE + "/user/repos?" + urlencode({
        "per_page": "100", "page": str(page), "sort": "updated",
        "affiliation": "owner,collaborator,organization_member",
    })
    payload, headers, _ = _request_json("GET", url, token=access_token)
    if not isinstance(payload, list):
        raise GitHubOAuthError("GitHub returned an invalid repository list.")
    has_more = "rel=\"next\"" in headers.get("Link", "")
    return [item for item in payload if isinstance(item, dict)], has_more


__all__ = [
    "GitHubOAuthError", "github_repository_request", "github_user",
    "list_user_repositories", "poll_device_token", "refresh_device_token",
    "request_device_code",
]
