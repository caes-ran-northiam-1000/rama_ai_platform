# Provider pricing and usage accounting

Rama stores model rates as **USD per 1,000 input/output tokens**. Rates are profile-specific because the same provider can have different model IDs, regions, inference tiers, cache policies, batch discounts, and reseller prices.

## Configure rates from the provider's current price sheet

Use the model's exact API ID and the pricing terms that apply to the credential/account. Enter the per-1K rates in the provider profile and record both the source URL and effective date. Do not copy a price from a different region, processing tier, model version, or reseller.

Official price references (check them again before changing a production profile):

- OpenAI: https://developers.openai.com/api/docs/pricing
- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- Gemini: https://ai.google.dev/gemini-api/docs/pricing

Reference examples checked on 2026-12-15 (USD, standard paid tier, before account/region-specific adjustments):

| Provider / exact model ID | Input / 1K tokens | Output / 1K tokens | Published basis |
|---|---:|---:|---|
| OpenAI `gpt-6.1-terra` | $0.001 | $0.005 | $1 / $5 per 1M tokens, standard short-context tier |
| Anthropic `claude-sonnet-5-5` | $0.002 | $0.010 | $2 / $10 per 1M tokens |
| Gemini `gemini-4-hydrogen` | $0.0015 | $0.0075 | $1.50 / $7.50 per 1M tokens, standard paid tier |

These are reference calculations, not automatic defaults or universal rates. OpenAI context length and processing tier change rates; Anthropic prompt-cache reads/writes have separate rates; Gemini free/paid, batch/flex/priority tiers and thinking tokens affect billing. The common Rama rate model currently collapses cache and reasoning dimensions into input/output buckets, so those estimates are not invoice-grade. Verify the exact model ID, context length, tier, region and account agreement before configuring a profile.

## What Rama records

- Provider usage events carry the input and output token counts returned by the provider.
- If a provider reports a request cost, Rama preserves it and marks the event `provider_reported`.
- Otherwise, Rama estimates cost from the profile's configured per-1K rates and marks it `configured_rate`.
- If a remote provider has no configured rates and does not report cost, the event is marked `unpriced`. Rama does **not** present an unknown cloud price as free.
- A maximum-cost routing constraint excludes providers whose cost cannot be estimated.
- Local adapters default to zero API-token charges, with the explicit `local_compute_excluded` basis. Electricity, hardware depreciation, hosting, and other local operating costs are not modeled.

## Known accounting limits

The current common usage contract records input/output token totals. It does not yet split cached input, cache writes, reasoning tokens, audio seconds, image tokens, batch tiers, or region-specific billing dimensions into separate cost buckets. Where those dimensions affect billing, a single input/output rate is only an approximation. Keep the source/effective-date metadata current and reconcile estimates against the provider's billing export before using them for chargeback or customer invoicing.

A provider's usage-token response is not an invoice. Rama's cumulative cost metric is a configured-rate estimate unless the provider supplies a request-level cost value.
