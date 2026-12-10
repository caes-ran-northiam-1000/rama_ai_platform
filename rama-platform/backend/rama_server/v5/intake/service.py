"""V5 source-intake service — the five DISTINCT lifecycle actions.

Blueprint mapping (RAMA_V5_PHASE_2 §2.1, §6.4):

- ``browse``   — transient reachability/metadata probe. Persists NOTHING.
- ``inspect``  — transient extraction for the current interaction. Returns
                 text + honest extraction status; persists NOTHING.
- ``capture``  — versioned snapshot: bytes + provenance (origin,
                 fetched_at, content_hash, method) under data_root/intake/.
- ``import_``  — retain the captured payload in the knowledge pipeline as a
                 ``documents`` row (explicit collection + scope). Does NOT
                 parse/chunk/embed — that is ``index``'s job.
- ``index``    — run the existing ingest pipeline (parse → chunk → embed →
                 add_chunks) so the document becomes retrievable.

Reused infrastructure (REUSE FIRST):
- ``knowledge.connectors``: URL validation, ``_probe_url`` fallback is NOT
  used for url sources anymore, ``_resolve_folder_path`` (allowed-root
  confinement), filename/extension helpers via ``.safe_fetch``.
- ``.safe_fetch``: V5 intake URL fetches route through the OWIS hardened
  fetch path (``v4.owis.fetch``/``safe_url`` — connect-time DNS+IP
  validation and pinning, per-hop redirect revalidation, byte/time caps).
  The legacy ``connectors.fetch_url_content`` urllib path (check-then-fetch
  TOCTOU, auto-redirects) is no longer used for intake; there is NO silent
  fallback — an unavailable/failed hardened fetch surfaces an honest
  blocked/failed status.
- ``rag.ingest.ingest_path`` + ``rag.index.KnowledgeIndex.create_document``
  for import/index — no parallel ingest path is invented.

Honesty rules: extraction states are explicit (``complete``/``partial``/
``text-only``/``failed``/``unsupported``); a failed parse is never reported
as a complete extraction; ``api`` sources register but content ops return an
explicit ``unsupported`` error rather than a fabricated result.
"""
from __future__ import annotations

import hashlib
import contextlib
import json
import ipaddress
import logging
import shutil
import socket
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ...knowledge import connectors
from ...rag.index import KnowledgeIndex
from ...rag.parsers import ParseError, parse_file
from ...settings import Settings
from .. import events as v5_events
from ...data_paths import layout_path, store_path
from ..parse import ProvenanceStore, try_normalize_file
from . import safe_fetch
from .store import IntakeStore, _utcnow

log = logging.getLogger("rama.v5.intake")

KINDS = ("url", "local_doc", "api")
VISIBILITIES = ("private",)  # Prompt-08 scope: no workspace/shared ACL yet
#: transient inspect payload cap — inspection is for the current interaction,
#: not bulk export.
INSPECT_MAX_CHARS = 200_000


def _parse_metadata(kind: str, sections: list[dict[str, Any]]) -> dict[str, Any]:
    """Small, safe extraction summary shown in inspect/content responses."""
    fields: list[str] = []
    for section in sections:
        for field in (section.get("record_fields", [])
                      if isinstance(section.get("record_fields"), list) else []):
            value = str(field)
            if value not in fields:
                fields.append(value)
    page_numbers = [s.get("page") for s in sections if isinstance(s.get("page"), int)]
    document_meta = next((s.get("document_meta") for s in sections
                          if isinstance(s.get("document_meta"), dict)), {})
    return {
        "parser_kind": kind,
        "section_count": len(sections),
        "page_count": (document_meta.get("page_count")
                       if isinstance(document_meta.get("page_count"), int)
                       else max(page_numbers) if page_numbers else None),
        "record_count": sum(bool(s.get("record")) for s in sections),
        "fields": fields[:200],
        "document": {str(k): str(v)[:500] for k, v in document_meta.items()
                     if k in {"title", "author", "subject", "creator", "page_count"}},
    }
SNAPSHOT_SUBDIR = "intake/snapshots"


class IntakeError(Exception):
    """Actionable intake failure — ``status_code`` maps to HTTP upstream."""

    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _assert_public_url(url: str) -> None:
    """Best-effort SSRF guard used at REGISTRATION time only: reject URLs
    whose hostname resolves ONLY to non-public addresses (loopback/
    private/link-local/reserved). It is an early UX check, NOT the security
    boundary — the actual fetch goes through ``safe_fetch`` (OWIS), which
    re-validates statically and re-resolves+pins IPs at connect time on
    every redirect hop, closing the check-then-fetch TOCTOU this helper
    cannot defend against (DNS rebinding, redirect-to-private).
    """
    host = (urlparse(url).hostname or "").strip("[]")
    if not host:
        raise IntakeError("URL has no host.", 422)
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return  # unresolvable — let the fetch surface the real error
    addrs = {info[4][0] for info in infos}
    for raw in addrs:
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if not ip.is_global:
            raise IntakeError(
                "URL resolves to a non-public address; intake fetches are "
                "restricted to public hosts.", 422)


