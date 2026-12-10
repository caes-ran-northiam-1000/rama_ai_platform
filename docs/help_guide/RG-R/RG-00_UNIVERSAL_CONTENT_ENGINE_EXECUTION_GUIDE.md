# RG-00 — Universal Content Engine Execution Guide

Plan 11 deliverable. One canonical content model serving ingestion,
rendering, persistence, knowledge, Studio and export — verified against
source at commits `ad07ad2e`..`680d2f2f` on `cathy_700`.

## 1. Canonical architecture

```
SOURCE → v5/intake (register/capture/import/index)
       → v5/parse normalize_file → NormalizedDocument
         (typed blocks + Locator + ProvenanceRecord)
       → v5/content/extract.py → ContentBlock[] + provenance
       → v5/content/documents.py → durable revisions
       → RichBlocks.tsx (shared renderer) / export_document()
```

Chat stream path (pre-existing, verified): `routers/chat.py` rich_stream
→ `BlockProducer` → `StreamEvent`s → `RichReducer` → `RichBlocks` →
persisted `data.blocks` → reload via `toMessage`.

## 2. Module ownership (verified)

| Concern | Owner |
|---|---|
| Protocol schema/reducer | `backend/rama_server/v5/content/protocol.py` |
| Frontend mirror | `frontend/src/lib/rich/protocol.ts` |
| Stream production | `v5/content/producer.py` |
| Extraction→blocks | `v5/content/extract.py` (RG-G) |
| Transforms | `v5/content/transform.py` (RG-F) |
| Documents store | `v5/content/documents.py` |
| Document API | `routers/v5_documents.py` (`/api/v5/documents*`) |
| Renderer | `frontend/src/components/chat/RichBlocks.tsx` |
| Studio UI | `frontend/src/components/studio/StudioDocuments.tsx` |

## 3. ContentBlock contract (`v5.content/1`)

`block_id` stable · `type` ∈ ~50 BLOCK_TYPES · `state`
streaming|complete|error · `text` ≤200k · `data` · `provenance` ·
`truncated`. Unknown types → `unknown` + `_original_type`. Hard caps:
500 blocks/doc, 25MB assets.

## 4. Extraction & provenance (RG-G)

`SourceIntakeService.normalized_document(source_id, principal)` returns
the `NormalizedDocument` — persisted `ProvenanceStore` payload when
indexed, else on-demand `try_normalize_file` on captured snapshot bytes.
`normalized_to_blocks()` maps HEADING/PARAGRAPH/LIST_ITEM/TABLE/CODE →
canonical types; every block carries `provenance.origin='extraction'`,
`source_id`, `content_hash`, `output_hash`, `extraction.{method,
version,status,kind}`, `locator.{page,section,char_*}`, `source_meta`.
Degraded statuses prepend an honest `warning` block. Deterministic ids:
`ext-<output_hash>-<idx>`.

Endpoint: `POST /api/v5/documents/from-source {source_id,title?,project_id?}`
— intake read authz inside service; doc scope via ProjectService.

## 5. Renderer coverage (RG-C)

`RichBlocks.tsx` REGISTRY now has an explicit entry for EVERY
`BLOCK_TYPES` member (J6 e2e asserts this source-level). Families:
MD-types → Markdown; fence types → sanitized fence components; table/
data_grid → safe tables; image/gallery → authorized asset cards;
audio/video/document → native player or honest missing state;
chem/music → notation preview; GenUI (button…map) → read-only "preview
only" chips — NO fake interactivity; artifact → card; unknown →
disclosure. `BlockErrorBoundary` isolates per-block render crashes.

## 6. Transform contract (RG-F)

`v5/content/transform.py`: `TransformRequest{operation_id, operation,
document_id, blocks, params}` → `TransformResult{status:
ok|partial|failed|unsupported, blocks, warnings, lossy}`.
Operations: `revalidate`, `annotate`, `to_text` (declared lossy),
`merge`. Identities preserved; new blocks get `blk-` ids; every output
block gains bounded `transform_chain` lineage. Endpoint:
`POST /api/v5/documents/{id}/transform` (new revision by default;
original untouched on failure) + `GET /api/v5/documents/transforms`.

## 7. Exports (RG-H)

`export_document(doc, fmt)` in documents.py: `markdown|html|text` +
`pdf` (fpdf2), `docx` (python-docx), `xlsx` (openpyxl — Tables sheet +
Content sheet). Authz via `_doc_authz`; failures return 4xx, never
mutate revisions. Verified by parsing outputs back (pypdf/docx/
openpyxl) in tests.

## 8. Flags & config

`v5.content_documents` (config `content_documents_v1`) gates
`/api/v5/documents*`; `v5.source_intake` additionally required for
`from-source`. Both enabled in repo `config.json` and e2e
`global-setup.ts`.

## 9. Test & E2E map

- `tests/test_v5_content_{protocol,producer,rich_stream}.py` — 34
- `tests/test_v5_content_documents.py` — 12 (service, authz, export
  parse-back, transforms)
- `tests/test_v5_content_extract.py` — 5 (mapper + from-source)
- `frontend/e2e/documents.spec.ts` — 3 journeys (slice 1)
- `frontend/e2e/content_engine.spec.ts` — 5 journeys J1/J4/J5/J6/J7

## 10. Known limitations

- Echo backend may persist asset blocks without answer prose →
  "Save as document" button appears only when `message.blocks` non-empty
  (honest, by design).
- GenUI blocks are preview-only — no action contract exists yet.
- chem/music render as text previews, not rendered notation.
- PDF export is text/table-faithful but not pixel-faithful to the
  web renderer (no embedded rasterization of charts/mermaid).
- XLSX represents non-tabular blocks as text rows — declared, not
  silent.
