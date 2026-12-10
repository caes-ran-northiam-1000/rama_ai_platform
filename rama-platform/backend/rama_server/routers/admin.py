"""Administrator routes. Parity with the legacy workbench: every route except key setup/status
requires the X-Rama-Admin-Key header, verified (and brute-force throttled) by AccountStore."""
from __future__ import annotations

from ..data_paths import store_path
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..feedback import public_row
from ..rag.ingest import sync_trusted_feedback
from ..security import Principal, get_user, require_admin

router = APIRouter(prefix="/api/admin", tags=["admin"])
ADMIN_KEY_HEADER = "X-Rama-Admin-Key"


def admin_session(p: Principal = Depends(require_admin)) -> Principal:
    if p.via != "session":
        raise HTTPException(403, "Administrator console routes require an interactive session.")
    return p


def admin_key_verified(request: Request, p: Principal = Depends(admin_session)) -> Principal:
    try:
        request.app.state.accounts.verify_admin_access_key(p.user_id, request.headers.get(ADMIN_KEY_HEADER, ""), "admin")
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError:
        raise HTTPException(403, "Administrator access key required.") from None
    return p


class KeysBody(BaseModel):
    master_key: str = Field(max_length=512)
    access_key: str = Field(max_length=512)
    bootstrap_password: str = Field(default="", max_length=1024)
    current_master_key: str = Field(default="", max_length=512)


class StatusBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    account_status: str = Field(pattern=r"^(active|disabled)$")


class RecoveryAction(BaseModel):
    request_id: str = Field(min_length=1, max_length=64)


class TrustBody(BaseModel):
    master_rating: int | None = Field(default=None, ge=0, le=1)


@router.get("/keys/status")
def keys_status(request: Request, p: Principal = Depends(admin_session)) -> dict:
    try:
        return request.app.state.accounts.admin_keys_status(p.user_id)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None


@router.post("/keys")
def configure_keys(body: KeysBody, request: Request, p: Principal = Depends(admin_session)) -> dict:
    store = request.app.state.accounts
    if not request.app.state.limiter.check(f"adminkeys:{p.user_id}", 5, 900):
        raise HTTPException(429, "Too many attempts.")
    try:
        store.configure_admin_keys(p.user_id, body.master_key, body.access_key,
                                   bootstrap_password=body.bootstrap_password,
                                   current_master_key=body.current_master_key or request.headers.get(ADMIN_KEY_HEADER, ""))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"configured": True}


@router.post("/keys/verify")
def verify_key(p: Principal = Depends(admin_key_verified)) -> dict:
    return {"verified": True}


