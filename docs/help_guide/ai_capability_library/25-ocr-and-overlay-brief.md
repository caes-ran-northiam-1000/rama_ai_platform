# OCR extraction and overlay

**Status:** Proposal-only brief; no implementation code supplied.

## Purpose
Represent OCR as spans with image/page identity, bounding boxes, reading order, language, confidence and engine/version. Align overlays to source pixels; provide accessible text and user corrections without modifying the original image.

## Dependencies and proof
Needs OCR service, page model, overlay renderer and provenance. Test scans, columns, rotation, mixed scripts/Devanagari, low confidence, missing regions, zoom alignment and correction history.

## Adoption rule
Keep OCR extraction, visual inference and user correction as distinct data layers.

## Portability
This capability can help other AI systems when adapted to their own permission, privacy, persistence, evaluation and operational contracts. A proposal is not an implementation or authorization.
