# Rama Platform

`rama-platform/` is the canonical V5 web product and main Rama web experience
in this repository: a FastAPI server and the React single-page application in
`frontend/`. In local development, the V5 UI runs at `http://localhost:5173/`
and uses the backend API at `http://127.0.0.1:8798`. It is a distinct
Python distribution (`rama-platform`, versioned in this directory's
`pyproject.toml`) from the root `rama-slm` desktop/local-model package.

## What is here

| Path | Responsibility | Status |
|---|---|---|
| `backend/rama_server/` | FastAPI app, auth, APIs, domain services, model adapters, RAG, and persistence | Canonical web backend |
| `backend/rama_server/sydney/` | Integrated workspace/project, organization, notification, connector, and durable-job services | Active, feature-gated where configured |
| `backend/rama_server/v4/` and `backend/rama_server/routers/v4*.py` | V4 domain APIs and routers | Integrated, feature-gated server code; not an archived UI |
| `frontend/` | React/Vite web UI consuming the backend APIs | Sole canonical web frontend |
| `deploy/` | Example configuration and deployment/service assets | Operational support; review machine-specific settings before use |
| `tests/` | Platform tests | Tests only |
| `legacy-fixes/` | Historical patch set for an older `webapp/` tree | Reference only; not applied to the canonical frontend |

`../archive/legacy-rama/_old_web_app_v4/` contains the retained V4 design. It
is not the primary UI; Rama Launchpad exposes it under **Old Frontends** as an
open-only link at `http://127.0.0.1:8798/` when the backend is configured to
serve that build. `docs/v4/` is a historical design/evidence archive, while
`backend/rama_server/v4/` is code integrated into this server. These similarly
named paths have different roles.

## Install and run

Python 3.14 is declared by the package manifest. From this directory:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -e '.[dev,gguf,pdf-ocr,image-heic,pptx,xlsx]'
.venv/bin/rama-server serve
```

In another terminal:

```bash
cd frontend
npm ci
npm run dev
```

For local OCR and audio/video sidecars, install their native tools on the host
and make them available on `PATH`. On macOS, for example:

```bash
brew install tesseract ffmpeg
```

On Debian/Ubuntu, install `tesseract-ocr` and `ffmpeg` with the system package
manager. `ffprobe` is typically included with FFmpeg. On Windows, install
Tesseract and FFmpeg and verify `tesseract`, `ffmpeg`, and `ffprobe` resolve
from the environment used to launch Rama; Windows support is not yet validated
by the project test suite. The `pdf-ocr` Python extra supplies the PDF raster
renderer; the external Tesseract executable performs OCR. Audio transcription
also needs a `whisper.cpp` CLI and a model configured via `RAMA_WHISPER_MODEL`.
The optional `image-heic` extra installs the HEIF decoder used to normalize
HEIC/HEIF originals for vision models and local OCR.

For network or service deployment, use [`deploy/README.md`](deploy/README.md)
and its environment examples. Keep local secrets, credentials, databases, and
user uploads out of Git. Configure the data root and feature flags explicitly
for the environment rather than assuming a developer's local state.

## Feature boundaries

- The backend is authoritative for identities, authorization, project/tenant
  scope, jobs, and durable state. The browser is a client, not a second store.
- Routes and features can be flag-gated. Inspect the active configuration and
  the relevant route/service before treating a design document as a live
  capability.
- V4 APIs remain integrated server modules behind their flags. This does not
  make the old V4 frontend current.
- `frontend/README.md` describes the live UI boundary. The separate
  `rama_data_workbench/`, `rama_coffee_shop/`, and other PySide6 tools are not
  alternate web clients in this package.

## Multimodal architecture and current coverage

The target flow is:

```text
CLI / Python / HTTP / WebSocket
        -> typed message parts and bounded file adapters
        -> format extractors and modality sidecars
        -> capability-aware routing
        -> local or remote model/provider adapters
        -> typed content blocks, stream events, and export renderers
