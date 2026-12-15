# Model provider orchestration

The llm package exposes one normalized ModelBackend streaming contract and provider-specific adapters in backends.py. orchestration.py adds the shared registry and routing policy over those adapters.

## Registry and routing

- ModelProvider describes an adapter, supported capabilities, context/output limits, locality, priority, quality estimate, expected latency, and optional per-1k input/output costs.
- ModelProviderRegistry owns provider registration, health probes, latency observations, and a configurable circuit breaker.
- ModelRouteRequest expresses required capabilities, token budgets, locality preference, cost/latency/quality limits, hints, exclusions, and routing strategy (balanced, quality, cost, latency, or locality).
- ModelRouter filters incompatible providers, ranks eligible candidates, and retries a different provider only before the first output token. Once a stream starts, it never switches providers mid-response or splices answers.

ModelManager automatically publishes the default backend and warmed saved profiles to the registry. Existing callers retain their current behavior. ModelManager.stream(...) and ModelManager.complete(...) infer text, vision, and native document-input requirements from messages and route automatically. Callers may pass a ModelRouteRequest to override inferred constraints or preferences. Provider telemetry is available from ModelManager.provider_status().

## Configuration metadata

Saved model profile config may optionally include:

- capabilities: canonical capability names (for example vision, document-in, audio-in, tool-use) that the model profile explicitly declares. A capability is routable only when the adapter contract also supports it.
- context_window, max_output_tokens
- input_cost_per_1k, output_cost_per_1k
- quality_score (0–1), expected_latency_ms, priority
- locality: local for an operator-verified self-hosted endpoint on a private network. Use this only when the deployment operator controls the inference host and its network boundary.

Unset cost and quality metadata use conservative neutral defaults; the router does not invent provider pricing or claim measured quality. Latency estimates are refined using observed successful-call latency.

## Operational guarantees

- Health checks are explicit and do not run during synchronous status reads.
- Repeated failures open a provider circuit; the cooldown permits a half-open probe/attempt.
- Timeouts are bounded per provider attempt and fallback uses exponential backoff.
- Authentication/configuration failures are not retried as transient errors.
- Failover is prohibited after output begins, preventing duplicate or mixed partial answers.
- API keys are not included in provider status metadata.

The native adapter wire formats remain in backends.py; adding tool calling, JSON-schema response formats, or new modalities requires implementing the feature in that adapter before advertising the capability. Capability metadata alone never upgrades an adapter's actual support.
