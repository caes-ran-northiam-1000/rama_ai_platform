"""Path selection for the flat and grouped local data layouts."""
from pathlib import Path


def canonical_data_root(project_root: str | Path | None = None) -> Path:
    """Return the one data directory owned by the active Rama platform.

    The checkout can be launched from the workspace root or from the
    ``rama-platform`` project itself. Both resolve to the same physical
    ``rama-platform/data`` directory; sibling/legacy ``data`` directories
    are never selected by searching ancestors.
    """
    root = Path(project_root).expanduser().resolve() if project_root is not None else \
        Path(__file__).resolve().parents[2]
    if (root / "backend" / "rama_server").is_dir():
        app_root = root
    elif (root / "rama-platform" / "backend" / "rama_server").is_dir():
        app_root = root / "rama-platform"
    else:
        app_root = root
    return (app_root / "data").resolve()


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
    """Return the sole active knowledge database inside ``data_root``.

    Retired/archived databases may be empty or lack the ``collections``
    schema. They are migration inputs only and are never runtime fallbacks.
    """
    return Path(data_root) / "knowledge.sqlite3"
