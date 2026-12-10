"""Path selection for the flat and grouped local data layouts."""
from pathlib import Path


def layout_path(data_root: str | Path, grouped_path: str, legacy_path: str) -> Path:
    """Keep flat-layout behavior until the exported knowledge store is active."""
    root = Path(data_root)
    if (root / "knowledge_store").is_dir():
        return root / grouped_path
    return root / legacy_path


def store_path(data_root: str | Path, group: str, filename: str) -> Path:
    return layout_path(data_root, f"{group}/{filename}", filename)


def store_files(data_root: str | Path, group: str, pattern: str) -> list[Path]:
    root = Path(data_root)
    directory = root / group if (root / "knowledge_store").is_dir() else root
    return sorted(directory.glob(pattern))


def knowledge_database_path(data_root: str | Path) -> Path:
    root = Path(data_root)
    candidates = (
        root / "archive" / "knowledge.sqlite3.retired",
        root / "archive" / "knowledge.sqlite3",
        root / "knowledge.sqlite3",
    )
    return next((path for path in candidates if path.is_file()), candidates[-1])
