from __future__ import annotations
import os
from pathlib import Path

def discover_project_root(source_file=None) -> Path:
    """Find the Rama checkout; RAMA_ROOT is the explicit override."""
    override = os.environ.get("RAMA_ROOT", "").strip()
    if override:
        root = Path(override).expanduser().resolve()
        if not root.exists():
            raise FileNotFoundError(f"RAMA_ROOT does not exist: {root}")
        return root
    source = Path(source_file).resolve() if source_file else Path(__file__).resolve()
    candidates = [source.parent, *source.parents, Path.cwd().resolve()]
    # Strong markers first: ``one_wireframe`` alone can sit in unrelated parents.
    for markers in (("rama-engine", "rama-platform"), ("one_wireframe",)):
        for candidate in candidates:
            if any((candidate / marker).exists() for marker in markers):
                return candidate
    try:
        return source.parents[2]
    except IndexError:
        return Path.cwd().resolve()
