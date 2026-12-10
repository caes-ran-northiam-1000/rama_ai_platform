# components/models

V5 Models admin page — model backend management.

- `ModelsPage.tsx` — active backend/model KPIs, generation queue,
  backend tabs (Ollama, OpenAI-compatible, llama.cpp, Transformers,
  Rama SLM, Rama Daemon, Echo), profiles CRUD, embedder control,
  daemon connect/disconnect, health check.
  Wired to `/api/models/*` (admin-only).
