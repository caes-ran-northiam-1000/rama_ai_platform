"""ReportService — mission/research report generation for the v4 studio.

Builds a structured report model (goal, plan, evidence summary, claims with
citations, conflicts, uncertainty/gaps, sources appendix) from a mission
(``v4_missions`` via :class:`MissionService`) or a research subject
(saved-search / caller-supplied research brief), renders it to Markdown
(always) plus DOCX/PDF when ``python-docx``/``fpdf`` are importable (same
optional-renderer posture as ``sydney.workspace_runtime``), and persists
rows + files in the shared ``v4.sqlite3`` store.

Evidence is gathered best-effort from injected services:

- ``evidence``: an OWIS :class:`EvidenceService` (claims + evidence links);
- ``sources``: an OWIS :class:`WebSourceRegistry` (source metadata lookup);
- ``history``: an OWIS :class:`SearchHistoryService` (``research_id`` →
  saved search / recorded search resolution).

None are required — reports still generate from mission fields and any
explicit ``claims``/``sources``/``conflicts``/``uncertainty`` carried on the
research subject or ``extra`` payload; missing evidence is surfaced as
uncertainty per the template's evidence standard, never fabricated.
"""
from __future__ import annotations

from ...data_paths import layout_path
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from ..missions import MissionService
from ..missions._common import Principal, NotFoundError
from . import _common as st
from . import templates as tpl

try:  # optional binary renderers — same posture as workspace_runtime
    from fpdf import FPDF as _FPDF
    _HAS_FPDF = True
except Exception:  # noqa: BLE001
    _FPDF = None
    _HAS_FPDF = False
try:
    import docx as _docx
    _HAS_DOCX = True
except Exception:  # noqa: BLE001
    _docx = None
    _HAS_DOCX = False

REPORT_SCHEMA = "v4.report.v1"
DEFAULT_FORMATS = ("markdown",)
MAX_CLAIMS = 100
MAX_SOURCES = 200


