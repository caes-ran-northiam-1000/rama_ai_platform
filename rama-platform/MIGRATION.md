# Migrating from the original Rama webapp

v2 reads your existing data in place and doesn't rewrite legacy formats. You can keep the old folder as a backup and run v2 next to it.

## 1. Copy your data

```bash
mkdir -p rama-platform/runtime
cp -r  /path/to/rama_main/users            rama-platform/runtime/
cp -r  /path/to/rama_main/rama_data_room   rama-platform/runtime/
cp     /path/to/rama_main/config.json      rama-platform/runtime/
export RAMA_PROJECT_ROOT=$PWD/rama-platform/runtime
```

| Legacy item | In v2 |
|-------------|-------|
| `users/` (AccountStore SQLite + per-user JSONL memory/history) | Used directly by the same `AccountStore` code. Passwords, sessions, conversations, memory, admin keys and admin flags all carry over. |
| `rama_data_room/knowledge_source/default/*.jsonl` | Imported once (idempotent by SHA-256) into a global "Rama corpus" collection; the source files are not modified |
| `rama_data_room/feedback_store/default/feedback_default.tsv` (17 columns) | Read and appended in the same 17-column format; malformed rows are kept verbatim and reported as `malformed_rows` |
| SQLite admin audit log | Kept; new admin actions are appended to it |
| Static UI (`webapp/static`) | Replaced by the React PWA |

New data goes into `data/platform.sqlite3` (API keys, request metrics, eval runs, model profiles) and `data/knowledge.sqlite3` (collections, documents, chunks, embeddings). Both are created automatically.

## 2. Adjust `config.json`

You don't have to change anything for it to start. These changes are recommended:

- **`paths.knowledge_store`**: the old file pointed at `rama_data_room/knowledge_store/default`, which doesn't exist. v2 automatically falls back to `knowledge_source/default`. Fix the path to make this explicit.
- **Absolute paths**: replace `/Users/northiamran/...` (for example `retrieval.embedding_model`) with paths relative to the project root, so the config works on other machines.
- **`model.backend: "gguf"`**: this is treated as `llamacpp`, so it works as-is. Install the extra with `pip install -e ".[gguf]"`.
- **Add a `server` section** for network use. Copy it from `deploy/config.example.json`:

```json
"server": {
  "host": "0.0.0.0", "port": 8767,
  "public_url": "https://rama.example.com",
  "allowed_hosts": ["rama.example.com", "192.168.1.20"],
  "allowed_model_hosts": ["127.0.0.1", "localhost"],
  "registration_open": false,
  "require_email_verification": false
}
```

Your legacy `retrieval` and `generation` sections are still used: `candidate_limits`, `record_limits` and `rrf_k` are honoured.

## 3. Behaviour changes to know about

- Model load, unload and connect, evaluation, and global knowledge are now admin-only. Previously any member could change them.
- The OpenAI API no longer accepts session tokens. Create a scoped API key in Settings.
- New users are no longer forced through email verification. Set `RAMA_REQUIRE_EMAIL_VERIFICATION=true` if you have Resend set up (`RESEND_API_KEY`).
- Feedback tags are now written as JSON arrays, and newlines are escaped instead of flattened. The reader understands both the old comma-joined format and the new one.
- The feedback TSV is no longer rotated at 50 MB.
- The browse-filesystem endpoint is gone. Uploads go through Knowledge → Upload.

## 4. Check

```bash
.venv/bin/rama-server check    # prints resolved paths, HTTPS state, allowed hosts, formats and model health
.venv/bin/rama-server serve
```

Log in with your existing account. Admins should re-enter the master key once per browser session.

## Keeping the old app running

If you need the old `webapp/` for a while, apply `legacy-fixes/0001-critical-and-high-fixes.patch` to it. Even patched, keep it bound to `127.0.0.1`.
