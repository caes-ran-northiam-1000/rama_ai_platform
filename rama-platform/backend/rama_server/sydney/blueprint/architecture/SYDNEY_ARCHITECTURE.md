# Sydney application architecture

## Architectural invariant

Sydney is a layer within Rama, not a separate Rama.

```text
One backend
One runtime daemon
One account system
One knowledge corpus
One credential store
One activity log
One primary product experience
```

## Layered architecture

```text
┌──────────────────────────────────────────────────────────────┐
│ Sydney experience layer                                       │
│ Projects · Documents · Research · Sources · Speech · Export   │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│ Sydney application services                                    │
│ Workspace · Retrieval · Documents · Jobs · Tools · Evaluation  │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│ Rama platform services                                         │
│ Accounts · Authorization · Knowledge · Feedback · Models       │
└──────────────────────────────┬───────────────────────────────┘
                               │
┌──────────────────────────────▼───────────────────────────────┐
│ Shared runtime daemon                                          │
│ GGUF / Transformers / Ollama / local inference                 │
└──────────────────────────────────────────────────────────────┘
```

## Module ownership

| Module | Owner | Responsibility |
|---|---|---|
| `sydney.workspace` | Sydney | Projects, chats, documents, exports |
| `sydney.retrieval` | Sydney | Hybrid retrieval, reranking, citations, conflicts |
| `sydney.documents` | Sydney | Parsing, chunking, indexing, summarization |
| `sydney.jobs` | Sydney | Durable background work |
| `sydney.tools` | Sydney | Tool registry, permissions, invocation audit |
| `sydney.plugins` | Sydney | Plugin lifecycle and permission enforcement |
| `rama_server.accounts` | Rama | Users, sessions, recovery, API keys |
| `rama_server.rag` | Rama | Canonical retrieval and knowledge indexing |
| `rama_slm.runtime_daemon` | Rama | Model ownership and inference |
| `rama_data_room` | Rama | Canonical knowledge and feedback storage |

## Integration rules

1. Sydney must call Rama services through stable adapters.
2. Sydney must not duplicate account, retrieval, model, or data-room logic.
3. Sydney must not directly load model weights.
4. Sydney must not bypass daemon ownership.
5. Sydney must not mutate canonical knowledge files in place.
6. Sydney must not automatically trust feedback.
7. Sydney must preserve user isolation at every boundary.
8. Sydney must use feature flags for every substantial capability.

## Process topology

```text
Browser / desktop client
        │
        ▼
rama_server :8798
        │
        ├── Sydney API
        ├── Rama API
        ├── SQLite stores
        └── Background workers
                    │
                    ▼
          Shared runtime daemon
                    │
                    ▼
             Local model runtime
```

## Future-proofing

Sydney must support future Rama development without a rewrite:

- New model backends through the existing model contract.
- New retrieval methods through retrieval adapters.
- New document formats through parser plugins.
- New tools through the tool registry.
- New client surfaces through the same API contract.
- New evaluation methods through the evaluation registry.
- New agent capabilities through permissioned tool use.
- New collaboration features through project membership and role expansion.

## Migration strategy

Sydney must use a strangler-pattern migration:

1. Add Sydney alongside existing Rama.
2. Run Sydney in shadow mode.
3. Enable Sydney features per user or per flag.
4. Promote proven features to default.
5. Archive legacy paths only after parity and user adoption.
6. Never delete a working path without a documented migration and rollback plan.
