"""V5 WP-15 — knowledge index service: source lifecycle, owner-scoped
listing/status/removal, and a citation-ready retrieval adapter.

Wraps ``rama_server.rag.index.KnowledgeIndex`` (real schema:
``collections.owner_id IS NULL`` = global/shared, visible to every verified
member; non-NULL = personal to that owner). No parallel index, no schema
rewrite — lifecycle states live in the existing TEXT ``status`` columns and
transitions are enforced here as a service-level state machine.

Lifecycle (documents):
    processing → ready | failed          (existing ingest path)
    ready/failed → archived              (restricted, restorable)
    archived → ready                     (restore)
    any non-purged → deleted             (soft-delete marker; excluded from
                                          retrieval + listings)
    deleted/archived/ready/failed → purged  (physical removal via
                                          ``KnowledgeIndex.delete_document``)
    ready/failed/archived → processing   (re-index)

Collections carry ``active | archived | deleted`` (added as an additive
column); ``purged`` = the row is gone. Global collections (owner_id NULL)
are writable only by callers passing ``admin=True`` — the service never
infers admin from user_id.

Consumers: WP-16/17 read ``retrieve_citations`` / ``resolve_citation`` —
read-only, citation-ready records (stable ``cite_id`` = chunk_id, source
locator, text). Nothing here mutates index state except the explicit
transition/remove methods.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from ..rag.index import KnowledgeIndex

log = logging.getLogger("rama.v5.index")

# ---------------------------------------------------------------- lifecycle

#: Canonical V5 source lifecycle states (document ``status`` column values).
DOCUMENT_STATES = ("processing", "ready", "failed", "archived", "deleted", "purged")

#: Allowed document transitions. ``purged`` is terminal (row removed);
#: ``deleted`` may only advance to ``purged``.
DOCUMENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "processing": frozenset({"ready", "failed", "deleted", "purged"}),
    "ready": frozenset({"archived", "deleted", "purged", "processing"}),
    "failed": frozenset({"archived", "deleted", "purged", "processing"}),
    "archived": frozenset({"ready", "deleted", "purged", "processing"}),
    "deleted": frozenset({"purged"}),
    "purged": frozenset(),
}

#: Collection lifecycle — the collections.status column stores these directly.
COLLECTION_STATES = ("active", "archived", "deleted", "purged")
COLLECTION_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"archived", "deleted", "purged"}),
    "archived": frozenset({"active", "deleted", "purged"}),
    "deleted": frozenset({"purged"}),
    "purged": frozenset(),
}

#: Document statuses that are retrievable/citable. Mirrors the
#: ``d.status = 'ready'`` filter in KnowledgeIndex.bm25/vector — kept here so
#: service-level checks don't depend on SQL internals.
RETRIEVABLE_STATES = frozenset({"ready"})

# ------------------------------------------------- citation resolution (P2)

#: Stable cite_id shape: ``KnowledgeIndex.add_chunks`` mints chunk ids as
#: ``f"{document_id}:{ord}"`` where document_id is a 32-char hex uuid.
#: Ephemeral per-turn labels (``K1``…``Kn``) and URNs are NOT resolvable
#: here — they are unsupported references, not missing sources.
CITE_ID_RE = re.compile(r"^[0-9a-f]{32}:\d+$")

#: ``resolution_status`` vocabulary for ``resolve_citation_detail``.
#: ``version_unavailable`` / ``locator_unavailable`` are declared for
#: forward-compat; the index layer cannot currently produce them (documents
#: are unversioned and chunk locators are structural), the router may.
CITATION_RESOLUTION_STATUSES = (
    "resolved", "source_unavailable", "version_unavailable",
    "locator_unavailable", "unsupported_reference",
)


class IndexLifecycleError(ValueError):
    """Illegal lifecycle transition, missing resource, or denied scope.

    404-safe by contract: callers must not distinguish "missing" from
    "exists but not visible" in upstream responses.
    """


def _norm(status: str | None) -> str:
    return (status or "").strip().lower() or "processing"


class V5IndexService:
    """Owner-scoped V5 facade over KnowledgeIndex.

    ``user_id=None`` means an anonymous/system caller: it can only ever see
    global collections and can never mutate anything.
    """

    def __init__(self, index: KnowledgeIndex):
        self.index = index

    # ---------------------------------------------------------- scoping ----

    def _collection_for_document(self, document_id: str) -> tuple[dict, dict] | None:
        doc = self.index.get_document(document_id)
        if doc is None:
            return None
        col = self.index.get_collection(doc["collection_id"])
        if col is None:
            return None  # fail closed — orphan doc is invisible
        return doc, col

    @staticmethod
    def _can_read(col: dict, user_id: str | None) -> bool:
        owner = col.get("owner_id")
        return owner is None or (user_id is not None and owner == user_id)

    @staticmethod
    def _can_manage(col: dict, user_id: str | None, admin: bool) -> bool:
        owner = col.get("owner_id")
        if owner is None:
            return bool(admin)          # global collections: admin-only writes
        return user_id is not None and owner == user_id

    def _check_doc_access(self, document_id: str, user_id: str | None,
                          admin: bool = False, write: bool = False) -> tuple[dict, dict]:
        pair = self._collection_for_document(document_id)
        if pair is None:
            raise IndexLifecycleError("Resource not found.")
        doc, col = pair
        ok = self._can_manage(col, user_id, admin) if write else self._can_read(col, user_id)
        if not ok:
            # 404-safe: denied and missing are indistinguishable upstream.
            raise IndexLifecycleError("Resource not found.")
        return doc, col

    # ------------------------------------------------------- lifecycle -----

    @staticmethod
    def document_state(document: dict) -> str:
        """Normalized V5 lifecycle state for a document row."""
        return _norm(document.get("status"))

    @staticmethod
    def collection_state(collection: dict) -> str:
        status = _norm(collection.get("status")) or "active"
        # collections never use document-only states; anything unexpected
        # fails closed to 'active' only for the additive-default NULL case,
        # otherwise is reported verbatim-ish via the known set.
        return status if status in COLLECTION_STATES else "active"

    def transition_document(self, document_id: str, target: str, *,
                            user_id: str | None = None, admin: bool = False,
                            error: str | None = None) -> dict:
        """Move a document through the V5 lifecycle. Returns the new doc row.

        ``purged`` physically deletes the row (chunks + embeddings cascade);
        ``deleted`` is a soft marker. ``ready`` from ``archived`` restores.
        """
        target = _norm(target)
        if target not in DOCUMENT_STATES:
            raise IndexLifecycleError(f"Unknown lifecycle state: {target!r}")
        doc, _col = self._check_doc_access(document_id, user_id, admin, write=True)
        current = self.document_state(doc)
        if current == "purged" or target not in DOCUMENT_TRANSITIONS.get(current, frozenset()):
            raise IndexLifecycleError(
                f"Illegal transition {current} → {target} for document {document_id}.")

        if target == "purged":
            self.index.delete_document(document_id)
        elif target == "failed":
            self.index.fail_document(document_id, error or "transition to failed")
        elif target == "ready" and current == "archived":
            self.index.set_document_status(document_id, "ready")
        elif target == "processing":
            self.index.set_document_status(document_id, "processing")
        else:  # archived / deleted / ready-from-processing are plain status writes
            self.index.set_document_status(document_id, target)
        updated = self.index.get_document(document_id)
        return updated if updated is not None else {"document_id": document_id,
                                                    "status": "purged"}

    def transition_collection(self, collection_id: str, target: str, *,
                              user_id: str | None = None, admin: bool = False) -> dict:
        """Move a collection through active/archived/deleted(/purged)."""
        target = _norm(target)
        if target not in COLLECTION_STATES:
            raise IndexLifecycleError(f"Unknown collection state: {target!r}")
        col = self.index.get_collection(collection_id)
        if col is None or not self._can_manage(col, user_id, admin):
            raise IndexLifecycleError("Resource not found.")
        current = self.collection_state(col)
        if target not in COLLECTION_TRANSITIONS.get(current, frozenset()):
            raise IndexLifecycleError(
                f"Illegal transition {current} → {target} for collection {collection_id}.")
        if target == "purged":
            self.index.delete_collection(collection_id)
            return {"collection_id": collection_id, "status": "purged"}
        self.index.set_collection_status(collection_id, target)
        return {**self.index.get_collection(collection_id),
                "state": target}

    # --------------------------------------------------- scoped inventory --

    def visible_collections(self, user_id: str | None, *,
                            include_archived: bool = False) -> list[dict]:
        """Collections visible to ``user_id`` with lifecycle state attached."""
        cols = self.index.visible_collections(user_id, include_archived=include_archived)
        return [{**c, "state": self.collection_state(c)} for c in cols]

    def list_documents(self, user_id: str | None, *,
                       collection_id: str | None = None,
                       include_non_ready: bool = False) -> list[dict]:
        """Owner-scoped document listing with V5 lifecycle state.

        Default hides ``deleted``/``purged`` rows and (unless
        ``include_non_ready``) non-ready documents — the same set retrieval
        can legally cite.
        """
        if collection_id is not None:
            col = self.index.get_collection(collection_id)
            if col is None or not self._can_read(col, user_id):
                return []
            cols = [col]
        else:
            cols = self.index.visible_collections(user_id, include_archived=True)
        out: list[dict] = []
        for col in cols:
            for doc in self.index.list_documents(col["collection_id"]):
                state = self.document_state(doc)
                if state in ("deleted", "purged"):
                    continue
                if not include_non_ready and state not in RETRIEVABLE_STATES:
                    continue
                out.append({**doc, "state": state,
                            "collection_owner": col.get("owner_id"),
                            "scope": "global" if col.get("owner_id") is None else "personal"})
        return out

    def indexed_status(self, document_id: str, *,
                       user_id: str | None = None) -> dict | None:
        """Lifecycle + index detail for one document (owner-scoped, read)."""
        pair = self._collection_for_document(document_id)
        if pair is None:
            return None
        doc, col = pair
        if not self._can_read(col, user_id):
            return None  # denied and missing are indistinguishable
        return {"document_id": doc["document_id"], "name": doc.get("name"),
                "state": self.document_state(doc),
                "status": doc.get("status"), "error": doc.get("error"),
                "collection_id": doc["collection_id"],
                "collection_state": self.collection_state(col),
                "scope": "global" if col.get("owner_id") is None else "personal",
                "chunks": doc.get("chunks", 0), "sections": doc.get("sections", 0),
                "retrievable": self.document_state(doc) in RETRIEVABLE_STATES
                and self.collection_state(col) == "active"}

    # ------------------------------------------------------------- remove --

    def remove_document(self, document_id: str, *, user_id: str | None = None,
                        admin: bool = False, mode: str = "soft") -> dict:
        """Remove a document. ``mode='soft'`` → status 'deleted' (restorable
        audit row excluded from retrieval); ``mode='purge'`` → physical
        deletion of row, chunks, FTS entries and embedding vectors."""
        if mode not in ("soft", "purge"):
            raise IndexLifecycleError(f"Unknown remove mode: {mode!r}")
        return self.transition_document(document_id, "purged" if mode == "purge" else "deleted",
                                        user_id=user_id, admin=admin)

    def remove_collection(self, collection_id: str, *, user_id: str | None = None,
                          admin: bool = False, mode: str = "soft") -> dict:
        """Remove a collection. ``soft`` → 'deleted' (hidden everywhere);
        ``purge`` → physical cascade delete."""
        if mode not in ("soft", "purge"):
            raise IndexLifecycleError(f"Unknown remove mode: {mode!r}")
        return self.transition_collection(collection_id,
                                          "purged" if mode == "purge" else "deleted",
                                          user_id=user_id, admin=admin)

    # ------------------------------------------- citation-ready retrieval --

    def retrieval_scope(self, user_id: str | None) -> list[str]:
        """Collection IDs this user may retrieve from: visible AND active.

        Archived/deleted collections are excluded — their documents stay
        stored but are not eligible for retrieval (V5 'restricted').
        """
        return [c["collection_id"] for c in
                self.index.visible_collections(user_id)  # archived hidden by default
                if self.collection_state(c) == "active"]

    def retrieve_citations(self, query: str, user_id: str | None, *,
                           limit: int = 8, candidates: int = 40,
                           query_vecs: list[list[float]] | None = None,
                           embedding_model: str | None = None,
                           collection_ids: list[str] | None = None
                           ) -> tuple[list[dict], dict]:
        """Read-only retrieval → citation-ready records for WP-16/17.

        Reuses ``KnowledgeIndex.hybrid`` (BM25 + optional vector fusion) over
        the caller's active visible collections. Only ``ready`` documents in
        ``active`` collections can appear (enforced in SQL). ``cite_id`` is
        the stable chunk_id — resolvable later via ``resolve_citation``.

        ``collection_ids`` optionally narrows scope; it is ALWAYS intersected
        with ``retrieval_scope`` so a caller can never widen authorization.
        """
        scope = self.retrieval_scope(user_id)
        if collection_ids is not None:
            wanted = {str(c) for c in collection_ids}
            scope = [c for c in scope if c in wanted]
        if not scope:
            return [], {"backend": "none", "selected": 0}
        fused, info = self.index.hybrid([query], scope, query_vecs=query_vecs,
                                        model=embedding_model,
                                        candidates=candidates)
        # hybrid already dedupes via RRF; keep first occurrence per chunk.
        seen: set[str] = set()
        records: list[dict] = []
        for rec in fused:
            cid = rec.get("chunk_id")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            records.append(self._citation_record(rec, cite_ordinal=len(records) + 1))
            if len(records) >= limit:
                break
        return records, {**info, "scope_collections": len(scope),
                         "selected": len(records)}

    @staticmethod
    def _citation_record(rec: dict, *, cite_ordinal: int) -> dict:
        """Normalize a pipeline record into a citation-ready shape.

        ``cite_id`` is stable (chunk_id) — NOT the ephemeral K1..Kn labels
        the answer pipeline assigns per-turn. ``locator`` carries everything
        WP-16/17 need to cite without re-querying: collection, document,
        page, heading, chunk ordinal.
        """
        chunk_id = rec.get("cite_id") or rec.get("chunk_id") or rec.get("record_id") or ""
        return {
            "cite_id": chunk_id,
            "cite_ordinal": cite_ordinal,
            "record_id": rec.get("record_id"),
            "chunk_id": chunk_id,
            "document_id": rec.get("document_id"),
            "document_name": rec.get("document_name"),
            "collection_id": rec.get("collection_id"),
            "page": rec.get("page"),
            "heading": rec.get("heading"),
            "question": rec.get("question") or "",
            "topic": rec.get("topic") or "",
            "source_type": rec.get("source_type") or "knowledge",
            "locator": {
                "collection_id": rec.get("collection_id"),
                "document_id": rec.get("document_id"),
                "page": rec.get("page"),
                "heading": rec.get("heading"),
                "chunk_id": chunk_id,
            },
            "text": rec.get("text") or "",
            "scores": {k: rec[k] for k in ("bm25_score", "vector_score", "rrf_score")
                       if k in rec},
        }

    def resolve_citation(self, cite_id: str, *,
                         user_id: str | None = None) -> dict | None:
        """Resolve a cite_id back to a citation record (read-only).

        Returns None when the chunk is gone, its document is not ``ready``,
        or its collection is not visible/active for ``user_id`` — citation
        resolution never leaks existence or content.
        """
        rec = self.index.get_chunk(cite_id)
        if rec is None:
            return None
        doc, col = self._collection_for_document(rec["document_id"]) or (None, None)
        if doc is None:
            return None
        if self.document_state(doc) not in RETRIEVABLE_STATES:
            return None
        if not self._can_read(col, user_id):
            return None
        if self.collection_state(col) != "active":
            return None
        return self._citation_record(rec, cite_ordinal=0)

    # ------------------------------------------- repeatable resolution ----

    @staticmethod
    def _unresolved(cite_id: str, status: str, *,
                    evidence_id: str | None = None) -> dict:
        """404-safe unresolved ResolvedCitation skeleton.

        Every failure mode returns the SAME shape — callers (and upstream
        clients) cannot distinguish "missing", "deleted", "not-ready" or
        "exists but owned by someone else". Only ``unsupported_reference``
        (malformed cite_id) is distinguishable, because it asserts nothing
        about any stored resource.
        """
        return {
            "citation_id": cite_id or None,
            "resolved": False,
            "resolution_status": status,
            "source_urn": None,
            "source_version": None,
            "content_hash": None,
            "title": None,
            "excerpt": None,
            "locator": None,
            "evidence_id": evidence_id,
            "claim_ids": [],
        }

    def resolve_citation_detail(self, cite_id: str, *,
                                user_id: str | None = None) -> dict:
        """Resolve a stable cite_id → ResolvedCitation (P2-07).

        Same authz contract as ``resolve_citation`` — owner/visibility via
        the document's collection, denied ≡ unavailable, existence never
        leaks — but returns the richer wire shape the citation endpoint
        serves: source URN, content hash, title, excerpt, locator, and the
        ``resolution_status`` vocabulary. ``source_version``/``claim_ids``
        are left empty here; the router enriches them (intake snapshot
        version, claim-ledger links) best-effort.
        """
        cid = str(cite_id or "").strip()
        if not CITE_ID_RE.match(cid):
            return self._unresolved(cid, "unsupported_reference")

        rec = self.index.get_chunk(cid)
        if rec is None:
            # Well-formed id, no chunk: purged document, deleted chunk, or
            # never existed — all "source unavailable" to the caller.
            return self._unresolved(cid, "source_unavailable", evidence_id=cid)

        pair = self._collection_for_document(rec.get("document_id") or "")
        if pair is None:
            return self._unresolved(cid, "source_unavailable", evidence_id=cid)
        doc, col = pair
        if (self.document_state(doc) not in RETRIEVABLE_STATES
                or self.collection_state(col) != "active"
                or not self._can_read(col, user_id)):
            return self._unresolved(cid, "source_unavailable", evidence_id=cid)

        document_id = rec.get("document_id")
        if not document_id:
            # Structural impossibility for a real chunk row — fail closed
            # without pretending the locator resolved.
            return self._unresolved(cid, "locator_unavailable", evidence_id=cid)

        text = str(rec.get("text") or "")
        return {
            "citation_id": cid,
            "resolved": True,
            "resolution_status": "resolved",
            "source_urn": f"rama://document/{document_id}",
            "source_version": None,          # router: intake snapshot version
            "content_hash": doc.get("sha256"),
            "title": doc.get("name") or rec.get("document_name"),
            "excerpt": text[:600] or None,
            "locator": {
                "collection_id": rec.get("collection_id"),
                "document_id": document_id,
                "page": rec.get("page"),
                "heading": rec.get("heading"),
                "record_id": rec.get("record_id"),
                "chunk_id": cid,
            },
            "evidence_id": cid,
            "claim_ids": [],                  # router: claim-ledger links
            # extras for clients/debugging — not part of the contract
            "document_id": document_id,
            "collection_id": rec.get("collection_id"),
        }


__all__ = ["V5IndexService", "IndexLifecycleError",
           "DOCUMENT_STATES", "DOCUMENT_TRANSITIONS", "COLLECTION_STATES",
           "COLLECTION_TRANSITIONS", "RETRIEVABLE_STATES",
           "CITE_ID_RE", "CITATION_RESOLUTION_STATUSES"]
