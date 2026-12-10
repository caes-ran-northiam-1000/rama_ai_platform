"""PublishService — versioned publications for v4 reports/documents.

A *publication* is a stable permalink-addressable object
(``pub_<hex>`` id used as ``/api/v4/studio/publications/{id}``); every
: meth:`publish` call appends an immutable row to
``v4_publication_versions`` and bumps ``current_version``. The subject is
the report's underlying object (mission or research id), so regenerating a
report and republishing produces v2, v3, … of the same permalink with a
changelog — never a new URL.

Visibility (``private | workspace | org``):

- ``private``  — owner or tenant admin only.
- ``workspace``— owner, admin, or a principal whose ``workspace_ids``
  contains the publication's ``workspace_id``.
- ``org``      — owner/admin, or a principal carrying ``org_ids``
  (``getattr(principal, "org_ids", ())`` — the field does not exist on the
  current frozen ``Principal`` yet; the check is forward-compatible) that
  includes the publication's ``org_id``. Publications without an ``org_id``
  fall back to workspace visibility rules.

``org_id`` is never trusted from the caller: ``publish()`` requires an
``org_check`` callable that confirms the publishing principal's membership
of the org (wired to the sydney org registry by the HTTP/job callers).
Without it an ``org_id`` is rejected outright.
"""
from __future__ import annotations

import sqlite3
from typing import Any
from collections.abc import Callable, Mapping

from ..missions._common import ForbiddenError, Principal
from . import _common as st


