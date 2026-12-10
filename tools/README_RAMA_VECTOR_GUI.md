# Rama Vector Store Manager

Standalone PySide6 desktop GUI for managing Rama's file-backed vector stores.

## Run

```bash
python3 archive/vector-me
```

From Launchpad, open **Vector Store Manager** in the Tools section. The source is
split into `vector_me/core.py`, `api.py`, `workers.py`, `theme.py`, and `window.py`.

## Features

- Pick the Rama data root and knowledge folder.
- Refresh the JSONL knowledge export from the current RMS indexed database.
- Choose or enter an embedding model and dimensions.
- Configure embedding server URL and generation batch size.
- Generate vectors in a background process with live progress and logs.
- Automatically sync indexed chunks before generation by default; uncheck this
  to generate from a manually selected JSONL knowledge folder.
- Refuse to overwrite an existing model folder.
- Activate only a `complete` manifest.
- Test the owner impulse question through Rama's normal search endpoint.
- Open the vector-store folder in macOS Finder.
- Inspect active model, complete stores, and generation status.
