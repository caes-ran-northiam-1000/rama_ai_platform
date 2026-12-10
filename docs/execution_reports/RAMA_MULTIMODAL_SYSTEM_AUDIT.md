# Rama Multimodal System Audit

Product intent: **to make Rama a truly great platform in both form and function capable of harnessing any models, or compute resources available**. This audit treats model and compute flexibility, clear capability routing, and graceful local fallbacks as core product requirements.

Status: incomplete; see the current audit run at the end. This inventory describes the active `rama-platform` web application; legacy applications are excluded unless called out. The local stack is served from `rama-platform/frontend` and `rama-platform/backend/rama_server`.

## Phase 1 — System inventory and known gaps

| Modality / format | Ingestion | Processing | Generation | Rendering | Export | Known gaps at audit start |
|---|---|---|---|---|---|---|
| Text / chat | `frontend/src/components/composer/Composer.tsx`; `/api/chat/stream` in `backend/rama_server/routers/chat.py` | `backend/rama_server/rag/pipeline.py` (planning, retrieval, prompt packing, stream cleanup); `v5/content` | RAG pipeline, model manager and provider gateway | `frontend/src/components/chat/StreamingMarkdown.tsx`, `Markdown.tsx`, `RichBlocks.tsx` | Copy, save-to-document, chat export | Six known frontend test failures; artifact normalization and stray artifact notices need validation. |
| Images | Composer attachment classification/OCR; backend media routes in `routers/chat.py` | `backend/rama_server/v5/media.py`; local OCR; attachment context formatting | Model vision capability is provider/model dependent; OCR text is a fallback | `RichBlocks.tsx` image/gallery blocks and media previews | Image/document assets via media endpoints | Vision API is explicitly not configured by default; actual image understanding not established. |
| Audio | Composer recording hook and audio upload/transcription endpoint | `v5/media.py`, local STT/Whisper-compatible path; browser recording | TTS in `frontend/src/lib/ttsBus.ts` and backend model capabilities | `renderers/AudioWave.tsx`, read-aloud controls | Audio/media route and artifact download | STT engine and model availability are environment-dependent; no end-to-end audio result verified yet. |
| Video | Attachment handling / media endpoints; browser-side preview paths | `v5/media.py` and ffmpeg-dependent extraction where installed | Video generation not established | `RichBlocks.tsx` video/media blocks | Media download/asset endpoints | Frame extraction and video understanding need live verification; ffmpeg is optional system dependency. |
| PDF | Upload/source intake and `pypdf` | `v5/content` extractors and document routes | RAG answer generation over extracted text | `renderers/PdfViewer.tsx`, document blocks | Document export route, PDF viewer/download | Need verify actual sample through UI and determine limits/error display. |
| DOCX | Source/upload intake; `python-docx` | `v5/content` extraction and document routes | RAG / document writing | Documents editor and rich blocks | `v5_documents.py` export; `docx` frontend dependency | Need actual roundtrip verification. |
| XLSX / CSV / JSON | Upload/composer and compute/data routes; `openpyxl` optional extra | Python parsing, compute subsystem, table artifact builder | Table/chart artifact specs and data answers | `DataTable.tsx`, `InteractiveTable.tsx`, chart renderers | CSV/TSV export buttons, workbook/document routes | XLSX dependency optional; quoted CSV and JSON row cases have newly added fixes pending edge coverage. |
| Code | Attachments and engineering/repository routes | syntax/structured tools and engineering subsystem | code answer/artifact generation | Monaco/CodeMirror renderers | code artifact/document export | Verify safe limits and UI errors in live tests. |
| Charts / plots | Tabular input, user prompt, retrieved series | `backend/rama_server/v5/artifacts.py`; frontend `artifacts/rescue.ts`; chart schemas | `_FORMAT_RULES` in `rag/pipeline.py`; chart artifact/Plotly JSON | `ChartBlock`/Recharts, `PlotlyChart`, Vega | chart CSV/PNG, artifact workspace | Native Plotly was escaping rescue; fixed, but full render/browser verification remains. |
| Tables | CSV/TSV/JSON files and structured answer output | backend `v5/artifacts.py::table_data`; frontend rescue and `TableSpec` | GFM / table artifacts | `DataTable.tsx`, `InteractiveTable.tsx`, `RichBlocks.tsx` | CSV/TSV | Prior parser split quoted data; fixed with CSV reader and JSON rows; more malformed/mixed/embedded-newline cases pending. |
| Diagrams / graphs | Prompts, graph specs, Mermaid fences | `artifacts/rescue.ts`, graph/table schemas | Mermaid format rules; artifact spec generation | Mermaid renderer, Cytoscape, XYFlow | artifact export/image copy | Model may choose Cytoscape when user explicitly asks Mermaid; should verify format compliance and direct graph payloads. |
| 3D / maps / math | Prompt or artifact spec | Zod contracts and bounded renderers | `mol3d`, map and mathplot artifact specs | 3Dmol, MapLibre, Mafs/KaTeX | artifact snapshots/downloads | Renderer stack exists; map/3D sources and external data are constrained; no E2E verification yet. |
| Documents / generated artifacts | Composer, uploads, Studio documents | `v5/content`, document service, artifact contracts | Document blocks and AI edits | RichBlocks and Studio workspace | `v5_documents.py` formats, `docx`, `jspdf`, `pptxgenjs` | Need representative roundtrip testing and explicit unsupported/corrupt-file behavior. |

