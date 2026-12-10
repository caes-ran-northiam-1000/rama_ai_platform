# Rama AI+ RAG System — Version Sydney

**Sydney** is an upgrade overlay for the existing Rama platform. It is not a
replacement repository and does not include model weights, corpora, databases,
or user data.

It adds three coordinated upgrade tracks:

1. **Core RAG upgrade** — better retrieval, reranking, citation enforcement,
   query rewriting, conflict review, and evaluation.
2. **Platform hardening** — durable background jobs, worker isolation,
   idempotency, health checks, metrics, and backup/restore procedures.
3. **Full Sydney overlay** — backend integration router, frontend source/citation
   components, configuration, operations documentation, and tests.

## What Sydney changes

Sydney is designed to be applied to the active backend:

```text
rama-platform/backend/rama_server/
```

It does **not** target the deleted `webapp/` tree or the retired
`web_workbench_v2/backend/` scaffold.

## Installation

Copy the package into the repository root, then follow:

```bash
python scripts/install_sydney_overlay.py --dry-run
python scripts/install_sydney_overlay.py --apply
```

The installer copies new files into:

```text
rama-platform/backend/rama_server/sydney/
```

It does not overwrite existing source files. Integration instructions are in
`INTEGRATION.md`.

## Runtime dependencies

The core package uses only Python standard-library modules. Optional production
dependencies are documented in `requirements-sydney.txt`.

## Safety rules

- Canonical knowledge remains separate from feedback.
- Feedback is not retrieval-eligible until explicitly trusted.
- Citations may reference only source IDs supplied to the generator.
- Generated answers must distinguish record-supported claims from general knowledge.
- No user data, secrets, model weights, or databases are included in this package.
