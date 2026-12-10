"""Centralized resolver for ``rama_data_room/`` data sources & destinations.

Every Rama system should resolve knowledge/feedback paths through this module
instead of hardcoding paths. It implements the data-room contract:

Resolution rules (reading AND writing):

- No file specified      -> the whole ``default/`` folder is used. Reads treat
                            every file in it as the data source; writes use the
                            folder as the destination directory.
- File, no folder        -> ``<kind>/default/<file>``.
- Custom folder/file     -> exactly what was configured; a missing custom path
                            raises ``DataRoomError`` — never a silent fallback.
- Folder, no file        -> all files in that folder (same as "no file").

Kinds: ``knowledge_source``, ``knowledge_store``, ``feedback_store``.
"""
from __future__ import annotations

from pathlib import Path

__all__ = [
    "DataRoomError",
    "DATA_ROOM_KINDS",
    "data_room_root",
    "kind_dir",
    "default_dir",
    "resolve_source_files",
    "resolve_destination",
]

DATA_ROOM_KINDS = ("knowledge_source", "knowledge_store", "feedback_store")


class DataRoomError(FileNotFoundError):
    """Raised when an explicitly configured data-room path does not exist."""


def data_room_root(project_root: str | Path) -> Path:
    return Path(project_root).expanduser().resolve() / "rama_data_room"


def kind_dir(project_root: str | Path, kind: str) -> Path:
    if kind not in DATA_ROOM_KINDS:
        raise ValueError(f"Unknown data-room kind: {kind!r} (expected one of {DATA_ROOM_KINDS})")
    return data_room_root(project_root) / kind


def default_dir(project_root: str | Path, kind: str) -> Path:
    return kind_dir(project_root, kind) / "default"


def _folder_files(directory: Path, pattern: str | None = None) -> list[Path]:
    if not directory.is_dir():
        raise DataRoomError(f"Data-room folder does not exist: {directory}")
    glob = pattern or "*"
    files = sorted(
        p for p in directory.glob(glob)
        if p.is_file() and ".bak" not in p.name and not p.name.startswith(".")
    )
    if not files:
        raise DataRoomError(f"Data-room folder has no matching files: {directory} ({glob})")
    return files


def resolve_source_files(
    project_root: str | Path,
    kind: str,
    *,
    folder: str | Path | None = None,
    file: str | Path | None = None,
    pattern: str | None = None,
) -> list[Path]:
    """Resolve a data source to the list of files to read.

    ``folder``/``file`` may be absolute or project-relative. Omitted values
    fall back to the kind's ``default/`` folder.
    """
    root = Path(project_root).expanduser().resolve()
    base = kind_dir(root, kind)

    if folder is not None:
        folder_path = Path(folder).expanduser()
        if not folder_path.is_absolute():
            folder_path = root / folder_path
        folder_path = folder_path.resolve()
        # Custom folder: exact, no silent fallback.
        return _folder_files(folder_path, pattern)

    if file is not None:
        file_path = Path(file).expanduser()
        if not file_path.is_absolute():
            file_path = root / file_path
        file_path = file_path.resolve()
        # A directory passed as `file` means "every file inside it".
        if file_path.is_dir():
            return _folder_files(file_path, pattern)
        # File inside default/ unless an absolute/explicit path was given.
        if not file_path.is_file():
            candidate = default_dir(root, kind) / file_path.name
            if candidate.is_file():
                file_path = candidate
            else:
                raise DataRoomError(f"Data-room file does not exist: {file_path}")
        return [file_path]

    # No file, no folder -> every file in default/.
    return _folder_files(default_dir(root, kind), pattern)


def resolve_destination(
    project_root: str | Path,
    kind: str,
    *,
    folder: str | Path | None = None,
    file: str | Path | None = None,
) -> Path:
    """Resolve a write destination to a file or directory path.

    Returns a directory when no file is named (writers may shard inside it),
    or a concrete file path. Missing *custom* paths raise ``DataRoomError``;
    the default folder is created on demand for writes.
    """
    root = Path(project_root).expanduser().resolve()

    if folder is not None:
        folder_path = Path(folder).expanduser()
        if not folder_path.is_absolute():
            folder_path = root / folder_path
        folder_path = folder_path.resolve()
        if file is not None:
            file_path = Path(file).expanduser()
            if not file_path.is_absolute():
                file_path = folder_path / file_path.name
            else:
                file_path = file_path.resolve()
            folder_path.mkdir(parents=True, exist_ok=True)
            return file_path
        folder_path.mkdir(parents=True, exist_ok=True)
        return folder_path

    if file is not None:
        file_path = Path(file).expanduser()
        if not file_path.is_absolute():
            file_path = root / file_path
        file_path = file_path.resolve()
        if not file_path.is_file():
            candidate = default_dir(root, kind) / file_path.name
            if candidate.parent.is_dir():
                file_path = candidate
            else:
                raise DataRoomError(f"Data-room file does not exist: {file_path}")
        return file_path

    dest = default_dir(root, kind)
    dest.mkdir(parents=True, exist_ok=True)
    return dest


def resolve_path_string(value: str, project_root: str | Path) -> Path:
    """Expand a config path value: absolute stays, relative resolves from root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else Path(project_root) / path