### Cross-cutting control points

- API/auth/session and dev login: `backend/rama_server/routers/auth.py`, `scripts/rama_live_acceptance.py`.
- Prompt and generation pipeline: `backend/rama_server/rag/pipeline.py`, `backend/rama_server/llm/`.
- Output contracts and rescue: `frontend/src/artifacts/contract/`, `frontend/src/artifacts/rescue.ts`, `frontend/src/components/chat/fenceRegistry.ts`.
- Local processing/system prerequisites: `rama-platform/pyproject.toml`, root `requirements.txt`, `scripts/rama_stack_health.py`.
- Build/test entry points: `rama-platform/frontend/package.json`, `rama-platform/pyproject.toml`.

### Failure handling observed

- Artifact schema failures become an “Artifact unavailable” detail panel in `artifacts/host/ArtifactHost.tsx`.
- Unknown Markdown fences fall back to Markdown/code rendering; legacy JSON shape rescue is in `artifacts/rescue.ts`.
- Retrieved table/chart failures become callout blocks in `backend/rama_server/routers/chat.py::_artifact_block_events`.
- Image OCR and media transcription report local engine/unsupported states in the composer, but depend on optional system tools.
- Vite’s current production bundle exhausts the default ~2 GB Node heap; full test suite has known unrelated failures. These require diagnosis, not suppression.

## Repairs and verification log

See “Current audit run” below for the repair and verification log. No system-wide completion claim should be inferred until all phases are explicitly marked and verified.

## Current audit run — 2026-12-10 (Asia/Kathmandu)

### Environment and health

- `rama-platform/pyproject.toml` requires Python `>=3.14`; the active interpreter was Python 3.14.10. `uv` is the Python environment/package runner and was used with isolated project environments. `requirements.txt` is a pip requirements entry point; the Python project uses optional extras `gguf`, `transformers`, `epub`, `xlsx` (including `openpyxl>=3.1`) and `dev` (including `pytest>=8.3`, `ruff>=0.7`). The XLSX extra is optional and was explicitly included in the complete test run.
- `rama-platform/frontend/package.json` uses npm scripts; `package-lock.json` is lockfile v3. Node observed: v26.13.0; npm: 11.20.0. The project does not declare a Node engine range.
- System tools present: ffmpeg 9.1, Tesseract, whisper-cli, and `uv`. `python` is not an available shell alias; use `python3`.
- `python3 scripts/rama_stack_health.py` (from workspace root): daemon READY, model READY, backend READY, frontend READY at `http://127.0.0.1:5173`; liveness, model, knowledge_store, platform_db, sydney, and storage_migrations all reported `ok`.
- `python3 scripts/rama_live_acceptance.py`: PASS frontend reachable; PASS dev login and session; PASS retrieval (5 results); PASS chat streaming and citations (6 cited). This validates authenticated text/chat, not file uploads.

### Inventory corrections and verified gaps

- Image attachments are not sent to a vision model. `Composer.tsx` sets an image attachment to `unsupported` with the note: “Preview only — use ‘Extract text (local OCR)’ to process locally. No external vision API is configured.” The image remains a preview; the user must invoke local OCR to add recognized text. Therefore a question about the image itself has no image-derived context. Vision understanding remains unavailable, but the explicit UI status avoids silently pretending that the image was understood.
- Audio upload invokes the local transcription endpoint and either adds returned transcript text with engine/confidence or marks the item unsupported/failed. Actual authenticated audio upload and transcription accuracy were not exercised in this run. `whisper-cli` and a local speech binary exist, but the configured model/runtime result for a UI upload is unverified.
- Video frame extraction/understanding was not validated through the UI. ffmpeg exists, but its build lacks the `drawtext` filter; this limited synthetic fixture generation, not the app health check.
- Parser behavior was hardened as detailed below. It now reports specific errors for invalid encodings, empty/whitespace input, malformed JSON/CSV, file-byte limit, row limit, and column limit rather than silently returning no table. UTF-8/UTF-16 BOMs, quoted commas, embedded newlines/quotes, ragged CSV, mixed JSON shapes, and header-only inputs are covered by `tests/test_v5_artifact_table_parsing.py`.
- Existing integration inventory paths were checked against the active `rama-platform` tree. The frontend composer image note is verified in source; API live acceptance confirms dev login/retrieval/streaming. The full modality-by-modality UI upload, render, and export inventory remains unverified.