@router.get("/users")
def users(request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    store = request.app.state.accounts
    store.record_admin_audit(p.user_id, "admin_users_read")
    return {"users": store.list_users()}


@router.post("/users/status")
def user_status(body: StatusBody, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    try:
        request.app.state.accounts.set_user_status(body.user_id, body.account_status, p.user_id)
    except (ValueError, PermissionError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from None
    if body.account_status == "disabled":
        request.app.state.platform.revoke_all_for_user(body.user_id)
    return {"status": "updated"}


@router.get("/audit")
def audit(request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    return {"events": request.app.state.accounts.list_admin_audit_history(p.user_id)}


@router.get("/recovery")
def recovery(request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    store = request.app.state.accounts
    store.record_admin_audit(p.user_id, "recovery_list_read")
    return {"requests": store.list_recovery_requests()}


@router.post("/recovery/approve")
def approve(body: RecoveryAction, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    try:
        token = request.app.state.accounts.approve_recovery(body.request_id, p.user_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"approved": True, "reset_token": token,
            "notice": "Relay this one-time reset token to the user over a trusted channel."}


@router.post("/recovery/reject")
def reject(body: RecoveryAction, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    try:
        request.app.state.accounts.reject_recovery(body.request_id, p.user_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"rejected": True}


@router.get("/feedback")
def feedback(request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    fb = request.app.state.feedback
    rows = fb.read_all()
    valid = [public_row(r) for r in rows if r["_valid"]]
    return {"feedback": valid[-2000:], "stats": {**fb.stats(), "malformed_rows": len(rows) - len(valid)}}


@router.post("/feedback/{feedback_id}/trust")
def trust(feedback_id: str, body: TrustBody, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    fb = request.app.state.feedback
    value = "" if body.master_rating is None else str(body.master_rating)
    try:
        record = fb.set_master_rating(feedback_id, value)
    except KeyError:
        raise HTTPException(404, "Feedback record not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    # legacy logged "feedback_trusted" for every value; record the real action
    request.app.state.accounts.record_feedback_trust_action(p.user_id, feedback_id, body.master_rating)
    synced = sync_trusted_feedback(request.app.state.index, fb.trusted())
    return {**record, "trusted_collection": synced}


class RatingBody(BaseModel):
    rating: int = Field(ge=0, le=100)


@router.post("/feedback/{feedback_id}/rating")
def set_rating(feedback_id: str, body: RatingBody, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    fb = request.app.state.feedback
    try:
        rec = fb.set_rating(feedback_id, body.rating)
    except KeyError:
        raise HTTPException(404, "Feedback record not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return rec


class ReviewBody(BaseModel):
    review_type: str = ""
    aspects: list[str] | None = None
    original_rating: int | None = Field(default=None, ge=0, le=100)
    corrected_rating: int | None = Field(default=None, ge=0, le=100)


@router.post("/feedback/{feedback_id}/review")
def set_review(feedback_id: str, body: ReviewBody, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    fb = request.app.state.feedback
    try:
        return fb.set_review(feedback_id, body.review_type, body.original_rating, body.corrected_rating, body.aspects)
    except KeyError:
        raise HTTPException(404, "Feedback record not found.") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class BatchTrustBody(BaseModel):
    feedback_ids: list[str] = Field(min_length=1, max_length=500)
    master_rating: int | None = Field(default=None, ge=0, le=1)
    rating: int | None = Field(default=None, ge=0, le=100)
    review_type: str | None = None
    original_rating: int | None = Field(default=None, ge=0, le=100)
    corrected_rating: int | None = Field(default=None, ge=0, le=100)


@router.post("/feedback/batch")
def batch_trust(body: BatchTrustBody, request: Request, p: Principal = Depends(admin_key_verified)) -> dict:
    fb = request.app.state.feedback
    value = "" if body.master_rating is None else str(body.master_rating)
    updated, missing = [], []
    for fid in dict.fromkeys(body.feedback_ids):
        try:
            if body.review_type is not None or body.original_rating is not None or body.corrected_rating is not None:
                rec = fb.set_review(fid, body.review_type or "",
                                    body.original_rating, body.corrected_rating)
            elif body.rating is not None:
                rec = fb.set_rating(fid, body.rating)
            else:
                rec = fb.set_master_rating(fid, value)
            if body.rating is None:
                request.app.state.accounts.record_feedback_trust_action(p.user_id, fid, body.master_rating)
            updated.append(rec["feedback_id"])
        except KeyError:
            missing.append(fid)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    synced = sync_trusted_feedback(request.app.state.index, fb.trusted())
    return {"updated": len(updated), "missing": missing, "trusted_collection": synced}


# ---- org oversight (read-only) -------------------------------------------------
#
# Orgs are user-managed via /api/sydney/orgs/*; platform admins get read-only
# oversight here. Unlike the Sydney routes these are NOT flag-gated — an
# admin may need to inspect orgs that existed before a flag was turned off.
# Both services are the same lazily-built singletons the Sydney routers use
# (shared via app.state), so no second connection pool is opened.


def _orgs_service(request: Request):
    from ..sydney.orgs.service import OrgService
    svc = getattr(request.app.state, "orgs_service", None)
    if svc is None:
        svc = OrgService(store_path(
            request.app.state.settings.data_root, "sydney", "sydney_orgs.sqlite3"))
        request.app.state.orgs_service = svc
    return svc


def _projects_service(request: Request):
    from ..sydney.workspace.services.projects_service import ProjectService
    svc = getattr(request.app.state, "sydney_projects_service", None)
    if svc is None:
        svc = ProjectService(
            store_path(request.app.state.settings.data_root, "sydney", "sydney_projects.sqlite3"))
        request.app.state.sydney_projects_service = svc
    return svc


def _member_public(request: Request, member: dict) -> dict:
    """Best-effort username enrichment for member listings (cosmetic)."""
    try:
        user = get_user(request.app.state.accounts, member["user_id"])
        member = {**member, "username": (user or {}).get("username")}
    except Exception:  # noqa: BLE001 - enrichment is cosmetic
        member = {**member, "username": None}
    return member


@router.get("/orgs")
def admin_orgs(request: Request, p: Principal = Depends(admin_session)) -> dict:
    """All organizations with member + org-shared project counts."""
    svc = _orgs_service(request)
    projects = _projects_service(request)
    rows = svc._connection.execute(
        "SELECT o.org_id, o.name, o.owner_id, o.created_at, "
        "COUNT(m.user_id) AS member_count "
        "FROM sydney_orgs o "
        "LEFT JOIN sydney_org_members m ON m.org_id = o.org_id "
        "GROUP BY o.org_id ORDER BY o.created_at DESC").fetchall()
    project_counts = {
        r["org_id"]: r["n"] for r in projects._connection.execute(
            "SELECT org_id, COUNT(*) AS n FROM sydney_projects "
            "WHERE visibility = 'org' GROUP BY org_id")}
    orgs = []
    for r in rows:
        org = svc._org_dict(r)
        org["member_count"] = r["member_count"]
        org["project_count"] = project_counts.get(r["org_id"], 0)
        orgs.append(org)
    request.app.state.accounts.record_admin_audit(p.user_id, "admin_orgs_read")
    return {"orgs": orgs}


@router.get("/orgs/{org_id}")
def admin_org_detail(org_id: str, request: Request,
                     p: Principal = Depends(admin_session)) -> dict:
    """Org detail + full member list + org-shared projects (read-only)."""
    svc = _orgs_service(request)
    try:
        row = svc._org_row(org_id)
    except KeyError:
        raise HTTPException(404, "Organization not found.") from None
    members = [
        {"user_id": r["user_id"], "role": r["role"], "added_at": r["added_at"]}
        for r in svc._connection.execute(
            "SELECT user_id, role, added_at FROM sydney_org_members "
            "WHERE org_id=? ORDER BY added_at, user_id", (org_id,)).fetchall()
    ]
    shared = _projects_service(request).list_org_projects(
        org_id, include_archived=True)
    org = svc._org_dict(row)
    org["member_count"] = len(members)
    org["project_count"] = len(shared)
    org["members"] = [_member_public(request, m) for m in members]
    org["projects"] = [pr.as_dict() for pr in shared]
    request.app.state.accounts.record_admin_audit(
        p.user_id, "admin_org_read", subject_user_id=row["owner_id"])
    return org


# ---------------------------------------------------------------------------
# systems / rag operations
# ---------------------------------------------------------------------------

def _rag_state(request: Request):
    rag = getattr(request.app.state, "rag_app", None)
    return getattr(rag, "state", None) if rag is not None else None


@router.get("/systems")
def systems_status(request: Request,
                   p: Principal = Depends(admin_key_verified)) -> dict:
    """Overview of the rag-master subsystems: worker, queue depth, corpus size."""
    st = _rag_state(request)
    worker = getattr(st, "worker", None) if st else None
    db = getattr(st, "db", None) if st else None
    out = {"rag_mounted": st is not None,
           "ingest_worker": {"alive": False, "paused": False},
           "jobs": {}, "knowledge": {}}
    if worker is not None:
        thread = getattr(worker, "_thread", None)
        out["ingest_worker"] = {
            "alive": bool(thread and thread.is_alive()),
            "paused": bool(getattr(worker, "paused", False))}
    if db is not None:
        try:
            with db.jobs() as c:
                out["jobs"] = {r[0]: int(r[1]) for r in c.execute(
                    "SELECT status,COUNT(*) FROM sydney_jobs GROUP BY status")}
        except Exception:
            pass
        try:
            with db.knowledge() as c:
                for key, sql in (("documents", "SELECT COUNT(*) FROM documents"),
                                 ("chunks", "SELECT COUNT(*) FROM chunks"),
                                 ("embedded", "SELECT COUNT(*) FROM chunks WHERE embedding IS NOT NULL"),
                                 ("collections", "SELECT COUNT(*) FROM collections")):
                    out["knowledge"][key] = int(c.execute(sql).fetchone()[0])
        except Exception:
            pass
    request.app.state.accounts.record_admin_audit(p.user_id, "admin_systems_read")
    return out


@router.post("/ingest/pause")
def ingest_pause(request: Request,
                 p: Principal = Depends(admin_key_verified)) -> dict:
    st = _rag_state(request)
    worker = getattr(st, "worker", None) if st else None
    if worker is None:
        raise HTTPException(503, "Ingestion worker is not available.")
    worker.paused = True
    request.app.state.accounts.record_admin_audit(p.user_id, "admin_ingest_pause")
    return {"paused": True}


@router.post("/ingest/resume")
def ingest_resume(request: Request,
                  p: Principal = Depends(admin_key_verified)) -> dict:
    st = _rag_state(request)
    worker = getattr(st, "worker", None) if st else None
    if worker is None:
        raise HTTPException(503, "Ingestion worker is not available.")
    worker.paused = False
    request.app.state.accounts.record_admin_audit(p.user_id, "admin_ingest_resume")
    return {"paused": False}


@router.post("/rag/reset")
def rag_reset(request: Request,
              p: Principal = Depends(admin_key_verified)) -> dict:
    """Wipe the rag knowledge corpus (documents/chunks/sources/conversations)
    and drop the Qdrant vector collection. Collections and accounts are kept."""
    st = _rag_state(request)
    if st is None or getattr(st, "db", None) is None:
        raise HTTPException(503, "Rag store is not available.")
    with st.db.knowledge(write=True) as c:
        for table in ("chunks", "embedding_rebuild_staging", "documents", "sources",
                      "conversations", "messages", "collection_members", "audit_events"):
            c.execute(f"DELETE FROM {table}")
    vs = getattr(st, "vector_store", None)
    qdrant = "unavailable"
    if vs is not None and getattr(vs, "available", False):
        try:
            vs.client.delete_collection(collection_name=vs.settings.qdrant_collection)
            qdrant = "deleted"
        except Exception:
            qdrant = "missing_or_error"
    request.app.state.accounts.record_admin_audit(p.user_id, "admin_rag_reset")
    return {"ok": True, "qdrant_collection": qdrant}
