# Usage, cost estimation, and reconciliation

## Accounting contract

Rama normalizes provider-reported usage into `rama_server.llm.contracts.Usage`.
The contract preserves the backwards-compatible input/output/total token fields
and adds separate dimensions for:

- ordinary input tokens;
- cached input tokens;
- cache-write / cache-creation tokens;
- output tokens;
- reasoning / thinking tokens;
- audio input and output units;
- image input and output units;
- video input seconds; and
- provider-specific raw usage metadata.

Adapters should not double-count a dimension in the aggregate token fields.
The normalized fields are estimates of provider usage, not a claim that all
providers expose identical billing semantics. Raw metadata must be retained
when supplied so provider-specific changes can be audited.

## Cost estimation policy

Rates are configured per model/provider profile. Token rates are expressed
per 1,000 tokens; audio rates per 1,000 provider-defined audio units; image
rates per image unit; video rates per second.

An estimate is returned only when every non-zero dimension has a configured
rate. Reasoning tokens use the explicit reasoning rate when configured, or
the output-token rate when the provider bills them as output. Cache-read and
cache-write dimensions are not silently priced at the ordinary input rate.
Missing rates produce an unpriced record rather than a deceptively precise
estimate.

Provider-reported cost, when available, takes precedence over configured-rate
estimates. The source is labeled `provider_reported`, `configured_rate`, or
`unpriced`. Configured rates are estimates; they are not invoice-grade costs.

## Provider normalization

- OpenAI-compatible usage reads cached prompt tokens from
  `prompt_tokens_details.cached_tokens` and reasoning tokens from
  `completion_tokens_details.reasoning_tokens` when present.
- Anthropic usage preserves ordinary input, cache-read, cache-creation, and
  output token dimensions from the provider usage object.
- Gemini usage separates `cachedContentTokenCount`, candidate output tokens,
  and `thoughtsTokenCount`; the original `usageMetadata` is retained.
- Providers that do not expose a dimension leave it at zero. Missing usage is
  not inferred from generated text length and should remain visibly
  approximate or unpriced.

Media endpoints must preserve provider usage metadata when the provider
returns it. Until media usage is wired into durable per-request records, media
operations must not be represented as having verified token-equivalent costs.
A missing media rate or missing provider usage remains unpriced.

## Operational reconciliation

A genuine invoice reconciliation requires both (1) provider billing exports
or billing APIs authorized for the relevant provider accounts and (2) Rama
request-level usage records for the same time window. CI fixtures cannot
establish invoice parity.

For each reconciliation period:

1. Export provider usage/cost records with account, project, model, timestamp,
   request identifier (when available), currency, and billing dimensions.
2. Export Rama usage records for the same period, including provider,
   configured profile/model, request correlation ID, normalized dimensions,
   estimate, estimate source, and timestamp.
3. Normalize timestamps to UTC, model aliases to provider model IDs, and
   currency to a common currency using a documented exchange-rate source.
4. Match exact request IDs first. Where unavailable, use a documented
   composite key (provider, model, time bucket, dimensions); mark ambiguous
   matches rather than forcing them.
5. Report provider-only records, Rama-only records, duplicate candidates,
   dimension deltas, estimated-versus-billed cost deltas, and unexplained
   variance.
6. Keep source exports and the generated report immutable for auditability.
7. Repeat after pricing/model changes and investigate systematic variance.

Do not claim reconciliation is complete until authorized billing data has
actually been imported and matched. The current repository changes provide
the normalized contract, explicit pricing dimensions, and deterministic
accounting tests; provider-account access and billing exports remain external
operational prerequisites.
