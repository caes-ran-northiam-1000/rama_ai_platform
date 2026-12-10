"""Shared Rama Platform 2.0 backend client for RCS.

Talks to the same FastAPI server the web app uses (default :8798) with
session-cookie auth, so RCS and the web app share accounts, conversations,
knowledge, models, logs and activity.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

BASE = "http://127.0.0.1:8798"
STATE_FILE = Path.home() / ".rama_rcs_platform.json"
CRED_FILE = Path.home() / ".rama_rcs_creds.json"


class PlatformError(Exception):
    pass


class PlatformClient:
    def __init__(self, base: str = BASE):
        self.base = base.rstrip("/")
        self._cookies = CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookies))
        self.user: dict | None = None
        self.csrf: str | None = None
        self.admin_key: str | None = None

    # -- persistence ---------------------------------------------------------
    def save(self) -> None:
        try:
            STATE_FILE.write_text(json.dumps({
                "base": self.base,
                "login_ts": getattr(self, "_login_ts", None) or __import__("time").time(),
                "cookies": [{"name": c.name, "value": c.value, "domain": c.domain,
                             "path": c.path} for c in self._cookies],
            }))
        except OSError:
            pass

    def restore(self) -> bool:
        try:
            st = json.loads(STATE_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            return False
        # one-day remember: client gate expires the saved session after 24h
        import time as _t
        if _t.time() - float(st.get("login_ts") or 0) > 86400:
            try:
                STATE_FILE.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        self.base = st.get("base", self.base)
        import http.cookiejar
        for c in st.get("cookies", []):
            ck = http.cookiejar.Cookie(
                version=0, name=c["name"], value=c["value"], port=None, port_specified=False,
                domain=c.get("domain") or "127.0.0.1", domain_specified=bool(c.get("domain")),
                domain_initial_dot=False, path=c.get("path") or "/", path_specified=True,
                secure=False, expires=None, discard=True, comment=None, comment_url=None,
                rest={}, rfc2109=False)
            self._cookies.set_cookie(ck)
        return self.me() is not None

    # -- transport ------------------------------------------------------------
    def _req(self, method: str, path: str, body=None, raw: bool = False,
             admin: bool = False, timeout: float = 30):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("X-Rama-Client", "rcs")
        if self.csrf and method not in ("GET", "HEAD", "OPTIONS"):
            req.add_header("X-CSRF-Token", self.csrf)
        if admin and self.admin_key:
            req.add_header("X-Rama-Admin-Key", self.admin_key)
        try:
            with self._opener.open(req, timeout=timeout) as r:
                payload = r.read()
                return payload if raw else (json.loads(payload) if payload else {})
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail", str(e))
            except Exception:
                detail = str(e)
            raise PlatformError(detail if isinstance(detail, str) else json.dumps(detail))
        except urllib.error.URLError as e:
            raise PlatformError(f"Backend unreachable: {e.reason}")

    # -- auth -----------------------------------------------------------------
    def login(self, username: str, password: str) -> dict:
        res = self._req("POST", "/api/auth/login",
                        {"username": username, "password": password, "remember": True})
        import time as _t
        self._login_ts = _t.time()
        self.save_credentials(username, password)
        self.user = res.get("user")
        self.csrf = res.get("csrf_token") or self.csrf
        self.save()
        return res

    def dev_login(self) -> dict:
        """Dev builds only: session without username/password."""
        res = self._req("POST", "/api/auth/dev-login", {})
        import time as _t
        self._login_ts = _t.time()
        self.user = res.get("user")
        self.csrf = res.get("csrf_token") or self.csrf
        self.save()
        return res

    def me(self) -> dict | None:
        try:
            res = self._req("GET", "/api/auth/me")
            self.user = res.get("user")
            if res.get("csrf_token"):
                self.csrf = res["csrf_token"]
            return self.user
        except PlatformError:
            return None

    def logout(self) -> None:
        try:
            self._req("POST", "/api/auth/logout")
        except PlatformError:
            pass
        self.user = None
        self.csrf = None
        try:
            STATE_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    # -- models ---------------------------------------------------------------
    def model_status(self) -> dict: return self._req("GET", "/api/models/status")
    def model_profiles(self) -> list: return self._req("GET", "/api/models/profiles")
    def activate_model(self, profile_id: str) -> dict:
        return self._req("POST", "/api/models/activate", {"profile_id": profile_id})
    def daemon_connect(self) -> dict: return self._req("POST", "/api/models/daemon/connect", {})
    def daemon_disconnect(self) -> dict: return self._req("POST", "/api/models/daemon/disconnect", {})

    # -- knowledge ------------------------------------------------------------
    def collections(self) -> list: return self._req("GET", "/api/knowledge/collections")
    def create_collection(self, name: str, scope: str = "personal") -> dict:
        return self._req("POST", "/api/knowledge/collections", {"name": name, "scope": scope})
    def documents(self, collection_id: str) -> list:
        return self._req("GET", f"/api/knowledge/collections/{collection_id}/documents")
    def delete_document(self, document_id: str) -> dict:
        return self._req("DELETE", f"/api/knowledge/documents/{document_id}")
    def knowledge_search(self, query: str, collection_ids=None, limit: int = 10) -> dict:
        return self._req("POST", "/api/knowledge/search",
                         {"query": query, "collection_ids": collection_ids, "limit": limit})
    def knowledge_stats(self) -> dict: return self._req("GET", "/api/knowledge/stats")

    # -- models (extended) -----------------------------------------------------
    def activate_backend(self, backend: str, config: dict, save_as=None, make_default=False) -> dict:
        return self._req("POST", "/api/models/activate",
                         {"backend": backend, "config": config,
                          "save_as": save_as, "make_default": make_default})
    def activate_profile(self, profile_id: str) -> dict:
        return self._req("POST", f"/api/models/profiles/{profile_id}/activate", {})
    def delete_profile(self, profile_id: str) -> dict:
        return self._req("DELETE", f"/api/models/profiles/{profile_id}")
    def model_test(self) -> dict: return self._req("POST", "/api/models/test", {})
    def set_embedder(self, backend=None, config=None) -> dict:
        return self._req("POST", "/api/models/embedder",
                         {"backend": backend, "config": config or {}})

    # -- knowledge (extended) --------------------------------------------------
    def knowledge_formats(self) -> dict: return self._req("GET", "/api/knowledge/formats")
    def delete_collection(self, collection_id: str) -> dict:
        return self._req("DELETE", f"/api/knowledge/collections/{collection_id}")
    def reindex_embeddings(self) -> dict:
        return self._req("POST", "/api/knowledge/reindex-embeddings", {})

    # -- evaluation (extended) -------------------------------------------------
    def eval_metrics_days(self, days: int) -> dict:
        return self._req("GET", f"/api/eval/metrics?days={days}")
    def eval_retrieval(self, collection_ids, cases, auto_cases: int, k: int, mode: str) -> dict:
        return self._req("POST", "/api/eval/retrieval",
                         {"collection_ids": collection_ids, "cases": cases,
                          "auto_cases": auto_cases, "k": k, "mode": mode})
    def eval_answers(self, collection_ids, cases, max_new_tokens: int = 384) -> dict:
        return self._req("POST", "/api/eval/answers",
                         {"collection_ids": collection_ids, "cases": cases or [],
                          "max_new_tokens": max_new_tokens})

    # -- admin -----------------------------------------------------------------
    def admin_keys_status(self) -> dict: return self._req("GET", "/api/admin/keys/status", admin=True)
    def admin_keys_verify(self, access_key: str) -> dict:
        self.admin_key = access_key
        try:
            return self._req("POST", "/api/admin/keys/verify", {}, admin=True)
        except PlatformError:
            self.admin_key = None
            raise
    def admin_keys_setup(self, master_key: str, access_key: str, password: str) -> dict:
        return self._req("POST", "/api/admin/keys",
                         {"master_key": master_key, "access_key": access_key,
                          "bootstrap_password": password}, admin=True)
    def admin_users(self) -> dict: return self._req("GET", "/api/admin/users", admin=True)
    def admin_user_status(self, user_id: str, account_status: str) -> dict:
        return self._req("POST", "/api/admin/users/status",
                         {"user_id": user_id, "account_status": account_status}, admin=True)
    def admin_feedback(self) -> dict: return self._req("GET", "/api/admin/feedback", admin=True)
    def admin_feedback_trust(self, fid: str, master_rating) -> dict:
        return self._req("POST", f"/api/admin/feedback/{fid}/trust",
                         {"master_rating": master_rating}, admin=True)
    def admin_feedback_set_rating(self, fid: str, rating: int) -> dict:
        return self._req("POST", f"/api/admin/feedback/{fid}/rating",
                         {"rating": rating}, admin=True)
    def admin_feedback_set_review(self, fid: str, review_type: str,
                                  original_rating, corrected_rating) -> dict:
        return self._req("POST", f"/api/admin/feedback/{fid}/review",
                         {"review_type": review_type, "original_rating": original_rating,
                          "corrected_rating": corrected_rating}, admin=True)
    def admin_feedback_batch(self, ids: list, master_rating, rating=None,
                             review_type=None, original_rating=None, corrected_rating=None) -> dict:
        return self._req("POST", "/api/admin/feedback/batch",
                         {"feedback_ids": ids, "master_rating": master_rating,
                          "rating": rating, "review_type": review_type,
                          "original_rating": original_rating,
                          "corrected_rating": corrected_rating}, admin=True)
    def admin_recovery(self) -> dict: return self._req("GET", "/api/admin/recovery", admin=True)
    def admin_recovery_act(self, rid: str, approve: bool) -> dict:
        return self._req("POST", f"/api/admin/recovery/{'approve' if approve else 'reject'}",
                         {"request_id": rid}, admin=True)
    def admin_audit(self) -> dict: return self._req("GET", "/api/admin/audit", admin=True)

    # -- sydney workspace (shared /api/sydney/* overlay) -----------------------
    SYDNEY = "/api/sydney/workspace"

    def sydney_config(self) -> dict:
        return self._req("GET", "/api/sydney/config")

    def sydney_projects(self, include_archived: bool = False,
                        scope: str = "mine") -> list:
        parts = []
        if include_archived:
            parts.append("include_archived=1")
        if scope and scope != "mine":
            parts.append(f"scope={scope}")
        q = ("?" + "&".join(parts)) if parts else ""
        return (self._req("GET", f"{self.SYDNEY}/projects{q}") or {}).get("projects", [])

    def sydney_create_project(self, title: str, description: str = "",
                              org_id: str | None = None,
                              visibility: str | None = None) -> dict:
        body = {"title": title, "description": description}
        if org_id:
            body["org_id"] = org_id
        if visibility:
            body["visibility"] = visibility
        return self._req("POST", f"{self.SYDNEY}/projects", body)

    def sydney_project(self, project_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/projects/{project_id}")

    def sydney_project_stats(self, project_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/projects/{project_id}/stats")

    def sydney_archive_project(self, project_id: str, archived: bool) -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/archive",
                         {"archived": archived})

    def sydney_delete_project(self, project_id: str) -> dict:
        return self._req("DELETE", f"{self.SYDNEY}/projects/{project_id}")

    def sydney_add_chat(self, project_id: str, chat_id: str) -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/chats",
                         {"chat_id": chat_id})

    def sydney_notes(self, project_id: str) -> str:
        return (self._req("GET", f"{self.SYDNEY}/projects/{project_id}/notes")
                or {}).get("notes", "")

    def sydney_save_notes(self, project_id: str, notes: str) -> dict:
        return self._req("PUT", f"{self.SYDNEY}/projects/{project_id}/notes",
                         {"notes": notes})

    def sydney_index_document(self, project_id: str, document_id: str) -> dict:
        return self._req("POST",
                         f"{self.SYDNEY}/projects/{project_id}/documents/{document_id}/index", {})

    def sydney_delete_document(self, document_id: str) -> dict:
        return self._req("DELETE", f"{self.SYDNEY}/documents/{document_id}")

    def sydney_document_status(self, document_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/documents/{document_id}/status")

    def sydney_summarize(self, document_id: str, style: str = "executive",
                         max_words: int = 500) -> dict:
        return self._req("POST", f"{self.SYDNEY}/documents/{document_id}/summarize",
                         {"style": style, "max_words": max_words})

    def sydney_treaty(self, document_id: str) -> dict:
        return self._req("POST", f"{self.SYDNEY}/documents/{document_id}/treaty-analysis", {})

    def sydney_ask(self, project_id: str, question: str,
                   document_ids=None, conversation_context: str = "") -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/ask",
                         {"question": question, "document_ids": document_ids or [],
                          "conversation_context": conversation_context})

    def sydney_summaries(self, project_id: str) -> list:
        r = self._req("GET", f"{self.SYDNEY}/summaries?project_id={project_id}")
        return r.get("summaries", r) if isinstance(r, dict) else (r or [])

    def sydney_project_collections(self, project_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/projects/{project_id}/collections")

    def sydney_set_collections(self, project_id: str, collection_ids: list) -> dict:
        return self._req("PUT", f"{self.SYDNEY}/projects/{project_id}/collections",
                         {"collection_ids": collection_ids})

    def sydney_chat_project(self, chat_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/chats/{chat_id}/project")

    def sydney_export_project(self, project_id: str) -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/export", {})

    # -- sydney: research canvas + activity + intel ------------------------------
    def sydney_canvas(self, project_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/projects/{project_id}/canvas")

    def sydney_put_canvas(self, project_id: str, items: list) -> dict:
        """Whole-document replace — callers send the full items array."""
        return self._req("PUT", f"{self.SYDNEY}/projects/{project_id}/canvas",
                         {"items": items})

    def sydney_canvas_evidence(self, project_id: str, claim_id: str,
                               document_id: str = "", note: str = "") -> dict:
        body = {}
        if document_id:
            body["document_id"] = document_id
        if note:
            body["note"] = note
        return self._req("POST",
                         f"{self.SYDNEY}/projects/{project_id}/canvas/claims/"
                         f"{claim_id}/evidence", body)

    def sydney_canvas_comment(self, project_id: str, item_id: str, text: str) -> dict:
        return self._req("POST",
                         f"{self.SYDNEY}/projects/{project_id}/canvas/items/"
                         f"{item_id}/comments", {"text": text})

    def sydney_canvas_delete_comment(self, project_id: str, item_id: str,
                                     comment_id: str) -> dict:
        return self._req("DELETE",
                         f"{self.SYDNEY}/projects/{project_id}/canvas/items/"
                         f"{item_id}/comments/{comment_id}")

    def sydney_activity(self, project_id: str, limit: int = 200) -> dict:
        return self._req("GET",
                         f"{self.SYDNEY}/projects/{project_id}/activity?limit={limit}")

    def sydney_compare(self, project_id: str, document_ids=None, aspect: str = "") -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/compare",
                         {"document_ids": document_ids or [],
                          "aspect": aspect or None}, timeout=600)

    def sydney_timeline(self, project_id: str, document_ids=None, query: str = "") -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/timeline",
                         {"document_ids": document_ids or [],
                          "query": query or None}, timeout=600)

    def sydney_contradictions(self, project_id: str, document_ids=None) -> dict:
        return self._req("POST", f"{self.SYDNEY}/projects/{project_id}/contradictions",
                         {"document_ids": document_ids or []}, timeout=600)

    def sydney_findings(self, project_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY}/projects/{project_id}/findings")

    def sydney_upload_document(self, project_id: str, file_path: str,
                               title: str = "") -> dict:
        """Multipart upload — same pattern as the knowledge upload path."""
        import mimetypes
        p = Path(file_path)
        boundary = "----rcs" + str(int(time.time() * 1000000))
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        parts = []
        fields = {"title": title or p.name}
        for name, value in fields.items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{p.name}\"\r\nContent-Type: {ctype}\r\n\r\n".encode()
            + p.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        req = urllib.request.Request(
            f"{self.base}{self.SYDNEY}/projects/{project_id}/documents",
            data=body, method="POST")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("Accept", "application/json")
        req.add_header("X-Rama-Client", "rcs")
        if self.csrf:
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self._opener.open(req, timeout=600) as r:
                payload = r.read()
                return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail", str(e))
            except Exception:
                detail = str(e)
            raise PlatformError(detail if isinstance(detail, str) else json.dumps(detail))
        except urllib.error.URLError as e:
            raise PlatformError(f"Backend unreachable: {e.reason}")

    # -- sydney: organizations (sydney_orgs_v1) ---------------------------------
    SYDNEY_ORGS = "/api/sydney/orgs"

    def sydney_orgs(self) -> list:
        return (self._req("GET", f"{self.SYDNEY_ORGS}") or {}).get("orgs", [])

    def sydney_create_org(self, name: str) -> dict:
        return self._req("POST", f"{self.SYDNEY_ORGS}", {"name": name})

    def sydney_org(self, org_id: str) -> dict:
        return self._req("GET", f"{self.SYDNEY_ORGS}/{org_id}")

    def sydney_rename_org(self, org_id: str, name: str) -> dict:
        return self._req("PATCH", f"{self.SYDNEY_ORGS}/{org_id}", {"name": name})

    def sydney_delete_org(self, org_id: str) -> dict:
        return self._req("DELETE", f"{self.SYDNEY_ORGS}/{org_id}")

    def sydney_add_org_member(self, org_id: str, user_id: str,
                              role: str = "member") -> dict:
        return self._req("POST", f"{self.SYDNEY_ORGS}/{org_id}/members",
                         {"user_id": user_id, "role": role})

    def sydney_remove_org_member(self, org_id: str, user_id: str) -> dict:
        return self._req("DELETE",
                         f"{self.SYDNEY_ORGS}/{org_id}/members/{user_id}")

    def sydney_org_projects(self, org_id: str) -> list:
        return (self._req("GET", f"{self.SYDNEY_ORGS}/{org_id}/projects")
                or {}).get("projects", [])

    # -- sydney: notifications (sydney_notifications_v1) -------------------------
    SYDNEY_NOTIFICATIONS = "/api/sydney/notifications"

    def sydney_notifications(self, unread_only: bool = False,
                             limit: int = 50) -> dict:
        q = f"?unread_only={'1' if unread_only else '0'}&limit={limit}"
        return self._req("GET", f"{self.SYDNEY_NOTIFICATIONS}{q}") or {}

    def sydney_notification_read(self, notification_id: str) -> dict:
        return self._req("POST",
                         f"{self.SYDNEY_NOTIFICATIONS}/{notification_id}/read", {})

    def sydney_notifications_read_all(self) -> dict:
        return self._req("POST", f"{self.SYDNEY_NOTIFICATIONS}/read-all", {})

    # -- account (extended) ----------------------------------------------------
    def update_profile(self, fields: dict) -> dict:
        return self._req("PATCH", "/api/account/profile", fields)
    def update_preferences(self, fields: dict) -> dict:
        return self._req("PATCH", "/api/account/preferences", fields)
    def memory(self) -> dict: return self._req("GET", "/api/account/memory")
    def memory_add(self, content: str) -> dict:
        return self._req("POST", "/api/account/memory", {"content": content})
    def memory_delete(self, mid: str) -> dict:
        return self._req("DELETE", f"/api/account/memory/{mid}")
    def change_password(self, current: str, new: str, confirm: str) -> dict:
        return self._req("POST", "/api/account/password",
                         {"current_password": current, "password": new,
                          "confirm_password": confirm})
    def delete_session(self, sid: str) -> dict:
        return self._req("DELETE", f"/api/account/sessions/{sid}")
    def create_api_key(self, name: str, scopes: list, expires_days=None) -> dict:
        return self._req("POST", "/api/account/api-keys",
                         {"name": name, "scopes": scopes, "expires_days": expires_days})
    def revoke_api_key(self, kid: str) -> dict:
        return self._req("DELETE", f"/api/account/api-keys/{kid}")
    def export_data(self) -> bytes:
        return self._req("GET", "/api/account/export", raw=True)

    # -- saved credentials (local autofill) -----------------------------------
    def save_credentials(self, username: str, password: str) -> None:
        try:
            CRED_FILE.write_text(json.dumps({"username": username, "password": password}))
        except OSError:
            pass

    def saved_credentials(self) -> dict | None:
        try:
            return json.loads(CRED_FILE.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def save_admin_key(self, key: str) -> None:
        try:
            data = self.saved_credentials() or {}
            data["admin_key"] = key
            CRED_FILE.write_text(json.dumps(data))
        except OSError:
            pass

    def saved_admin_key(self) -> str | None:
        return (self.saved_credentials() or {}).get("admin_key")

    # -- conversations / chat -------------------------------------------------
    def conversations(self) -> list: return self._req("GET", "/api/conversations")
    def conversation(self, conv_id: str) -> dict:
        return self._req("GET", f"/api/conversations/{conv_id}")

    def chat_stream(self, question: str, conversation_id=None, history=None,
                    collection_ids=None, use_knowledge: bool = True,
                    on_event=None) -> dict:
        """POST /api/chat/stream — returns parsed SSE events list (non-streaming read)."""
        body = {"question": question, "conversation_id": conversation_id,
                "depth": "auto", "use_knowledge": use_knowledge,
                "collection_ids": collection_ids or None}
        if history:
            body["history"] = history
        data = json.dumps(body).encode()
        req = urllib.request.Request(self.base + "/api/chat/stream", data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "text/event-stream")
        req.add_header("X-Rama-Client", "rcs")
        if self.csrf:
            req.add_header("X-CSRF-Token", self.csrf)
        events = []
        answer_parts, follow, sources, telemetry = [], [], [], None
        saved, conv_started = None, None
        with self._opener.open(req, timeout=600) as r:
            buf = b""
            for chunk in iter(lambda: r.read(65536), b""):
                buf += chunk
                while b"\n\n" in buf:
                    raw_ev, buf = buf.split(b"\n\n", 1)
                    for line in raw_ev.decode("utf-8", "replace").splitlines():
                        if line.startswith("data:"):
                            try:
                                ev = json.loads(line[5:].strip())
                            except json.JSONDecodeError:
                                continue
                            events.append(ev)
                            if on_event:
                                try:
                                    on_event(ev)
                                except Exception:
                                    pass
                            t = ev.get("type")
                            if t == "start":
                                conv_started = ev.get("conversation_id")
                            elif t == "saved":
                                saved = ev
                            if t == "token":
                                answer_parts.append(ev.get("text", ""))
                            elif t == "sources":
                                sources = ev.get("records", [])
                            elif t == "done":
                                follow = ev.get("follow_ups", [])
                                telemetry = ev.get("telemetry")
        return {"answer": "".join(answer_parts).strip(), "events": events,
                "follow_ups": follow, "sources": sources, "telemetry": telemetry,
                "saved": saved, "conversation_id": conv_started}

    # -- evaluation -----------------------------------------------------------
    def eval_metrics(self) -> dict: return self._req("GET", "/api/eval/metrics")
    def eval_runs(self) -> list: return self._req("GET", "/api/eval/runs")
    def eval_run(self, run_id: str) -> dict: return self._req("GET", f"/api/eval/runs/{run_id}")

    # -- logs / activity ------------------------------------------------------
    def logs(self, limit: int = 200) -> dict: return self._req("GET", f"/api/logs?limit={limit}")
    def logs_summary(self) -> dict: return self._req("GET", "/api/logs/summary")
    def logs_export(self) -> bytes:
        return self._req("GET", "/api/logs/export", raw=True)

    # -- account --------------------------------------------------------------
    def profile(self) -> dict: return self._req("GET", "/api/account/profile")
    def preferences(self) -> dict: return self._req("GET", "/api/account/preferences")
    def sessions(self) -> list: return self._req("GET", "/api/account/sessions")
    def api_keys(self) -> list: return self._req("GET", "/api/account/api-keys")
