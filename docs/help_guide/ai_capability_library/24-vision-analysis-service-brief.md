# Vision analysis service

**Status:** Proposal-only brief; no implementation code supplied.

## Purpose
Define a provider-neutral service accepting authorized asset IDs, checking ownership before model access, recording provider/model and image revision, and returning typed observations with uncertainty and region/page locators. Keep OCR text distinct from visual inference; never invent unseen details.

## Dependencies and proof
Needs asset store, provider gateway, schema validation, safety and provenance. Test authorization, malformed images, provider outage, prompt injection in image text, low-confidence output, ordering and lineage.

## Adoption rule
Inspect the canonical vision/asset pipeline first. Do not add a parallel asset store or provider client.

## Portability
This capability can help other AI systems when adapted to their own permission, privacy, persistence, evaluation and operational contracts. A proposal is not an implementation or authorization.
