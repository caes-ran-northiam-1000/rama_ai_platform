# Rama Engine

Engine-side Python packages moved out of the repository root. Import names are unchanged; consumers still import `rama_slm`, `rama_finetuner`, and `rama_coffee_shop`.

- `rama_slm/` — local model runtime, daemon, corpus I/O, schema/data contracts, retrieval helpers, CLI (`python main.py` adds this directory to `sys.path`).
- `rama_finetuner/` — SFT/LoRA fine-tuning workbench and subprocess trainer integration.
- `rama_coffee_shop/` — local PySide6 chat shell on top of `rama_slm` and the desktop shell packages.

Project-root resolution inside these packages points at the repository root (`parents[2]` from package modules). Runtime configuration is read from `config/config.json` with `config.json` kept as a legacy fallback; admin overlays live under `config/main_configs/`.