```

The canonical stream protocol has typed chart, image, audio, video, document,
and text blocks. The model-message contract now has corresponding typed parts;
existing OpenAI-compatible, Anthropic, Gemini, and text-only adapters explicitly
reject parts they cannot encode. Anthropic and Gemini adapters accept native PDF
parts; other supported documents use bounded extraction and OCR where available.
Extracted document text, transcripts, and chart descriptions can be represented
as text fallbacks. Model profiles may declare canonical capabilities
(`vision`, `document-in`, `audio-in`, `audio-out`, `video`, `image-gen`,
`embeddings`, and `tool-use`) in `config.capabilities`; legacy
`supports_images` and `embedding_model` fields remain supported. Routing
intersects each model declaration with the selected adapter's encoding
capabilities before forwarding image or native PDF parts; check
`/api/v5/capabilities` for live runtime status.

Chat attachment originals are stored in the owning account's data directory
(25 MB per file, 250 MB total per account), referenced by user messages, and
removed when their last linked conversation is deleted. Attachments have
owner-checked metadata and content routes. Message attachment buttons open a
responsive preview drawer backed by the MIT-licensed preview-kit source
vendored at `frontend/src/vendor/preview-kit`. It detects file types from names
and signatures and previews text/code, Markdown, HTML, PDF, DOCX, XLSX/CSV,
PPTX, images, audio, video, archives, and supported 3D files; unsupported or
failed previews retain a download fallback. The **Files & Attachments**
workspace lists chat attachments and saved artifacts, groups them by file
type, and links attached files back to their conversations. Account data
exports include each retained original file as base64 alongside its metadata
and extracted text.

| Modality | Current tested path | Important boundary |
|---|---|---|
| Text | Streaming chat and structured JSON/content blocks | WebSocket parity and tool-use interoperability are not complete. |
| Documents | Text, Markdown, HTML, CSV/TSV, JSON/JSONL, PDF, DOCX, XLSX, PPTX (slide text, tables, and image descriptions); ODT/ODS/ODP (text, tables, and slide text); ZIP archives of supported files; EPUB with the `epub` extra. Original chat files are retained; Anthropic/Gemini can receive native PDF bytes, while other PDFs use bounded extraction plus up to four rendered pages through the native-image or local vision route when configured. Scanned PDF OCR is available with the `pdf-ocr` extra plus Tesseract on `PATH`. Markdown-to-PPTX generation is available through the `pptx` extra; XLSX parsing/export needs `openpyxl` (`xlsx` extra). | ZIP extraction is bounded and does not recurse into nested archives. Preview coverage depends on the vendored viewer's supported formats; unsupported formats can still be downloaded. Embedded slide charts/media extraction and arbitrary PPTX layout generation are not supported. Existing exports include PDF, DOCX, XLSX, PPTX, HTML, text, and Markdown. |
| Images | PNG/JPEG/WebP chat input through a native image-capable profile or local vision sidecar; GIF/TIFF/BMP are normalized to JPEG; HEIC/HEIF conversion is available with the `image-heic` extra. The composer exposes browser camera capture where supported, and local Tesseract OCR supports raster conversion. | General image editing and model-generated raster images are not a uniform provider capability. |
| Audio | Local speech-to-text through `whisper.cpp` plus `ffmpeg`/`ffprobe` and a configured Whisper model; transcript segments include timestamps when SRT output is available. Audio blocks and local TTS with engine/voice selection exist. | Speaker diarization, streamed audio output, and music generation are not yet a portable end-to-end contract. |
| Video | Local bounded frame sampling and FFmpeg scene-change detection through `ffmpeg`/`ffprobe`; scene frames use the image/vision route and audio tracks can use local timestamped transcription. Uniform sampling is the explicit fallback when scene detection times out or finds no changes. | Whole-video temporal reasoning, generated clips, and narrated-slide export are not end-to-end features yet. |
| Charts and diagrams | Structured chart/diagram artifacts, Mermaid rendering, and document export paths exist. | Provider-neutral interactive visualization and consistent SVG/PNG/PDF export are incomplete. |
| Hardware and deployment | Startup reports CPU affinity, RAM, working-directory disk capacity, network-interface count, NVIDIA CUDA devices, platform accelerator candidates, and optional runtime packages through the authenticated capability endpoint. llama.cpp, Transformers, Ollama, OpenAI-compatible, Anthropic, Gemini, and Rama daemon backends exist. | ROCm/Metal/CoreML/Vulkan/DirectML device verification, automatic resource scheduling, multi-GPU/multi-node orchestration, Windows validation, and portable model unloading remain incomplete. |

The startup hardware snapshot is available to authenticated users at
`GET /api/v5/capabilities/host`. It reports interface presence without probing
external network connectivity.

### Configuration examples

These are supported backend shapes; paths and model identifiers must exist in
the target environment. Capability declarations are descriptive and do not
install models or sidecars.

Small CPU-only GGUF:

```json
{
  "model": {
    "backend": "llamacpp",
    "path": "models/small-instruct-q4.gguf",
    "context_length": 4096,
    "n_gpu_layers": 0,
    "capabilities": ["text"]
  }
}
```

Hosted OpenAI-compatible provider (put the credential in supported secret
configuration, not a checked-in file):

```json
{
  "model": {
    "backend": "openai",
    "base_url": "https://provider.example/v1",
    "model": "configured-model-id",
    "capabilities": ["text", "vision", "tool-use"]
  }
}
```

For GGUF GPU offload, set `n_gpu_layers` to the desired layer count (the backend
uses `-1` for all layers) and size `context_length` for the host. The current
configuration does not expose a tested multi-GPU sharding or multi-node
scheduler; use a separately managed hosted/server provider for those setups.

### Prioritized multimodal backlog

1. **Unify execution routing:** extend the shared adapter capability contract
   to remaining modalities, complete sidecar selection, and reject unsupported
   declarations. Image and native-PDF routing now intersects model profiles
   with the selected adapter's encoding support; audio/video routes remain
   separate.
2. **Complete document formats:** add nested archive readers, OCR page controls
   and provenance, and stable PPTX/ODF exports. ZIP ingestion handles bounded,
   non-nested archives; ODF extracts document text, spreadsheet tables, and
   slide text, but not embedded media. Workaround: convert unsupported office
   formats to PDF/DOCX and split deeply nested archives before upload.
3. **Complete image workflows:** add image editing and provider-neutral image
   generation. Workaround: use existing structured image/diagram artifact
   paths for generated visuals.
4. **Portable media pipelines:** standardize audio/video input parts and
   outputs, add speaker diarization and scene-aware summaries, and make
   media engine discovery platform-neutral. Workaround: use local STT and
   frame-sampling endpoints where their dependencies are installed; split
   media exceeding the documented limits.
5. **Resource-aware runtime:** verify all platform-specific accelerators;
   schedule model residency/offload, cache intermediate results, and stream
   large assets; validate macOS/Linux/Windows/container and remote-worker
   installs. Workaround: configure a model/backend explicitly and use a hosted
   provider on hosts without suitable local compute.
6. **Complete output and extension APIs:** add provider-neutral image/video/
   audio generation, interactive charts, plugin registration, export fidelity
   tests, and CLI/Python/WebSocket parity. Workaround: use existing typed
   artifact blocks and the available PDF/DOCX/XLSX/Markdown export paths.

## Verification

```bash
.venv/bin/python -m pytest -q
cd frontend
npm run build
npx playwright test
```

Run the smallest relevant suite first. A passing build or focused E2E journey
is evidence for that check only; it is not a full release certificate. See
[`../help_guide/CURRENT_STATE.md`](../help_guide/CURRENT_STATE.md) for accepted
work and outstanding verification, and
[`../help_guide/architecture/FRONTEND_AND_BACKEND_MAP.md`](../help_guide/architecture/FRONTEND_AND_BACKEND_MAP.md)
for the broader repository map.

---

*Last updated: 2026-12-12*