### Repairs made and test evidence

- Fixed six stale frontend expectations against current behavior: activity timing/details labels; correction editor’s 0–100 scales and card sections; note creation requiring “New note”; source editor wiring through the actual ProseMirror contenteditable; and Sydney shadow events not fabricating completed source status. The one source editor issue was a real accessibility gap: `RichTextEditor` now accepts an editor label and exposes it on the contenteditable. Component tests use a controlled editor mock because jsdom cannot model ProseMirror keyboard transactions.
- The six initial frontend failures and their concrete mismatches were: `ActivityPanel.test` expected “Elapsed 500 ms” but the current completed activity says “Took 500 ms”; the same test expected a “View summary for …” action where the current row exposes “About this step”; `FeedbackAnswersEditor.test` expected `.fb-answer-section` and 0–5 radios while the current editor uses `.fb-card-section` and 0–100 sliders; `FeedbackPanel.test` expected 0–5 radios and “Send feedback” while the current correction flow uses 0–100 sliders and “Submit correction”; `ShelfPage.test` expected the note title form on initial mount while the current workflow first requires clicking “New note”; `SourceDocumentWorkspace.test` could not find the editor by accessible name because the ProseMirror contenteditable lacked a label (fixed in code); `activity.test` expected a Sydney advisory event to fabricate a completed source status even though the stream handler intentionally retains conflict metadata and leaves status null. Assertions were updated only for intended current behavior; the missing editor label was fixed.
- Fixed frontend layer-boundary lint error by re-exporting `knowledgeApi` through `ramaAdapter.ts`, then importing through that adapter.
- Feedback migration now preserves an invalid legacy TSV row marker so misaligned rows cannot enter trusted feedback views. Legacy projection tests were updated to assert the retained answer and canonical `title` JSONL key.
- Table artifact parsing changed from lossy UTF-8 replacement / silent parse fallback to bounded, explicit parsing. New limits: 10 MiB, 60 data rows, 12 columns. UTF-16 is supported when BOM-marked. `TableParseError` is surfaced as a user-visible artifact callout from chat routing.
- Plotly/Cytoscape normalization previously reported as fixed was checked through code/tests; live rendered chart/graph output and format compliance were not validated in a browser session.
- No runtime dependency was added for parsing. CSV/JSON use Python standard library. For the build fix, the existing installed Plotly.js, Mermaid, and 3Dmol package UMD artifacts are copied locally by `scripts/prepare-renderer-vendors.mjs`; this adds no npm package or license obligation. Local scripts avoid remote CDN loading. Mermaid and 3Dmol test branches no longer force their full packages into the production graph. A renderer smoke test mocks the local loader failure path and confirms the UI shows a recoverable error.

### Build diagnosis and result

- Measured the initial high-heap bundle once to diagnose composition; Vite transformed 4,169 modules. The initial output contained a ~5.62 MB welcome-question JSON module, a ~4.80 MB Plotly chunk, and a ~4.60 MB Mermaid chunk. Adding `rollup-plugin-visualizer` was attempted but npm rejected the dependency tree (`@testing-library/jest-dom@8.0.0` peer range conflicts with Vitest 2.1.9); no forced install or lockfile mutation was made.
- The large welcome-question JSON is now served as a static asset and fetched by URL. Heavy Cytoscape loading is lazy. Plotly, Mermaid, and 3Dmol load from local vendor assets; manual chunking covers Mermaid/Cytoscape/Vega/PDF/export families and Vite file operations are capped.
- `npm run build` (default Node heap) now passes, including typecheck, in 17.60 seconds. Largest remaining built chunks: MapLibre 1.10 MB, OpenChemLib 1.10 MB, Vega 0.89 MB, document export 0.77 MB, TimelineView 0.67 MB, CodeMirror 0.61 MB. Vite still prints the >500 kB chunk advisory. The prior 2 GB heap OOM is resolved under default memory.

### Complete suites and lint status

