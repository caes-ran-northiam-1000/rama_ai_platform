"""RG-D — multimodal asset extraction, provenance & authorized delivery.

One module: AssetRecord model + sqlite store + per-format extractors +
permission-aware byte serving. Extends (never replaces) v5.parse and
the intake snapshot lifecycle — assets are keyed by content hash and
carry exact source locators; missing coordinates stay None.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sqlite3
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from contextlib import contextmanager
from typing import Any
from collections.abc import Iterable, Iterator

SCHEMA_VERSION = "v5.assets/1"
MAX_ASSET_BYTES = 8 * 1024 * 1024          # 8 MiB per asset
MAX_DIMENSION = 8192                        # px — decompression guard

DB_NAME = "v5_assets.sqlite3"
_IMAGE_FIELDS = {"image", "images", "image_url", "image_path",
                 "image_file", "image_base64", "photo", "thumbnail",
                 "img", "picture", "media"}


# ---------------------------------------------------------------- model

@dataclass
class AssetRecord:
    asset_id: str                 # sha256(bytes)[:24] — content-addressed
    content_hash: str             # sha256 of asset bytes
    media_type: str
    byte_size: int
    width: int | None = None
    height: int | None = None
    alt_text: str | None = None
    caption: str | None = None
    kind: str = "image"
    locator: dict[str, Any] = field(default_factory=dict)
    context_text: str = ""        # nearby record/paragraph text
    filename: str | None = None
    warnings: list[str] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION
    payload: bytes | None = field(default=None, repr=False)  # transient

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items()
                if k != "payload"}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _dims(b: bytes) -> tuple[int | None, int | None]:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(b))
        if max(im.size) > MAX_DIMENSION:
            return None, None
        return im.size
    except Exception:  # noqa: BLE001
        return None, None


def _mime(b: bytes, hint: str | None = None) -> str:
    if b[:8].startswith(b"\x89PNG"):
        return "image/png"
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:4] == b"GIF8":
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:4] == b"<svg" or b[:5] == b"<?xml":
        return "image/svg+xml"
    return hint or "application/octet-stream"


def _make_asset(data: bytes, *, media_hint=None, alt=None, caption=None,
                locator=None, context="", filename=None,
                warnings=None) -> AssetRecord | None:
    if not data or len(data) > MAX_ASSET_BYTES:
        return None
    mt = _mime(data, media_hint)
    if not mt.startswith("image/"):
        return None
    w, h = _dims(data)
    ch = _sha(data)
    return AssetRecord(
        asset_id=ch[:24], content_hash=ch, media_type=mt,
        byte_size=len(data), width=w, height=h,
        alt_text=alt, caption=caption, locator=dict(locator or {}),
        context_text=context[:500], filename=filename,
        warnings=list(warnings or []), payload=data)


# ------------------------------------------------------------ extractors

def extract_markdown(path: Path) -> list[AssetRecord]:
    """![]() refs — resolved ONLY inside the file's own directory."""
    out: list[AssetRecord] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    base = path.parent.resolve()
    # RG-D.2 B4: captured Markdown snapshots keep deps in
    # ``<name>.deps/`` — resolve there FIRST so extraction reads the
    # immutable captured bytes, not mutable upload-dir files.
    deps_base = path.parent / f"{path.stem}.deps"
    for i, m in enumerate(re.finditer(
            r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", text)):
        alt, ref = m.group(1), m.group(2)
        loc = {"format": "markdown", "line": text[:m.start()].count("\n") + 1,
               "ref": ref}
        if ref.startswith(("http://", "https://")):
            out.append(AssetRecord(
                asset_id=f"ext-{i}", content_hash="", media_type="external",
                byte_size=0, alt_text=alt, kind="external_ref",
                locator=loc, warnings=["external URL not fetched"]))
            continue
        rel_ref = ref.split("#")[0]
        # RG-D.2 B4: captured snapshot deps live in ``<name>.deps/`` —
        # resolve there FIRST so extraction reads immutable captured
        # bytes, falling back to the source dir for uncaptured layouts.
        candidates = []
        if deps_base.is_dir():
            candidates.append((deps_base / rel_ref).resolve())
        candidates.append((base / rel_ref).resolve())
        target = next((t for t in candidates if t.is_file()), None)
        try:
            if target is None:
                t0 = candidates[-1]
                inside0 = base in t0.parents or t0 == base
                out.append(AssetRecord(
                    asset_id=f"bad-{i}" if not inside0 else f"miss-{i}",
                    content_hash="", media_type="", byte_size=0,
                    locator=loc,
                    warnings=["path escapes source boundary"
                              if not inside0
                              else "referenced image missing"]))
                continue
            from_deps = deps_base.is_dir() and (
                deps_base.resolve() in target.parents
                or target.parent == deps_base.resolve())
            t_orig = (base / rel_ref).resolve()
            inside = from_deps or base in t_orig.parents or t_orig == base
            if not inside:
                out.append(AssetRecord(
                    asset_id=f"bad-{i}", content_hash="", media_type="",
                    byte_size=0, locator=loc,
                    warnings=["path escapes source boundary"]))
                continue
            a = _make_asset(target.read_bytes(), alt=alt,
                            locator=loc, filename=target.name)
            if a:
                out.append(a)
        except OSError:
            out.append(AssetRecord(
                asset_id=f"miss-{i}", content_hash="", media_type="",
                byte_size=0, locator=loc,
                warnings=["referenced image missing"]))
    return out


def extract_pdf(path: Path) -> list[AssetRecord]:
    """Page-embedded images via pypdf — page number + ordinal preserved."""
    out: list[AssetRecord] = []
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        for pno, page in enumerate(reader.pages, start=1):
            try:
                images = page.images
            except Exception:  # noqa: BLE001
                continue
            for ordinal, img in enumerate(images):
                try:
                    data = img.data
                except Exception:  # noqa: BLE001
                    continue
                a = _make_asset(
                    data, media_hint=img.image.get("/Subtype") and
                    "image/" + str(img.image.get("/Subtype", "")).lstrip("/")
                    if isinstance(img.image, dict) else None,
                    locator={"format": "pdf", "page": pno,
                             "ordinal": ordinal})
                if a:
                    out.append(a)
    except Exception as exc:  # noqa: BLE001
        out.append(AssetRecord(
            asset_id="pdf-err", content_hash="", media_type="",
            byte_size=0, warnings=[f"pdf image extraction failed: {exc}"]))
    return out


def extract_docx(path: Path) -> list[AssetRecord]:
    """Word/media/* parts in document order via zip relationships."""
    out: list[AssetRecord] = []
    try:
        with zipfile.ZipFile(path) as z:
            media = sorted(n for n in z.namelist()
                           if n.startswith("word/media/"))
            for i, name in enumerate(media):
                try:
                    data = z.read(name)
                except Exception:  # noqa: BLE001
                    continue
                a = _make_asset(data, locator={
                    "format": "docx", "part": name, "ordinal": i})
                if a:
                    out.append(a)
    except Exception as exc:  # noqa: BLE001
        out.append(AssetRecord(
            asset_id="docx-err", content_hash="", media_type="",
            byte_size=0, warnings=[f"docx image extraction failed: {exc}"]))
    return out


def _walk_image_fields(obj: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else k
            if k.lower() in _IMAGE_FIELDS:
                yield p, v
            yield from _walk_image_fields(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_image_fields(v, f"{path}[{i}]")


def extract_jsonl(path: Path) -> list[AssetRecord]:
    """Image-bearing JSONL records — field path + line + record context."""
    out: list[AssetRecord] = []
    try:
        lines = path.read_text(encoding="utf-8-sig",
                               errors="replace").splitlines()
    except OSError:
        return out
    base = path.parent.resolve()
    for lno, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        text_ctx = json.dumps(rec, ensure_ascii=False)[:300]
        rid = rec.get("id") or rec.get("record_id") or rec.get("doc_id")
        for field_path, val in _walk_image_fields(rec):
            loc = {"format": "jsonl", "line": lno,
                   "field": field_path,
                   "record_id": str(rid) if rid is not None else None}
            vals = val if isinstance(val, list) else [val]
            for v in vals:
                if not isinstance(v, str):
                    continue
                if v.startswith("data:image/"):
                    try:
                        head, b64 = v.split(",", 1)
                        mt = head[5:].split(";")[0]
                        data = base64.b64decode(b64, validate=True)
                        a = _make_asset(data, media_hint=mt, locator=loc,
                                        context=text_ctx)
                        if a:
                            out.append(a)
                    except Exception:  # noqa: BLE001
                        out.append(AssetRecord(
                            asset_id=f"j{lno}-bad", content_hash="",
                            media_type="", byte_size=0, locator=loc,
                            warnings=["invalid base64 image data"]))
                elif v.startswith(("http://", "https://")):
                    out.append(AssetRecord(
                        asset_id=f"j{lno}-ext", content_hash="",
                        media_type="external", byte_size=0, kind="external_ref",
                        locator=loc,
                        warnings=["external URL not fetched"],
                        context_text=text_ctx[:120]))
                else:
                    try:
                        target = (base / v).resolve()
                        inside = base in target.parents or target == base
                        if inside and target.is_file():
                            a = _make_asset(target.read_bytes(),
                                            locator=loc, filename=target.name,
                                            context=text_ctx[:300])
                            if a:
                                out.append(a)
                    except OSError:
                        out.append(AssetRecord(
                            asset_id=f"j{lno}-miss", content_hash="",
                            media_type="", byte_size=0, locator=loc,
                            warnings=["referenced image missing"],
                            context_text=text_ctx[:120]))
    return out


def extract_assets(path: str | Path, kind: str) -> list[AssetRecord]:
    """Dispatch by parser kind. Unknown kinds -> []."""
    p = Path(path)
    if kind in ("markdown", "md", "text"):
        return extract_markdown(p)
    if kind == "pdf":
        return extract_pdf(p)
    if kind == "docx":
        return extract_docx(p)
    if kind in ("jsonl", "json", "ndjson"):
        return extract_jsonl(p)
    return []


# ---------------------------------------------------------------- store

class AssetStore:
    """sqlite metadata + content-addressed bytes under data_root.

    Bytes live at ``assets/sha256/<hash>`` — immutable, deduplicated.
    """

    def __init__(self, data_root: Path):
        self.root = Path(data_root)
        self.blob_dir = self.root / "assets" / "sha256"
        self.blob_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.root / DB_NAME
        self._init()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Open a short-lived connection and always release its file handle."""
        conn = sqlite3.connect(self.path)
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init(self) -> None:
        with self._connection() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS v5_assets(
                asset_id TEXT PRIMARY KEY,
                content_hash TEXT NOT NULL,
                document_key TEXT NOT NULL,
                source_id TEXT,
                media_type TEXT, byte_size INTEGER,
                width INTEGER, height INTEGER,
                alt_text TEXT, caption TEXT, kind TEXT,
                locator_json TEXT, context_text TEXT,
                filename TEXT, warnings_json TEXT,
                schema_version TEXT,
                created_at INTEGER NOT NULL)""")
            c.execute("CREATE INDEX IF NOT EXISTS ix_assets_doc "
                      "ON v5_assets(document_key)")
            # RG-D.1: many-to-many asset<->document associations. The
            # same content-addressed bytes can serve multiple documents
            # without losing any association (INSERT OR REPLACE on the
            # asset row alone used to drop earlier document links).
            c.execute("""CREATE TABLE IF NOT EXISTS v5_asset_docs(
                asset_id TEXT NOT NULL,
                document_key TEXT NOT NULL,
                source_id TEXT,
                locator_json TEXT,
                context_text TEXT,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (asset_id, document_key))""")
            c.execute("CREATE INDEX IF NOT EXISTS ix_asset_docs_doc "
                      "ON v5_asset_docs(document_key)")
            # migration: backfill associations from legacy single-doc rows
            c.execute("""INSERT OR IGNORE INTO v5_asset_docs
                (asset_id, document_key, source_id, created_at)
                SELECT asset_id, document_key, source_id, created_at
                FROM v5_assets WHERE document_key != ''""")

    def put(self, rec: AssetRecord, data: bytes,
            *, document_key: str, source_id: str | None = None) -> None:
        import time
        if not rec.content_hash:
            return
        dest = self.blob_dir / rec.content_hash
        if not dest.exists():
            dest.write_bytes(data)
        with self._connection() as c:
            c.execute(
                "INSERT OR REPLACE INTO v5_assets VALUES(?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?,?)",
                (rec.asset_id, rec.content_hash, document_key, source_id,
                 rec.media_type, rec.byte_size, rec.width, rec.height,
                 rec.alt_text, rec.caption, rec.kind,
                 json.dumps(rec.locator), rec.context_text, rec.filename,
                 json.dumps(rec.warnings), rec.schema_version,
                 int(time.time() * 1000)))
            # association row — many documents may share one asset
            c.execute(
                "INSERT OR IGNORE INTO v5_asset_docs"
                "(asset_id, document_key, source_id, locator_json,"
                " context_text, created_at) VALUES(?,?,?,?,?,?)",
                (rec.asset_id, document_key, source_id,
                 json.dumps(rec.locator), rec.context_text,
                 int(time.time() * 1000)))

    def for_document(self, document_key: str,
                     limit: int = 12) -> list[dict]:
        with self._connection() as c:
            rows = c.execute(
                "SELECT a.asset_id,a.media_type,a.byte_size,a.width,"
                "a.height,a.alt_text,a.caption,a.kind,"
                "COALESCE(d.locator_json,a.locator_json),"
                "COALESCE(d.context_text,a.context_text),"
                "a.filename,a.warnings_json "
                "FROM v5_asset_docs d JOIN v5_assets a "
                "ON a.asset_id=d.asset_id "
                "WHERE d.document_key=? AND a.content_hash!='' "
                "ORDER BY d.rowid LIMIT ?",
                (document_key, limit)).fetchall()
        out = []
        for r in rows:
            out.append({
                "asset_id": r[0], "media_type": r[1], "byte_size": r[2],
                "width": r[3], "height": r[4], "alt_text": r[5],
                "caption": r[6], "kind": r[7],
                "locator": json.loads(r[8] or "{}"),
                "context_text": r[9] or "", "filename": r[10],
                "warnings": json.loads(r[11] or "[]")})
        return out

    def recent(self, limit: int = 60,
               owner: str | None = None) -> list[dict]:
        """Newest assets first — cross-thread object library feed.
        `owner` filters on locator.owner (capability-produced assets);
        pass None for all rows."""
        with self._connection() as c:
            rows = c.execute(
                "SELECT asset_id,media_type,byte_size,width,height,"
                "alt_text,caption,kind,locator_json,filename,created_at "
                "FROM v5_assets WHERE content_hash!='' "
                "ORDER BY created_at DESC LIMIT ?",
                (limit * 4,)).fetchall()
        out = []
        for r in rows:
            loc = json.loads(r[8] or "{}")
            if owner is not None and loc.get("owner") != owner:
                continue
            out.append({
                "asset_id": r[0], "media_type": r[1],
                "byte_size": r[2], "width": r[3], "height": r[4],
                "alt_text": r[5], "caption": r[6], "kind": r[7],
                "locator": loc, "filename": r[9],
                "created_at": r[10],
                "url": f"/api/v5/assets/{r[0]}"})
            if len(out) >= limit:
                break
        return out

    def get_bytes(self, asset_id: str) -> tuple[bytes, str] | None:
        with self._connection() as c:
            row = c.execute(
                "SELECT content_hash, media_type FROM v5_assets "
                "WHERE asset_id=? AND content_hash!=''",
                (asset_id,)).fetchone()
        if not row:
            return None
        blob = self.blob_dir / row[0]
        if not blob.is_file():
            return None
        return blob.read_bytes(), row[1] or "application/octet-stream"

    def meta(self, asset_id: str) -> dict | None:
        with self._connection() as c:
            r = c.execute(
                "SELECT asset_id,media_type,byte_size,width,height,"
                "alt_text,caption,kind,locator_json,context_text,"
                "filename FROM v5_assets WHERE asset_id=?",
                (asset_id,)).fetchone()
        if not r:
            return None
        return {"asset_id": r[0], "media_type": r[1], "byte_size": r[2],
                "width": r[3], "height": r[4], "alt_text": r[5],
                "caption": r[6], "kind": r[7],
                "locator": json.loads(r[8] or "{}"),
                "context_text": r[9] or "", "filename": r[10]}
