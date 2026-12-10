#!/usr/bin/env python3
"""Migration script for chunking schema updates.

This script migrates existing RAG databases to support:
- Token-based chunking (vs character-based)
- parent_id, strategy, chunk_index, token_count on chunks
- word_count, token_count on documents
- record_group metadata for grouped records
- part_index, part_total for split records

Run this after deploying the new chunking code to migrate existing databases.
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from pathlib import Path

from ..data_paths import canonical_data_root

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def migrate_database(db_path: str | Path) -> bool:
    """Migrate a single RAG database to the new schema."""
    db_path = Path(db_path)
    if not db_path.exists():
        logger.error(f"Database not found: {db_path}")
        return False

    logger.info(f"Migrating database: {db_path}")

    conn = None
    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Enable WAL mode for better concurrency
        cursor.execute("PRAGMA journal_mode=WAL")

        # Check current schema
        cursor.execute("PRAGMA table_info(chunks)")
        chunk_cols = {r[1] for r in cursor.fetchall()}

        cursor.execute("PRAGMA table_info(documents)")
        doc_cols = {r[1] for r in cursor.fetchall()}

        # Add columns to chunks table
        if "parent_id" not in chunk_cols:
            logger.info("Adding parent_id column to chunks")
            cursor.execute("ALTER TABLE chunks ADD COLUMN parent_id TEXT")

        if "strategy" not in chunk_cols:
            logger.info("Adding strategy column to chunks")
            cursor.execute("ALTER TABLE chunks ADD COLUMN strategy TEXT")

        if "chunk_index" not in chunk_cols:
            logger.info("Adding chunk_index column to chunks")
            cursor.execute("ALTER TABLE chunks ADD COLUMN chunk_index INTEGER")

        if "token_count" not in chunk_cols:
            logger.info("Adding token_count column to chunks")
            cursor.execute("ALTER TABLE chunks ADD COLUMN token_count INTEGER")

        # Add columns to documents table
        if "word_count" not in doc_cols:
            logger.info("Adding word_count column to documents")
            cursor.execute("ALTER TABLE documents ADD COLUMN word_count INTEGER NOT NULL DEFAULT 0")

        if "token_count" not in doc_cols:
            logger.info("Adding token_count column to documents")
            cursor.execute("ALTER TABLE documents ADD COLUMN token_count INTEGER NOT NULL DEFAULT 0")

        cursor.execute("PRAGMA table_info(chunks)")
        chunk_cols = {r[1] for r in cursor.fetchall()}
        cursor.execute("PRAGMA table_info(documents)")
        doc_cols = {r[1] for r in cursor.fetchall()}

        # Populate chunk_index from ord column
        if "chunk_index" in chunk_cols and "ord" in chunk_cols:
            logger.info("Populating chunk_index from ord")
            cursor.execute("UPDATE chunks SET chunk_index = ord WHERE chunk_index IS NULL")

        # Populate token_count for existing chunks (estimate: chars / 4)
        if "token_count" in chunk_cols and "text" in chunk_cols:
            logger.info("Estimating token_count for existing chunks")
            cursor.execute("""
                UPDATE chunks
                SET token_count = LENGTH(text) / 4
                WHERE token_count IS NULL
            """)

        # Populate word_count and token_count for existing documents
        if {"word_count", "token_count", "document_id"} <= doc_cols and {"document_id", "token_count"} <= chunk_cols:
            logger.info("Populating word_count and token_count for existing documents")
            cursor.execute("""
                UPDATE documents
                SET word_count = (
                    SELECT COALESCE(SUM(LENGTH(c.text) / 5), 0)
                    FROM chunks c
                    WHERE c.document_id = documents.document_id
                ),
                token_count = (
                    SELECT COALESCE(SUM(c.token_count), 0)
                    FROM chunks c
                    WHERE c.document_id = documents.document_id
                )
                WHERE documents.word_count = 0 OR documents.token_count = 0
            """)

        conn.commit()
        logger.info(f"Successfully migrated: {db_path}")
        return True

    except Exception as e:
        logger.error(f"Migration failed for {db_path}: {e}")
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()


def main():
    parser = argparse.ArgumentParser(description="Migrate RAG databases to new chunking schema")
    parser.add_argument("db_path", nargs="+", help="Path(s) to RAG database file(s)")
    parser.add_argument("--all", action="store_true", help="Migrate all .db files in the default data directory")
    args = parser.parse_args()

    if args.all:
        # Find all .db files in the default data directory
        data_dir = canonical_data_root()
        if not data_dir.exists():
            logger.error(f"Default data directory not found: {data_dir}")
            sys.exit(1)
        db_paths = list(data_dir.glob("*.db"))
        if not db_paths:
            logger.error(f"No .db files found in {data_dir}")
            sys.exit(1)
        logger.info(f"Found {len(db_paths)} database(s) to migrate")
    else:
        db_paths = args.db_path

    success_count = 0
    for db_path in db_paths:
        if migrate_database(db_path):
            success_count += 1

    logger.info(f"Migration complete: {success_count}/{len(db_paths)} successful")
    sys.exit(0 if success_count == len(db_paths) else 1)


if __name__ == "__main__":
    main()