- `uv run --project . --extra dev --extra xlsx pytest -q`: **2,249 passed, 4 skipped** in 370.97 s.
- Frontend `npm test -- --reporter=dot`: **29 files passed, 259 tests passed** (4.05 s).
- Frontend `npm run typecheck`: PASS (`tsc --noEmit`).
- Frontend `npm run lint`: exits 0, but reports **319 warnings** (0 errors). These include unused symbols and React hook/ref warnings; they are not clean/zero-warning.
- `uv run --project . --extra dev ruff check backend tests --output-format concise`: **fails with 1,452 pre-existing/style/security-rule findings**; Ruff reports 817 safe auto-fixes and 197 unsafe fixes. Findings span large portions of backend and tests (unused imports, formatting, possible SQL injection, process-path rules, duplicated test imports, and other rules). They have not been mass-autofixed because that would rewrite broad unrelated backend/test code and requires a separate reviewed cleanup with a full regression run. Backend lint therefore does not meet the requested zero-failure condition.

### Dev-login and modality evidence

- Authenticated page opened at the local dev frontend, showing the signed-in Northiam account and chat workspace. Screenshot captured inline in the audit handoff, but CUA did not provide a save-to-workspace path; no screenshot file is present in `docs/execution_reports/evidence/` yet.
- The browser file chooser could not be activated by the available automation surface (the hidden file input was not interactable and “Attach files” did not yield a native chooser). No UI upload was claimed or attempted through direct protected API calls.
- Generated synthetic fixtures are in `rama-platform/tests/fixtures/multimodal/` (text, CSV/JSON, Python, PNGs, WAV speech, MP4, DOCX, XLSX, malformed/empty/unsupported examples). The MP4 is a color test pattern, not a semantic video sample; PNG photo-like geometry and text-screen fixtures are not sufficient substitutes for camera photographs. These are available for the next UI run.
- Modalities still requiring authenticated upload, rendered-content verification, export/open verification, and screenshot/log evidence: images/OCR; audio transcription accuracy; video; multipage PDF; DOCX round-trip; multi-sheet XLSX; CSV/JSON through UI; code; charts; Mermaid/Cytoscape format compliance; map, 3D and math. PDF fixture generation was not completed. Error cases (unsupported/corrupt/oversized/empty/malformed CSV/JSON) remain unverified in the UI.

### Status

The active app starts and is healthy; authenticated text chat/retrieval, full Python tests, full frontend tests, TypeScript check, and default-memory production build pass. Table parsing now has bounded, explicit failures. The app is **not fully verified or fully working**: browser-based modality uploads/exports and screenshot evidence remain outstanding, frontend lint has 319 warnings, backend Ruff fails with 1,452 findings, and image understanding is unavailable (preview + explicit local OCR only). The requested handoff exit conditions are not met.

## Autonomous audit continuation — 2026-12-10 (Asia/Kathmandu)

### Vision model inspection and smoke (completed)

- `default_vision/default.gguf` (167 MiB) and `default_vision/default.mmproj` (99 MiB) are opaque GGUF data files; README identifies them as SmolVLM-256M-Instruct GGUF. README metadata states Apache-2.0, English image-text-to-text, based on SmolLM2-135M-Instruct and SigLIP base patch16-512; it says they were generated with llama.cpp commit `7f4fbe5183b23b6b2e25fd1ccc5d1fa8bb010cb7`. No standalone LICENSE file was supplied. SHA-256: model `aae9358a0a5df8e9f7ec47ec21185d77aa4c0aa8c84c695778b3974afac4156e`; projector `1f0a81b8fa88671e1f4a3094356667775452a1d47c6c7214070fcab606ee51f9`.
- Host llama.cpp was `llama-server 1.1.0 (build 12774, commit 171527522)`, with `--mmproj`, `--image-min-tokens`, and `--image-max-tokens` supported. Started with the local model/projector and 64 image tokens. Server loaded both successfully. The known-image fixture response was “The dominant color in this image is red.” Request latency 0.763 s; server timings 674.3 ms prompt processing and 57.4 ms decode. `ps` reported RSS 3,808 KiB at observation (macOS RSS is not representative of GPU/shared mapped model memory); exact resource measurement remains limited. The image is synthetic, so this is a protocol smoke, not a real-photo evaluation.
- Evidence: `docs/execution_reports/evidence/vision_smoke/request.json`, `response.json`, `server.log`, `memory.txt`.

### Implementation added in this continuation

