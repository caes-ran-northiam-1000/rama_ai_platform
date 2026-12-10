"""Model acquisition — HF hub downloads with progress + selective files."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


def download_hf(repo_id: str, dest: str | Path, allow_patterns: list[str] | None = None,
                progress: Callable[[int, int], None] | None = None) -> Path:
    """Download HF repo (or selected files) to dest. Returns dest path."""
    from huggingface_hub import snapshot_download
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=repo_id, local_dir=str(dest),
                      allow_patterns=allow_patterns,
                      max_workers=4)
    return dest


def hf_search(query: str, limit: int = 10) -> list[dict[str, Any]]:
    try:
        from huggingface_hub import HfApi
        return [{"id": m.id, "downloads": m.downloads} for m in
                HfApi().list_models(search=query, limit=limit, sort="downloads")]
    except Exception:
        return []
