"""Additive RAG+ v0.1 records layer for the SQLite knowledge index.

Legacy documents/chunks remain available during the compatibility period. This
module owns validation, canonical record identity, lineage, and rebuildable
FTS/chunk/vector projections.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timezone
from typing import Any

RAGPLUS_CHUNKING = {"target_tokens": 800, "max_tokens": 1024, "overlap_tokens": 100}
RAGPLUS_SCHEMA = "rama_universal_base_schema"
RAGPLUS_SCHEMA_VERSION = "1.0"
_KIND = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
_STATUSES = {"processing", "ready", "failed", "superseded", "archived"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_default(value: Any) -> str:
    """Keep structured source metadata JSON-safe without losing date values."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=_json_default)


def normalize_language(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    parts = str(value).strip().replace("_", "-").split("-")
    normalized = [parts[0].lower(), *(p.upper() if len(p) == 2 and p.isalpha() else p for p in parts[1:])]
    result = "-".join(normalized)
    if not _LANGUAGE.fullmatch(result):
        raise ValueError("language must be a BCP-47 language tag")
    return result


def validate_record(record: dict[str, Any]) -> dict[str, Any]:
    """Normalize and validate a record for every RAG+ writer."""
    required = ("record_id", "collection", "kind", "title", "text", "tags", "created_at", "updated_at")
    missing = [key for key in required if key not in record]
    if missing:
        raise ValueError(f"Missing record fields: {', '.join(missing)}")
    kind = str(record["kind"])
    if not _KIND.fullmatch(kind):
        raise ValueError("kind must match ^[a-z][a-z0-9_]{0,39}$")
    tags = record["tags"]
    if not isinstance(tags, (list, tuple)):
        raise ValueError("tags must be a list")
    clean_tags = list(dict.fromkeys(str(tag).strip().lower() for tag in tags if str(tag).strip()))
    extensions = record.get("extensions") or {}
    if not isinstance(extensions, dict):
        raise ValueError("extensions must be a namespaced object")
    schema = str(record.get("schema") or RAGPLUS_SCHEMA)
    version = str(record.get("schema_version") or RAGPLUS_SCHEMA_VERSION)
    if schema != RAGPLUS_SCHEMA or version != RAGPLUS_SCHEMA_VERSION:
        raise ValueError(f"Unsupported record schema: {schema} {version}")
    parent = record.get("parent_record_id")
    return {**record, "schema": schema, "schema_version": version,
            "record_id": str(record["record_id"]), "collection": str(record["collection"]),
            "kind": kind, "title": str(record["title"] or ""), "text": str(record["text"] or ""),
            "tags": clean_tags, "extensions": extensions,
            "parent_record_id": str(parent).strip() if parent not in (None, "") else None}


def normalize_prompts(value: Any) -> list[str]:
    """Return the canonical prompt list used by retrieval chunks."""
    if value in (None, ""):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ragplus_records (
      record_id TEXT PRIMARY KEY, collection TEXT NOT NULL, kind TEXT NOT NULL,
      title TEXT NOT NULL, text TEXT NOT NULL, tags TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, extensions TEXT NOT NULL DEFAULT '{}',
      schema TEXT NOT NULL DEFAULT 'rama_universal_base_schema',
      schema_version TEXT NOT NULL DEFAULT '1.0', parent_record_id TEXT
    );
    CREATE INDEX IF NOT EXISTS ragplus_records_collection_idx ON ragplus_records(collection, record_id);
    CREATE TABLE IF NOT EXISTS ragplus_lineage (
      record_id TEXT PRIMARY KEY REFERENCES ragplus_records(record_id) ON DELETE CASCADE,
      status TEXT NOT NULL CHECK(status IN ('processing','ready','failed','superseded','archived')),
      language TEXT, source_system TEXT NOT NULL, original_id TEXT, document_id TEXT,
      source_uri TEXT, content_sha256 TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
    );
    CREATE INDEX IF NOT EXISTS ragplus_lineage_status_idx ON ragplus_lineage(status, document_id);
    CREATE TABLE IF NOT EXISTS ragplus_chunks (
      chunk_id TEXT PRIMARY KEY, record_id TEXT NOT NULL REFERENCES ragplus_records(record_id) ON DELETE CASCADE,
      ordinal INTEGER NOT NULL, locator TEXT NOT NULL, prompts TEXT NOT NULL DEFAULT '[]', question TEXT NOT NULL DEFAULT '', text TEXT NOT NULL,
      token_count INTEGER NOT NULL, UNIQUE(record_id, ordinal)
    );
    CREATE TABLE IF NOT EXISTS ragplus_vectors (
      chunk_id TEXT NOT NULL REFERENCES ragplus_chunks(chunk_id) ON DELETE CASCADE,
      model TEXT NOT NULL, dimensions INTEGER NOT NULL, vector BLOB NOT NULL,
      PRIMARY KEY(chunk_id, model)
    );
    CREATE INDEX IF NOT EXISTS ragplus_vectors_model_idx ON ragplus_vectors(model);
    CREATE TABLE IF NOT EXISTS ragplus_legacy_chunk_map (
      legacy_chunk_id TEXT PRIMARY KEY,
      ragplus_chunk_id TEXT NOT NULL REFERENCES ragplus_chunks(chunk_id) ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS ragplus_migrations (
      migration_key TEXT PRIMARY KEY, completed_at TEXT NOT NULL, records_written INTEGER NOT NULL
    );
    """)
    chunk_cols = {row[1] for row in conn.execute("PRAGMA table_info(ragplus_chunks)")}
    record_cols = {row[1] for row in conn.execute("PRAGMA table_info(ragplus_records)")}
    if "schema" not in record_cols:
        conn.execute("ALTER TABLE ragplus_records ADD COLUMN schema TEXT NOT NULL DEFAULT 'rama_universal_base_schema'")
    if "schema_version" not in record_cols:
        conn.execute("ALTER TABLE ragplus_records ADD COLUMN schema_version TEXT NOT NULL DEFAULT '1.0'")
    if "parent_record_id" not in record_cols:
        conn.execute("ALTER TABLE ragplus_records ADD COLUMN parent_record_id TEXT")
    if "question" not in chunk_cols:
        conn.execute("ALTER TABLE ragplus_chunks ADD COLUMN question TEXT NOT NULL DEFAULT ''")
    if "prompts" not in chunk_cols:
        conn.execute("ALTER TABLE ragplus_chunks ADD COLUMN prompts TEXT NOT NULL DEFAULT '[]'")
        conn.execute("UPDATE ragplus_chunks SET prompts=json_array(question) WHERE question<>'' AND (prompts IS NULL OR prompts='[]')")
    fts_cols = {row[1] for row in conn.execute("PRAGMA table_info(ragplus_fts)")}
    if fts_cols and "prompts" not in fts_cols:
        conn.executescript("DROP TRIGGER IF EXISTS ragplus_chunks_ai; DROP TRIGGER IF EXISTS ragplus_chunks_ad; DROP TABLE ragplus_fts;")
        fts_cols = set()
    if not fts_cols:
        conn.execute("CREATE VIRTUAL TABLE ragplus_fts USING fts5(title,prompts,text,tags, tokenize='unicode61 remove_diacritics 2')")
        conn.execute("INSERT INTO ragplus_fts(rowid,title,prompts,text,tags) SELECT k.rowid,r.title,k.prompts,k.text,r.tags "
                     "FROM ragplus_chunks k JOIN ragplus_records r USING(record_id)")
    conn.executescript("""
    CREATE TRIGGER IF NOT EXISTS ragplus_chunks_ai AFTER INSERT ON ragplus_chunks BEGIN
      INSERT INTO ragplus_fts(rowid,title,prompts,text,tags)
      SELECT new.rowid,r.title,new.prompts,new.text,r.tags FROM ragplus_records r WHERE r.record_id=new.record_id;
    END;
    CREATE TRIGGER IF NOT EXISTS ragplus_chunks_ad AFTER DELETE ON ragplus_chunks BEGIN
      DELETE FROM ragplus_fts WHERE rowid=old.rowid;
    END;
    """)


def upsert_chunk(conn: sqlite3.Connection, *, record_id: str, collection: str, kind: str,
                 title: str, text: str, tags: list[str], extensions: dict[str, Any],
                 status: str, language: str | None, source_system: str, original_id: str | None,
                 document_id: str | None, source_uri: str | None, revision: int,
                 locator: str, token_count: int, prompts: Any = None, question: str = "", ordinal: int = 0, vector: bytes | None = None,
                 model: str | None = None) -> None:
    if status not in _STATUSES:
        raise ValueError(f"Invalid lineage status: {status}")
    language = normalize_language(language)
    now = _now()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    record = validate_record({"schema": RAGPLUS_SCHEMA, "schema_version": RAGPLUS_SCHEMA_VERSION,
                              "record_id": record_id, "collection": collection, "kind": kind,
                              "title": title, "text": text, "tags": tags,
                              "created_at": now, "updated_at": now, "extensions": extensions})
    prior = conn.execute("SELECT text,extensions FROM ragplus_records WHERE record_id=?", (record_id,)).fetchone()
    changed_text = prior is None or prior[0] != text
    if prior and not changed_text:
        # Metadata-only update preserves the derived chunk and vector.
        conn.execute("DELETE FROM ragplus_fts WHERE rowid IN (SELECT rowid FROM ragplus_chunks WHERE record_id=?)",
                     (record_id,))
        conn.execute("UPDATE ragplus_records SET collection=?,kind=?,title=?,tags=?,updated_at=?,extensions=? WHERE record_id=?",
                     (collection, kind, title, json.dumps(record["tags"], ensure_ascii=False), now,
                      _dump_json(record["extensions"]), record_id))
        conn.execute("INSERT INTO ragplus_fts(rowid,title,prompts,text,tags) SELECT k.rowid,r.title,k.prompts,k.text,r.tags "
                     "FROM ragplus_chunks k JOIN ragplus_records r USING(record_id) WHERE r.record_id=?", (record_id,))
        conn.execute("UPDATE ragplus_lineage SET status=?,language=?,source_system=?,original_id=?,document_id=?,source_uri=?,revision=? WHERE record_id=?",
                     (status, language, source_system, original_id, document_id, source_uri, revision, record_id))
        return
    if prior:
        lineage = conn.execute("SELECT revision FROM ragplus_lineage WHERE record_id=?", (record_id,)).fetchone()
        if lineage:
            revision = max(int(revision), int(lineage[0]) + 1)
        old_chunk = conn.execute("SELECT chunk_id FROM ragplus_chunks WHERE record_id=?", (record_id,)).fetchone()
        if old_chunk:
            conn.execute("DELETE FROM ragplus_chunks WHERE record_id=?", (record_id,))
    conn.execute("""INSERT INTO ragplus_records(record_id,collection,kind,title,text,tags,created_at,updated_at,extensions,schema,schema_version,parent_record_id)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET collection=excluded.collection,
      kind=excluded.kind,title=excluded.title,text=excluded.text,tags=excluded.tags,updated_at=excluded.updated_at,
      extensions=excluded.extensions,schema=excluded.schema,schema_version=excluded.schema_version,parent_record_id=excluded.parent_record_id""",
      (record_id, collection, kind, title, text, json.dumps(record["tags"], ensure_ascii=False), now, now,
       _dump_json(record["extensions"]), record["schema"], record["schema_version"], record["parent_record_id"]))
    conn.execute("""INSERT INTO ragplus_lineage(record_id,status,language,source_system,original_id,document_id,
      source_uri,content_sha256,revision) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET
      status=excluded.status,language=excluded.language,source_system=excluded.source_system,
      original_id=excluded.original_id,document_id=excluded.document_id,source_uri=excluded.source_uri,
      content_sha256=excluded.content_sha256,revision=excluded.revision""",
      (record_id, status, language, source_system, original_id, document_id, source_uri, digest, revision))
    chunk_id = hashlib.sha256(f"{record_id}:{ordinal}".encode()).hexdigest()
    prompt_list = normalize_prompts(prompts if prompts is not None else question)
    conn.execute("INSERT INTO ragplus_chunks(chunk_id,record_id,ordinal,locator,prompts,question,text,token_count) VALUES(?,?,?,?,?,?,?,?)",
                 (chunk_id, record_id, ordinal, locator, _dump_json(prompt_list), question or (prompt_list[0] if prompt_list else ""), text, max(0, int(token_count))))
    if vector is not None and model:
        import numpy as np
        dimensions = int(np.frombuffer(vector, dtype=np.float32).size)
        conn.execute("INSERT OR REPLACE INTO ragplus_vectors(chunk_id,model,dimensions,vector) VALUES(?,?,?,?)",
                     (chunk_id, model, dimensions, vector))


def upsert_record(conn: sqlite3.Connection, *, record_id: str, collection: str, kind: str,
                  title: str, text: str, tags: list[str], extensions: dict[str, Any],
                  status: str, language: str | None, source_system: str, original_id: str | None,
                  document_id: str | None, source_uri: str | None, revision: int,
                  chunks: list[dict[str, Any]]) -> None:
    """Upsert one source record and atomically rebuild its derived chunks/vectors."""
    if status not in _STATUSES:
        raise ValueError(f"Invalid lineage status: {status}")
    language = normalize_language(language)
    now = _now()
    record = validate_record({"schema": RAGPLUS_SCHEMA, "schema_version": RAGPLUS_SCHEMA_VERSION,
                              "record_id": record_id, "collection": collection, "kind": kind,
                              "title": title, "text": text, "tags": tags,
                              "created_at": now, "updated_at": now, "extensions": extensions})
    prior = conn.execute("SELECT text FROM ragplus_records WHERE record_id=?", (record_id,)).fetchone()
    prior_lineage = conn.execute("SELECT revision FROM ragplus_lineage WHERE record_id=?", (record_id,)).fetchone()
    changed_text = prior is None or prior[0] != text
    if prior_lineage and changed_text:
        revision = max(int(revision), int(prior_lineage[0]) + 1)
    conn.execute("""INSERT INTO ragplus_records(record_id,collection,kind,title,text,tags,created_at,updated_at,extensions,schema,schema_version,parent_record_id)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET collection=excluded.collection,
      kind=excluded.kind,title=excluded.title,text=excluded.text,tags=excluded.tags,updated_at=excluded.updated_at,
      extensions=excluded.extensions,schema=excluded.schema,schema_version=excluded.schema_version,parent_record_id=excluded.parent_record_id""",
      (record_id, collection, kind, title, text, json.dumps(record["tags"], ensure_ascii=False), now, now,
       _dump_json(record["extensions"]), record["schema"], record["schema_version"], record["parent_record_id"]))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    conn.execute("""INSERT INTO ragplus_lineage(record_id,status,language,source_system,original_id,document_id,
      source_uri,content_sha256,revision) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO UPDATE SET
      status=excluded.status,language=excluded.language,source_system=excluded.source_system,
      original_id=excluded.original_id,document_id=excluded.document_id,source_uri=excluded.source_uri,
      content_sha256=excluded.content_sha256,revision=excluded.revision""",
      (record_id, status, language, source_system, original_id, document_id, source_uri, digest, revision))
    if not changed_text:
        conn.execute("DELETE FROM ragplus_fts WHERE rowid IN (SELECT rowid FROM ragplus_chunks WHERE record_id=?)",
                     (record_id,))
        conn.execute("INSERT INTO ragplus_fts(rowid,title,prompts,text,tags) SELECT k.rowid,r.title,k.prompts,k.text,r.tags "
                     "FROM ragplus_chunks k JOIN ragplus_records r USING(record_id) WHERE r.record_id=?", (record_id,))
        return
    conn.execute("DELETE FROM ragplus_chunks WHERE record_id=?", (record_id,))
    for ordinal, chunk in enumerate(chunks):
        chunk_id = hashlib.sha256(f"{record_id}:{ordinal}".encode()).hexdigest()
        chunk_text = str(chunk.get("text") or "")
        prompt_list = normalize_prompts(chunk.get("prompts", chunk.get("question")))
        question = prompt_list[0] if prompt_list else ""
        conn.execute("INSERT INTO ragplus_chunks(chunk_id,record_id,ordinal,locator,prompts,question,text,token_count) "
                     "VALUES(?,?,?,?,?,?,?,?)", (chunk_id, record_id, ordinal, str(chunk.get("locator") or ""),
                     _dump_json(prompt_list), question, chunk_text, max(0, int(chunk.get("token_count") or 0))))
        vector = chunk.get("vector")
        model = chunk.get("model")
        if vector is not None and model:
            import numpy as np
            dimensions = int(np.frombuffer(vector, dtype=np.float32).size)
            conn.execute("INSERT OR REPLACE INTO ragplus_vectors(chunk_id,model,dimensions,vector) VALUES(?,?,?,?)",
                         (chunk_id, model, dimensions, vector))


def migrate_legacy(conn: sqlite3.Connection) -> int:
    """Idempotently project legacy rows; retain both legacy tables unchanged."""
    ensure_schema(conn)
    key = "legacy_chunks_to_ragplus_v1"
    if conn.execute("SELECT 1 FROM ragplus_migrations WHERE migration_key=?", (key,)).fetchone():
        return 0
    rows = conn.execute("""SELECT k.*,d.name,d.kind document_kind,d.status document_status,d.meta document_meta
      FROM chunks k JOIN documents d USING(document_id) ORDER BY k.rowid""").fetchall()
    written = 0
    for row in rows:
        data = dict(row)
        meta = json.loads(data.get("meta") or "{}")
        collection = data["collection_id"]
        name = data["name"]
        locator_bits = [f"page:{data['page']}" if data.get("page") else "",
                        f"heading:{data['heading']}" if data.get("heading") else "",
                        f"chunk:{data.get('chunk_index') if data.get('chunk_index') is not None else data['ord']}"]
        locator = "/".join(bit for bit in locator_bits if bit)
        stable = meta.get("record_id") or hashlib.sha256(
            f"{collection}\0{name}\0{locator}\0{hashlib.sha256(data['text'].encode()).hexdigest()}".encode()).hexdigest()
        rid = str(stable)
        try:
            kind = str(data.get("record_kind") or data.get("document_kind") or "text").lower().replace("-", "_")
            kind = re.sub(r"[^a-z0-9_]", "_", kind)[:40] or "text"
            if not kind[0].isalpha() or not kind[0].islower():
                kind = "source_" + kind
            if not _KIND.fullmatch(kind):
                kind = "text"
            tags = meta.get("tags") or []
            if isinstance(tags, str):
                tags = [tags]
            extensions = {"legacy": meta, "document": json.loads(data.get("document_meta") or "{}")}
            emb = data.get("embedding")
            model = data.get("embedding_model")
            upsert_chunk(conn, record_id=rid, collection=collection, kind=kind, title=name,
                         text=data["text"], tags=tags, extensions=extensions,
                         status="ready" if data.get("document_status") == "ready" else "processing",
                         language=(meta.get("language") or "en"), source_system="rms_legacy",
                         original_id=data.get("chunk_id"), document_id=data.get("document_id"),
                         source_uri=name, revision=1, locator=locator,
                         token_count=data.get("token_count") or len(data["text"].split()),
                         question=data.get("question") or "", ordinal=int(data.get("ord") or 0),
                         vector=emb, model=model)
            conn.execute("INSERT OR REPLACE INTO ragplus_legacy_chunk_map(legacy_chunk_id,ragplus_chunk_id) VALUES(?,?)",
                         (data.get("chunk_id"), hashlib.sha256(f"{rid}:{int(data.get('ord') or 0)}".encode()).hexdigest()))
            written += 1
        except (TypeError, ValueError, json.JSONDecodeError):
            # Bad legacy metadata cannot block the rest of this migration;
            # the legacy row remains readable and the caller reports counts.
            continue
    conn.execute("INSERT INTO ragplus_migrations(migration_key,completed_at,records_written) VALUES(?,?,?)",
                 (key, _now(), written))
    return written