class ReportService:
    """Generate + persist v4 reports.

    Args:
        db: ``sqlite3.Connection`` or path to ``v4.sqlite3``.
        out_dir: directory report files are written under
            (``<out_dir>/<report_id>/<slug>.<ext>``). Defaults to
            ``<db_dir>/v4_studio/reports`` for path DBs.
        evidence/sources/history: optional OWIS services (see module docs).
    """

    def __init__(
        self,
        db: sqlite3.Connection | str | Path,
        *,
        out_dir: str | Path | None = None,
        evidence: Any = None,
        sources: Any = None,
        history: Any = None,
    ) -> None:
        self._owns_conn = not isinstance(db, sqlite3.Connection)
        self.conn = st.connect(db)
        if out_dir is not None:
            self.out_dir = Path(out_dir)
        elif self._owns_conn:
            db_parent = Path(db).parent
            data_root = db_parent.parent if db_parent.name == "v4" else db_parent
            self.out_dir = layout_path(data_root, "v4/studio", "v4_studio") / "reports"
        else:
            self.out_dir = Path.cwd() / "v4_studio" / "reports"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.evidence = evidence
        self.sources = sources
        self.history = history

    # -- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        if self._owns_conn:
            self.conn.close()

    def __enter__(self) -> ReportService:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- generation ----------------------------------------------------------

    def generate_report(
        self,
        principal: Principal,
        *,
        mission_id: str | None = None,
        research_id: str | None = None,
        research: Mapping[str, Any] | None = None,
        template: str | None = None,
        formats: Sequence[str] | None = None,
        title: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build, render and persist a report. Returns ``{report, files}``."""
        subjects = [bool(mission_id), bool(research_id), bool(research)]
        if sum(subjects) != 1:
            raise st.StudioError(
                "exactly one of mission_id, research_id or research is required")

        if mission_id:
            subject = self._load_mission(principal, mission_id)
            kind = "mission"
            subj_id = mission_id
        elif research_id:
            subject = self._load_research(principal, research_id)
            kind = "research"
            subj_id = research_id
        else:
            subject = dict(research or {})
            kind = str(subject.get("kind") or "research")
            subj_id = str(subject.get("id") or "") or None

        template_name = template or ("mission_report" if kind == "mission"
                                     else "research_report")
        template_def = tpl.get_template(template_name)
        report = self._build_report(
            principal, subject, kind=kind, subject_id=subj_id,
            template_name=template_name, template_def=template_def,
            title=title, extra=extra or {},
        )

        files = self._render_and_store(report, formats)

        now = st.utcnow()
        self.conn.execute(
            """
            INSERT INTO v4_reports (
                id, tenant_id, workspace_id, owner_id, kind,
                mission_id, research_id, title, template, report_json,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)
            """,
            (
                report["id"], principal.tenant_id,
                report.get("workspace_id"), principal.user_id,
                kind,
                report.get("mission_id"), report.get("research_id"),
                report["title"], template_name,
                st.dumps(report), now, now,
            ),
        )
        for f in files:
            self.conn.execute(
                """
                INSERT INTO v4_report_files
                (id, report_id, format, path, sha256, bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (st.new_id("rptf"), report["id"], f["format"], f["path"],
                 f["sha256"], f["bytes"], now),
            )
        self.conn.commit()
        st.emit_event(
            self.conn,
            tenant_id=principal.tenant_id,
            event_type="report.generated",
            object_type="report",
            object_id=report["id"],
            actor=principal.actor_json(),
            payload={
                "kind": kind,
                "mission_id": report.get("mission_id"),
                "research_id": report.get("research_id"),
                "template": template_name,
                "formats": [f["format"] for f in files],
            },
        )
        self.conn.commit()
        return {"report": self.get_report(principal, report["id"]),
                "files": files}

    # -- reads ---------------------------------------------------------------

    def _visibility_clause(self, principal: Principal,
                           params: list[Any]) -> str:
        clauses = ["tenant_id = ?", "status != 'deleted'"]
        params.append(principal.tenant_id)
        if principal.is_admin:
            clauses.append("(owner_id = ? OR workspace_id IS NOT NULL OR ? = 1)")
            params.extend([principal.user_id, 1])
            return " AND ".join(clauses)
        inner = ["owner_id = ?"]
        params.append(principal.user_id)
        if principal.workspace_ids:
            marks = ",".join("?" for _ in principal.workspace_ids)
            inner.append(f"workspace_id IN ({marks})")
            params.extend(principal.workspace_ids)
        clauses.append("(" + " OR ".join(inner) + ")")
        return " AND ".join(clauses)

    def _fetch_row(self, principal: Principal, report_id: str) -> sqlite3.Row:
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        row = self.conn.execute(
            f"SELECT * FROM v4_reports WHERE id = ? AND {clause}",
            [report_id] + params,
        ).fetchone()
        if row is None:
            raise ReportNotFoundError(f"report {report_id!r} not found")
        return row

    def get_report(self, principal: Principal, report_id: str) -> dict[str, Any]:
        row = self._fetch_row(principal, report_id)
        data = dict(row)
        data["report"] = st.loads(data.pop("report_json"), {})
        files = self.conn.execute(
            "SELECT format, path, sha256, bytes, created_at "
            "FROM v4_report_files WHERE report_id = ? ORDER BY format",
            (report_id,),
        ).fetchall()
        data["files"] = [dict(f) for f in files]
        return data

    def list_reports(
        self,
        principal: Principal,
        *,
        kind: str | None = None,
        mission_id: str | None = None,
        research_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit or 50), 200))
        params: list[Any] = []
        clause = self._visibility_clause(principal, params)
        sql = f"SELECT * FROM v4_reports WHERE {clause}"
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if mission_id:
            sql += " AND mission_id = ?"
            params.append(mission_id)
        if research_id:
            sql += " AND research_id = ?"
            params.append(research_id)
        sql += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d.pop("report_json", None)
            items.append(d)
        return {"items": items, "limit": limit}

    def file_path(self, principal: Principal, report_id: str,
                  fmt: str) -> tuple[Path, dict[str, Any]]:
        """Resolve a rendered file for download (visibility-checked)."""
        self._fetch_row(principal, report_id)
        canon = _canon_format(fmt)
        row = self.conn.execute(
            "SELECT * FROM v4_report_files WHERE report_id = ? AND format = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (report_id, canon),
        ).fetchone()
        if row is None:
            raise ReportNotFoundError(
                f"report {report_id!r} has no {canon!r} rendering")
        path = Path(row["path"])
        if not path.is_file():
            raise ReportNotFoundError("report file missing on disk")
        return path, dict(row)

    # -- subject loading ------------------------------------------------------

    def _load_mission(self, principal: Principal, mission_id: str) -> dict[str, Any]:
        svc = MissionService(self.conn)
        try:
            return svc.get(principal, mission_id)
        except NotFoundError as exc:
            raise ReportNotFoundError(str(exc)) from exc

    def _load_research(self, principal: Principal,
                       research_id: str) -> dict[str, Any]:
        """Resolve ``research_id`` via the injected history service.

        Tries saved-search lookup first, then recorded-search lookup; the
        result is normalized to a research-subject mapping. Raises
        ReportNotFoundError when no history service is wired or nothing
        matches — callers may also pass an explicit ``research`` mapping.
        """
        if self.history is None:
            raise ReportNotFoundError(
                f"research {research_id!r} not found (no history service wired)")
        saved = None
        for meth, kwargs in (
            ("get_saved", {"owner_id": principal.user_id}),
            ("get", {"owner_id": principal.user_id}),
        ):
            fn = getattr(self.history, meth, None)
            if fn is None:
                continue
            try:
                saved = fn(research_id, **kwargs)
            except Exception:  # noqa: BLE001 - try next lookup
                saved = None
            if saved:
                break
        if not saved:
            raise ReportNotFoundError(f"research {research_id!r} not found")
        return {
            "id": research_id,
            "kind": "research",
            "title": saved.get("name") or saved.get("title")
                     or saved.get("query") or "Research report",
            "goal": saved.get("query") or saved.get("goal") or "",
            "query": saved.get("query"),
            "filters": saved.get("filters") or saved.get("options") or {},
            "workspace_id": saved.get("workspace_id"),
            "saved": saved,
        }

    # -- evidence collection ---------------------------------------------------

    def _collect_evidence(self, principal: Principal,
                          subject: Mapping[str, Any],
                          extra: Mapping[str, Any]) -> dict[str, Any]:
        """Gather claims + sources; never fabricates evidence."""
        claims: list[dict[str, Any]] = []
        sources: dict[str, dict[str, Any]] = {}

        # 1) explicit claims/sources on the subject or extra payload win.
        raw_claims = list(extra.get("claims") or subject.get("claims") or [])
        raw_sources = list(extra.get("sources") or subject.get("sources") or [])
        for s in raw_sources:
            sid = str(s.get("id") or s.get("source_id") or "")
            if sid:
                sources[sid] = _norm_source(s, sid)
        for c in raw_claims[:MAX_CLAIMS]:
            claims.append(_norm_claim(c))

        # 2) OWIS evidence service: tenant(+workspace)-scoped claims.
        if self.evidence is not None:
            try:
                rows = self.evidence.list_claims(
                    tenant_id=principal.tenant_id,
                    limit=MAX_CLAIMS)
            except Exception:  # noqa: BLE001 - evidence is best-effort
                rows = []
            ws = subject.get("workspace_id")
            for row in rows:
                if ws and row.get("workspace_id") not in (None, ws):
                    continue
                claim = _norm_claim(row)
                if claim["id"] in {c["id"] for c in claims}:
                    continue
                try:
                    claim["links"] = self.evidence.links_for_claim(claim["id"])
                except Exception:  # noqa: BLE001
                    claim["links"] = []
                claims.append(claim)
                for link in claim["links"]:
                    sid = str(link.get("source_id") or "")
                    if not sid or sid in sources:
                        continue
                    src = self._lookup_source(sid)
                    sources[sid] = src or {"id": sid, "title": sid}

        # number sources deterministically in first-appearance order
        ordered = _order_sources(sources, claims)
        return {"claims": claims[:MAX_CLAIMS], "sources": ordered}

    def _lookup_source(self, source_id: str) -> dict[str, Any] | None:
        if self.sources is None:
            return None
        for meth in ("get",):
            fn = getattr(self.sources, meth, None)
            if fn is None:
                continue
            try:
                src = fn(source_id)
            except Exception:  # noqa: BLE001
                return None
            if src is None:
                return None
            if hasattr(src, "model_dump"):
                src = src.model_dump(mode="json")
            elif not isinstance(src, dict):
                src = dict(getattr(src, "__dict__", {}) or {})
            return _norm_source(src, source_id)
        return None

    # -- report assembly ---------------------------------------------------------

    def _build_report(
        self,
        principal: Principal,
        subject: Mapping[str, Any],
        *,
        kind: str,
        subject_id: str | None,
        template_name: str,
        template_def: Mapping[str, Any],
        title: str | None,
        extra: Mapping[str, Any],
    ) -> dict[str, Any]:
        evidence = self._collect_evidence(principal, subject, extra)
        standard = tpl.evidence_standard_for(subject, template_def)
        report_id = st.new_id("rpt")
        title = (title or subject.get("title") or "Untitled report").strip()

        claims = evidence["claims"]
        sources = evidence["sources"]
        conflicts = _find_conflicts(claims, subject, extra)
        uncertainty = _find_uncertainty(
            subject, extra, claims, sources, standard)
        compliance = _compliance(standard, claims, sources,
                                 conflicts, uncertainty, template_def)
        report_meta = {
            "id": report_id,
            "kind": kind,
            "title": title,
            "template": template_name,
            "tenant_id": principal.tenant_id,
            "workspace_id": subject.get("workspace_id"),
            "generated_at": st.utcnow(),
        }

        sections = self._render_sections(
            template_def, subject=subject, kind=kind,
            claims=claims, sources=sources, conflicts=conflicts,
            uncertainty=uncertainty, compliance=compliance,
            standard=standard, extra=extra, report=report_meta,
        )

        return {
            "schema": REPORT_SCHEMA,
            "id": report_id,
            "kind": kind,
            "title": title,
            "template": template_name,
            "tenant_id": principal.tenant_id,
            "workspace_id": subject.get("workspace_id"),
            "owner_id": principal.user_id,
            "mission_id": subject_id if kind == "mission" else None,
            "research_id": subject_id if kind == "research" else None,
            "generated_at": report_meta["generated_at"],
            "evidence_standard": standard.get("label"),
            "subject": _subject_summary(subject, kind),
            "claims": claims,
            "sources": sources,
            "conflicts": conflicts,
            "uncertainty": uncertainty,
            "compliance": compliance,
            "sections": sections,
        }

    # -- section rendering ---------------------------------------------------------

    def _render_sections(
        self,
        template_def: Mapping[str, Any],
        *,
        subject: Mapping[str, Any],
        kind: str,
        claims: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        conflicts: list[dict[str, Any]],
        uncertainty: list[str],
        compliance: dict[str, Any],
        standard: Mapping[str, Any],
        extra: Mapping[str, Any],
        report: Mapping[str, Any] | None = None,
    ) -> dict[str, str]:
        out: dict[str, str] = {}
        for key in template_def.get("sections") or []:
            builder = _SECTION_BUILDERS.get(key)
            if builder is None:
                continue
            text = builder(
                subject=subject, kind=kind, claims=claims, sources=sources,
                conflicts=conflicts, uncertainty=uncertainty,
                compliance=compliance, standard=standard, extra=extra,
                report=report or {},
            )
            if text:
                out[key] = text
        return out

    # -- file rendering ---------------------------------------------------------

    def _render_and_store(
        self, report: Mapping[str, Any],
        formats: Sequence[str] | None,
    ) -> list[dict[str, Any]]:
        wanted = [_canon_format(f) for f in (formats or DEFAULT_FORMATS)]
        seen: set[str] = set()
        wanted = [f for f in wanted if not (f in seen or seen.add(f))]
        slug = _slug(report["title"])
        out_dir = self.out_dir / report["id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        files: list[dict[str, Any]] = []
        for fmt in wanted:
            if fmt == "markdown":
                path = out_dir / f"{slug}.md"
                path.write_text(render_markdown(report), encoding="utf-8")
            elif fmt == "docx":
                if not _HAS_DOCX:
                    raise st.UnsupportedFormatError(
                        "DOCX export unavailable: python-docx not installed")
                path = out_dir / f"{slug}.docx"
                render_docx(report, path)
            elif fmt == "pdf":
                if not _HAS_FPDF:
                    raise st.UnsupportedFormatError(
                        "PDF export unavailable: fpdf not installed")
                path = out_dir / f"{slug}.pdf"
                render_pdf(report, path)
            else:
                raise st.UnsupportedFormatError(f"unsupported format: {fmt!r}")
            raw = path.read_bytes()
            files.append({
                "format": fmt,
                "path": str(path),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
            })
        return files


# ---------------------------------------------------------------------------
# module-level helpers
# ---------------------------------------------------------------------------

def _canon_format(fmt: str) -> str:
    f = str(fmt or "").strip().lower()
    if f in {"md", "markdown"}:
        return "markdown"
    if f in st.REPORT_FORMATS:
        return f
    raise st.UnsupportedFormatError(f"unsupported format: {fmt!r}")


def _slug(title: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-.").lower()
    return (slug or "report")[:80]


def _norm_source(src: Mapping[str, Any], sid: str) -> dict[str, Any]:
    url = src.get("canonical_url") or src.get("url") or src.get("original_url")
    return {
        "id": sid,
        "title": src.get("title") or src.get("name") or sid,
        "url": url,
        "publisher": src.get("publisher"),
        "author": src.get("author"),
        "source_type": src.get("source_type"),
        "published_at": src.get("published_at"),
        "fetch_status": src.get("fetch_status"),
    }


def _norm_claim(claim: Any) -> dict[str, Any]:
    if isinstance(claim, str):
        return {"id": "", "text": claim, "epistemic_status": "extracted_claim",
                "links": [], "validation_statuses": []}
    if isinstance(claim, Mapping):
        links = claim.get("links") or claim.get("evidence_links") or []
        statuses = [str(l.get("validation_status")) for l in links
                    if isinstance(l, Mapping) and l.get("validation_status")]
        return {
            "id": str(claim.get("id") or ""),
            "text": str(claim.get("claim_text") or claim.get("text") or ""),
            "claim_type": claim.get("claim_type"),
            "epistemic_status": claim.get("epistemic_status")
                                or "extracted_claim",
            "extraction_confidence": claim.get("extraction_confidence"),
            "review_status": claim.get("review_status"),
            "links": list(links),
            "validation_statuses": statuses,
        }
    return {"id": "", "text": str(claim), "epistemic_status": "extracted_claim",
            "links": [], "validation_statuses": []}


def _order_sources(sources: Mapping[str, dict[str, Any]],
                   claims: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic source ordering: first citation appearance, then id."""
    order: list[str] = []
    for claim in claims:
        for link in claim.get("links") or []:
            sid = str(link.get("source_id") or "")
            if sid and sid in sources and sid not in order:
                order.append(sid)
    for sid in sources:
        if sid not in order:
            order.append(sid)
    numbered = []
    for i, sid in enumerate(order, start=1):
        src = dict(sources[sid])
        src["label"] = f"S{i}"
        numbered.append(src)
    return numbered


def _find_conflicts(claims: Sequence[Mapping[str, Any]],
                    subject: Mapping[str, Any],
                    extra: Mapping[str, Any]) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    for c in list(extra.get("conflicts") or []) + list(subject.get("conflicts") or []):
        conflicts.append(c if isinstance(c, dict)
                         else {"description": str(c)})
    seen = {json.dumps(c, sort_keys=True, default=str) for c in conflicts}
    for c in claims:
        statuses = set(c.get("validation_statuses") or [])
        relations = {str(l.get("relation"))
                     for l in (c.get("links") or []) if isinstance(l, Mapping)}
        contested = ("contradicts" in statuses or "refutes" in relations
                     or ("supports" in relations and "refutes" in relations))
        if contested and c.get("id"):
            entry = {
                "claim_id": c["id"],
                "claim": c.get("text"),
                "kind": "contradicted_claim",
                "detail": "Claim has refuting or contradicting evidence links.",
            }
            key = json.dumps(entry, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                conflicts.append(entry)
    return conflicts


def _find_uncertainty(subject: Mapping[str, Any], extra: Mapping[str, Any],
                      claims: Sequence[Mapping[str, Any]],
                      sources: Sequence[Mapping[str, Any]],
                      standard: Mapping[str, Any]) -> list[str]:
    notes: list[str] = []
    for item in (extra.get("uncertainty") or subject.get("uncertainty")
                 or subject.get("gaps") or []):
        notes.append(str(item))
    for q in subject.get("open_questions") or []:
        text = q.get("question") if isinstance(q, Mapping) else str(q)
        if text:
            notes.append(f"Open question: {text}")
    if not claims:
        notes.append("No claims recorded — evidence collection appears empty.")
    if not sources:
        notes.append("No sources cited — the sources appendix is empty.")
    unvalidated = sum(
        1 for c in claims for l in (c.get("links") or [])
        if isinstance(l, Mapping)
        and str(l.get("validation_status") or "unvalidated") == "unvalidated")
    total_links = sum(len(c.get("links") or []) for c in claims)
    if total_links and unvalidated / total_links > float(
            standard.get("max_unvalidated_ratio", 1.0)):
        notes.append(
            f"{unvalidated}/{total_links} evidence links remain unvalidated "
            f"(standard allows at most "
            f"{standard.get('max_unvalidated_ratio')}).")
    return notes


def _compliance(standard: Mapping[str, Any],
                claims: Sequence[Mapping[str, Any]],
                sources: Sequence[Mapping[str, Any]],
                conflicts: Sequence[Mapping[str, Any]],
                uncertainty: Sequence[str],
                template_def: Mapping[str, Any] | None = None) -> dict[str, Any]:
    cited = [c for c in claims
             if any(isinstance(l, Mapping) and l.get("source_id")
                    for l in (c.get("links") or []))]
    sections = set((template_def or {}).get("sections") or [])
    checks = {
        # numeric evidence floor
        "min_cited_claims": {
            "required": int(standard.get("min_cited_claims") or 0),
            "actual": len(cited),
            "met": len(cited) >= int(standard.get("min_cited_claims") or 0),
        },
        # section-presence requirements: met when the template renders the
        # section (conflicts/uncertainty may legitimately be empty — the
        # section still documents that nothing was found).
        "require_conflicts_section": {
            "required": bool(standard.get("require_conflicts_section")),
            "met": (not standard.get("require_conflicts_section"))
                   or "conflicts" in sections,
        },
        "require_uncertainty_section": {
            "required": bool(standard.get("require_uncertainty_section")),
            "met": (not standard.get("require_uncertainty_section"))
                   or "uncertainty" in sections,
        },
        # the sources appendix must exist AND have content
        "require_sources_appendix": {
            "required": bool(standard.get("require_sources_appendix")),
            "met": (not standard.get("require_sources_appendix"))
                   or ("sources" in sections and bool(sources)),
        },
    }
    return {
        "standard": standard.get("label"),
        "checks": checks,
        "met": all(c["met"] for c in checks.values()),
        "conflict_count": len(conflicts),
        "uncertainty_count": len(uncertainty),
    }


def _subject_summary(subject: Mapping[str, Any], kind: str) -> dict[str, Any]:
    keys = ("id", "title", "goal", "query", "status", "plan_version",
            "evidence_standard", "workspace_id", "project_id")
    return {k: subject.get(k) for k in keys if subject.get(k) is not None}


# ---------------------------------------------------------------------------
# section builders — each returns markdown (or "" to skip the section)
# ---------------------------------------------------------------------------

def _fmt_list(items: Iterable[Any]) -> str:
    lines = []
    for item in items:
        if isinstance(item, Mapping):
            text = item.get("title") or item.get("question") \
                or item.get("name") or item.get("text") or ""
            detail = item.get("detail") or item.get("description")
            if detail and detail != text:
                lines.append(f"- {text} — {detail}")
            elif text:
                lines.append(f"- {text}")
        elif item:
            lines.append(f"- {item}")
    return "\n".join(lines)


def _sec_goal(**kw: Any) -> str:
    subject = kw["subject"]
    parts = []
    if subject.get("title"):
        parts.append(f"**{subject['title']}**")
    goal = subject.get("goal") or subject.get("query") or ""
    if goal:
        parts.append(str(goal))
    why = subject.get("why") or subject.get("rationale")
    if why:
        parts.append(f"\n*Why this matters:* {why}")
    return "\n\n".join(parts)


def _sec_context(**kw: Any) -> str:
    subject = kw["subject"]
    scope = subject.get("scope")
    lines = []
    if isinstance(scope, Mapping):
        for key in ("in_scope", "out_of_scope", "constraints", "time_horizon"):
            val = scope.get(key)
            if val:
                lines.append(f"**{key.replace('_', ' ').title()}:**")
                lines.append(_fmt_list(val if isinstance(val, list)
                                       else [val]) or str(val))
    elif scope:
        lines.append(str(scope))
    if subject.get("subquestions"):
        lines.append("**Subquestions:**")
        lines.append(_fmt_list(subject["subquestions"]))
    return "\n\n".join(l for l in lines if l)


def _sec_plan(**kw: Any) -> str:
    plan = kw["subject"].get("plan") or {}
    if not isinstance(plan, Mapping) or not plan:
        return ""
    lines = []
    steps = plan.get("steps") or []
    if steps:
        lines.append("**Steps**")
        for i, s in enumerate(steps, 1):
            if isinstance(s, Mapping):
                title = s.get("title") or s.get("id") or f"Step {i}"
                desc = s.get("description") or ""
                gates = []
                if s.get("approval_gate"):
                    gates.append("approval gate")
                if s.get("requires_evidence"):
                    gates.append("requires evidence")
                suffix = f" *({', '.join(gates)})*" if gates else ""
                lines.append(f"{i}. **{title}**{suffix}")
                if desc:
                    lines.append(f"   {desc}")
    subs = plan.get("subquestions")
    if subs:
        lines.append("\n**Subquestions:**")
        lines.append(_fmt_list(subs))
    ev = plan.get("evidence_standard")
    if ev:
        lines.append(f"\n**Evidence standard:** {ev}")
    risks = plan.get("risks")
    if risks:
        lines.append("\n**Risks:**")
        lines.append(_fmt_list(risks))
    stops = plan.get("stop_conditions")
    if stops:
        lines.append("\n**Stop conditions:**")
        lines.append(_fmt_list(stops))
    return "\n".join(lines)


def _sec_evidence_summary(**kw: Any) -> str:
    claims = kw["claims"]
    sources = kw["sources"]
    links = sum(len(c.get("links") or []) for c in claims)
    unvalidated = sum(
        1 for c in claims for l in (c.get("links") or [])
        if isinstance(l, Mapping)
        and str(l.get("validation_status") or "unvalidated") == "unvalidated")
    statuses: dict[str, int] = {}
    for c in claims:
        for l in (c.get("links") or []):
            if isinstance(l, Mapping):
                rel = str(l.get("relation") or "mentions")
                statuses[rel] = statuses.get(rel, 0) + 1
    lines = [
        f"- Claims recorded: **{len(claims)}**",
        f"- Evidence links: **{links}**",
        f"- Distinct sources cited: **{len(sources)}**",
        f"- Unvalidated links: **{unvalidated}**",
    ]
    if statuses:
        rel_txt = ", ".join(f"{k}: {v}" for k, v in sorted(statuses.items()))
        lines.append(f"- Link relations — {rel_txt}")
    comp = kw["compliance"]
    lines.append(
        f"- Evidence standard: **{kw['standard'].get('label')}** "
        f"({'met' if comp.get('met') else 'NOT fully met'})")
    return "\n".join(lines)


def _sec_claims(**kw: Any) -> str:
    claims = kw["claims"]
    sources = {s["id"]: s for s in kw["sources"]}
    if not claims:
        return ""
    lines = []
    for i, c in enumerate(claims, 1):
        cid = c.get("id") or f"claim-{i}"
        text = c.get("text") or "(empty claim)"
        tags = []
        if c.get("epistemic_status"):
            tags.append(str(c["epistemic_status"]))
        if c.get("review_status"):
            tags.append(f"review: {c['review_status']}")
        tag_txt = f" *({', '.join(tags)})*" if tags else ""
        lines.append(f"{i}. **[{cid}]** {text}{tag_txt}")
        cites = []
        for link in c.get("links") or []:
            if not isinstance(link, Mapping):
                continue
            sid = str(link.get("source_id") or "")
            src = sources.get(sid)
            label = src["label"] if src else sid or "?"
            rel = link.get("relation")
            val = link.get("validation_status")
            bits = [f"[{label}]"]
            if rel:
                bits.append(str(rel))
            if val and val != "unvalidated":
                bits.append(str(val))
            cites.append(" ".join(bits))
        if cites:
            lines.append(f"   - citations: {', '.join(cites)}")
        elif c.get("id") == "" and not c.get("links"):
            lines.append("   - *no citations recorded*")
    return "\n".join(lines)


def _sec_findings(**kw: Any) -> str:
    findings = kw["extra"].get("findings") or kw["subject"].get("findings")
    return _fmt_list(findings or [])


def _sec_conflicts(**kw: Any) -> str:
    conflicts = kw["conflicts"]
    if not conflicts:
        return ""
    lines = []
    for c in conflicts:
        if isinstance(c, Mapping):
            desc = c.get("description") or c.get("detail") or c.get("claim") or ""
            cid = c.get("claim_id")
            prefix = f"**[{cid}]** " if cid else ""
            lines.append(f"- {prefix}{desc}")
        else:
            lines.append(f"- {c}")
    return "\n".join(lines)


def _sec_uncertainty(**kw: Any) -> str:
    notes = kw["uncertainty"]
    if not notes:
        return ""
    return "\n".join(f"- {n}" for n in notes)


def _sec_sources(**kw: Any) -> str:
    sources = kw["sources"]
    if not sources:
        return ""
    lines = []
    for s in sources:
        title = s.get("title") or s.get("id")
        pub = s.get("publisher") or s.get("author")
        url = s.get("url")
        meta = []
        if pub:
            meta.append(str(pub))
        if s.get("source_type"):
            meta.append(str(s["source_type"]))
        if s.get("published_at"):
            meta.append(str(s["published_at"]))
        line = f"- **[{s['label']}]** {title}"
        if meta:
            line += f" — {', '.join(meta)}"
        if url:
            line += f" — {url}"
        lines.append(line)
    return "\n".join(lines)


def _sec_methods(**kw: Any) -> str:
    subject = kw["subject"]
    methods = subject.get("methods") or (subject.get("plan") or {}).get("methods")
    return _fmt_list(methods or []) if methods else ""


def _sec_deliverables(**kw: Any) -> str:
    subject = kw["subject"]
    dels = subject.get("deliverables") or []
    return _fmt_list(dels) if dels else ""


def _sec_open_questions(**kw: Any) -> str:
    subject = kw["subject"]
    qs = subject.get("open_questions") or []
    return _fmt_list(qs) if qs else ""


def _sec_metadata(**kw: Any) -> str:
    r = kw.get("report") or {}
    lines = [
        f"- Report ID: `{r.get('id', '')}`",
        f"- Schema: `{REPORT_SCHEMA}`",
        f"- Kind: {kw.get('kind') or r.get('kind') or ''}",
        f"- Template: {r.get('template') or kw.get('template_name') or ''}",
        f"- Generated: {r.get('generated_at') or st.utcnow()}",
        f"- Tenant: {r.get('tenant_id') or ''}",
    ]
    ws = r.get("workspace_id")
    if ws:
        lines.append(f"- Workspace: {ws}")
    return "\n".join(lines)


_SECTION_BUILDERS = {
    "goal": _sec_goal,
    "context": _sec_context,
    "plan": _sec_plan,
    "evidence_summary": _sec_evidence_summary,
    "claims": _sec_claims,
    "findings": _sec_findings,
    "conflicts": _sec_conflicts,
    "uncertainty": _sec_uncertainty,
    "sources": _sec_sources,
    "methods": _sec_methods,
    "deliverables": _sec_deliverables,
    "open_questions": _sec_open_questions,
    "metadata": _sec_metadata,
}


# ---------------------------------------------------------------------------
# renderers (markdown canonical; docx/pdf best-effort)
# ---------------------------------------------------------------------------

def _section_order(report: Mapping[str, Any]) -> list[str]:
    tpl_name = report.get("template") or "mission_report"
    try:
        template_def = tpl.get_template(tpl_name)
    except KeyError:
        template_def = tpl.REPORT_TEMPLATES["mission_report"]
    order = [k for k in (template_def.get("sections") or [])
             if k in (report.get("sections") or {})]
    # append any sections not in the template order (defensive)
    for k in (report.get("sections") or {}):
        if k not in order:
            order.append(k)
    return order


def _iter_blocks(report: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """Yield ``(kind, text)`` blocks: h1/h2/h3/p/li."""
    yield "h1", str(report.get("title") or "Untitled report")
    meta = []
    if report.get("kind"):
        meta.append(f"kind: {report['kind']}")
    if report.get("template"):
        meta.append(f"template: {report['template']}")
    if report.get("generated_at"):
        meta.append(f"generated: {report['generated_at']}")
    if report.get("evidence_standard"):
        meta.append(f"evidence standard: {report['evidence_standard']}")
    if meta:
        yield "p", " · ".join(meta)
    yield "p", ""
    sections = report.get("sections") or {}
    for key in _section_order(report):
        title = tpl.SECTION_TITLES.get(key, key.replace("_", " ").title())
        yield "h2", title
        body = sections.get(key) or ""
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("### "):
                yield "h3", stripped[4:].strip()
            elif stripped.startswith("## "):
                yield "h3", stripped[3:].strip()
            elif stripped.startswith("- ") or stripped.startswith("* "):
                yield "li", stripped[2:].strip()
            elif re.match(r"^\d+\.\s", stripped):
                yield "li", re.sub(r"^\d+\.\s*", "", stripped)
            else:
                yield "p", stripped
        yield "p", ""


def render_markdown(report: Mapping[str, Any]) -> str:
    """Canonical Markdown rendering of a report model."""
    lines: list[str] = []
    yield_lines = _iter_blocks(report)
    # rebuild markdown from the same block stream for a single source of truth
    for kind, text in yield_lines:
        if kind == "h1":
            lines.append(f"# {text}")
        elif kind == "h2":
            lines.append(f"\n## {text}")
        elif kind == "h3":
            lines.append(f"### {text}")
        elif kind == "li":
            lines.append(f"- {text}")
        else:
            lines.append(text)
    return "\n".join(lines).rstrip() + "\n"


def _latin1(text: str) -> str:
    return str(text).encode("latin-1", "replace").decode("latin-1")


def render_docx(report: Mapping[str, Any], output_path: str | Path) -> Path:
    """Render a report to DOCX via python-docx (optional dependency)."""
    if not _HAS_DOCX:
        raise st.UnsupportedFormatError("python-docx is not installed")
    doc = _docx.Document()
    for kind, text in _iter_blocks(report):
        if kind == "h1":
            doc.add_heading(text, level=1)
        elif kind == "h2":
            doc.add_heading(text, level=2)
        elif kind == "h3":
            doc.add_heading(text, level=3)
        elif kind == "li":
            doc.add_paragraph(text, style="List Bullet")
        else:
            if text:
                doc.add_paragraph(text)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def render_pdf(report: Mapping[str, Any], output_path: str | Path) -> Path:
    """Render a report to PDF via fpdf (optional dependency)."""
    if not _HAS_FPDF:
        raise st.UnsupportedFormatError("fpdf is not installed")
    pdf = _FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    for kind, text in _iter_blocks(report):
        if not text:
            pdf.ln(2)
            continue
        if kind == "h1":
            pdf.set_font("helvetica", "B", 16)
            pdf.multi_cell(0, 9, _latin1(text), new_x="LMARGIN", new_y="NEXT")
        elif kind == "h2":
            pdf.ln(3)
            pdf.set_font("helvetica", "B", 13)
            pdf.multi_cell(0, 7, _latin1(text), new_x="LMARGIN", new_y="NEXT")
        elif kind == "h3":
            pdf.set_font("helvetica", "B", 11)
            pdf.multi_cell(0, 6, _latin1(text), new_x="LMARGIN", new_y="NEXT")
        elif kind == "li":
            pdf.set_font("helvetica", "", 10)
            pdf.multi_cell(0, 5, _latin1(f"- {text}"), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("helvetica", "", 10)
            pdf.multi_cell(0, 5, _latin1(text), new_x="LMARGIN", new_y="NEXT")
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


__all__ = [
    "ReportService",
    "render_markdown",
    "render_docx",
    "render_pdf",
    "REPORT_SCHEMA",
    "DEFAULT_FORMATS",
]
