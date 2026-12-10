import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_api_contract_is_valid_yaml():
    text = (ROOT / "api" / "sydney_api_contract.v1.yaml").read_text(encoding="utf-8")
    assert "openapi: 3.1.0" in text
    assert "/api/sydney/v1/retrieve" in text
    assert "/api/sydney/v1/projects" in text


def test_data_model_has_user_isolation_rules():
    model = json.loads((ROOT / "data" / "sydney_data_model.v1.json").read_text())
    assert model["schema"] == "sydney.data_model.v1"
    for entity in ("project", "document", "document_chunk", "summary"):
        assert entity in model["entities"]
    assert any("user-scoped" in rule for rule in model["entities"]["document"]["rules"])


def test_plugin_manifest_schema_requires_permissions():
    schema = json.loads(
        (ROOT / "plugins" / "sydney_plugin_manifest.schema.json").read_text()
    )
    assert "permissions" in schema["required"]
    assert "entrypoint" in schema["required"]


def test_example_plugin_has_no_external_network_permission():
    plugin = json.loads(
        (ROOT / "plugins" / "example_plugin.manifest.json").read_text()
    )
    assert plugin["permissions"] == ["chat:read", "document:read"]
    assert plugin["network"]["allowed_hosts"] == []
    assert plugin["network"]["requires_consent"] is False


def test_quality_gates_include_human_review():
    text = (ROOT / "evaluation" / "sydney_quality_gates.md").read_text(encoding="utf-8")
    assert "Human review" in text
    assert "Citation integrity" in text
    assert "Prompt-injection" in text
