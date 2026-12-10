"""V5 compute dataset registry — bounded slice (Extra Prompt 04).

Named, owner-scoped tabular datasets addressable from compute jobs as
``rama://dataset/<dataset_id>`` URIs. This replaces the executor's blanket
rejection of ``rama://`` URNs *when a registry is configured* — without a
registry the executor still fails closed.

Design (deliberately minimal):

- **Content-addressed identity.** ``dataset_id`` is derived from the
  payload sha256 (``ds_<sha256[:24]>``), so re-registering identical bytes
  is idempotent and *version = content hash*: there is no mutable
  version counter to forge. Records are keyed ``(owner_id, dataset_id)``
  in ``index.json`` — two principals registering identical bytes each get
  their own record pointing at the same content blob.
- **Bytes are copied, not referenced.** Registration validates the source
  through ``io.load_table`` (which enforces ``MAX_FILE_BYTES`` /
  ``MAX_ROWS`` / ``MAX_COLS`` / cell caps), then stores an immutable copy
  under ``blobs/<sha256><suffix>``. The executor reads only the blob —
  a later mutation of the caller's source file cannot change what a
  dataset URI resolves to, and ``expected_sha256`` pinning still applies
  at execution time.
- **Owner-scoped.** ``get``/``list``/``resolve`` are keyed by owner; a
  dataset id is invisible to other principals (resolve returns ``None``
  → executor reports ``DATASET_NOT_FOUND`` as a FAILED result, matching
  the input-policy failure convention).

Storage layout::

    <root>/index.json            {"version": 1, "datasets": {owner: {id: record}}}
    <root>/blobs/<sha256>.<ext>  immutable payload copy
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from . import io as cio

log = logging.getLogger("rama.v5.compute.datasets")

DATASET_ID_PREFIX = "ds_"
DATASET_ID_HEX_LEN = 24
_INDEX_VERSION = 1

#: URN form accepted by the executor: ``rama://dataset/<id>``.
DATASET_URN_PREFIX = "rama://dataset/"


def dataset_id_for(sha256: str) -> str:
    """Content-derived dataset id — the registry's 'version'."""
    return f"{DATASET_ID_PREFIX}{sha256[:DATASET_ID_HEX_LEN]}"


class DatasetRegistry:
    """Filesystem-backed registry rooted at ``root`` (e.g.
    ``<data_root>/v5_datasets``).

    All public lookups are owner-scoped; ``register`` validates through
    the shared bounded loader so byte/row/column caps are identical to
    compute-input caps (``io.MAX_*``).
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "blobs").mkdir(exist_ok=True)
        self._index_path = self.root / "index.json"

    # ------------------------------------------------------------ index io

    def _load_index(self) -> dict[str, Any]:
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": _INDEX_VERSION, "datasets": {}}
        if not isinstance(data, dict):
            return {"version": _INDEX_VERSION, "datasets": {}}
        data.setdefault("datasets", {})
        return data

    def _store_index(self, index: dict[str, Any]) -> None:
        tmp = self._index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(index, indent=2, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(self._index_path)

    # ------------------------------------------------------------ register

    def register(self, source: str | Path, *, name: str | None,
                 owner_id: str) -> dict[str, Any]:
        """Validate + store ``source`` as an owner-scoped dataset.

        Raises ``io.InputError`` on any cap/format violation (callers map
        it to a 4xx — same code surface as compute input failures).
        Returns the stored record (also visible via ``get``).
        """
        src = Path(source)
        owner = (owner_id or "").strip()
        if not owner:
            raise cio.InputError("OWNER_REQUIRED",
                                 "dataset registration requires an owner")
        # Bounded load FIRST — enforces size/rows/cols/format caps and
        # proves the payload is a supported table before we store bytes.
        table = cio.load_table(src)
        digest = cio.sha256_file(src)
        size = src.stat().st_size
        fmt = cio.detect_format(src)
        dataset_id = dataset_id_for(digest)

        # Immutable content blob — shared across owners registering
        # identical bytes (content-addressed, write-once).
        blob = self.root / "blobs" / f"{digest}{src.suffix.lower()}"
        if not blob.exists():
            shutil.copyfile(src, blob)

        clean_name = (name or src.name or dataset_id).strip()[:256] \
            or dataset_id
        record = {
            "dataset_id": dataset_id,
            "name": clean_name,
            "owner_id": owner,
            "sha256": digest,
            "version": digest,          # version == content hash
            "size_bytes": size,
            "row_count": table.row_count,
            "format": fmt,
            "blob": str(blob.relative_to(self.root)),
            "created_at": time.time(),
        }

        index = self._load_index()
        owner_bucket = index["datasets"].setdefault(owner, {})
        owner_bucket[dataset_id] = record
        self._store_index(index)
        return record

    # ------------------------------------------------------------ lookups

    def _record(self, owner_id: str | None,
                dataset_id: str) -> dict[str, Any] | None:
        owner = (owner_id or "").strip()
        if not owner or not dataset_id:
            return None
        index = self._load_index()
        bucket = index.get("datasets", {}).get(owner)
        if not isinstance(bucket, dict):
            return None
        rec = bucket.get(dataset_id)
        return rec if isinstance(rec, dict) else None

    def get(self, owner_id: str | None,
            dataset_id: str) -> dict[str, Any] | None:
        """Owner-scoped record lookup — ``None`` for missing OR foreign."""
        return self._record(owner_id, dataset_id)

    def list(self, owner_id: str | None) -> list[dict[str, Any]]:
        """All datasets owned by ``owner_id`` (newest first)."""
        owner = (owner_id or "").strip()
        if not owner:
            return []
        index = self._load_index()
        bucket = index.get("datasets", {}).get(owner)
        if not isinstance(bucket, dict):
            return []
        recs = [r for r in bucket.values() if isinstance(r, dict)]
        recs.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return recs

    def resolve(self, owner_id: str | None,
                dataset_id: str) -> Path | None:
        """Resolve ``rama://dataset/<id>`` for ``owner_id`` to the stored
        blob path, or ``None`` when missing/foreign/blob-gone. The
        executor treats ``None`` as ``DATASET_NOT_FOUND``."""
        rec = self._record(owner_id, dataset_id)
        if rec is None:
            return None
        blob = self.root / str(rec.get("blob") or "")
        try:
            resolved = blob.resolve(strict=True)
        except OSError:
            return None
        # Confine to the registry root — a tampered index must not turn
        # dataset resolution into an arbitrary-file read.
        try:
            resolved.relative_to(self.root.resolve())
        except ValueError:
            return None
        return resolved if resolved.is_file() else None
