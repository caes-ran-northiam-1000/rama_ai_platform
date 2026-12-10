from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from rama_server.data_paths import canonical_data_root, knowledge_database_path
from rama_server.settings import load_settings


def test_workspace_and_project_roots_resolve_to_same_app_data(tmp_path: Path) -> None:
    workspace = tmp_path / "checkout"
    project = workspace / "rama-platform"
    (project / "backend" / "rama_server").mkdir(parents=True)
    (workspace / "data").mkdir()
    (project / "data").mkdir()

    assert canonical_data_root(workspace) == project / "data"
    assert canonical_data_root(project) == project / "data"


def test_default_root_is_the_installed_rama_platform_data() -> None:
    assert canonical_data_root() == Path(__file__).resolve().parents[1] / "data"


def test_knowledge_database_never_falls_back_to_an_archived_zero_byte_db(tmp_path: Path) -> None:
    (tmp_path / "archive").mkdir()
    (tmp_path / "archive" / "knowledge.sqlite3.retired").touch()
    valid = tmp_path / "knowledge.sqlite3"
    with sqlite3.connect(valid) as conn:
        conn.execute("CREATE TABLE collections (collection_id TEXT PRIMARY KEY)")

    assert knowledge_database_path(tmp_path) == valid


def test_enforced_config_uses_canonical_account_and_feedback_stores(tmp_path: Path) -> None:
    project = tmp_path / "rama-platform"
    project.mkdir()
    (project / "backend" / "rama_server").mkdir(parents=True)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "server": {"data_root": "rama-platform/data", "enforce_canonical_data_root": True},
        "paths": {
            "users_store": "data/users",
            "feedback_store": "data/feedback/feedback.jsonl",
            "knowledge_store": "knowledge_store",
        },
    }))

    settings = load_settings(config, tmp_path)

    assert settings.data_root == project / "data"
    assert settings.users_root == project / "data" / "platform" / "users"
    assert settings.feedback_path == project / "data" / "platform" / "feedback" / "feedback.jsonl"
    assert settings.knowledge_paths == [project / "data" / "knowledge_store"]


def test_enforced_config_rejects_external_data_root_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "rama-platform"
    project.mkdir()
    (project / "backend" / "rama_server").mkdir(parents=True)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"server": {"enforce_canonical_data_root": True}}))
    monkeypatch.setenv("RAMA_DATA_ROOT", str(tmp_path / "old-data"))

    with pytest.raises(ValueError, match="enforced canonical data root"):
        load_settings(config, tmp_path)


def test_enforced_config_rejects_external_account_store_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "rama-platform"
    project.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"server": {"enforce_canonical_data_root": True}}))
    monkeypatch.setenv("RAMA_USERS_ROOT", str(tmp_path / "old-users"))

    with pytest.raises(ValueError, match="enforced local account store"):
        load_settings(config, tmp_path)
