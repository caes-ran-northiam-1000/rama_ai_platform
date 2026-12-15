"""Canonical provider contracts shared by adapters, routing, and evaluation.

The legacy ModelBackend string-stream API remains supported. New adapters can
implement the richer request/event contract without forcing existing callers
to migrate in one release.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .base import BackendError, ChatMessage, GenParams, ModelBackend

_NAME = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
ROUTING_POLICIES = frozenset({
    "balanced", "quality", "cost", "latency", "locality",
    "cheapest", "fastest", "quality-first", "local-first", "privacy-first",
})
_POLICY_ALIASES = {
    "cheapest": "cost", "fastest": "latency",
    "quality-first": "quality", "local-first": "locality",
    "privacy-first": "locality",
}


@dataclass(frozen=True)
class ToolDefinition:
    """Provider-neutral function tool definition using JSON Schema arguments."""
    name: str
    description: str
    parameters: Mapping[str, Any]
    strict: bool = True

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("tool name must be 1-64 safe identifier characters")
        if not isinstance(self.parameters, Mapping) or self.parameters.get("type") != "object":
            raise ValueError("tool parameters must be a JSON Schema object schema")


@dataclass(frozen=True)
class StructuredOutputSpec:
    """Requested JSON output shape; schema validation is performed after parsing."""
    schema: Mapping[str, Any]
    name: str = "response"
    strict: bool = True

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("structured output name must be a safe identifier")
        if not isinstance(self.schema, Mapping):
            raise ValueError("structured output schema must be an object")


@dataclass(frozen=True)
class AdapterCapabilities:
    """Features the adapter actually implements, not model marketing metadata."""
    modalities_in: frozenset[str] = frozenset({"text"})
    modalities_out: frozenset[str] = frozenset({"text"})
    tool_calling: bool = False
    structured_outputs: bool = False
    streaming: bool = True
    cancellation: bool = True
    health_checks: bool = True

    def supports(self, required: "AdapterCapabilities") -> bool:
        return (
            required.modalities_in.issubset(self.modalities_in)
            and required.modalities_out.issubset(self.modalities_out)
            and (not required.tool_calling or self.tool_calling)
            and (not required.structured_outputs or self.structured_outputs)
            and (not required.streaming or self.streaming)
            and (not required.cancellation or self.cancellation)
        )


@dataclass(frozen=True)
class AdapterRequest:
    messages: Sequence[ChatMessage]
    params: GenParams
    tools: Sequence[ToolDefinition] = ()
    tool_choice: str = "auto"
    response_format: StructuredOutputSpec | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    cancellation: Any | None = None

    def __post_init__(self) -> None:
        names = [tool.name for tool in self.tools]
        if len(names) != len(set(names)):
            raise ValueError("tool names must be unique")
        if self.tool_choice not in {"auto", "none", "required"}:
            raise ValueError("tool_choice must be auto, none, or required")
        if self.tool_choice == "required" and not self.tools:
            raise ValueError("tool_choice=required needs at least one tool")


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    result: Any
    is_error: bool = False


@dataclass(frozen=True)
class Usage:
    """Provider token and media usage with explicit billing dimensions."""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    estimated_cost: float | None = None
    cost_source: str | None = None
    cached_input_tokens: int = 0
    audio_input_units: float = 0.0
    audio_output_units: float = 0.0
    image_input_units: float = 0.0
    image_output_units: float = 0.0
    video_input_seconds: float = 0.0
    provider_metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("input_tokens", "output_tokens", "total_tokens", "cache_read_tokens",
                     "cache_write_tokens", "reasoning_tokens", "cached_input_tokens"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} cannot be negative and must be a non-negative integer")
        for name in ("audio_input_units", "audio_output_units", "image_input_units",
                     "image_output_units", "video_input_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} cannot be negative and must be a finite non-negative number")
        if self.total_tokens == 0 and (self.input_tokens or self.output_tokens):
            object.__setattr__(self, "total_tokens", self.input_tokens + self.output_tokens)
        if self.estimated_cost is not None and (
            isinstance(self.estimated_cost, bool)
            or not isinstance(self.estimated_cost, (int, float))
            or not math.isfinite(self.estimated_cost)
            or self.estimated_cost < 0
        ):
            raise ValueError("estimated_cost must be a finite non-negative number")


@dataclass(frozen=True)
class StructuredOutput:
    value: Any
    raw_text: str


@dataclass(frozen=True)
class ProviderError:
    code: str
    message: str
    retryable: bool = False


@dataclass(frozen=True)
class Completed:
    finish_reason: str = "stop"
    usage: Usage | None = None


ProviderEvent = TextDelta | ToolCall | ToolResult | Usage | StructuredOutput | ProviderError | Completed


@runtime_checkable
class ProviderAdapter(Protocol):
    """Lifecycle and streaming contract for new provider adapters."""
    name: str

    def capabilities(self) -> AdapterCapabilities: ...
    async def initialize(self) -> None: ...
    def stream_events(self, request: AdapterRequest) -> AsyncIterator[ProviderEvent]: ...
    async def health(self) -> Mapping[str, Any]: ...
    async def close(self) -> None: ...


async def backend_events(
    backend: ModelBackend, messages: list[ChatMessage], params: GenParams,
    cancel: Any,
) -> AsyncIterator[ProviderEvent]:
    """Bridge legacy text backends and event-native adapters into one protocol."""
    native = getattr(backend, "stream_events", None)
    if callable(native):
        request = AdapterRequest(messages=messages, params=params, cancellation=cancel)
        async for event in native(request):
            yield event
        return
    async for chunk in backend.stream(messages, params, cancel):
        if chunk:
            yield TextDelta(str(chunk))
    yield Completed()


def _validate_schema_definition(schema: Mapping[str, Any], path: str = "$") -> None:
    """Validate the schema itself before using it to validate untrusted output.

    In particular, malformed or unsupported constraints must not be hidden
    inside optional properties that happen not to appear in a model response.
    """
    supported = {"type", "properties", "required", "additionalProperties",
                 "items", "enum", "minimum", "maximum", "minLength", "maxLength",
                 "minItems", "maxItems", "description", "title"}
    if not isinstance(schema, Mapping):
        raise BackendError(f"Invalid JSON Schema object at {path}")
    unknown = set(schema) - supported
    if unknown:
        raise BackendError(
            f"Unsupported JSON Schema keywords at {path}: {', '.join(sorted(unknown))}"
        )
    expected = schema.get("type")
    if not isinstance(expected, str) or expected not in {
        "object", "array", "string", "integer", "number", "boolean", "null"
    }:
        raise BackendError(f"Unsupported or missing JSON Schema type at {path}")
    object_keywords = {"properties", "required", "additionalProperties"}
    array_keywords = {"items", "minItems", "maxItems"}
    string_keywords = {"minLength", "maxLength"}
    numeric_keywords = {"minimum", "maximum"}
    if expected != "object" and object_keywords.intersection(schema):
        raise BackendError(f"Object-only keyword used with {expected} schema at {path}")
    if expected != "array" and array_keywords.intersection(schema):
        raise BackendError(f"Array-only keyword used with {expected} schema at {path}")
    if expected != "string" and string_keywords.intersection(schema):
        raise BackendError(f"String-only keyword used with {expected} schema at {path}")
    if expected not in {"integer", "number"} and numeric_keywords.intersection(schema):
        raise BackendError(f"Numeric-only keyword used with {expected} schema at {path}")
    for key in ("minimum", "maximum"):
        if key in schema:
            value = schema[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise BackendError(f"Invalid {key} constraint at {path}")
            if not math.isfinite(value):
                raise BackendError(f"Invalid {key} constraint at {path}")
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        if key in schema and (type(schema[key]) is not int or schema[key] < 0):
            raise BackendError(f"Invalid {key} constraint at {path}")
    for low, high in (("minimum", "maximum"), ("minLength", "maxLength"),
                      ("minItems", "maxItems")):
        if low in schema and high in schema and schema[low] > schema[high]:
            raise BackendError(f"{low} exceeds {high} at {path}")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise BackendError(f"Invalid enum constraint at {path}")
    if expected == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, Mapping) or not isinstance(required, list):
            raise BackendError(f"Invalid object schema at {path}")
        if any(not isinstance(key, str) for key in properties):
            raise BackendError(f"Invalid property name at {path}")
        if any(not isinstance(key, str) for key in required):
            raise BackendError(f"Invalid required field at {path}")
        if len(required) != len(set(required)):
            raise BackendError(f"Duplicate required field at {path}")
        missing_schemas = set(required) - set(properties)
        if missing_schemas:
            raise BackendError(
                f"Required fields lack property schemas at {path}: {', '.join(sorted(missing_schemas))}"
            )
        if not isinstance(schema.get("additionalProperties", True), bool):
            raise BackendError(f"additionalProperties must be boolean at {path}")
        for key, child in properties.items():
            _validate_schema_definition(child, f"{path}.{key}")
    elif expected == "array" and "items" in schema:
        _validate_schema_definition(schema["items"], f"{path}[]")


def parse_structured_output(raw_text: str, spec: StructuredOutputSpec) -> StructuredOutput:
    """Parse JSON and validate the supported JSON Schema vocabulary.

    The validator intentionally fails closed for unsupported schema keywords;
    it never silently treats unvalidated JSON as schema-conformant.
    """
    _validate_schema_definition(spec.schema)
    try:
        value = json.loads(raw_text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise BackendError(f"Provider returned invalid JSON: {exc}") from exc
    _validate_schema(value, spec.schema, "$")
    return StructuredOutput(value=value, raw_text=raw_text)


def _validate_schema(value: Any, schema: Mapping[str, Any], path: str) -> None:
    supported = {"type", "properties", "required", "additionalProperties",
                 "items", "enum", "minimum", "maximum", "minLength", "maxLength",
                 "minItems", "maxItems", "description", "title"}
    unknown = set(schema) - supported
    if unknown:
        raise BackendError(f"Unsupported JSON Schema keywords at {path}: {', '.join(sorted(unknown))}")
    expected = schema.get("type")
    types = {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }
    if expected not in types:
        raise BackendError(f"Unsupported or missing JSON Schema type at {path}")
    if not types[expected](value):
        raise BackendError(f"Expected {expected} at {path}")
    if "enum" in schema and value not in schema["enum"]:
        raise BackendError(f"Value at {path} is not in the allowed enum")
    if expected == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, Mapping) or not isinstance(required, list):
            raise BackendError(f"Invalid object schema at {path}")
        missing = set(required) - set(value)
        if missing:
            raise BackendError(f"Missing required fields at {path}: {', '.join(sorted(missing))}")
        if schema.get("additionalProperties", True) is False:
            extra = set(value) - set(properties)
            if extra:
                raise BackendError(f"Unexpected fields at {path}: {', '.join(sorted(extra))}")
        for key, item in value.items():
            if key in properties:
                _validate_schema(item, properties[key], f"{path}.{key}")
    elif expected == "array":
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", float("inf")):
            raise BackendError(f"Array length out of bounds at {path}")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate_schema(item, schema["items"], f"{path}[{index}]")
    elif expected == "string":
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", float("inf")):
            raise BackendError(f"String length out of bounds at {path}")
    elif expected in {"integer", "number"}:
        if value < schema.get("minimum", float("-inf")) or value > schema.get("maximum", float("inf")):
            raise BackendError(f"Number out of bounds at {path}")


def validate_tool_call(call: ToolCall, tools: Sequence[ToolDefinition]) -> ToolDefinition:
    """Resolve a tool call and validate its arguments before execution."""
    tool = next((item for item in tools if item.name == call.name), None)
    if tool is None:
        raise BackendError(f"Provider requested undeclared tool '{call.name}'")
    _validate_schema_definition(tool.parameters, f"tool.{tool.name}")
    _validate_schema(dict(call.arguments), tool.parameters, f"tool.{tool.name}")
    if not call.call_id.strip():
        raise BackendError("Tool call id cannot be empty")
    return tool


def normalize_routing_policy(policy: str) -> str:
    key = str(policy).strip().lower().replace("_", "-")
    if key not in ROUTING_POLICIES:
        raise ValueError(f"unsupported routing policy: {policy}")
    return _POLICY_ALIASES.get(key, key)


def validate_event_sequence(events: Sequence[ProviderEvent]) -> None:
    """Conformance check: errors and completion are terminal; completion is unique."""
    completed = 0
    terminal = False
    for index, event in enumerate(events):
        if terminal:
            raise BackendError(f"Provider emitted an event after terminal event at index {index}")
        if isinstance(event, Completed):
            completed += 1
            terminal = True
        elif isinstance(event, ProviderError):
            terminal = True
        elif isinstance(event, TextDelta) and not isinstance(event.text, str):
            raise BackendError("TextDelta.text must be a string")
    if completed > 1:
        raise BackendError("Provider emitted more than one completion event")