def _validate_url_or_422(url: str) -> str:
    try:
        return connectors._validate_url(url)  # noqa: SLF001 - reuse
    except connectors.ConnectorError as exc:
        raise IntakeError(str(exc), 422) from None


def _fetchable(rec: dict[str, Any]) -> bool:
    """Sources whose content ops may fetch bytes: ``url`` always; ``api``
    only when its origin descriptor is a plain http(s) endpoint (JSON or
    otherwise — the snapshot stores whatever bytes come back and parsing
    reports honest status). Non-http api URIs stay unsupported."""
    if rec.get("kind") == "url":
        return True
    return (rec.get("kind") == "api"
            and str(rec.get("uri") or "").startswith(("http://", "https://")))


def _fetch_public(res: "safe_fetch.SafeFetchResult") -> dict[str, Any]:
    """Client-facing fetch provenance — URLs/chain/status only, never
    filesystem details."""
    return {"fetch_status": res.status,
            "final_url": res.final_url or None,
            "redirect_chain": list(res.redirect_chain or []),
            "status_code": res.status_code,
            "mime": res.mime}


class SourceIntakeService:
    """Owns the intake registry + snapshot area for one data_root."""

    def __init__(self, settings: Settings,
                 fetch_policy: Any | None = None):
        self.settings = settings
        self.store = IntakeStore(settings.data_root)
        self.snap_root = layout_path(
            settings.data_root, "platform/intake", "intake") / "snapshots"
        self._prov_store: ProvenanceStore | None = None
        #: Optional OWIS FetchPolicy override (tests tighten byte/port
        #: limits); ``None`` → ``safe_fetch.default_policy()``.
        self._fetch_policy = fetch_policy

    def _provenance_store(self) -> ProvenanceStore:
        """Lazily-opened V5 parse-provenance sidecar (v5_parse.sqlite3)."""
        if self._prov_store is None:
            self._prov_store = ProvenanceStore(
                store_path(self.settings.data_root, "v5", "v5_parse.sqlite3"))
        return self._prov_store

    # ------------------------------------------------------------- events
    def _emit(self, principal: Any, event_type: str, source_id: str,
              payload: dict[str, Any] | None = None,
              rec: dict[str, Any] | None = None) -> None:
        """Best-effort ``v5.*`` domain event into ``v5_intake.sqlite3``.

        The ``v5_*.sqlite3`` glob in ``v5.activity`` picks this store up;
        ``v4_domain_events`` is created on first emit by the EventStore.
        Never raises — observability must not break intake.
        """
        uid = self._uid(principal)
        actor = v5_events.user_actor(
            uid, is_admin=bool(getattr(principal, "is_admin", False)))
        scope = {"visibility": (rec or {}).get("visibility")}
        v5_events.emit_event(
            self.store.path,
            event_type=event_type,
            object_type="v5_intake_source",
            object_id=source_id,
            actor=actor,
            payload=payload or {},
            scope=scope,
            correlation_id=source_id,
        )

    # ------------------------------------------------------------------ authz
    @staticmethod
    def _uid(principal: Any) -> str:
        return str(getattr(principal, "user_id", "") or "")

    def _record_or_404(self, source_id: str) -> dict[str, Any]:
        rec = self.store.get_source(source_id)
        if rec is None:
            raise IntakeError("Source not found.", 404)
        return rec

    def _authorize(self, rec: dict[str, Any], principal: Any,
                   write: bool = False) -> None:
        """Owner-scoped authz only. Prompt-08 contract is private-only:
        legacy ``shared`` records get NO cross-user reads (no workspace
        ACL exists). Writes were always owner-only; admins are NOT
        implicitly granted."""
        if rec.get("owner_id") == self._uid(principal):
            return
        # 404, not 403 — never reveal another user's source exists.
        raise IntakeError("Source not found.", 404)

    # ------------------------------------------------------------- register
    def register(self, *, kind: str, uri: str, name: str | None,
                 visibility: str, principal: Any,
                 origin_meta: dict[str, Any] | None = None) -> dict[str, Any]:
        kind = (kind or "").strip()
        if kind not in KINDS:
            raise IntakeError(f"Unknown source kind '{kind}'.")
        visibility = (visibility or "private").strip()
        if visibility not in VISIBILITIES:
            raise IntakeError(f"Unknown visibility '{visibility}'.", 422)
        uri = (uri or "").strip()
        if not uri:
            raise IntakeError("uri is required.")

        normalized_uri = uri
        resolved_path: Path | None = None
        if kind == "url":
            normalized_uri = _validate_url_or_422(uri)
            _assert_public_url(normalized_uri)
        elif kind == "local_doc":
            resolved_path = self._resolve_local(uri)
            normalized_uri = str(resolved_path)
            if not resolved_path.is_file():
                raise IntakeError("local_doc source must be an existing file.", 422)
        # kind == "api": uri is an opaque origin descriptor; no fetch contract
        # is implied. Content ops report 'unsupported' honestly.

        uid = self._uid(principal)
        now = _utcnow()
        default_name = name or (
            resolved_path.name if resolved_path else
            Path(urlparse(normalized_uri).path).name or normalized_uri[:80])
        record = {
            "source_id": self.store.new_id("src"),
            "kind": kind,
            "uri": normalized_uri[:1024],
            "name": (default_name or "source")[:255],
            "owner_id": uid,
            "visibility": visibility,
            "status": "proposed",
            "version": 0,
            "origin_meta": json.dumps(origin_meta or {}),
            "content_hash": None,
            "fetched_at": None,
            "snapshot_count": 0,
            "collection_id": None,
            "document_id": None,
            "last_error": None,
            "created_at": now,
            "created_by": uid,
            "updated_at": now,
        }
        saved = self.store.insert_source(record)
        self._emit(principal, "v5.intake_source.created",
                   record["source_id"],
                   {"kind": kind, "visibility": visibility,
                    "name": record["name"]},
                   rec=saved)
        return self._public(saved)

    def _resolve_local(self, raw: str) -> Path:
        """Resolve a local_doc path inside the connector allowed roots
        (data_root + knowledge_paths). Reuses connectors' confinement."""
        try:
            return connectors._resolve_folder_path(raw, self.settings)  # noqa: SLF001
        except connectors.ConnectorError as exc:
            raise IntakeError(str(exc), 422) from None

    def _url_fetch_or_error(self, url: str,
                            dest_dir: Path) -> "safe_fetch.SafeFetchResult":
        """Fetch ``url`` through the OWIS-hardened path (``safe_fetch``).

        Only a complete ``fetched`` result yields snapshot bytes. Every
        other outcome is surfaced honestly: ``blocked`` → 422 (SSRF policy
        denial, same class as the old ``_assert_public_url`` rejection),
        ``failed``/``partial``/``metadata_only``/fetcher-unavailable → 502.
        There is NO fallback to ``connectors.fetch_url_content``.
        """
        try:
            res = safe_fetch.fetch_url_to_file(
                url, dest_dir, policy=self._fetch_policy)
        except Exception as exc:  # noqa: BLE001 - adapter must not raise,
            # but if it ever does the honest answer is still an error.
            raise IntakeError(f"URL fetch failed: {exc}", 502) from None
        if res.status == "fetched" and res.path is not None:
            return res
        detail = res.error or f"fetch status '{res.status}'"
        if res.status == "blocked":
            raise IntakeError(f"URL blocked by fetch policy: {detail}", 422)
        raise IntakeError(
            f"URL fetch failed ({res.status}): {detail}", 502)

    @staticmethod
    def _phase(rec: dict[str, Any]) -> str:
        """Derived lifecycle phase — single source for the registered →
        captured → imported → indexed progression the UI renders."""
        status = rec.get("status")
        if status == "archived":
            return "archived"
        if status == "failed":
            return "failed"
        if rec.get("document_id"):
            return ("indexed" if status in ("indexed", "ready")
                    else "imported")
        if (rec.get("snapshot_count") or 0) > 0 or status == "captured":
            return "captured"
        return "registered"

    @staticmethod
    def _public(rec: dict[str, Any]) -> dict[str, Any]:
        """Client-facing source record: internal filesystem paths are
        backend storage detail and must never leave the process. local_doc
        URIs are replaced with a safe ``local://<filename>`` form; URL/api
        URIs are already client-safe."""
        out = dict(rec)
        if out.get("kind") == "local_doc":
            uri = str(out.get("uri") or "")
            if "/" in uri or "\\" in uri:
                out["uri"] = f"local://{Path(uri).name}"
        out["phase"] = SourceIntakeService._phase(out)
        return out

    # ----------------------------------------------------------------- reads
    def get(self, source_id: str, principal: Any) -> dict[str, Any]:
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        return self._public(rec)

    def list(self, principal: Any, q: str | None = None,
             include_archived: bool = False) -> list[dict[str, Any]]:
        uid = self._uid(principal)
        rows = [self._public(r) for r in self.store.list_sources(
            owner_id=uid or None, include_shared=False)]
        if not include_archived:
            rows = [r for r in rows if r.get("status") != "archived"]
        needle = (q or "").strip().lower()
        if not needle:
            return rows
        return [r for r in rows
                if needle in str(r.get("name") or "").lower()
                or needle in str(r.get("uri") or "").lower()]

    def rename(self, source_id: str, principal: Any,
               name: str) -> dict[str, Any]:
        """Owner-scoped display-name update — the URI/kind/lifecycle are
        immutable after registration."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        clean = (name or "").strip()[:255]
        if not clean:
            raise IntakeError("name must not be empty.", 422)
        updated = self.store.update_source(source_id, name=clean)
        self._emit(principal, "v5.intake_source.updated", source_id,
                   {"name": clean}, rec=updated)
        return self._public(updated) if updated else self._public(rec)

    _RESTORABLE = {"proposed", "received", "captured", "imported",
                   "indexed", "failed"}

    def set_archived(self, source_id: str, principal: Any,
                     archived: bool) -> dict[str, Any]:
        """Soft-hide/show a source. Archived sources keep snapshots and
        their imported document — only hard delete removes data. The
        pre-archive status is preserved in ``origin_meta`` so unarchive
        restores the real lifecycle state, not a guess."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        meta = dict(rec.get("origin_meta") or {})
        if archived:
            meta["_archived_from"] = rec.get("status")
            updated = self.store.update_source(
                source_id, status="archived",
                origin_meta=json.dumps(meta))
        else:
            prev = meta.pop("_archived_from", None)
            restored = (prev if prev in self._RESTORABLE else
                        "imported" if rec.get("document_id") else
                        "captured" if (rec.get("snapshot_count") or 0) > 0
                        else "proposed")
            updated = self.store.update_source(
                source_id, status=restored,
                origin_meta=json.dumps(meta))
        self._emit(principal,
                   "v5.intake_source.archived" if archived
                   else "v5.intake_source.unarchived",
                   source_id, {}, rec=updated)
        return self._public(updated) if updated else self._public(rec)

    @staticmethod
    def _public_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
        """Snapshot records can carry meta.source_path / provenance with
        absolute filesystem paths — redact before client serialization."""
        out = dict(snap)
        meta = dict(out.get("meta") or {})
        if "source_path" in meta:
            meta["source_path"] = f"local://{Path(str(meta['source_path'])).name}"
        out["meta"] = meta
        return out

    def snapshots(self, source_id: str, principal: Any) -> list[dict[str, Any]]:
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        return [self._public_snapshot(s)
                for s in self.store.list_snapshots(source_id)]

    def delete_source(self, source_id: str, principal: Any,
                      index: KnowledgeIndex) -> dict[str, Any]:
        """Delete an owned source, its imported private document and snapshots."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        document_id = rec.get("document_id")
        if document_id:
            doc = index.get_document(str(document_id))
            collection = index.get_collection(str(rec.get("collection_id") or ""))
            owned_collection = bool(collection and (
                collection.get("owner_id") == self._uid(principal)
                or (collection.get("owner_id") is None
                    and getattr(principal, "is_admin", False))))
            if doc is not None and (
                    doc.get("created_by") != self._uid(principal)
                    or doc.get("collection_id") != rec.get("collection_id")
                    or not owned_collection):
                raise IntakeError("Linked document is outside this source's owner scope.", 409)
            if doc is not None:
                index.delete_document(str(document_id))

        original_upload: Path | None = None
        if rec.get("kind") == "local_doc":
            with contextlib.suppress(IntakeError, OSError):
                candidate = self._resolve_local(str(rec.get("uri") or ""))
                upload_root = (self.settings.data_root / "uploads").resolve()
                if candidate.resolve().is_relative_to(upload_root):
                    original_upload = candidate

        deleted, snapshots = self.store.delete_source(source_id)
        if deleted is None:
            raise IntakeError("Source not found.", 404)
        for snap in snapshots:
            candidate = (self.settings.data_root / str(snap.get("rel_path") or "")).resolve()
            if candidate.is_relative_to(self.snap_root.resolve()) and candidate.is_file():
                candidate.unlink(missing_ok=True)
        source_snap_dir = (self.snap_root / source_id).resolve()
        if source_snap_dir.is_relative_to(self.snap_root.resolve()):
            shutil.rmtree(source_snap_dir, ignore_errors=True)
        if original_upload is not None:
            original_upload.unlink(missing_ok=True)
        self._emit(principal, "v5.intake_source.deleted", source_id,
                   {"document_id": document_id,
                    "snapshots_deleted": len(snapshots)}, rec=deleted)
        return {"deleted": source_id, "document_id": document_id,
                "snapshots_deleted": len(snapshots)}

    # --------------------------------------------------------------- browse
    def browse(self, source_id: str, principal: Any) -> dict[str, Any]:
        """TRANSIENT probe — returns reachability/metadata, persists nothing."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        kind = rec["kind"]
        if _fetchable(rec):
            url = _validate_url_or_422(rec["uri"])
            probe = safe_fetch.probe_url(url, policy=self._fetch_policy)
            if probe.status == "blocked":
                raise IntakeError(
                    f"URL blocked by fetch policy: {probe.error or 'denied'}",
                    422)
            ok = (probe.status_code is not None
                  and 200 <= probe.status_code < 400)
            detail = probe.error or (
                f"HTTP {probe.status_code}" if probe.status_code is not None
                else f"fetch {probe.status}")
            return {"action": "browse", "source_id": source_id, "kind": kind,
                    "transient": True, "ok": ok, "detail": detail,
                    "fetch": _fetch_public(probe)}
        if kind == "local_doc":
            path = self._resolve_local(rec["uri"])
            if not path.exists():
                return {"action": "browse", "source_id": source_id, "kind": kind,
                        "transient": True, "ok": False,
                        "detail": "Path does not exist."}
            st = path.stat()
            return {"action": "browse", "source_id": source_id, "kind": kind,
                    "transient": True, "ok": True,
                    "detail": f"File readable ({st.st_size} bytes).",
                    "metadata": {"size": st.st_size, "name": path.name}}
        return {"action": "browse", "source_id": source_id, "kind": kind,
                "transient": True, "ok": False, "status": "unsupported",
                "detail": "api sources have no browse probe; register a URL "
                          "source for fetchable endpoints."}

    # -------------------------------------------------------------- inspect
    def inspect(self, source_id: str, principal: Any) -> dict[str, Any]:
        """TRANSIENT extraction for the current interaction — persists
        nothing. Extraction status is reported honestly (never 'complete'
        when the parser failed or truncated)."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        kind = rec["kind"]
        if kind == "api" and not _fetchable(rec):
            raise IntakeError(
                "inspect is unsupported for api sources without an "
                "http(s) endpoint (no fetch contract).", 422)

        tmp_dir: Path | None = None
        fetch_info: dict[str, Any] | None = None
        try:
            if _fetchable(rec):
                url = _validate_url_or_422(rec["uri"])
                self.settings.data_root.mkdir(parents=True, exist_ok=True)
                tmp_dir = Path(tempfile.mkdtemp(
                    prefix="intake-inspect-", dir=self.settings.data_root))
                fetched = self._url_fetch_or_error(url, tmp_dir)
                path = Path(fetched.path)
                filename = fetched.filename or path.name
                fetch_info = {"requested_url": url,
                              **_fetch_public(fetched)}
            else:
                path = self._resolve_local(rec["uri"])
                filename = path.name

            try:
                parsed_kind, sections = parse_file(path, filename)
            except ParseError as exc:
                return {"action": "inspect", "source_id": source_id,
                        "kind": kind, "transient": True,
                        "status": "failed", "error": str(exc)[:500],
                        "warnings": ["extraction failed — content not retained"]}
            except Exception as exc:  # noqa: BLE001 - honest failure state
                log.warning("inspect parse crashed for %s: %s", source_id, exc)
                return {"action": "inspect", "source_id": source_id,
                        "kind": kind, "transient": True,
                        "status": "failed", "error": type(exc).__name__,
                        "warnings": ["extraction failed — content not retained"]}

            texts = [str(s.get("text") or "").strip() for s in sections]
            texts = [t for t in texts if t]
            full = "\n\n".join(texts)
            truncated = len(full) > INSPECT_MAX_CHARS
            status = "complete" if texts else "metadata-only"
            out = {
                "action": "inspect", "source_id": source_id, "kind": kind,
                "transient": True, "status": status,
                "sections": len(sections), "text_blocks": len(texts),
                "extraction": _parse_metadata(parsed_kind, sections),
                "chars": len(full), "truncated": truncated,
                "text": full[:INSPECT_MAX_CHARS],
                "warnings": (["output truncated at inspect cap"] if truncated
                             else []),
            }
            if fetch_info is not None:
                out["fetch"] = fetch_info
            return out
        finally:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    # ------------------------------------------------------------ content

    #: Bounded full-text read for agent/tool callers — smaller than the
    #: transient inspect cap because output feeds agent evidence blocks.
    SOURCE_CONTENT_MAX_CHARS = 30_000

    def content(self, source_id: str, principal: Any,
                max_chars: int | None = None,
                snapshot_id: str | None = None) -> dict[str, Any]:
        """Extracted text from the CAPTURED snapshot — never a refetch.

        Unlike :meth:`inspect` (transient live fetch for url/local_doc),
        this reads the versioned snapshot bytes persisted by
        :meth:`capture`, so the returned text is stable evidence tied to
        ``version``/``content_hash``/``fetched_at`` provenance. No
        snapshot → honest ``capture_required`` state; ``api`` sources →
        honest unsupported; parse failure → honest ``failed``, never
        represented as successful extraction.
        """
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        cap = self.SOURCE_CONTENT_MAX_CHARS if max_chars is None else int(max_chars)
        base = {"action": "content", "source_id": source_id,
                "kind": rec["kind"]}
        if rec["kind"] == "api" and not _fetchable(rec):
            return {**base, "status": "unsupported",
                    "error": "api sources have no captured content contract"}
        if snapshot_id:
            snap = self.store.get_snapshot(snapshot_id)
            if snap is None or snap.get("source_id") != source_id:
                raise IntakeError("Snapshot not found.", 404)
        else:
            snap = self.store.latest_snapshot(source_id)
        if snap is None:
            return {**base, "status": "capture_required",
                    "error": "no captured snapshot — capture required "
                             "before content retrieval"}
        path = self.settings.data_root / str(snap.get("rel_path") or "")
        if not path.is_file():
            raise IntakeError("snapshot payload missing on disk.", 409)
        provenance = {
            "snapshot_id": snap.get("snapshot_id"),
            "snapshot_version": snap.get("version"),
            "content_hash": snap.get("content_hash"),
            "fetched_at": snap.get("fetched_at"),
            "bytes": snap.get("bytes"),
        }
        try:
            parsed_kind, sections = parse_file(path, path.name)
        except ParseError as exc:
            return {**base, "status": "failed",
                    "error": str(exc)[:500],
                    "warnings": ["extraction failed — snapshot retained"],
                    "snapshot": provenance}
        except Exception as exc:  # noqa: BLE001 - honest failure state
            log.warning("content parse crashed for %s: %s", source_id, exc)
            return {**base, "status": "failed",
                    "error": type(exc).__name__,
                    "warnings": ["extraction failed — snapshot retained"],
                    "snapshot": provenance}
        texts = [str(s.get("text") or "").strip() for s in sections]
        texts = [t for t in texts if t]
        full = "\n\n".join(texts)
        if not texts:
            return {**base, "status": "metadata-only",
                    "sections": len(sections), "chars": 0,
                    "truncated": False, "text": "",
                    "warnings": ["snapshot parsed but yielded no text"],
                    "snapshot": provenance}
        truncated = len(full) > cap
        return {**base,
                "status": "complete" if not truncated else "truncated",
                "sections": len(sections), "text_blocks": len(texts),
                "extraction": _parse_metadata(parsed_kind, sections),
                "chars": len(full), "truncated": truncated,
                "text": full[:cap],
                "warnings": (["output truncated at content cap"]
                             if truncated else []),
                "snapshot": provenance}

    # -------------------------------------------------------------- capture
    def capture(self, source_id: str, principal: Any) -> dict[str, Any]:
        """Versioned snapshot — bytes + provenance persisted under
        ``data_root/intake/snapshots/<source_id>/``. Does NOT import or
        index; those are separate gated actions."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        kind = rec["kind"]
        if kind == "api" and not _fetchable(rec):
            raise IntakeError(
                "capture is unsupported for api sources without an "
                "http(s) endpoint (no fetch contract).", 422)

        version = int(rec.get("version") or 0) + 1
        snap_dir = self.snap_root / source_id
        snap_dir.mkdir(parents=True, exist_ok=True)
        fetched_at = _utcnow()

        fetch_meta: dict[str, Any] = {}
        if _fetchable(rec):
            url = _validate_url_or_422(rec["uri"])
            fetched = self._url_fetch_or_error(url, snap_dir)
            path = Path(fetched.path)
            method, content_type = "http_get", fetched.content_type or fetched.mime
            # Persist the full fetch provenance contract: what was asked
            # for, where it landed after redirects, and the OWIS fetch
            # status — exposed via snapshot meta below.
            meta = {"http": True, "filename": fetched.filename,
                    "requested_url": url,
                    "final_url": fetched.final_url or url,
                    "redirect_chain": list(fetched.redirect_chain or []),
                    "fetch_status": fetched.status,
                    "fetch_via": "owis.safe_fetch",
                    "status_code": fetched.status_code,
                    "mime": fetched.mime}
            fetch_meta = _fetch_public(fetched)
            result = {"sha256": fetched.sha256, "size": fetched.size}
        else:
            src_path = self._resolve_local(rec["uri"])
            if not src_path.is_file():
                raise IntakeError("local_doc source file no longer exists.",
                                  409)
            digest = _sha256_file(src_path)
            size = src_path.stat().st_size
            dest = snap_dir / f"{digest[:16]}_{src_path.name}"
            if not dest.exists():
                shutil.copy2(src_path, dest)
            path = dest
            method, content_type = "file_copy", None
            meta = {"source_path": str(src_path)}
            result = {"sha256": digest, "size": size}

        # RG-D.2 B4: Markdown sources capture their relative image
        # dependencies INTO the snapshot area so later parsing/extraction
        # reads immutable captured bytes, not mutable upload-dir files.
        deps_manifest: list[dict] = []
        if method == "file_copy" and path.suffix.lower() in (".md", ".markdown"):
            # resolve deps against the ORIGINAL source dir (src_path),
            # not the snapshot copy's directory — path.parent is snap_dir.
            deps_manifest = self._capture_md_deps(src_path.parent,
                                                  path, snap_dir)
            if deps_manifest:
                meta = {**meta, "deps": deps_manifest}

        rel_path = path.relative_to(self.settings.data_root).as_posix()
        content_hash = result.get("sha256") or _sha256_file(path)
        snap = self.store.insert_snapshot({
            "snapshot_id": self.store.new_id("snap"),
            "source_id": source_id,
            "version": version,
            "content_hash": content_hash,
            "bytes": int(result.get("size") or path.stat().st_size),
            "rel_path": rel_path,
            "method": method,
            "content_type": content_type,
            "fetched_at": fetched_at,
            "meta": meta,
        })
        updated = self.store.update_source(
            source_id, status="captured", version=version,
            content_hash=content_hash, fetched_at=fetched_at,
            snapshot_count=int(rec.get("snapshot_count") or 0) + 1,
            last_error=None)
        provenance = {"origin": (self._public(rec))["uri"],
                      "fetched_at": fetched_at,
                      "content_hash": content_hash,
                      "method": method, "version": version}
        if fetch_meta:
            provenance["fetch"] = fetch_meta
        self._emit(principal, "v5.intake_source.captured", source_id,
                   {"version": version, "content_hash": content_hash,
                    "bytes": snap.get("bytes")}, rec=updated)
        return {"action": "capture", "source": self._public(updated),
                "snapshot": self._public_snapshot(snap),
                "provenance": provenance}

    # --------------------------------------------------------------- import
    def _capture_md_deps(self, src_dir: Path, md_path: Path,
                         snap_dir: Path) -> list[dict]:
        """Copy Markdown ![]() relative deps into ``<snapshot>.deps/``
        preserving relative paths. Bounded (24 deps / 32 MiB); traversal
        and escapes rejected; external URLs never fetched. Idempotent —
        existing dep files are reused."""
        import re as _re
        try:
            text = md_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        deps_root = snap_dir / f"{md_path.stem}.deps"
        MAX_DEPS_BYTES = 32 * 1024 * 1024
        out: list[dict] = []
        total = 0
        seen: set[str] = set()
        for m in _re.finditer(r"!\[[^\]]*\]\(([^)\s]+)", text):
            ref = m.group(1).split("#")[0]
            if not ref or ref.startswith(("http://", "https://",
                                          "data:")) or ref in seen:
                continue
            seen.add(ref)
            if len(out) >= 24:
                out.append({"ref": ref, "warning": "dependency limit reached"})
                continue
            try:
                target = (src_dir / ref).resolve()
                inside = src_dir.resolve() in target.parents \
                    or target.parent == src_dir.resolve()
                if not inside or not target.is_file():
                    out.append({"ref": ref,
                                "warning": "missing or outside boundary"})
                    continue
                # strict byte bound: check ACTUAL size before copying —
                # a single dep or the running total may never exceed it.
                size = target.stat().st_size
                if size > MAX_DEPS_BYTES or total + size > MAX_DEPS_BYTES:
                    out.append({"ref": ref,
                                "warning": "dependency exceeds byte limit"})
                    continue
                rel = target.relative_to(src_dir.resolve()).as_posix()
                dest = deps_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists():
                    shutil.copy2(target, dest)
                total += size
                out.append({"ref": ref, "rel_path": rel,
                            "sha256": _sha256_file(dest),
                            "bytes": size})
            except (OSError, ValueError):
                out.append({"ref": ref, "warning": "capture failed"})
        return out

    def snapshot_path(self, rec: dict[str, Any]) -> Path:
        snap = self.store.latest_snapshot(rec["source_id"])
        if snap is None:
            raise IntakeError("capture required before import.", 409)
        path = self.settings.data_root / snap["rel_path"]
        if not path.is_file():
            raise IntakeError("snapshot payload missing on disk.", 409)
        return path

    def import_source(self, source_id: str, principal: Any,
                      collection_id: str, index: KnowledgeIndex) -> dict[str, Any]:
        """Retain the captured payload as a knowledge ``documents`` row.

        Creates the document record ONLY — parsing/chunking/embedding is the
        separate ``index`` action. Collection write authz mirrors
        ``routers/knowledge._collection_for``."""
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        uid = self._uid(principal)

        col = index.get_collection(collection_id)
        if col is None:
            raise IntakeError("Collection not found.", 404)
        if col.get("owner_id") is None:
            if not getattr(principal, "is_admin", False):
                raise IntakeError(
                    "Only administrators can import into global collections.",
                    403)
        elif col.get("owner_id") != uid:
            raise IntakeError("Collection not found.", 404)

        path = self.snapshot_path(rec)
        snap = self.store.latest_snapshot(source_id)
        assert snap is not None  # snapshot_path guarantees
        suffix = path.suffix.lstrip(".") or "bin"
        # Document-row metadata carries the intake lineage: which registered
        # source + which snapshot version produced this document.
        doc_meta = {
            "v5_intake": True,
            "v5_source_id": source_id,
            "v5_snapshot_id": snap.get("snapshot_id"),
            "v5_snapshot_version": snap.get("version"),
        }
        try:
            doc = index.create_document(
                collection_id, rec["name"], suffix, snap["content_hash"],
                snap["bytes"], uid or None, meta=doc_meta)
        except ValueError as exc:
            raise IntakeError(str(exc), 409) from None

        updated = self.store.update_source(
            source_id, status="imported", collection_id=collection_id,
            document_id=doc["document_id"], last_error=None)
        self._emit(principal, "v5.intake_source.imported", source_id,
                   {"document_id": doc["document_id"],
                    "collection_id": collection_id}, rec=updated)
        return {"action": "import", "source": self._public(updated),
                "document_id": doc["document_id"],
                "collection_id": collection_id,
                "document_status": doc["status"]}

    # ---------------------------------------------------------------- index
    async def index_source(self, source_id: str, principal: Any,
                           index: KnowledgeIndex, models: Any,
                           embedding_model: str) -> dict[str, Any]:
        """Trigger the existing ingest pipeline (parse → chunk → embed →
        add_chunks) for the imported document. Idempotent: an already-``ready``
        document returns ``already_indexed`` without duplicating chunks."""
        from ...rag.ingest import ingest_path  # deferred: avoids cycle weight
        from ...rag.parsers import is_boilerplate_filename

        rec = self._record_or_404(source_id)
        self._authorize(rec, principal, write=True)
        doc_id = rec.get("document_id")
        if not doc_id:
            raise IntakeError("import required before index.", 409)
        doc = index.get_document(doc_id)
        if doc is None:
            raise IntakeError("Imported document no longer exists.", 409)
        prov_store = self._provenance_store()

        def _normalize(path: Path) -> Any:
            """V5 normalization of the SAME snapshot bytes ingest parses.
            ``try_normalize_file`` never raises — failed/encrypted parses
            still yield an honest ProvenanceRecord (blueprint §7.2)."""
            snap = self.store.latest_snapshot(source_id)
            return try_normalize_file(
                path, path.name, source_id=rec["source_id"],
                document_id=doc_id,
                snapshot_version=(snap or {}).get("version"))

        def _extract_assets(path: Path, kind: str) -> int:
            """RG-D: extract embedded images from the SAME snapshot bytes,
            keyed by document_id. Never raises — asset failure must not
            break indexing."""
            try:
                from ..assets import AssetStore, extract_assets
                store = AssetStore(self.settings.data_root)
                n = 0
                for rec in extract_assets(path, kind):
                    if rec.payload:
                        store.put(rec, rec.payload,
                                  document_key=doc_id,
                                  source_id=source_id)
                        n += 1
                return n
            except Exception:  # noqa: BLE001
                return 0

        if doc.get("status") == "ready":
            # Idempotent re-index. Backfill provenance for documents indexed
            # before this wiring existed; do not re-ingest or duplicate rows.
            if prov_store.get(doc_id) is None:
                normalized = _normalize(self.snapshot_path(rec))
                _extract_assets(self.snapshot_path(rec),
                                normalized.provenance.kind or "")
                prov_store.record(
                    doc_id, normalized.provenance,
                    payload={"normalized": normalized.model_dump(mode="json"),
                             "ingest": {"status": "ready",
                                        "already_indexed": True}})
            return {"action": "index", "source_id": source_id,
                    "document_id": doc_id, "status": "ready",
                    "already_indexed": True, "chunks": doc.get("chunks")}

        path = self.snapshot_path(rec)
        if is_boilerplate_filename(path.name):
            index.set_document_status(doc_id, "archived", "boilerplate filename")
            return {"action": "index", "source_id": source_id,
                    "document_id": doc_id, "status": "skipped",
                    "reason": "boilerplate filename"}
        try:
            # Parser provenance BEFORE ingest: content_hash is the raw snapshot
            # sha256 (same domain as the documents.sha256 column), output_hash is
            # the canonical normalized-block hash — never conflated.
            normalized = _normalize(path)
            _extract_assets(path, normalized.provenance.kind or "")
            # filename must carry the real extension for parser dispatch —
            # rec["name"] is a display name and may lack one.
            result = await ingest_path(
                index, models, embedding_model, doc_id,
                doc["collection_id"], path, path.name, delete_after=False)
        except Exception as exc:  # noqa: BLE001 - surface + re-raise
            self._emit(principal, "v5.intake_source.failed", source_id,
                       {"document_id": doc_id,
                        "error": f"{type(exc).__name__}: {exc}"[:300]},
                       rec=rec)
            raise
        prov_store.record(
            doc_id, normalized.provenance,
            payload={"normalized": normalized.model_dump(mode="json"),
                     "ingest": {k: result.get(k) for k in
                                ("status", "chunks", "chunk_count", "error")
                                if k in result}})
        new_status = "indexed" if result.get("status") == "ready" else "failed"
        updated = self.store.update_source(
            source_id, status=new_status,
            last_error=(None if new_status == "indexed"
                        else str(result.get("error") or "index failed")[:500]))
        self._emit(
            principal,
            "v5.intake_source.indexed" if new_status == "indexed"
            else "v5.intake_source.failed",
            source_id,
            {"document_id": doc_id, "collection_id": doc["collection_id"],
             "ingest_status": result.get("status"),
             "error": (None if new_status == "indexed"
                       else str(result.get("error") or "")[:300])},
            rec=updated)
        return {"action": "index", "source": self._public(updated),
                "document_id": doc_id, "ingest": result}

    def normalized_document(self, source_id: str, principal: Any):
        """RG-G: return the NormalizedDocument for a source's latest
        snapshot — from the persisted ProvenanceStore payload when
        indexing already ran, else on-demand ``try_normalize_file`` over
        the same captured bytes (never raises; honest FAILED status for
        unsupported/corrupt input). Read authz only."""
        from ..parse.models import NormalizedDocument
        rec = self._record_or_404(source_id)
        self._authorize(rec, principal)
        prov_store = self._provenance_store()
        rows = prov_store.get_by_source_id(source_id)
        for row in rows:
            payload = row.get("payload") or {}
            norm = payload.get("normalized")
            if norm:
                return NormalizedDocument.model_validate(norm)
        # No persisted normalization (pre-index or legacy source):
        # normalize the latest snapshot on demand. Deterministic — the
        # same bytes produce the same blocks/hashes.
        path = self.snapshot_path(rec)
        snap = self.store.latest_snapshot(source_id)
        return try_normalize_file(
            path, path.name, source_id=source_id,
            document_id=rec.get("document_id"),
            snapshot_version=(snap or {}).get("version"))

    # ------------------------------------------------- shared singleton -----
    _CACHE: dict[str, "SourceIntakeService"] = {}

    @classmethod
    def shared(cls, settings: Settings) -> "SourceIntakeService":
        key = str(settings.data_root.resolve())
        svc = cls._CACHE.get(key)
        if svc is None:
            svc = cls(settings)
            cls._CACHE[key] = svc
        return svc
