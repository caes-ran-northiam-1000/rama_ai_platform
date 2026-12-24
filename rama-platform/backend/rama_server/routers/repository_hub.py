"""Unified repository, forge, copilot, merge, bisect and release API."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..data_paths import store_path
from ..security import Principal, rate_limit, require_scope, session_only
from ..repository_hub import (
    FORGE_PROVIDERS, ForgeConnectionStore, RepositoryHubError, copilot_context,
    fetch_latest_release, git_overview, list_forge_pipelines,
    list_forge_pull_requests, list_forge_repositories, merge_preview,
    quality_report, regression_plan, forge_pull_request_detail,
    submit_forge_pull_request_review, verify_forge_connection, forge_write, forge_get,
)
from ..v5.eng.worktrees import WorktreeError, WorktreeManager
from . import v5_eng
from .github_integration import _access_token
from ..github_oauth import GitHubOAuthError, github_repository_request, list_user_repositories

router = APIRouter(prefix="/api/v6/repository", tags=["repository-hub"])
forge_rate = Depends(rate_limit("repository_hub_forge", "api_rate_per_minute"))
eng_dep = require_scope("admin")


class ForgeConnectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=16, max_length=8192)
    base_url: str | None = Field(default=None, max_length=1000)


class CopilotContextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str = Field(min_length=1, max_length=6000)


class BisectPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    good_commit: str = Field(min_length=7, max_length=40)
    bad_commit: str = Field(min_length=7, max_length=40)


class MergePreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base: str = Field(max_length=1024 * 1024)
    ours: str = Field(max_length=1024 * 1024)
    theirs: str = Field(max_length=1024 * 1024)


class WorktreeFileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1000)
    content: str = Field(max_length=1024 * 1024)
    expected_sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")

    @field_validator("path")
    @classmethod
    def validate_relative_path(cls, value: str) -> str:
        parts = value.split("/")
        if (
            value.startswith("/")
            or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or any(not part or part in {".", ".."} or ":" in part or part.casefold() == ".git"
                   for part in parts)
        ):
            raise ValueError("Worktree file path must be a safe repository-relative path.")
        return value


class PullRequestInlineCommentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1000)
    line: int = Field(ge=1, le=1_000_000)
    side: str = Field(default="RIGHT", pattern=r"^(LEFT|RIGHT)$")
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        if (
            not value.strip()
            or value.startswith("/")
            or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            raise ValueError("Inline comment path must be a safe changed-file path.")
        return value


class PullRequestReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: str = Field(pattern=r"^(COMMENT|APPROVE|REQUEST_CHANGES)$")
    body: str = Field(default="", max_length=10_000)
    comments: list[PullRequestInlineCommentIn] = Field(default_factory=list, max_length=30)


class WorkflowDispatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_./-]+$")
    inputs: dict[str, str] = Field(default_factory=dict)


class WorktreeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=2, max_length=32, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,31}$")
    base_commit: str = Field(min_length=7, max_length=40)


def _allowed_hosts(request: Request) -> list[str]:
    cfg = request.app.state.settings.section("repository_hub")
    raw = cfg.get("allowed_forge_hosts", [])
    return [str(x) for x in raw] if isinstance(raw, list) else []


def _forge_store(request: Request) -> ForgeConnectionStore:
    settings = request.app.state.settings
    store = getattr(request.app.state, "repository_hub_forge_store", None)
    if store is None:
        store = ForgeConnectionStore(
            store_path(settings.data_root, "platform", "repository_hub_forges.sqlite3"),
            settings.secret_key, _allowed_hosts(request))
        request.app.state.repository_hub_forge_store = store
    return store


def _repo(request: Request, repo_id: str, principal: Principal) -> dict:
    v5_eng.require_eng(request)
    try:
        return v5_eng.eng_store(request).get_repo(repo_id, principal.user_id, principal.is_admin)
    except Exception as exc:
        raise HTTPException(404, "Registered repository not found or not accessible.") from None


def _worktree_manager(request: Request, principal: Principal, repo_id: str) -> WorktreeManager:
    settings = request.app.state.settings
    user_key = hashlib.sha256(principal.user_id.encode("utf-8")).hexdigest()[:16]
    repo_key = hashlib.sha256(repo_id.encode("utf-8")).hexdigest()[:16]
    root = Path(settings.data_root) / "v6_repository_worktrees" / user_key / repo_key
    cache = getattr(request.app.state, "repository_hub_worktree_managers", None)
    if cache is None:
        cache = {}
        request.app.state.repository_hub_worktree_managers = cache
    key = (principal.user_id, repo_id)
    if key not in cache:
        cache[key] = WorktreeManager(root)
    return cache[key]


def _parse_forge_repository(provider: str, full_name: str) -> tuple[str, str]:
    """Parse a forge repository path while supporting nested GitLab namespaces."""
    parts = full_name.split("/")
    expected_valid = (
        2 <= len(parts) <= 10 if provider == "gitlab" else len(parts) == 2
    )
    if (
        not expected_valid
        or len(full_name) > 1000
        or any(
            part in {"", ".", ".."}
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part)
            for part in parts
        )
    ):
        if provider == "gitlab":
            raise HTTPException(422, "GitLab repository paths must contain a project and up to nine safe namespace segments.")
        raise HTTPException(422, "Repository owner and name must be simple path segments.")
    return "/".join(parts[:-1]), parts[-1]


def _oauth_http(exc: GitHubOAuthError) -> HTTPException:
    status = exc.status_code if exc.status_code in {400, 401, 403, 404, 409, 429} else 502
    return HTTPException(status, str(exc)[:300])


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RepositoryHubError):
        return HTTPException(400, str(exc))
    if isinstance(exc, WorktreeError):
        return HTTPException(409, str(exc)[:500])
    return HTTPException(500, "Repository Hub could not complete the request.")


@router.get("/forges", dependencies=[forge_rate])
def list_forges(request: Request, p: Principal = Depends(session_only)) -> dict:
    stored = {x["provider"]: x for x in _forge_store(request).list(p.user_id)}
    github = request.app.state.platform.get_github_connection(p.user_id)
    items = [{
        "id": "github", "name": "GitHub", "connected": bool(github),
        "connection_mode": "OAuth", "base_url": "https://api.github.com",
        "updated_at": github.get("updated_at") if github else None,
    }]
    for provider, spec in FORGE_PROVIDERS.items():
        row = stored.get(provider)
        items.append({"id": provider, "name": spec["name"],
                      "connected": bool(row), "connection_mode": "encrypted token",
                      "base_url": row.get("base_url") if row else spec["api_base"] or None,
                      "updated_at": row.get("updated_at") if row else None})
    return {"items": items, "self_hosted_host_allowlist_required": True,
            "schema_version": "rama.repository-hub/1"}


@router.put("/forges/{provider}/connection", dependencies=[forge_rate])
def connect_forge(provider: str, body: ForgeConnectionIn, request: Request,
                  p: Principal = Depends(session_only)) -> dict:
    if provider == "github":
        raise HTTPException(409, "Connect GitHub through Settings → GitHub. Rama reuses the encrypted OAuth device-flow connection.")
    try:
        store = _forge_store(request)
        clean_token = ForgeConnectionStore.validate_token(body.token)
        api_base = store.validate_base_url(provider, body.base_url)
        candidate = {"provider": provider, "base_url": api_base, "token": clean_token}
        identity = verify_forge_connection(candidate, provider)
        result = store.save(p.user_id, provider, clean_token, body.base_url)
    except RepositoryHubError as exc:
        raise _map_error(exc) from None
    return {**result, "account": identity["account"]}


@router.delete("/forges/{provider}/connection", dependencies=[forge_rate])
def disconnect_forge(provider: str, request: Request,
                     p: Principal = Depends(session_only)) -> dict:
    if provider == "github":
        raise HTTPException(409, "Disconnect GitHub through Settings → GitHub.")
    if provider not in FORGE_PROVIDERS:
        raise HTTPException(404, "Forge provider not found.")
    return {"disconnected": _forge_store(request).delete(p.user_id, provider)}


def _forge_connection(request: Request, p: Principal, provider: str) -> dict:
    if provider == "github":
        try:
            token = _access_token(request, p.user_id)
        except HTTPException:
            raise
        return {"provider": "github", "token": token, "base_url": "https://api.github.com"}
    try:
        connection = _forge_store(request).get(p.user_id, provider)
    except RepositoryHubError as exc:
        raise _map_error(exc) from None
    if not connection:
        raise HTTPException(404, "This forge is not connected to your Rama account.")
    return connection


@router.get("/forges/{provider}/repositories", dependencies=[forge_rate])
def forge_repositories(provider: str, request: Request, page: int = 1,
                       p: Principal = Depends(session_only)) -> dict:
    if isinstance(page, bool) or not 1 <= page <= 100:
        raise HTTPException(422, "Repository page must be between 1 and 100.")
    connection = _forge_connection(request, p, provider)
    try:
        if provider == "github":
            rows, has_more = list_user_repositories(connection["token"], page=page)
            items = [{"id": x.get("id"), "full_name": x.get("full_name"),
                      "name": x.get("name"), "description": x.get("description"),
                      "html_url": x.get("html_url"), "default_branch": x.get("default_branch"),
                      "updated_at": x.get("updated_at"), "private": bool(x.get("private"))}
                     for x in rows]
        else:
            items, has_more = list_forge_repositories(connection, provider, page=page)
    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise
        raise _map_error(RepositoryHubError(str(exc)[:300])) from None
    return {"items": items, "count": len(items), "has_more": has_more, "page": page}


@router.get("/forges/{provider}/repositories/{full_name:path}/pull-requests", dependencies=[forge_rate])
def forge_pull_requests(provider: str, full_name: str, request: Request,
                        p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    connection = _forge_connection(request, p, provider)
    try:
        if provider == "github":
            payload, _, _ = github_repository_request(
                connection["token"], "GET", f"/repos/{owner}/{repo}/pulls",
                {"state": "open", "per_page": 20}, None)
            rows = payload if isinstance(payload, list) else []
            items = [{"id": x.get("number"), "title": x.get("title"),
                      "state": x.get("state"), "url": x.get("html_url"),
                      "author": (x.get("user") or {}).get("login"),
                      "updated_at": x.get("updated_at")} for x in rows]
        else:
            items = list_forge_pull_requests(connection, provider, owner, repo)
    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise
        raise _map_error(RepositoryHubError(str(exc)[:300])) from None
    return {"items": items, "count": len(items)}


@router.get("/forges/{provider}/repositories/{full_name:path}/pipelines", dependencies=[forge_rate])
def forge_pipelines(provider: str, full_name: str, request: Request,
                    p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    connection = _forge_connection(request, p, provider)
    try:
        if provider == "github":
            payload, _, _ = github_repository_request(
                connection["token"], "GET", f"/repos/{owner}/{repo}/actions/runs",
                {"per_page": 20}, None)
            rows = payload.get("workflow_runs", []) if isinstance(payload, dict) else []
            items = [{"id": x.get("id"), "name": x.get("name"),
                      "status": x.get("status"), "conclusion": x.get("conclusion"),
                      "branch": x.get("head_branch"), "url": x.get("html_url"),
                      "created_at": x.get("created_at")} for x in rows]
        else:
            items = list_forge_pipelines(connection, provider, owner, repo)
    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise
        raise _map_error(RepositoryHubError(str(exc)[:300])) from None
    return {"items": items, "count": len(items)}


@router.get("/forges/{provider}/repositories/{full_name:path}/pull-requests/{number}", dependencies=[forge_rate])
def forge_pull_request_detail_route(provider: str, full_name: str, number: int,
                                    request: Request,
                                    p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    connection = _forge_connection(request, p, provider)
    try:
        if provider == "github":
            root = f"/repos/{owner}/{repo}/pulls/{number}"
            detail, _, _ = github_repository_request(connection["token"], "GET", root, None, None)
            files, files_truncated = _github_list_pages(connection["token"], root + "/files")
            reviews, reviews_truncated = _github_list_pages(
                connection["token"], root + "/reviews", max_pages=5, per_page=100)
            issue_comments, issue_comments_truncated = _github_list_pages(
                connection["token"], f"/repos/{owner}/{repo}/issues/{number}/comments",
                max_pages=5, per_page=100)
            inline_comments, inline_comments_truncated = _github_list_pages(
                connection["token"], root + "/comments", max_pages=5, per_page=100)
            if not isinstance(detail, dict):
                raise RepositoryHubError("GitHub returned an invalid pull request.")
            return {
                "number": number, "title": detail.get("title"), "body": detail.get("body"),
                "state": detail.get("state"), "url": detail.get("html_url"),
                "author": ((detail.get("user") or {}).get("login")),
                "base_branch": ((detail.get("base") or {}).get("ref")),
                "head_branch": ((detail.get("head") or {}).get("ref")),
                "draft": bool(detail.get("draft")),
                "mergeable": detail.get("mergeable"),
                "files": [{"filename": x.get("filename"), "status": x.get("status"),
                           "additions": x.get("additions"), "deletions": x.get("deletions"),
                           "patch": x.get("patch")} for x in files],
                "reviews": [{"id": x.get("id"), "state": x.get("state"), "body": x.get("body"),
                             "author": ((x.get("user") or {}).get("login")),
                             "submitted_at": x.get("submitted_at")}
                            for x in reviews],
                "comments": [
                    {"id": x.get("id"), "body": x.get("body"),
                     "author": ((x.get("user") or {}).get("login")),
                     "created_at": x.get("created_at"), "path": x.get("path"),
                     "line": x.get("line"), "html_url": x.get("html_url")}
                    for x in (issue_comments + inline_comments)
                ],
                "pagination": {
                    "files_truncated": files_truncated,
                    "reviews_truncated": reviews_truncated,
                    "issue_comments_truncated": issue_comments_truncated,
                    "inline_comments_truncated": inline_comments_truncated,
                },
            }
        return forge_pull_request_detail(connection, provider, owner, repo, number)
    except HTTPException:
        raise
    except Exception as exc:
        if isinstance(exc, GitHubOAuthError):
            raise _oauth_http(exc) from None
        raise _map_error(exc if isinstance(exc, RepositoryHubError) else RepositoryHubError(str(exc)[:300])) from None


GITHUB_API_PAGE_SIZE = 100
GITHUB_API_MAX_PAGES = 10


def _github_list_pages(token: str, path: str, *, max_pages: int = GITHUB_API_MAX_PAGES,
                       per_page: int = GITHUB_API_PAGE_SIZE) -> tuple[list[dict], bool]:
    """Read a GitHub list endpoint through its Link header with a strict page cap.

    Returns (items, truncated). The cap keeps a pathological API response from
    causing unbounded calls; callers can surface truncation rather than silently
    presenting a partial list as complete.
    """
    if not 1 <= max_pages <= 30 or not 1 <= per_page <= 100:
        raise RepositoryHubError("GitHub pagination limits are outside the supported range.")
    items: list[dict] = []
    for page in range(1, max_pages + 1):
        payload, _status, headers = github_repository_request(
            token, "GET", path, {"per_page": per_page, "page": page}, None,
        )
        if not isinstance(payload, list):
            raise RepositoryHubError("GitHub returned an invalid paginated list response.")
        items.extend(row for row in payload if isinstance(row, dict))
        link_header = str((headers or {}).get("Link") or (headers or {}).get("link") or "")
        has_next = bool(re.search(r'<[^>]+>;\s*rel="next"', link_header))
        if not has_next:
            return items, False
    return items, has_next


def _review_diff_positions(patch: str) -> set[tuple[int, str]]:
    """Return commentable (file-line, side) pairs represented by a unified diff."""
    positions: set[tuple[int, str]] = set()
    old_line = 0
    new_line = 0
    for row in patch.splitlines():
        hunk = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", row)
        if hunk:
            old_line = int(hunk.group(1))
            new_line = int(hunk.group(2))
            continue
        if row.startswith("\\") or row.startswith("+++") or row.startswith("---"):
            continue
        if row.startswith("+"):
            positions.add((new_line, "RIGHT"))
            new_line += 1
        elif row.startswith("-"):
            positions.add((old_line, "LEFT"))
            old_line += 1
        elif row.startswith(" "):
            positions.add((old_line, "LEFT"))
            positions.add((new_line, "RIGHT"))
            old_line += 1
            new_line += 1
    return positions


@router.post("/forges/{provider}/repositories/{full_name:path}/pull-requests/{number}/reviews", dependencies=[forge_rate])
def submit_pull_request_review(provider: str, full_name: str, number: int,
                               body: PullRequestReviewIn, request: Request,
                               p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    connection = _forge_connection(request, p, provider)
    try:
        if provider == "github":
            if body.event in {"COMMENT", "REQUEST_CHANGES"} and not body.body.strip():
                raise HTTPException(
                    422, "A review summary is required for comment and change-request reviews."
                )
            payload = {"event": body.event, "body": body.body}
            if body.comments:
                changed_files, files_truncated = _github_list_pages(
                    connection["token"], f"/repos/{owner}/{repo}/pulls/{number}/files")
                body_paths = {item.path for item in body.comments}
                changed_by_path = {
                    str(item.get("filename", "")): item
                    for item in changed_files if isinstance(item, dict) and item.get("filename")
                }
                unknown_paths = sorted(body_paths - set(changed_by_path))
                if unknown_paths:
                    if files_truncated:
                        raise HTTPException(
                            422,
                            "Rama inspected the first 1,000 changed files, but could not verify: "
                            + ", ".join(unknown_paths[:5]) + ". Review a smaller PR or use the forge UI.",
                        )
                    raise HTTPException(
                        422,
                        "Inline review comments must target files changed in this pull request: "
                        + ", ".join(unknown_paths[:5]),
                    )
                invalid_positions: list[str] = []
                positions_by_path: dict[str, set[tuple[int, str]]] = {}
                for comment in body.comments:
                    if comment.path not in positions_by_path:
                        patch = changed_by_path[comment.path].get("patch")
                        positions_by_path[comment.path] = (
                            _review_diff_positions(patch) if isinstance(patch, str) else set()
                        )
                    if (comment.line, comment.side) not in positions_by_path[comment.path]:
                        invalid_positions.append(f"{comment.path}:{comment.line} ({comment.side})")
                if invalid_positions:
                    raise HTTPException(
                        422,
                        "Inline review comments must target a line and side present in the pull-request diff: "
                        + ", ".join(invalid_positions[:5]),
                    )
                payload["comments"] = [item.model_dump() for item in body.comments]
            result, _, _ = github_repository_request(
                connection["token"], "POST", f"/repos/{owner}/{repo}/pulls/{number}/reviews",
                None, payload)
            return {
                "submitted": True,
                "event": body.event,
                "id": result.get("id") if isinstance(result, dict) else None,
                "inline_comments_submitted": len(body.comments),
            }
        if body.comments:
            raise HTTPException(
                501,
                "Inline review comments are currently supported for GitHub pull requests only.",
            )
        return submit_forge_pull_request_review(connection, provider, owner, repo,
                                                number, body.event, body.body)
    except HTTPException:
        raise
    except Exception as exc:
        if isinstance(exc, GitHubOAuthError):
            raise _oauth_http(exc) from None
        raise _map_error(exc if isinstance(exc, RepositoryHubError) else RepositoryHubError(str(exc)[:300])) from None


@router.get("/forges/{provider}/repositories/{full_name:path}/workflows", dependencies=[forge_rate])
def forge_workflows(provider: str, full_name: str, request: Request,
                    p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    if provider != "github":
        raise HTTPException(501, "Workflow discovery is currently supported for GitHub Actions. Pipeline summaries remain available across connected forges.")
    connection = _forge_connection(request, p, provider)
    try:
        payload, _, _ = github_repository_request(
            connection["token"], "GET", f"/repos/{owner}/{repo}/actions/workflows",
            {"per_page": 100}, None)
        rows = payload.get("workflows", []) if isinstance(payload, dict) else []
        return {"items": [{"id": x.get("id"), "name": x.get("name"),
                           "path": x.get("path"), "state": x.get("state"),
                           "url": x.get("html_url")} for x in rows],
                "count": len(rows)}
    except GitHubOAuthError as exc:
        raise _oauth_http(exc) from None


@router.get("/forges/{provider}/repositories/{full_name:path}/pipelines/{run_id}/jobs", dependencies=[forge_rate])
def forge_pipeline_jobs(provider: str, full_name: str, run_id: str,
                        request: Request, p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    raw_id = str(run_id).strip()
    if provider == "bitbucket":
        bare_uuid = raw_id[1:-1] if raw_id.startswith("{") and raw_id.endswith("}") else raw_id
        if (
            raw_id.startswith("{") != raw_id.endswith("}")
            or not re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                bare_uuid,
            )
        ):
            raise HTTPException(422, "Bitbucket pipeline ID must be a UUID.")
        connection = _forge_connection(request, p, provider)
        pipeline_uuid = quote("{" + bare_uuid + "}", safe="")
        path = f"/repositories/{owner}/{repo}/pipelines/{pipeline_uuid}/steps"
        page_size = 100
        max_pages = 10
        all_rows: list[dict] = []
        total_count: int | None = None
        next_page = True
        try:
            for page in range(1, max_pages + 1):
                payload = forge_get(
                    connection, provider, path,
                    {"pagelen": page_size, "page": page},
                )
                if not isinstance(payload, dict) or not isinstance(payload.get("values"), list):
                    raise RepositoryHubError("Bitbucket returned an invalid pipeline step list.")
                rows = [row for row in payload["values"] if isinstance(row, dict)]
                all_rows.extend(rows)
                raw_total = payload.get("size")
                if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
                    total_count = raw_total
                next_page = bool(payload.get("next"))
                if not next_page:
                    break
            truncated = (
                len(all_rows) < total_count if total_count is not None
                else next_page
            )
            items = []
            for index, item in enumerate(all_rows, start=1):
                state = item.get("state") if isinstance(item.get("state"), dict) else {}
                state_name = str(state.get("name") or "").upper()
                result = state.get("result") if isinstance(state.get("result"), dict) else {}
                result_name = str(result.get("name") or "").upper()
                status = {
                    "PENDING": "queued", "IN_PROGRESS": "in_progress",
                    "COMPLETED": "completed",
                }.get(state_name, state_name.lower() or "unknown")
                conclusion = {
                    "SUCCESSFUL": "success", "FAILED": "failure",
                    "ERROR": "error", "STOPPED": "cancelled", "HALTED": "cancelled",
                }.get(result_name, result_name.lower() or None)
                links = item.get("links") if isinstance(item.get("links"), dict) else {}
                html = links.get("html") if isinstance(links.get("html"), dict) else {}
                items.append({
                    "id": item.get("uuid") or f"step-{index}",
                    "name": item.get("name") or item.get("type") or f"Pipeline step {index}",
                    "status": status, "conclusion": conclusion,
                    "started_at": item.get("started_on"),
                    "completed_at": item.get("completed_on"),
                    "html_url": html.get("href"),
                    "steps": [],
                })
            return {
                "items": items, "count": len(items),
                "total_count": total_count, "truncated": truncated,
            }
        except RepositoryHubError as exc:
            raise _map_error(exc) from None
    if not re.fullmatch(r"[1-9][0-9]{0,9}", raw_id) or int(raw_id) > 2_147_483_647:
        raise HTTPException(422, "Pipeline/run ID must be a positive integer.")
    numeric_id = int(raw_id)
    if provider == "gitlab":
        connection = _forge_connection(request, p, provider)
        project = quote(owner + "/" + repo, safe="")
        try:
            all_rows: list[dict] = []
            last_page_count = 0
            for page in range(1, 11):
                rows = forge_get(
                    connection, provider,
                    f"/projects/{project}/pipelines/{run_id}/jobs",
                    {"per_page": 100, "page": page, "include_retried": "true"},
                )
                if not isinstance(rows, list):
                    raise RepositoryHubError("GitLab returned an invalid pipeline job list.")
                page_rows = [row for row in rows if isinstance(row, dict)]
                last_page_count = len(page_rows)
                all_rows.extend(page_rows)
                if last_page_count < 100:
                    break
            truncated = len(all_rows) >= 1000 and last_page_count == 100
            items = [{
                "id": x.get("id"), "name": x.get("name"),
                "stage": x.get("stage"), "status": x.get("status"),
                "conclusion": x.get("status"),
                "started_at": x.get("started_at"), "completed_at": x.get("finished_at"),
                "html_url": x.get("web_url"), "steps": [],
                "failure_reason": x.get("failure_reason"),
                "allow_failure": bool(x.get("allow_failure")),
            } for x in all_rows]
            return {"items": items, "count": len(items), "truncated": truncated}
        except RepositoryHubError as exc:
            raise _map_error(exc) from None
    if provider in {"gitea", "forgejo"}:
        connection = _forge_connection(request, p, provider)
        path = f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs"
        page_size = 100
        max_pages = 10
        all_rows: list[dict] = []
        total_count: int | None = None
        last_page_count = 0
        try:
            for page in range(1, max_pages + 1):
                payload = forge_get(
                    connection, provider, path,
                    {"page": page, "limit": page_size, "sort": "id", "order": "asc"},
                )
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise RepositoryHubError("Forge returned an invalid workflow job list.")
                rows = [row for row in payload["jobs"] if isinstance(row, dict)]
                last_page_count = len(rows)
                all_rows.extend(rows)
                raw_total = payload.get("total_count")
                if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
                    total_count = raw_total
                if total_count is not None and len(all_rows) >= total_count:
                    break
                if last_page_count < page_size:
                    break
            truncated = (
                len(all_rows) < total_count if total_count is not None
                else len(all_rows) >= max_pages * page_size and last_page_count == page_size
            )
            items = [{
                "id": x.get("id"), "name": x.get("name"),
                "status": x.get("status"), "conclusion": x.get("conclusion"),
                "started_at": x.get("started_at"), "completed_at": x.get("completed_at"),
                "html_url": x.get("html_url") or x.get("url"),
                "steps": x.get("steps", []) if isinstance(x.get("steps"), list) else [],
            } for x in all_rows]
            return {
                "items": items, "count": len(items),
                "total_count": total_count, "truncated": truncated,
            }
        except RepositoryHubError as exc:
            raise _map_error(exc) from None
    if provider != "github":
        raise HTTPException(501, "Job-level pipeline inspection is currently supported for GitHub Actions and GitLab.")
    connection = _forge_connection(request, p, provider)
    try:
        path = f"/repos/{owner}/{repo}/actions/runs/{run_id}/jobs"
        all_rows: list[dict] = []
        total_count: int | None = None
        has_next = False
        for page in range(1, 11):
            payload, _status, headers = github_repository_request(
                connection["token"], "GET", path, {"per_page": 100, "page": page}, None)
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise RepositoryHubError("GitHub returned an invalid workflow job list.")
            rows = [row for row in payload["jobs"] if isinstance(row, dict)]
            all_rows.extend(rows)
            raw_total = payload.get("total_count")
            if isinstance(raw_total, int) and not isinstance(raw_total, bool) and raw_total >= 0:
                total_count = raw_total
            link_header = str((headers or {}).get("Link") or (headers or {}).get("link") or "")
            has_next = bool(re.search(r'<[^>]+>;\s*rel="next"', link_header))
            if (total_count is not None and len(all_rows) >= total_count) or not has_next:
                break
        truncated = (
            len(all_rows) < total_count if total_count is not None
            else has_next
        )
        items = [{"id": x.get("id"), "name": x.get("name"),
                  "status": x.get("status"), "conclusion": x.get("conclusion"),
                  "started_at": x.get("started_at"), "completed_at": x.get("completed_at"),
                  "html_url": x.get("html_url"),
                  "steps": x.get("steps", []) if isinstance(x.get("steps"), list) else []}
                 for x in all_rows]
        return {
            "items": items, "count": len(items),
            "total_count": total_count, "truncated": truncated,
        }
    except GitHubOAuthError as exc:
        raise _oauth_http(exc) from None


@router.post("/forges/{provider}/repositories/{full_name:path}/pipelines/{run_id}/{action}", dependencies=[forge_rate])
def forge_pipeline_action(provider: str, full_name: str, run_id: str,
                           action: str, request: Request,
                           p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    raw_id = str(run_id).strip()

    if provider == "bitbucket":
        # Bitbucket IDs are UUIDs (normally returned with braces). Its public
        # pipeline API exposes stopPipeline, but not a full-run rerun endpoint.
        bare_uuid = raw_id[1:-1] if raw_id.startswith("{") and raw_id.endswith("}") else raw_id
        if (
            raw_id.startswith("{") != raw_id.endswith("}")
            or not re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                bare_uuid,
            )
        ):
            raise HTTPException(422, "Bitbucket pipeline ID must be a UUID.")
        if action != "cancel":
            raise HTTPException(501, "Bitbucket Cloud currently supports stopping active pipelines only.")
        connection = _forge_connection(request, p, provider)
        pipeline_uuid = quote("{" + bare_uuid + "}", safe="")
        path = f"/repositories/{owner}/{repo}/pipelines/{pipeline_uuid}/stopPipeline"
        try:
            result = forge_write(connection, provider, path, {})
            return {"ok": True, "action": action, "run_id": raw_id, "result": result}
        except RepositoryHubError as exc:
            raise _map_error(exc) from None

    if not re.fullmatch(r"[1-9][0-9]{0,9}", raw_id) or int(raw_id) > 2_147_483_647:
        raise HTTPException(422, "Pipeline/run ID must be a positive integer.")
    numeric_id = int(raw_id)

    if provider == "gitlab":
        # GitLab retry re-runs failed/canceled jobs within a pipeline; it is
        # not equivalent to GitHub's full workflow rerun or manual dispatch.
        gitlab_actions = {"rerun-failed": "retry", "cancel": "cancel"}
        endpoint = gitlab_actions.get(action)
        if endpoint is None:
            raise HTTPException(404, "Unsupported GitLab pipeline action.")
        connection = _forge_connection(request, p, provider)
        project = quote(owner + "/" + repo, safe="")
        try:
            result = forge_write(
                connection, provider,
                f"/projects/{project}/pipelines/{numeric_id}/{endpoint}", {},
            )
            return {"ok": True, "action": action, "run_id": numeric_id, "result": result}
        except RepositoryHubError as exc:
            raise _map_error(exc) from None

    if provider in {"gitea", "forgejo"}:
        # Gitea documents both endpoints; Forgejo v16 added cancellation and
        # v17 added rerun for completed workflow runs.
        actions = {"cancel": "cancel", "rerun": "rerun"}
        endpoint = actions.get(action)
        if endpoint is None:
            raise HTTPException(404, "Unsupported Actions workflow-run action.")
        connection = _forge_connection(request, p, provider)
        try:
            result = forge_write(
                connection, provider,
                f"/repos/{owner}/{repo}/actions/runs/{numeric_id}/{endpoint}", {},
            )
            return {"ok": True, "action": action, "run_id": numeric_id, "result": result}
        except RepositoryHubError as exc:
            raise _map_error(exc) from None

    if provider != "github":
        raise HTTPException(501, "Pipeline controls are not supported for this provider.")
    endpoints = {
        "rerun": f"/repos/{owner}/{repo}/actions/runs/{numeric_id}/rerun",
        "rerun-failed": f"/repos/{owner}/{repo}/actions/runs/{numeric_id}/rerun-failed-jobs",
        "cancel": f"/repos/{owner}/{repo}/actions/runs/{numeric_id}/cancel",
    }
    path = endpoints.get(action)
    if not path:
        raise HTTPException(404, "Unsupported workflow-run action.")
    connection = _forge_connection(request, p, provider)
    try:
        result, status, _ = github_repository_request(connection["token"], "POST", path, None, {})
        return {"ok": status in {200, 201, 202}, "action": action,
                "run_id": numeric_id, "result": result}
    except GitHubOAuthError as exc:
        raise _oauth_http(exc) from None

@router.post("/forges/{provider}/repositories/{full_name:path}/workflows/{workflow_id}/dispatch", dependencies=[forge_rate])
def dispatch_forge_workflow(provider: str, full_name: str, workflow_id: str,
                            body: WorkflowDispatchIn, request: Request,
                            p: Principal = Depends(session_only)) -> dict:
    owner, repo = _parse_forge_repository(provider, full_name)
    if provider != "github":
        raise HTTPException(501, "Manual workflow dispatch is currently supported for GitHub Actions.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", workflow_id):
        raise HTTPException(422, "Workflow identifier is invalid.")
    if len(body.inputs) > 20 or any(len(k) > 100 or len(v) > 1000 for k, v in body.inputs.items()):
        raise HTTPException(422, "Workflow inputs exceed the supported limits.")
    connection = _forge_connection(request, p, provider)
    try:
        _, status, _ = github_repository_request(
            connection["token"], "POST",
            f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches",
            None, {"ref": body.ref, "inputs": body.inputs})
        return {"dispatched": status in {200, 201, 204},
                "workflow_id": workflow_id, "ref": body.ref}
    except GitHubOAuthError as exc:
        raise _oauth_http(exc) from None


@router.get("/repos/{repo_id}/git", dependencies=[forge_rate])
def local_git_overview(repo_id: str, request: Request,
                       p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    try:
        return git_overview(repo["path"])
    except Exception as exc:
        raise _map_error(exc) from None


@router.get("/repos/{repo_id}/quality", dependencies=[forge_rate])
def local_quality(repo_id: str, request: Request,
                  p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    try:
        return quality_report(repo["path"])
    except Exception as exc:
        raise _map_error(exc) from None


@router.post("/repos/{repo_id}/copilot/context", dependencies=[forge_rate])
def local_copilot_context(repo_id: str, body: CopilotContextIn, request: Request,
                          p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    try:
        return copilot_context(repo["path"], body.task)
    except Exception as exc:
        raise _map_error(exc) from None


@router.post("/repos/{repo_id}/bisect/plan", dependencies=[forge_rate])
def local_bisect_plan(repo_id: str, body: BisectPlanIn, request: Request,
                      p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    try:
        return regression_plan(repo["path"], body.good_commit, body.bad_commit)
    except Exception as exc:
        raise _map_error(exc) from None


@router.get("/repos/{repo_id}/worktrees", dependencies=[forge_rate])
def list_worktrees(repo_id: str, request: Request,
                   p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    manager = _worktree_manager(request, p, repo_id)
    try:
        paths = manager.list_worktrees(repo["path"])
        rows = []
        for path in paths:
            resolved = Path(path).resolve()
            if (
                not manager.owns(resolved)
                or resolved == manager.iso_root
                or not resolved.is_dir()
            ):
                continue
            status = manager.inspect(resolved)
            rows.append({
                "id": resolved.name,
                "path": str(resolved),
                "dirty": status["dirty"],
                "change_count": status["change_count"],
            })
        return {"items": rows, "count": len(rows)}
    except Exception as exc:
        raise _map_error(WorktreeError(str(exc)[:300])) from None


@router.post("/repos/{repo_id}/worktrees", status_code=201, dependencies=[forge_rate])
def create_worktree(repo_id: str, body: WorktreeIn, request: Request,
                    p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    if not re.fullmatch(r"[0-9a-fA-F]{7,40}", body.base_commit):
        raise HTTPException(422, "base_commit must be a hexadecimal commit ID.")
    manager = _worktree_manager(request, p, repo_id)
    try:
        path = manager.add(repo["path"], body.id, body.base_commit)
        return {"id": body.id, "path": str(path), "base_commit": body.base_commit,
                "isolated": True}
    except Exception as exc:
        raise _map_error(exc if isinstance(exc, WorktreeError) else WorktreeError(str(exc)[:300])) from None


@router.get("/repos/{repo_id}/worktrees/{worktree_id}/file", dependencies=[forge_rate])
def read_worktree_file(repo_id: str, worktree_id: str, path: str, request: Request,
                       p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}", worktree_id):
        raise HTTPException(422, "Invalid worktree ID.")
    manager = _worktree_manager(request, p, repo_id)
    try:
        return manager.read_text_file(repo["path"], worktree_id, path)
    except Exception as exc:
        raise _map_error(exc if isinstance(exc, WorktreeError) else WorktreeError(str(exc)[:300])) from None


@router.post("/repos/{repo_id}/worktrees/{worktree_id}/file", dependencies=[forge_rate])
def write_worktree_file(repo_id: str, worktree_id: str, body: WorktreeFileIn,
                        request: Request,
                        p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}", worktree_id):
        raise HTTPException(422, "Invalid worktree ID.")
    manager = _worktree_manager(request, p, repo_id)
    try:
        return manager.write_text_file(
            repo["path"], worktree_id, body.path, body.content,
            expected_sha256=body.expected_sha256,
        )
    except Exception as exc:
        raise _map_error(exc if isinstance(exc, WorktreeError) else WorktreeError(str(exc)[:300])) from None


@router.delete("/repos/{repo_id}/worktrees/{worktree_id}", dependencies=[forge_rate])
def remove_worktree(repo_id: str, worktree_id: str, request: Request,
                    p: Principal = Depends(eng_dep)) -> dict:
    repo = _repo(request, repo_id, p)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,31}", worktree_id):
        raise HTTPException(422, "Invalid worktree ID.")
    manager = _worktree_manager(request, p, repo_id)
    try:
        return {"removed": manager.remove(repo["path"], worktree_id), "id": worktree_id}
    except Exception as exc:
        raise _map_error(exc if isinstance(exc, WorktreeError) else WorktreeError(str(exc)[:300])) from None


@router.post("/merge/preview", dependencies=[forge_rate])
def preview_merge(body: MergePreviewIn, p: Principal = Depends(session_only)) -> dict:
    try:
        return merge_preview(body.base, body.ours, body.theirs)
    except Exception as exc:
        raise _map_error(exc) from None


@router.get("/releases/latest", dependencies=[forge_rate])
def latest_release(request: Request, channel: str = "stable",
                   p: Principal = Depends(session_only)) -> dict:
    cfg = request.app.state.settings.section("repository_hub")
    repository = str(cfg.get("release_repository") or "caes-ran-northiam-1000/rama_ai_platform")
    try:
        return fetch_latest_release(repository, channel)
    except Exception as exc:
        raise _map_error(exc) from None


@router.get("/health")
def repository_hub_health() -> dict:
    return {"ok": True, "version": "rama.repository-hub/1",
            "features": ["copilot-context", "multi-forge", "pull-requests",
                         "actions-pipelines", "worktrees", "bisect-plans",
                         "three-way-merge-preview", "three-way-merge-apply", "release-checks"]}
