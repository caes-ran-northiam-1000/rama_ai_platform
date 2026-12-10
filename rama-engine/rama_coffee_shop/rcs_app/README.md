# Rama Coffee Shop — modular package (report_900)


> **Repository classification:** Standalone local desktop chat application, separate from the web platform. **Scope:** Rama Coffee Shop component for rcs app.

Split from `ignore/rcs_standalone.py` into a folder; report_900 fixes applied
to internals without changing the product surface.

## Modules
- `_core.py` — CoffeeBackend/ModelManager glue, design tokens, settings,
  Store (validated IDs + path containment + content search + atomic writes),
  Knowledge (persistent BM25 index + chunk metadata), Engine, build_prompt,
  GenWorker, `stream_raw` (verbatim prompt path — A1/A2 fix)
- `_chat.py` — chat widgets (AutoText incremental markdown, CodeBlock,
  sources accordion w/ click-preview, Composer, ChatPage, status signals,
  perf stats tokens/elapsed/tok-s)
- `_drawer.py` — ConversationsDrawer
- `_pages.py` — KnowledgePage + FullModelsPage (grouped config, engine
  capability matrix, model inventory scan, preflight health check,
  background load/download workers)
- `_shell.py` — CoffeeShell(AppShell): chat main page + Knowledge/
  Configuration/Themes rail pages, verified shutdown (A6)

## report_900 fixes applied
A1/A2 single prompt path (stream_raw) · A4 dead controls gated ·
A5 load/download off UI thread · A6 verified shutdown + unload guard ·
A7 store path validation + atomic-write logging · source parity records ·
persistent KB index · chunk metadata · source preview · capability matrix ·
model inventory · preflight checks · regen/retry

## Run / test
- `python -m rama_coffee_shop.rcs` (GUI) · `python -m rama_coffee_shop.rcs_app`
- `./.venv/bin/python -m pytest tests/rcs_app/ -q` — 8 tests

---

*Last updated: 2026-11-27*