- Added `backend/rama_server/llm/vision.py`, a local-only OpenAI-compatible image adapter; configuration in `Settings` (`vision.enabled`, URL, model, model/projector paths, port; `RAMA_VISION_*` overrides); app lifespan starts/stops local `llama-server`, writes its log under the data root, and exposes provider readiness. `/api/media/vision-health` is used by the composer to show Ready only while the server responds. Image bytes and the user's question are transmitted as a data URL in the chat request and vision result becomes labeled attachment context. Image analysis error is logged and chat continues with any OCR-derived context; disabled/uninitialized vision returns an explicit 503. Existing OCR action remains available for images marked unsupported when health is down.
- Focused adapter/routing tests: **5 passed**. Frontend full suite after changes: **266 passed** in 31 files; TypeScript check passed. Python compileall passed. `scripts/rama_stack_health.py --json` reported backend/frontend/vision/daemon/model ready while the smoke server was running.
- The backend lifespan process-management path has not been exercised by restarting the live stack; the pre-existing manual smoke server occupied port 8080. A fresh-start integration run remains outstanding.

### Authenticated UI and remaining modality verification

- CUA opened the already authenticated workspace (Northiam, `localhost:5173`) and showed the composer. The attachment control did not expose a file chooser/menu and this CUA surface has no documented Playwright locator/CDP access or screenshot-to-workspace save method. No modality uploads were completed or claimed. The attempted screenshot was visible inline only and is not saved as a file; UI evidence requirement remains unmet. Protected API requests were not substituted for UI evidence.
- Therefore all listed end-to-end modalities remain **unverified**: real photograph/image answer, OCR fallback UI, audio transcript accuracy, semantic video extraction/understanding, multipage PDF, DOCX export/roundtrip, multi-sheet XLSX, CSV/JSON UI import/export, code, chart rendering/export, Mermaid/Cytoscape format selection/render/export, maps, 3D, math, and UI error handling for unsupported/corrupt/oversized/empty/malformed CSV/JSON. Current files remain largely synthetic. New open-licensed photo and speech fixtures were not obtained in this pass.
- ffmpeg 9.1 is installed; the earlier audit reports its build lacks the `drawtext` filter. No UI video extraction was attempted.

### Current limitations and exit status

- Repository staging/commit blocker: this checkout has no commits (`git log` reports the current branch has no commits yet) and all 2,945 existing repository files were pre-staged as additions at task start. Numerous unrelated existing changes are present. Creating requested phase commits would require committing the entire staged baseline; those files were preserved and no commit was created. The vision implementation files are also staged by that original state, not as an isolated reviewed commit.
- Full lint targets are not met: frontend warnings remain at the previously reported 319 (full lint was not rerun after these edits); Ruff remains at the previously reported 1,452 findings (only targeted changed paths were examined; chat router reports pre-existing warnings). No bulk auto-fix or suite reruns were done for those lint batches.
- Full Python suite has not been rerun after the continuation; baseline 2,249 passed/4 skipped is stale for the new changes. Default-memory build has not been rerun after the frontend edits. Targeted tests/typecheck above are the only current verification.
- **Audit exit conditions are not met.** Blocked items: (1) phase commits cannot be isolated safely in the zero-commit, fully staged checkout; (2) CUA attachment chooser and screenshot-file export unavailable, with no Playwright browser attachment API exposed to this session; (3) all modality-by-modality UI evidence, logs/screenshots, modality fixes, full lint remediation, post-change full suites/build remain outstanding. These are environment/workflow blockers, not modality passes.

| Modality / case | Test performed | Result | Evidence files | Commit hash |
|---|---|---|---|---|
| Local image vision smoke | llama-server request using `known-image.png`; known red dominant-color answer | Pass (model protocol smoke only; fixture synthetic) | `evidence/vision_smoke/request.json`, `response.json`, `server.log`, `memory.txt` | None — zero-commit checkout; phase commits unsafe |
| Image adapter/routing | Mocked HTTP adapter, chat routing, unavailable-provider response | Pass, 5 focused tests | Test source: `rama-platform/tests/test_local_vision_provider.py`, `test_local_vision_routing.py`; no UI evidence | None |
| Audio transcription | No authenticated UI upload | Unverified | None | None |
| Video | No authenticated UI upload or semantic fixture run | Unverified | None | None |
| Multipage PDF | No UI fixture/upload | Unverified | None | None |
| DOCX round-trip | No UI upload/export/open | Unverified | None | None |
| Multi-sheet XLSX | No UI upload/export | Unverified | None | None |
| CSV/JSON UI | No UI upload/export | Unverified | None | None |
| Code | No UI upload/render/export | Unverified | None | None |
| Charts | No UI render/export | Unverified | None | None |
| Mermaid/Cytoscape | No UI format/render/export check | Unverified | None | None |
| Maps, 3D, math | No UI render/export checks | Unverified | None | None |
| Unsupported/corrupt/oversized/empty/malformed CSV/JSON | No UI error-path runs | Unverified | None | None |

