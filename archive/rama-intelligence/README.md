# Rama Intelligence

Retrieval/RAG experiments and sidecars that are not part of the canonical `rama-platform` backend yet.

- `rms/` — RMS (RAG Management System) desktop client. It is a GUI client only; all `/api/*` traffic goes to the shared `rama_server` backend in `rama-platform/backend`.
- `rms/sidecars/` — RMS sidecars (Qdrant storage/run files, rerank server, watchdog). Runtime logs/PIDs under `logs/` and `qdrant_run/` are ignored.

The production RAG implementation remains inside `rama-platform/backend/rama_server/rag_master*` until a deliberate extraction is made.
