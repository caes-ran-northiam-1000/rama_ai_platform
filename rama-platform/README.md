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
.venv/bin/pip install -e '.[dev,gguf,pdf-ocr]'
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
reject parts they cannot encode. Extracted document text, transcripts, and
chart descriptions can be represented as text fallbacks. Model profiles may
declare canonical capabilities (`vision`, `audio-in`, `audio-out`, `video`,
`image-gen`, `embeddings`, and `tool-use`) in `config.capabilities`; legacy
`supports_images` and `embedding_model` fields remain supported. A declaration
is metadata, not proof that an execution adapter or device is available; check
`/api/v5/capabilities` for live status.

| Modality | Current tested path | Important boundary |
|---|---|---|
| Text | Streaming chat and structured JSON/content blocks | WebSocket parity and tool-use interoperability are not complete. |
| Documents | Text, Markdown, HTML, CSV/TSV, JSON/JSONL, PDF, DOCX, XLSX; EPUB with the `epub` extra. PDF/DOCX/EPUB/XLSX parsing is isolated in a worker. The chat composer can attach PDF/DOCX/XLSX/EPUB via the bounded local parser. Scanned PDF OCR is available with the `pdf-ocr` extra plus Tesseract on `PATH`. | PPTX, ODF, archives, and general PPTX generation are not supported. XLSX parsing/export needs `openpyxl` (`xlsx` extra); exports currently include PDF, DOCX, XLSX, HTML, text, and Markdown. |
| Images | PNG/JPEG/WebP chat input through a native image-capable profile or local vision sidecar; local Tesseract OCR for supported raster formats. | HEIC conversion, camera capture, general image editing, and model-generated raster images are not a uniform provider capability. |
| Audio | Local speech-to-text through `whisper.cpp` plus `ffmpeg`/`ffprobe` and a configured Whisper model; audio blocks and a TTS capability path exist. | Diarization, guaranteed timestamps, streamed audio output, voice selection, and music generation are not yet a portable end-to-end contract. |
| Video | Local bounded frame sampling through `ffmpeg`/`ffprobe`; frames can use the image/vision route and audio can use local transcription. | Whole-video temporal reasoning, scene detection, generated clips, and narrated-slide export are not end-to-end features yet. |
| Charts and diagrams | Structured chart/diagram artifacts, Mermaid rendering, and document export paths exist. | Provider-neutral interactive visualization and consistent SVG/PNG/PDF export are incomplete. |
| Hardware and deployment | llama.cpp, Transformers, Ollama, OpenAI-compatible, Anthropic, Gemini, and Rama daemon backends exist; CPU/GPU behavior is backend-dependent. | Hardware discovery, automatic resource scheduling, multi-GPU/multi-node orchestration, Windows validation, and portable model unloading are not complete. |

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

1. **Unify execution routing:** make the live capability registry drive
   adapter selection and sidecar fallback, and reject config declarations
   unsupported by the selected adapter.
2. **Complete document formats:** add PPTX/ODF/archive readers, OCR page
   controls and provenance, and stable PPTX/ODF exports. Workaround: convert
   unsupported office formats to PDF/DOCX and extract archives before upload.
3. **Complete image workflows:** add HEIC normalization, image editing and
   provider-neutral image generation. Workaround: convert HEIC to PNG/JPEG and
   use existing structured image/diagram artifact paths for generated visuals.
4. **Portable media pipelines:** standardize audio/video input parts and
   outputs, add timestamps/diarization and scene-aware summaries, and make
   media engine discovery platform-neutral. Workaround: use local STT and
   frame-sampling endpoints where their dependencies are installed; split
   media exceeding the documented limits.
5. **Resource-aware runtime:** discover CPU, memory, accelerators, and disk;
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