Final current counts: focused backend 5 passed; frontend 266 passed; TypeScript pass; Python full suite and production build not rerun. Lint targets not achieved (frontend previously 319 warnings; backend previously 1,452 Ruff findings). Vision measured response: 0.763 s total; 10 output tokens; response correctly identified red as dominant color. **Audit exit conditions not met.**

## Audio accuracy continuation — 2026-12-11 (Asia/Kathmandu)

- Replayed the locally generated, ground-truth `speech-grounded.wav` through `v5.media.transcribe_audio` using installed `whisper-cli`, `ffmpeg`, and `ggml-base.en.bin`.
- The returned transcript exactly matched `expected.json`: “Hello Rama. 1, 2, 3. The sky is blue.” The result reported `location: local` and `persisted: false`.
- Added `tests/test_v5_media_acceptance.py`, an integration check that skips explicitly when the local binary or model is absent. Focused run: **1 passed**; Ruff passed for the media service and acceptance test.
- This verifies one synthetic TTS sample and the local processing path. Accuracy on diverse human recordings, accents, noise, and other languages remains unverified.

## Later continuation — 2026-12-10 (Asia/Kathmandu)

### Product intent and routing decision

The user's product intent is to make Rama a truly great platform in both form and function, able to harness any available models or compute resources. For image questions, this means the selected model is used natively only when its saved profile explicitly advertises `supports_images`; otherwise the configured local SmolVLM helper supplies visual context. If neither is available, the UI retains an explicit preview/unsupported state and local OCR remains available. This avoids sending images to an unadvertised provider capability and keeps the helper as a local fallback for text-only profiles. The choice is implemented in `backend/rama_server/llm/vision_routing.py` and the chat request path.

### Evidence reconciliation

The UI evidence saved after the earlier audit section supersedes its statement that no modality uploads were completed. Playwright/system Chrome authenticated with the Dev button and set file inputs directly. Each cited run has a screenshot and log under `docs/execution_reports/evidence/ui/`; these runs must still be judged by their actual results, not treated as universal modality passes:

- Image helper on the synthetic red-square fixture: correct red answer (`ui/image-helper.png`, `ui/image-helper.log`).
- Image helper on the public-domain Wikimedia apple photo: correct apple answer (`ui/image-photo.png`, `ui/image-photo.log`).
- OCR: exact `RAMA OCR TEST 2042` extraction and saved text (`ui/ocr-text.png`, `ui/ocr-text.log`, `ui/ocr-extraction.txt`).
- Audio upload and extraction completed, but the transcript does not match independently established ground truth; accuracy remains unverified (`ui/audio.png`, `ui/audio.log`).
- CSV and JSON produced partial answers with omissions/unsupported details (`ui/csv.png`, `ui/csv.log`; `ui/json.png`, `ui/json.log`). Code response was generic and needs a fixture-grounded correctness assertion (`ui/code.png`, `ui/code.log`).
- Chart generation failed with a JSON artifact error (`ui/chart.png`, `ui/chart.log`). Mermaid rendered controls were visible, but compliance/export were not established (`ui/mermaid.png`, `ui/mermaid.log`).
- DOCX, XLSX, and corrupt-PDF attempts do not establish file processing; DOCX/PDF reported that the type must be added through Sources. Map/math captures were invalid because the automation did not send the intended prompts. Those runs remain open work.

These authenticated UI runs are meaningful evidence and replace the obsolete no-upload statement, but do not close modality requirements unless the file was actually processed, output was checked, and required export was verified. The earlier failed chart and partial CSV/JSON results remain failures.

### Current continuation results

- Routing implementation inspection confirmed explicit native image opt-in and helper fallback for text-only profiles. Focused behavior tests are being rerun along with a newly added real `llama-server` smoke test. That test uses the locally installed server and repository GGUF fixtures; it skips with an explicit reason if the server or model/projector is absent.
- Fresh process inspection found the Vite frontend still running, while the prior handoff's backend and manual vision-server PIDs were no longer present. Recheck stack health before relying on those earlier process IDs.
- The checkout still has no commit history and roughly 2,945 files pre-staged as additions, plus hundreds of working-tree changes. No broad reset or commit is safe; commit hashes remain unavailable until the staged baseline can be isolated without discarding user state.
- Audit exit conditions remain unmet. Open work includes full-suite and lint reruns after the recent cleanup, proving backend lifespan auto-launch, resolving/accurately reporting modality UI failures and remaining modalities, and safe commit isolation.

## Final continuation validation — 2026-12-10 (Asia/Kathmandu)

### Model routing, startup and fallback evidence

