"""v4 learning environments — ``/api/v4/learning/*``.

Thin adapter over the landed ``rama_server.v4.learning`` services, all
sharing ``<data_root>/v4_learning.sqlite3`` (disjoint ``lc_*`` / ``lp_*`` /
``ls_*`` table prefixes):

- ``CurriculumService``  — learning paths built from knowledge collections
  + web sources, sequenced modules, per-user progress.
- ``DomainPackService``  — domain-pack manifest validate/register/resolve
  + enable/disable (owner/admin only, enforced by the service).
- ``StudySession``       — spaced-repetition-lite flashcard decks generated
  from claims/evidence, SM-2-lite reviews, mastery metrics.

Actor model: every service method takes the ``memory_actor`` mapping
(``user_id``/``org_id``/``project_id``/``role``) — same convention as the
v4 memory routes. Not-found errors (``PathNotFoundError``,
``DeckNotFoundError``, ``CardNotFoundError``, ``PackNotFoundError``) are
``LookupError`` subclasses the shared ``v4_api`` map does not cover, so a
local decorator translates them (plus the service base errors) into the
``{code, message, request_id}`` envelope *before* ``v4_api`` sees them.
Access errors (``CurriculumAccessError``→PermissionError→403,
``PackValidationError``/``ValueError``→400) are already mapped.

All routes require an authenticated principal and 404 while
``v4_core_v1`` is off. Mount (parent-owned)::

    app.include_router(v4_learning.router)
"""
from __future__ import annotations

import functools
from typing import Any
from collections.abc import Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..data_paths import store_path
from ..security import Principal
from ..v4 import http as v4http
from ..v4.learning import (
    CardNotFoundError,
    CurriculumError,
    CurriculumService,
    DeckNotFoundError,
    DomainPackError,
    DomainPackService,
    PackNotFoundError,
    PathNotFoundError,
    StudyError,
    StudySession,
)

router = APIRouter(tags=["v4-learning"])

Auth = Depends(v4http.require_v4_user)


# ---------------------------------------------------------------------------
# domain-error envelope (runs inside v4_api so its codes win)
# ---------------------------------------------------------------------------

_NOT_FOUND_ERRORS = (
    PathNotFoundError,
    DeckNotFoundError,
    CardNotFoundError,
    PackNotFoundError,
)
_SERVICE_ERRORS = (
    CurriculumError,
    StudyError,
    DomainPackError,
)


