"""Sydney Organizations API — /api/sydney/orgs/*

Flag-gated by ``sydney_orgs_v1`` (default OFF → 404). All routes require an
authenticated principal; mutations go through ``require_user`` which enforces
CSRF for session principals. v1 membership registry plus org-shared project
listing (``GET /orgs/{id}/projects``); project read/write ACLs live in the
workspace router/service.
"""
from __future__ import annotations

from ....data_paths import store_path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ....security import Principal, get_user, require_user
from ..service import OrgService

router = APIRouter()

_FLAG = "sydney_orgs_v1"


def _service(request: Request) -> OrgService:
    """Flag check + lazily-built OrgService cached on app.state."""
    rt = getattr(request.app.state, "sydney", None)
    if rt is None or not rt.flags.get(_FLAG):
        raise HTTPException(status_code=404, detail="Sydney feature is disabled.")
    svc = getattr(request.app.state, "orgs_service", None)
    if svc is None:
        svc = OrgService(store_path(
            request.app.state.settings.data_root, "sydney", "sydney_orgs.sqlite3"))
        request.app.state.orgs_service = svc
    return svc


def _projects_service(request: Request):
    """Lazily-built ProjectService for org→project listings (same data root)."""
    from ...workspace.services.projects_service import ProjectService
    svc = getattr(request.app.state, "sydney_projects_service", None)
    if svc is None:
        svc = ProjectService(
            store_path(request.app.state.settings.data_root, "sydney", "sydney_projects.sqlite3"))
        request.app.state.sydney_projects_service = svc
    return svc


class CreateOrgRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class RenameOrgRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class AddMemberRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    role: str = Field(default="member", pattern="^(owner|admin|member)$")


def _member_public(request: Request, member: dict) -> dict:
    """Best-effort username enrichment for member listings."""
    try:
        user = get_user(request.app.state.accounts, member["user_id"])
        member = {**member, "username": (user or {}).get("username")}
    except Exception:  # noqa: BLE001 - enrichment is cosmetic
        member = {**member, "username": None}
    return member


# ---- orgs -------------------------------------------------------------------

@router.post("/orgs")
def create_org(body: CreateOrgRequest, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        org = svc.create_org(p.user_id, body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {**org, "my_role": org.pop("role")}


@router.get("/orgs")
def list_orgs(request: Request,
              p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    return {"orgs": svc.list_orgs(p.user_id)}


@router.get("/orgs/{org_id}")
def get_org(org_id: str, request: Request,
            p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        org = svc.get_org(org_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Organization not found.") from None
    role = org.pop("role")
    return {**org, "my_role": role,
            "members": [_member_public(request, m) for m in org["members"]]}


@router.patch("/orgs/{org_id}")
def rename_org(org_id: str, body: RenameOrgRequest, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        return svc.rename_org(org_id, p.user_id, body.name)
    except KeyError:
        raise HTTPException(status_code=404, detail="Organization not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.delete("/orgs/{org_id}")
def delete_org(org_id: str, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        return svc.delete_org(org_id, p.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Organization not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None


# ---- org-shared projects -----------------------------------------------------

@router.get("/orgs/{org_id}/projects")
def list_org_projects(org_id: str, request: Request,
                      p: Principal = Depends(require_user)) -> dict:
    """Projects shared to this org (``visibility='org'``). Members only —
    non-members get 404 like every other org route."""
    svc = _service(request)
    try:
        svc.get_org(org_id, p.user_id)  # 404 for missing orgs AND non-members
    except KeyError:
        raise HTTPException(status_code=404,
                            detail="Organization not found.") from None
    projects = _projects_service(request)
    return {"org_id": org_id,
            "projects": [pr.as_dict() for pr in
                         projects.list_org_projects(org_id)]}


# ---- members ------------------------------------------------------------------

@router.post("/orgs/{org_id}/members")
def add_member(org_id: str, body: AddMemberRequest, request: Request,
               p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    target = get_user(request.app.state.accounts, body.user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.") from None
    try:
        return svc.add_member(org_id, p.user_id, body.user_id, body.role)
    except KeyError:
        raise HTTPException(status_code=404, detail="Organization not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.delete("/orgs/{org_id}/members/{user_id}")
def remove_member(org_id: str, user_id: str, request: Request,
                  p: Principal = Depends(require_user)) -> dict:
    svc = _service(request)
    try:
        return svc.remove_member(org_id, p.user_id, user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Member not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