- Image path rule remains: native image input is used only when the selected profile explicitly sets `supports_images`; the configured local SmolVLM helper handles text-only profiles. If the helper is down, the composer marks the image unavailable and retains local OCR.
- Added a real `llama-server` integration test that starts a separate local GGUF server, submits the known red-square fixture, checks the answer, and skips with a concrete reason if the executable or GGUF/projector is absent. Focused provider/routing run: **10 passed** in 94.71 s. Added a lifespan regression test for missing model assets; it verifies the server health endpoint is checked once instead of waiting through 30 pointless polls: **1 passed** in 0.18 s.
- A clean local backend instance on port 8799 started `llama-server` itself. The initial `GET /health` returned 503, then 200 about one second later; Rama logged its model ready and Uvicorn listening. The known red-square request returned “The dominant color of the square is red.” in **0.464 s**. Captured server RSS was **331,104 KiB**; this includes mapped/shared memory and is a process-level observation, not a complete host/GPU memory measurement. Evidence: `evidence/ui/backend-lifespan-retry.log`, `evidence/vision_smoke/vision-server-autolaunch.log`, and `evidence/vision_smoke/autolaunch/{request.json,response.json,memory.txt,stack-health.json}`.
- The isolated autolaunch app's `/api/ready` returned 503 because its temporary Echo-model config did not include an active vector store. Its vision health was true, as were frontend and the local runtime daemon checks. The first startup attempt used port 8798 and correctly logged `address already in use` because the Launchpad-managed backend already owned it; the successful retry used port 8799. No existing backend or user data was stopped or reset.
- Authenticated UI with the helper unavailable: uploaded `ocr-text.png` through the chat composer. The composer clearly displayed “Vision model unavailable” and the local OCR action. `POST /api/media/ocr` returned 200, and Save extraction downloaded the exact text `RAMA OCR TEST 2042`. Evidence: `evidence/ui/image-helper-down.png`, `image-helper-down.log`, `image-helper-down-ocr.png`, `image-helper-down-ocr.log`.
- A fresh authenticated UI math-plot attempt requested the quadratic `y=x^2`, `xrange=[-2,2]`, `yrange=[0,4]`. The generated response instead wrapped a Plotly object in malformed nested fence JSON; the UI showed `failed json`. This is a confirmed format failure, not a math-plot pass. Evidence: `evidence/ui/math-rerun.jpg`, `math-rerun.log`.

### Latest validation snapshot

- Python full suite from `rama-platform/`: **2,262 passed, 4 skipped** in 912.24 s. This run started before the final lifespan fast-fail test was added; that new test separately passed. A final post-change full-suite rerun remains open.
- Frontend full suite, single worker: **373 passed** across 44 files. A parallel run had 2 PDF parser failures (`pdf-lib` received `NaN`); the isolated PDF file then passed all 6 tests and the serialized full suite passed. The interaction is a parallel-suite flake candidate and remains documented.
- `npm run typecheck`: pass. `npm run build`: pass in 46.43 s, with the existing >500 kB chunk advisory.
- Frontend `npm run lint -- --max-warnings 0`: **0 errors, 315 warnings**, so the command exits nonzero. The warning distribution is: unused variables 152; state updates in effects 42; react-refresh exports 38; ref usage 35; exhaustive dependencies 32; remaining rules 16. No blanket rule suppression was added. Fixing the owner-module ESLint override removed five false-positive/error findings; export modules may now import their owned dependencies. One `exportJob` timer is `const`.
- Backend full Ruff: **625 findings**, 196 unsafe fixes available. Targeted Ruff on the new lifespan/integration tests and touched app/provider files passed; the workspace-wide target remains open.

### Final modality table

