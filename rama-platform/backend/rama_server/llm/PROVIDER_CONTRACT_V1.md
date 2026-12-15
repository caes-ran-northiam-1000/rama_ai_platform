# Provider contract v1

The provider orchestration layer now has a canonical extension contract in
`rama_server.llm.contracts`. Existing `ModelBackend.stream(...)` adapters
remain valid and are bridged to normalized `TextDelta` and `Completed`
events by `backend_events`. New adapters can implement `ProviderAdapter`
and expose their real capabilities through `AdapterCapabilities`.

## Event vocabulary

The normalized event union includes text deltas, tool calls/results, usage,
structured output, provider errors, and terminal completion. Consumers should
treat errors and completion as terminal and must not splice provider output
after a stream has begun.

## Tool and structured output safety

Tool calls must resolve to a declared `ToolDefinition` and their arguments
must validate against its object JSON Schema before dispatch. Structured JSON
output is parsed and checked against the supported schema vocabulary. Unknown
schema keywords fail closed rather than being ignored. This is a validation
boundary, not a tool executor: authorization, approval, idempotency, and
execution remain the responsibility of the application tool runtime.

## Capability and modality honesty

`AdapterCapabilities` describes adapter implementation, separately from model
profile metadata. A profile must not be routed for tools, structured output,
audio, video, or image generation merely because a model claims that feature.
An adapter should only advertise a modality after implementing its wire-format
conversion, cancellation, and error normalization.

The OpenAI-compatible adapter now has a native non-streaming event path for
function tool calls, JSON-schema response_format, usage, and normalized
completion events. Tool calls are still proposals: the application must
validate them with `validate_tool_call`, apply authorization/approval policy,
execute the tool, and return a tool result in a subsequent model turn. The OpenAI-compatible message converter also supports WAV/MP3 audio input.
Gemini native content conversion supports audio/* and video/* inline media, as
well as explicitly sampled video frames. Model profiles must declare the
corresponding audio-in/video capability; unsupported MIME types and empty
media payloads fail before the upstream request. Other legacy adapters
continue to provide text streaming and selected image/PDF input conversions. Direct native audio/video generation and equivalent native
tool/structured-output paths for Anthropic, Gemini, and local adapters remain
future adapter work.

## Routing policy names

The contract normalizes user-facing aliases: `cheapest` to `cost`,
`fastest` to `latency`, `quality-first` to `quality`, and
`local-first`/`privacy-first` to `locality`. Existing routing score and
health/circuit-breaker behavior remains the source of provider selection.

## Conformance

Run `pytest rama-platform/tests/test_llm_contracts.py` from the backend test
environment. New adapters should additionally test initialization, health,
cancellation, provider error classification, usage, and exactly one terminal
event against their real transport.
