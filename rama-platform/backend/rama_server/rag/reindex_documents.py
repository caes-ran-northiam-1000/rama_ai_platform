#!/usr/bin/env python3
"""Re-index script for existing documents with new chunking logic.

This script re-chunks existing documents using the new token-based chunking
system. Run this after running the migration script to update existing chunks.

Usage:
    python reindex_documents.py --db-path /path/to/rag.db --collection-id <id>
    python reindex_documents.py --db-path /path/to/rag.db --all
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def reindex_document(db_path: str | Path, document_id: str) -> bool:
    """Re-chunk a single document with the new chunking logic."""
    from .index import KnowledgeIndex, chunk_sections

    db_path = Path(db_path)
    logger.info(f"Re-indexing document: {document_id}")

    try:
        index = KnowledgeIndex(db_path)

        # Get document info
        doc = index.get_document(document_id)
        if not doc:
            logger.error(f"Document not found: {document_id}")
            return False

        collection_id = doc["collection_id"]

        # Get existing chunks to re-use their sections/text
        with index.connect() as c:
            existing_chunks = c.execute(
                "SELECT text, page, heading, question, meta FROM chunks WHERE document_id=? ORDER BY ord",
                (document_id,)
            ).fetchall()

        if not existing_chunks:
            logger.warning(f"No existing chunks found for document: {document_id}")
            return False

        # Reconstruct sections from existing chunks
        sections = []
        for chunk in existing_chunks:
            section = {
                "text": chunk["text"],
                "page": chunk["page"],
                "heading": chunk["heading"],
                "question": chunk["question"],
            }
            # Parse meta for record fields
            if chunk["meta"]:
                import json
                try:
                    meta = json.loads(chunk["meta"])
                    for k, v in meta.items():
                        if k not in section:
                            section[k] = v
                except json.JSONDecodeError:
                    pass
            sections.append(section)

        # Re-chunk with new logic
        new_chunks = chunk_sections(sections)

        # Rebuild derived data under the existing source document identity.
        index.clear_document_chunks(document_id)

        # Add new chunks
        index.add_chunks(document_id, collection_id, new_chunks, len(sections))

        logger.info(f"Successfully re-indexed document: {document_id}")
        logger.info(f"  Old chunks: {len(existing_chunks)}, New chunks: {len(new_chunks)}")
        return True

    except Exception as e:
        logger.error(f"Re-index failed for document {document_id}: {e}")
        return False


def reindex_collection(db_path: str | Path, collection_id: str) -> bool:
    """Re-chunk all documents in a collection."""
    from .index import KnowledgeIndex

    db_path = Path(db_path)
    logger.info(f"Re-indexing collection: {collection_id}")

    try:
        index = KnowledgeIndex(db_path)
        documents = index.list_documents(collection_id)

        success_count = 0
        for doc in documents:
            if reindex_document(db_path, doc["document_id"]):
                success_count += 1

        logger.info(f"Collection re-index complete: {success_count}/{len(documents)} successful")
        return success_count == len(documents)

    except Exception as e:
        logger.error(f"Collection re-index failed: {e}")
        return False


def reindex_all(db_path: str | Path) -> bool:
    """Re-chunk all documents in the database."""
    from .index import KnowledgeIndex

    db_path = Path(db_path)
    logger.info(f"Re-indexing all documents in database: {db_path}")

    try:
        index = KnowledgeIndex(db_path)
        collections = index.visible_collections(None, include_global=True)

        success_count = 0
        for col in collections:
            if reindex_collection(db_path, col["collection_id"]):
                success_count += 1

        logger.info(f"Database re-index complete: {success_count}/{len(collections)} collections successful")
        return success_count == len(collections)

    except Exception as e:
        logger.error(f"Database re-index failed: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Re-index documents with new chunking logic")
    parser.add_argument("--db-path", required=True, help="Path to RAG database file")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--document-id", help="Re-index a specific document")
    group.add_argument("--collection-id", help="Re-index all documents in a collection")
    group.add_argument("--all", action="store_true", help="Re-index all documents in the database")
    args = parser.parse_args()

    if args.document_id:
        success = reindex_document(args.db_path, args.document_id)
    elif args.collection_id:
        success = reindex_collection(args.db_path, args.collection_id)
    else:  # args.all
        success = reindex_all(args.db_path)

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
