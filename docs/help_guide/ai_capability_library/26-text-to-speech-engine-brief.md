# Text-to-speech engine

**Status:** Proposal-only brief; no implementation code supplied. **Scope change:** the source explicitly says Grace Plan Max excluded audio.

## Purpose
Before implementation, record an ADR defining provider/local execution, languages, streaming, caching, retention, cost and controls. Separate ordinary TTS from voice cloning; cloning requires explicit consent and abuse controls.

## Dependencies and proof
Needs provider gateway, rich-block text extraction, audio artifact contract and privacy policy. Test languages, chunking, cancellation, autoplay restrictions, account isolation, retention, consent and provider outage.

## Portability
This capability can help other AI systems when adapted to their own permission, privacy, persistence, evaluation and operational contracts. A proposal is not an implementation or authorization.
