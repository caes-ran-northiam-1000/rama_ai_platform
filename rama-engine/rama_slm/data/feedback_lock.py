"""Cross-process lock for shared local feedback-table updates."""
from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def exclusive_feedback_file(path: str | Path):
    """Serialize read-modify-write operations across Rama app processes."""
    feedback_path = Path(path)
    lock_path = feedback_path.with_name(f".{feedback_path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(lock_path.parent, 0o700)
    if feedback_path.exists():
        os.chmod(feedback_path, 0o600)
    with lock_path.open("a+", encoding="utf-8") as handle:
        os.chmod(lock_path, 0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
