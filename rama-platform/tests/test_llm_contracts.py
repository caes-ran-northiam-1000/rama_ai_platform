from __future__ import annotations

import pytest

from rama_server.llm.base import BackendError
from rama_server.llm.contracts import (
    AdapterCapabilities, Completed, ProviderError, StructuredOutputSpec,
    TextDelta, ToolCall, ToolDefinition, normalize_routing_policy,
    parse_structured_output, validate_event_sequence, validate_tool_call,
)
from rama_server.llm.orchestration import ModelRouteRequest


def test_adapter_capabilities_require_real_implementation():
    declared = AdapterCapabilities(modalities_in=frozenset({"text", "image"}),
                                   tool_calling=True)
    required = AdapterCapabilities(modalities_in=frozenset({"image"}),
                                   tool_calling=True)
    assert declared.supports(required)
    assert not AdapterCapabilities().supports(required)


def test_structured_output_parses_and_validates_nested_schema():
    spec = StructuredOutputSpec(schema={
        "type": "object", "required": ["answer"],
        "additionalProperties": False,
        "properties": {"answer": {"type": "string", "minLength": 1}},
    })
    assert parse_structured_output('{"answer":"42"}', spec).value == {"answer": "42"}
    with pytest.raises(BackendError, match="Missing required"):
        parse_structured_output("{}", spec)


def test_structured_output_rejects_invalid_json_and_unknown_schema_keywords():
    with pytest.raises(BackendError, match="invalid JSON"):
        parse_structured_output("{", StructuredOutputSpec(schema={"type": "object"}))
    with pytest.raises(BackendError, match="Unsupported JSON Schema"):
        parse_structured_output('{"x":1}', StructuredOutputSpec(
            schema={"type": "object", "oneOf": []}))


def test_tool_call_must_be_declared_and_arguments_must_match_schema():
    tool = ToolDefinition("lookup", "Look up a record", {
        "type": "object", "required": ["id"],
        "properties": {"id": {"type": "string"}},
        "additionalProperties": False,
    })
    assert validate_tool_call(ToolCall("call-1", "lookup", {"id": "A1"}), [tool]) is tool
    with pytest.raises(BackendError, match="Undeclared"):
        validate_tool_call(ToolCall("call-2", "delete", {}), [tool])
    with pytest.raises(BackendError, match="Missing required"):
        validate_tool_call(ToolCall("call-3", "lookup", {}), [tool])


def test_routing_policy_aliases_are_normalized_and_used_by_router():
    assert normalize_routing_policy("cheapest") == "cost"
    assert normalize_routing_policy("fastest") == "latency"
    assert normalize_routing_policy("privacy-first") == "locality"
    assert ModelRouteRequest(strategy="quality-first").strategy == "quality"
    assert ModelRouteRequest(strategy="local-first").strategy == "locality"
    with pytest.raises(ValueError):
        normalize_routing_policy("random")


def test_provider_event_protocol_rejects_events_after_terminal():
    validate_event_sequence([TextDelta("hi"), Completed()])
    validate_event_sequence([ProviderError("unavailable", "offline", retryable=True)])
    with pytest.raises(BackendError, match="after terminal"):
        validate_event_sequence([Completed(), TextDelta("late")])
