"""Size-based log rotation: app.log -> app.log.1 -> ... -> app.log.<keep>."""
from __future__ import annotations
from pathlib import Path


def rotate_log(path: Path | str, max_bytes: int = 5 * 1024 * 1024, keep: int = 3) -> bool:
    """Rotate ``path`` if it exceeds ``max_bytes``. Returns True when rotated."""
    path = Path(path)
    try:
        if not path.exists() or path.stat().st_size <= max_bytes:
            return False
    except OSError:
        return False
    for i in range(keep, 0, -1):
        src = path.with_name(f"{path.name}.{i - 1}") if i > 1 else path
        dst = path.with_name(f"{path.name}.{i}")
        if src.exists():
            try:
                src.replace(dst)
            except OSError:
                pass
    return True
