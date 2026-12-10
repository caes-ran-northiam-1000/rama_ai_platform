# Multimodal fixture sources

- `real-photo-apple.jpg`: *Apple on table.jpg* by Kim Siever, sourced from [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Apple_on_table.jpg). The author released the photograph into the public domain; Commons marks it Public Domain Mark. Source file is 1536×1024 JPEG (1.79 MB). Retrieved 2026-12-10 using Commons Special:FilePath.
- `known-image.png`: synthetic solid green background with centered red square, generated locally for deterministic color QA. Not a photograph.
- `speech.wav`, `clip.mp4`, and other existing fixtures were present before this audit continuation; their current files are synthetic/local samples unless a source below explicitly states otherwise. The existing WAV's spoken wording/license has not been established in this run.
- `ocr-text.png`: generated locally in the browser for deterministic OCR fallback QA; contains the literal text “RAMA OCR TEST 2042”.
- `speech.wav`: existing synthetic fixture; spoken content was not independently sourced or recorded during this audit. The UI run produced a transcript that did not match the adjacent `text.txt`, so it is not a verified speech-accuracy sample.