class PublishService:
    """CRUD + versioning over ``v4_publications`` / ``v4_publication_versions``."""

    def __init__(self, db: sqlite3.Connection | str) -> None:
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = st.connect(db)

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> PublishService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- publish ---------------------------------------------------------------

    def publish(
        self,
        principal: Principal,
        report: Mapping[str, Any] | None = None,
        *,
        report_id: str | None = None,
        visibility: str = "private",
        changelog: str | None = None,
        org_id: str | None = None,
        title: str | None = None,
        org_check: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """Publish (or republish) a report as a new version of its permalink.

        ``report`` may be a report row dict (as returned by
        ``ReportService.get_report``) or ``report_id`` may be given and the
        row is loaded from ``v4_reports`` with a visibility check.
        """
        row = self._resolve_report(principal, report, report_id)
        report_doc = st.loads(row["report_json"], {})
        visibility = str(visibility or "private").strip().lower()
        if visibility not in st.VISIBILITIES:
            raise st.StudioError(
                f"visibility must be one of {sorted(st.VISIBILITIES)}")
        org_id = str(org_id).strip() if org_id else None
        if org_id:
            # Never persist an unverified org scope: the caller must prove
            # membership (or admin) via ``org_check``. No checker wired ->
            # reject rather than store a claim we cannot honor on reads.
            if org_check is None:
                raise st.StudioError(
                    "org publications require org membership validation")
            if not org_check(org_id):
                raise ForbiddenError(
                    "principal is not a member of this organization")

        object_type = str(row["kind"] or "report")
        object_id = (row["mission_id"] or row["research_id"]
                     or row["id"])
        pub = self._upsert_publication(
            principal, object_type=object_type, object_id=object_id,
            title=title or row["title"], visibility=visibility,
            workspace_id=row["workspace_id"], org_id=org_id,
        )
        version = int(pub["current_version"]) + 1
        now = st.utcnow()
        summary = {
            "report_id": row["id"],
            "kind": row["kind"],
            "template": row["template"],
            "title": row["title"],
            "claims": len(report_doc.get("claims") or []),
            "sources": len(report_doc.get("sources") or []),
            "conflicts": len(report_doc.get("conflicts") or []),
            "evidence_standard": report_doc.get("evidence_standard"),
        }
        self.conn.execute(
            """
            INSERT INTO v4_publication_versions
            (id, publication_id, version, report_id, title,
             summary_json, changelog, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                st.new_id("pubv"), pub["id"], version, row["id"],
                row["title"], st.dumps(summary), changelog,
                principal.user_id, now,
            ),
        )
        self.conn.execute(
            """
            UPDATE v4_publications
               SET current_version = ?, title = ?, visibility = ?,
                   workspace_id = COALESCE(?, workspace_id),
                   org_id = COALESCE(?, org_id),
                   updated_at = ?
             WHERE id = ?
            """,
            (version, title or row["title"], visibility,
             row["workspace_id"], org_id, now, pub["id"]),
        )
        self.conn.commit()
        st.emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="publication.version.published",
            object_type="publication",
            object_id=pub["id"],
            actor=principal.actor_json(),
            payload={"version": version, "report_id": row["id"],
                     "visibility": visibility, "object_id": object_id},
        )
        self.conn.commit()
        return self.get(principal, pub["id"])

    # -- reads -----------------------------------------------------------------

    def _resolve_report(self, principal: Principal,
                        report: Any,
                        report_id: str | None) -> sqlite3.Row:
        if report is not None:
            rid = report.get("id") if isinstance(report, dict) else None
            if not rid:
                raise st.StudioError("report mapping requires an 'id'")
            report_id = str(rid)
        if not report_id:
            raise st.StudioError("report or report_id is required")
        params: list[Any] = []
        clause = self._report_visibility_clause(principal, params)
        row = self.conn.execute(
            f"SELECT * FROM v4_reports WHERE id = ? AND {clause}",
            [report_id] + params,
        ).fetchone()
        if row is None:
            raise st.PublicationNotFoundError(
                f"report {report_id!r} not found")
        return row

    @staticmethod
    def _report_visibility_clause(principal: Principal,
                                  params: list[Any]) -> str:
        clauses = ["tenant_id = ?"]
        params.append(principal.tenant_id)
        if principal.is_admin:
            clauses.append("(owner_id = ? OR workspace_id IS NOT NULL OR ? = 1)")
            params.extend([principal.user_id, 1])
            return " AND ".join(clauses)
        inner = ["owner_id = ?"]
        params.append(principal.user_id)
        if principal.workspace_ids:
            marks = ",".join("?" for _ in principal.workspace_ids)
            inner.append(f"workspace_id IS NULL OR workspace_id IN ({marks})")
            params.extend(principal.workspace_ids)
        clauses.append("(" + " OR ".join(inner) + ")")
        return " AND ".join(clauses)

    def _upsert_publication(
        self,
        principal: Principal,
        *,
        object_type: str,
        object_id: str,
        title: str,
        visibility: str,
        workspace_id: str | None,
        org_id: str | None,
    ) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_publications "
            "WHERE tenant_id = ? AND object_type = ? AND object_id = ? "
            "AND deleted_at IS NULL",
            (principal.tenant_id, object_type, object_id),
        ).fetchone()
        now = st.utcnow()
        if row is not None:
            return row
        pub_id = st.new_id("pub")
        self.conn.execute(
            """
            INSERT INTO v4_publications (
                id, tenant_id, workspace_id, org_id, owner_id,
                object_type, object_id, title, visibility, status,
                current_version, created_at, updated_at, deleted_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'published', 0, ?, ?, NULL)
            """,
            (pub_id, principal.tenant_id, workspace_id, org_id,
             principal.user_id, object_type, object_id, title,
             visibility, now, now),
        )
        self.conn.commit()
        return self.conn.execute(
            "SELECT * FROM v4_publications WHERE id = ?", (pub_id,)
        ).fetchone()

    def _can_read(self, principal: Principal, pub: sqlite3.Row) -> bool:
        if principal.is_admin or pub["owner_id"] == principal.user_id:
            return True
        visibility = pub["visibility"]
        if visibility == "private":
            return False
        if visibility == "workspace":
            ws = pub["workspace_id"]
            # A workspace-visibility publication with NO workspace scope
            # must NOT degrade to tenant-wide readable — owner/admin were
            # already handled above, so a NULL workspace_id means only they
            # can read it. Explicit workspace match required otherwise.
            if not ws:
                return False
            return ws in tuple(principal.workspace_ids or ())
        if visibility == "org":
            org = pub["org_id"]
            if not org:
                # org publication without an org scope degrades to
                # workspace visibility.
                ws = pub["workspace_id"]
                return bool(ws) and ws in tuple(principal.workspace_ids or ())
            org_ids = tuple(getattr(principal, "org_ids", ()) or ())
            return org in org_ids
        return False

    def _fetch_publication(self, principal: Principal,
                           publication_id: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_publications WHERE id = ? AND deleted_at IS NULL",
            (publication_id,),
        ).fetchone()
        if row is None or row["tenant_id"] != principal.tenant_id \
                or not self._can_read(principal, row):
            raise st.PublicationNotFoundError(
                f"publication {publication_id!r} not found")
        return row

    def get(self, principal: Principal, publication_id: str,
            *, version: int | None = None) -> dict[str, Any]:
        pub = self._fetch_publication(principal, publication_id)
        data = self._pub_dict(pub)
        if version is None:
            version = int(pub["current_version"])
        vrow = self.conn.execute(
            "SELECT * FROM v4_publication_versions "
            "WHERE publication_id = ? AND version = ?",
            (publication_id, version),
        ).fetchone()
        data["version"] = self._version_dict(vrow) if vrow else None
        data["versions"] = [
            self._version_dict(r) for r in self.conn.execute(
                "SELECT * FROM v4_publication_versions "
                "WHERE publication_id = ? ORDER BY version DESC",
                (publication_id,)).fetchall()
        ]
        return data

    def list(self, principal: Principal, *,
             visibility: str | None = None,
             object_type: str | None = None,
             limit: int = 50) -> dict[str, Any]:
        limit = max(1, min(int(limit or 50), 200))
        params: list[Any] = [principal.tenant_id]
        sql = ("SELECT * FROM v4_publications WHERE tenant_id = ? "
               "AND deleted_at IS NULL")
        if visibility:
            sql += " AND visibility = ?"
            params.append(visibility)
        if object_type:
            sql += " AND object_type = ?"
            params.append(object_type)
        sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit)
        rows = [r for r in self.conn.execute(sql, params).fetchall()
                if self._can_read(principal, r)]
        return {"items": [self._pub_dict(r) for r in rows], "limit": limit}

    def changelog(self, principal: Principal,
                  publication_id: str) -> dict[str, Any]:
        """Version history as a changelog (newest first)."""
        pub = self._fetch_publication(principal, publication_id)
        rows = self.conn.execute(
            "SELECT * FROM v4_publication_versions "
            "WHERE publication_id = ? ORDER BY version DESC",
            (pub["id"],)).fetchall()
        return {
            "publication_id": pub["id"],
            "title": pub["title"],
            "current_version": pub["current_version"],
            "entries": [self._version_dict(r) for r in rows],
        }

    def unpublish(self, principal: Principal,
                  publication_id: str) -> dict[str, Any]:
        """Soft-delete a publication (owner/admin only)."""
        pub = self._fetch_publication_for_mutation(principal, publication_id)
        self.conn.execute(
            "UPDATE v4_publications SET deleted_at = ?, updated_at = ?, "
            "status = 'unpublished' WHERE id = ?",
            (st.utcnow(), st.utcnow(), pub["id"]),
        )
        self.conn.commit()
        st.emit_event(
            self.conn, tenant_id=principal.tenant_id,
            event_type="publication.unpublished",
            object_type="publication", object_id=pub["id"],
            actor=principal.actor_json(), payload={},
        )
        self.conn.commit()
        return {"id": pub["id"], "status": "unpublished"}

    def _fetch_publication_for_mutation(
            self, principal: Principal, publication_id: str) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM v4_publications WHERE id = ? AND deleted_at IS NULL",
            (publication_id,),
        ).fetchone()
        if row is None or row["tenant_id"] != principal.tenant_id:
            raise st.PublicationNotFoundError(
                f"publication {publication_id!r} not found")
        if not (principal.is_admin or row["owner_id"] == principal.user_id):
            from ..missions._common import ForbiddenError
            raise ForbiddenError(
                "only the owner or an admin may modify this publication")
        return row

    # -- serialization ---------------------------------------------------------

    @staticmethod
    def _pub_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["permalink"] = f"/api/v4/studio/publications/{d['id']}"
        return d

    @staticmethod
    def _version_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["summary"] = st.loads(d.pop("summary_json", None), {})
        return d


__all__ = ["PublishService"]