def _domain_api(fn: Callable) -> Callable:
    """Translate learning-service exceptions into the v4 error envelope.

    Applied *inside* ``v4http.v4_api``: mapped errors become
    ``error_response`` JSON; anything else propagates to ``v4_api``'s own
    map (``ValueError``→400, ``PermissionError``→403, ``KeyError``→404).
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except _NOT_FOUND_ERRORS as exc:
            request = v4http._find_request(args, kwargs)
            return v4http.error_response(request, 404, "not_found",
                                         str(exc) or "not_found")
        except _SERVICE_ERRORS as exc:
            request = v4http._find_request(args, kwargs)
            return v4http.error_response(request, 400, "bad_request",
                                         str(exc) or "bad_request")
    return wrapper


# ---------------------------------------------------------------------------
# service bundle (cached; services open per-call sqlite connections)
# ---------------------------------------------------------------------------

def _learning(request: Request) -> dict[str, Any]:
    bundle = getattr(request.app.state, "v4_learning", None)
    if bundle is None:
        path = store_path(request.app.state.settings.data_root, "v4",
                          "v4_learning.sqlite3")
        bundle = {
            "curriculum": CurriculumService(path),
            "packs": DomainPackService(path),
            "study": StudySession(path),
        }
        request.app.state.v4_learning = bundle
    return bundle


def _actor(request: Request, p: Principal, *,
           org_id: str | None = None,
           project_id: str | None = None) -> dict[str, Any]:
    return v4http.memory_actor(p, org_id=org_id, project_id=project_id,
                               request=request)


# ---------------------------------------------------------------------------
# request bodies
# ---------------------------------------------------------------------------

class PathBuild(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    collection_ids: list[str] | None = None
    web_sources: list[dict[str, Any]] | None = None
    documents: list[dict[str, Any]] | None = None
    topics: list[dict[str, Any]] | None = None
    pack: dict[str, Any] | None = None
    description: str = Field(default="", max_length=2000)


class ModuleComplete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: float | None = Field(default=None, ge=0.0, le=100.0)
    notes: str = Field(default="", max_length=2000)


class PackRegister(BaseModel):
    manifest: dict[str, Any]
    enabled: bool = True


class PackResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collection_ids: list[str] | None = None


class DeckCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=2000)
    source_kind: str = Field(default="manual", max_length=40)


class CardCreate(BaseModel):
    front: str = Field(min_length=1, max_length=4000)
    back: str = Field(min_length=1, max_length=8000)
    payload: dict[str, Any] | None = None
    tags: list[str] | None = None
    source_claim_id: str | None = Field(default=None, max_length=200)


class CardGenerate(BaseModel):
    claims: list[dict[str, Any]]
    evidence_by_claim: dict[str, Any] | None = None
    tags: list[str] | None = None


class CardReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quality: int = Field(ge=0, le=5)
    deck_id: str | None = Field(default=None, max_length=200)


class CardSuspend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suspended: bool = True


# ===========================================================================
# curricula — /api/v4/learning/paths*
# ===========================================================================

@router.post("/api/v4/learning/paths", status_code=201)
@v4http.v4_api
@_domain_api
def v4_learning_path_build(body: PathBuild, request: Request,
                           p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].build_path(
        actor, title=body.title, collection_ids=body.collection_ids,
        web_sources=body.web_sources, documents=body.documents,
        topics=body.topics, pack=body.pack, description=body.description)


@router.get("/api/v4/learning/paths")
@v4http.v4_api
@_domain_api
def v4_learning_paths(request: Request,
                      status: str | None = Query(default=None, max_length=40),
                      limit: int = Query(default=100, ge=1, le=500),
                      p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    items = _learning(request)["curriculum"].list_paths(
        actor, status=status, limit=limit)
    return {"items": items, "count": len(items)}


@router.get("/api/v4/learning/paths/{path_id}")
@v4http.v4_api
@_domain_api
def v4_learning_path_get(path_id: str, request: Request,
                         include_progress: bool = Query(default=True),
                         p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].get_path(
        actor, path_id, include_progress=include_progress)


@router.get("/api/v4/learning/paths/{path_id}/progress")
@v4http.v4_api
@_domain_api
def v4_learning_path_progress(path_id: str, request: Request,
                              p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].progress(actor, path_id)


@router.post("/api/v4/learning/paths/{path_id}/modules/{module_id}/start")
@v4http.v4_api
@_domain_api
def v4_learning_module_start(path_id: str, module_id: str,
                             request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].start_module(
        actor, path_id, module_id)


@router.post("/api/v4/learning/paths/{path_id}/modules/{module_id}/complete")
@v4http.v4_api
@_domain_api
def v4_learning_module_complete(path_id: str, module_id: str,
                                body: ModuleComplete, request: Request,
                                p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].complete_module(
        actor, path_id, module_id, score=body.score, notes=body.notes)


@router.post("/api/v4/learning/paths/{path_id}/modules/{module_id}/skip")
@v4http.v4_api
@_domain_api
def v4_learning_module_skip(path_id: str, module_id: str,
                            request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].skip_module(
        actor, path_id, module_id)


@router.post("/api/v4/learning/paths/{path_id}/archive")
@v4http.v4_api
@_domain_api
def v4_learning_path_archive(path_id: str, request: Request,
                             p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["curriculum"].archive(actor, path_id)


@router.delete("/api/v4/learning/paths/{path_id}")
@v4http.v4_api
@_domain_api
def v4_learning_path_delete(path_id: str, request: Request,
                            p: Principal = Auth) -> dict:
    """Soft delete — archives the path (canonical data is preserved)."""
    actor = _actor(request, p)
    return _learning(request)["curriculum"].archive(actor, path_id)


# ===========================================================================
# domain packs — /api/v4/learning/packs*
# ===========================================================================

@router.get("/api/v4/learning/packs")
@v4http.v4_api
@_domain_api
def v4_learning_packs(request: Request,
                      include_disabled: bool = Query(default=False),
                      p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    items = _learning(request)["packs"].list_packs(
        actor, include_disabled=include_disabled)
    return {"items": items, "count": len(items)}


@router.post("/api/v4/learning/packs/builtins")
@v4http.v4_api
@_domain_api
def v4_learning_packs_builtins(request: Request,
                               p: Principal = Auth) -> dict:
    """Register the three blueprint-derived built-in packs (idempotent)."""
    actor = _actor(request, p)
    items = _learning(request)["packs"].ensure_builtins(actor)
    return {"items": items, "count": len(items)}


@router.post("/api/v4/learning/packs/validate")
@v4http.v4_api
@_domain_api
def v4_learning_pack_validate(request: Request,
                              body: dict[str, Any] = Body(..., embed=False),
                              p: Principal = Auth) -> dict:
    """Validate a pack manifest without persisting it."""
    from ..v4.learning import PackValidationError

    try:
        normalized = DomainPackService.validate_manifest(body)
    except PackValidationError as exc:
        return {"valid": False, "errors": list(exc.errors)}
    return {"valid": True, "manifest": normalized}


@router.post("/api/v4/learning/packs", status_code=201)
@v4http.v4_api
@_domain_api
def v4_learning_pack_register(body: PackRegister, request: Request,
                              p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["packs"].register(
        actor, body.manifest, enabled=body.enabled)


@router.get("/api/v4/learning/packs/{pack_ref}")
@v4http.v4_api
@_domain_api
def v4_learning_pack_get(pack_ref: str, request: Request,
                         p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["packs"].get_pack(actor, pack_ref)


@router.post("/api/v4/learning/packs/{pack_ref}/resolve")
@v4http.v4_api
@_domain_api
def v4_learning_pack_resolve(pack_ref: str, body: PackResolve,
                             request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["packs"].resolve(
        actor, pack_ref, collection_ids=body.collection_ids)


def _require_pack_admin(p: Principal) -> None:
    """Pack enable/disable is owner/admin-only (service enforces too)."""
    if not p.is_admin:
        raise HTTPException(status_code=403,
                            detail="Only admins may toggle domain packs.")


@router.post("/api/v4/learning/packs/{pack_ref}/enable")
@v4http.v4_api
@_domain_api
def v4_learning_pack_enable(pack_ref: str, request: Request,
                            p: Principal = Auth) -> dict:
    _require_pack_admin(p)
    actor = _actor(request, p)
    return _learning(request)["packs"].set_enabled(actor, pack_ref, True)


@router.post("/api/v4/learning/packs/{pack_ref}/disable")
@v4http.v4_api
@_domain_api
def v4_learning_pack_disable(pack_ref: str, request: Request,
                             p: Principal = Auth) -> dict:
    _require_pack_admin(p)
    actor = _actor(request, p)
    return _learning(request)["packs"].set_enabled(actor, pack_ref, False)


# ===========================================================================
# study decks / cards — /api/v4/learning/decks* + /cards*
# ===========================================================================

@router.post("/api/v4/learning/decks", status_code=201)
@v4http.v4_api
@_domain_api
def v4_learning_deck_create(body: DeckCreate, request: Request,
                            p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].create_deck(
        actor, body.title, description=body.description,
        source_kind=body.source_kind)


@router.get("/api/v4/learning/decks")
@v4http.v4_api
@_domain_api
def v4_learning_decks(request: Request,
                      limit: int = Query(default=100, ge=1, le=500),
                      p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    items = _learning(request)["study"].list_decks(actor, limit=limit)
    return {"items": items, "count": len(items)}


@router.get("/api/v4/learning/decks/{deck_id}")
@v4http.v4_api
@_domain_api
def v4_learning_deck_get(deck_id: str, request: Request,
                         p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].get_deck(actor, deck_id)


@router.post("/api/v4/learning/decks/{deck_id}/cards", status_code=201)
@v4http.v4_api
@_domain_api
def v4_learning_card_add(deck_id: str, body: CardCreate,
                         request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].add_card(
        actor, deck_id, body.front, body.back, payload=body.payload,
        tags=body.tags, source_claim_id=body.source_claim_id)


@router.get("/api/v4/learning/decks/{deck_id}/cards")
@v4http.v4_api
@_domain_api
def v4_learning_deck_cards(deck_id: str, request: Request,
                           limit: int = Query(default=500, ge=1, le=2000),
                           p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    items = _learning(request)["study"].list_cards(
        actor, deck_id, limit=limit)
    return {"items": items, "count": len(items)}


@router.post("/api/v4/learning/decks/{deck_id}/cards/generate")
@v4http.v4_api
@_domain_api
def v4_learning_cards_generate(deck_id: str, body: CardGenerate,
                               request: Request, p: Principal = Auth) -> dict:
    """Generate flashcards from claims (+ optional per-claim evidence)."""
    actor = _actor(request, p)
    return _learning(request)["study"].generate_cards(
        actor, deck_id, body.claims, evidence_by_claim=body.evidence_by_claim,
        tags=body.tags)


@router.get("/api/v4/learning/decks/{deck_id}/queue")
@v4http.v4_api
@_domain_api
def v4_learning_deck_queue(deck_id: str, request: Request,
                           limit: int = Query(default=20, ge=1, le=500),
                           p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].study_queue(actor, deck_id,
                                                   limit=limit)


@router.get("/api/v4/learning/decks/{deck_id}/mastery")
@v4http.v4_api
@_domain_api
def v4_learning_deck_mastery(deck_id: str, request: Request,
                             p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].mastery(actor, deck_id)


@router.get("/api/v4/learning/cards/due")
@v4http.v4_api
@_domain_api
def v4_learning_cards_due(request: Request,
                          deck_id: str | None = Query(default=None,
                                                       max_length=200),
                          limit: int = Query(default=50, ge=1, le=500),
                          include_suspended: bool = Query(default=False),
                          p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    items = _learning(request)["study"].due_cards(
        actor, deck_id=deck_id, limit=limit,
        include_suspended=include_suspended)
    return {"items": items, "count": len(items)}


@router.get("/api/v4/learning/cards/{card_id}")
@v4http.v4_api
@_domain_api
def v4_learning_card_get(card_id: str, request: Request,
                         p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].get_card(actor, card_id)


@router.post("/api/v4/learning/cards/{card_id}/review")
@v4http.v4_api
@_domain_api
def v4_learning_card_review(card_id: str, body: CardReview,
                            request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].review(
        actor, card_id, body.quality, deck_id=body.deck_id)


@router.post("/api/v4/learning/cards/{card_id}/suspend")
@v4http.v4_api
@_domain_api
def v4_learning_card_suspend(card_id: str, body: CardSuspend,
                             request: Request, p: Principal = Auth) -> dict:
    actor = _actor(request, p)
    return _learning(request)["study"].suspend_card(
        actor, card_id, suspended=body.suspended)