| Modality / case | Test performed | Result | Evidence paths | Commit hash |
|---|---|---|---|---|
| Image understanding | Authenticated UI synthetic red square and public-domain apple photo through local helper | Pass for those two fixtures | `evidence/ui/image-helper.png`, `image-helper.log`, `image-photo.png`, `image-photo.log` | None; unsafe pre-staged checkout |
| Local vision server | Real llama.cpp integration smoke and backend-lifespan auto-launch with known red-square answer | Pass; local only | `evidence/vision_smoke/{request.json,response.json,server.log,memory.txt}`, `evidence/vision_smoke/autolaunch/*`, `evidence/ui/backend-lifespan-retry.log` | None; unsafe pre-staged checkout |
| Unsupported image / OCR fallback | Helper unavailable in authenticated UI, run local OCR, download extraction | Pass; exact text verified | `evidence/ui/image-helper-down.png`, `image-helper-down.log`, `image-helper-down-ocr.png`, `image-helper-down-ocr.log` | None; unsafe pre-staged checkout |
| Audio | Authenticated upload/transcription and Save extraction; no verified ground truth for WAV | Processing/export worked; accuracy unverified | `evidence/ui/audio.png`, `audio.log` | None; unsafe pre-staged checkout |
| Video | No authenticated semantic video run | Unverified | Existing color-pattern `tests/fixtures/multimodal/clip.mp4` is insufficient | None; unsafe pre-staged checkout |
| Multipage PDF | No valid multipage PDF uploaded through Sources | Unverified; corrupt-PDF composer attempt was unsupported | `evidence/ui/pdf.png`, `pdf.log` | None; unsafe pre-staged checkout |
| DOCX round-trip | Composer showed file type unsupported; no Sources export/reopen | Unverified | `evidence/ui/docx.png`, `docx.log` | None; unsafe pre-staged checkout |
| Multi-sheet XLSX | No verified Sources import/export | Unverified | `evidence/ui/xlsx.png`, `xlsx.log` | None; unsafe pre-staged checkout |
| CSV / tables | Authenticated CSV prompt plus parser tests | Partial UI accuracy failure; quoted/multiline details omitted | `evidence/ui/csv.png`, `csv.log`; `rama-platform/tests/test_v5_artifact_table_parsing.py` | None; unsafe pre-staged checkout |
| JSON | Authenticated JSON prompt plus parser tests | Partial UI accuracy failure; unsupported details included | `evidence/ui/json.png`, `json.log`; `rama-platform/tests/test_v5_artifact_table_parsing.py` | None; unsafe pre-staged checkout |
| Code | Authenticated Python attachment and prompt | Partial; generic answer, correctness not established | `evidence/ui/code.png`, `code.log` | None; unsafe pre-staged checkout |
| Charts | Authenticated chart request; output displayed `FAILED json` | Failure; no valid chart/export | `evidence/ui/chart.png`, `chart.log` | None; unsafe pre-staged checkout |
| Mermaid / Cytoscape | Mermaid controls visible; no verified format compliance/export; Cytoscape not run | Partial / unverified | `evidence/ui/mermaid.png`, `mermaid.log` | None; unsafe pre-staged checkout |
| Maps | Previous automation did not send intended prompt | Unverified; earlier capture invalid | `evidence/ui/map.png`, `map.log` (invalid run) | None; unsafe pre-staged checkout |
| 3D | No authenticated rendered molecule run | Unverified | None | None; unsafe pre-staged checkout |
| Math | Authenticated quadratic plot request | Failure; model returned Plotly wrapper and UI showed `failed json` | `evidence/ui/math-rerun.jpg`, `math-rerun.log` | None; unsafe pre-staged checkout |
| Error cases | Parser unit tests cover malformed/empty/size cases; no matching UI run for each | UI cases unverified | `rama-platform/tests/test_v5_artifact_table_parsing.py`; `tests/fixtures/multimodal/{bad.csv,bad.json,empty.csv,unsupported.bin,corrupt.pdf}` | None; unsafe pre-staged checkout |

The checkout still has no commit history and the original index contains roughly 2,945 staged additions plus unrelated working-tree changes. No reset, blanket staging change, or initial snapshot commit was made. Phase commit hashes are therefore unavailable and must not be inferred.

### Final verification update

- Backend full suite rerun after the lifespan test: **2,263 passed, 4 skipped** in 500.44 s. This supersedes the earlier stale count above.
- Frontend full suite after the artifact-rescue change: **376 passed** across 44 files. TypeScript and production build pass; the production build retains its existing large-chunk advisory.
- Frontend lint: **0 errors, 315 warnings**. Ruff: **625 findings**, including 196 unsafe-fix suggestions. These remain workspace-wide cleanup tasks.
- Artifact rescue now unwraps a valid nested typed artifact inside a `failed json`-style wrapper; the new focused test passes. The authenticated math UI rerun after this parser change did not complete because the browser page closed after sign-in/navigation. Therefore the math artifact generation/export outcome remains open; the prior confirmed math format failure is still the latest saved UI evidence.
- The saved UI evidence and modality table above remain the basis for modality status. The image helper and OCR fallback are verified for the listed fixtures. All listed partial failures and unverified modalities remain open.

**Audit exit conditions are not met.** Remaining work: zero-warning frontend lint; zero-finding Ruff; successful chart and math artifact generation/export in authenticated UI; authenticated verification of video, valid multipage PDF, DOCX/XLSX round-trip, Cytoscape, maps, 3D, audio accuracy, and remaining UI error cases; and safe phase commits after the staged baseline can be isolated. Full backend/frontend suites, typecheck, and production build are current and passing.
