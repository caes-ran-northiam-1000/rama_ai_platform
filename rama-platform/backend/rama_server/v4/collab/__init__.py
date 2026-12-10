"""v4 collaboration slice (backend service layer).

First-class workspaces with role-based membership, cross-scope share
grants, threaded comments with @mention fan-out, and a per-object
collaboration activity feed — per docs/v4/packages/master_v4
09_WORK_AND_COLLABORATION and the OWIS workspace-scoping contract.

All state lives in one additive sqlite store, ``data/v4_collab.sqlite3``
(see ``_common.default_db_path``). Services are actor-first: every method
takes a ``v4.missions._common.Principal`` and raise the shared
``CollabError`` hierarchy. HTTP routers are intentionally not part of this
slice.
"""
from ._common import (
    COMMENTABLE_TYPES,
    GRANTEE_KINDS,
    PERMISSIONS,
    ROLE_RANK,
    ROLES,
    CollabError,
    ConflictError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    Principal,
    connect,
    default_db_path,
    ensure_schema,
)
from .workspace import WorkspaceService
from .shares import ShareService
from .comments import CommentService, extract_mentions
from .activity import ActivityService, record_activity

__all__ = [
    "WorkspaceService",
    "ShareService",
    "CommentService",
    "ActivityService",
    "record_activity",
    "extract_mentions",
    "Principal",
    "CollabError",
    "NotFoundError",
    "ForbiddenError",
    "ConflictError",
    "InvalidStateError",
    "ROLE_RANK",
    "ROLES",
    "PERMISSIONS",
    "GRANTEE_KINDS",
    "COMMENTABLE_TYPES",
    "connect",
    "ensure_schema",
    "default_db_path",
]
