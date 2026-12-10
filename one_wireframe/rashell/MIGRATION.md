# Rashell migration

This records where each file from the Rama shell (v4/v5) ended up and its
current status. "Done" means the code is in the new location and nothing
refers to the old one.

| Old path | New path | Status | Notes |
|---|---|---|---|
| `rama_shell_v5/*` | `src/rashell/*` | done | canonical package name |
| `app.py` | `app/application.py` | done | bootstrap lives in `app/` |
| `shell.py` | `shell/main_window.py` | done | |
| `testing.py` | `testing/legacy.py` | done | old helpers kept; new tests use pytest in `tests/` |
| `platform.py` | `platform/` | done | no stdlib conflict: the code does not import the stdlib `platform` module |
| `core/secrets.py` | `core/secrets.py` | done, name kept | rename dropped; keyring service is now `rashell:<ns>` with a read fallback to `rama-shell-v5:<ns>` |
| `_composer/*` | `_composer/*` | kept in place | not moved to `extras/`; stays a package-level feature |
| `font_browser.py` | `devtools/font_browser.py` | done | development-only tool |
| `rama_shell_v4` (chrome) | `shell/`, `chrome/` | done (1.2.0) | native title bar by default (frameless opt-in), shared sliding pill for workspace tabs |

## Names kept on purpose

- Environment variables `RAMA_SHELL_NO_TRANSLUCENCY`, `RAMA_SHELL_NO_BACKDROP`
  and `RAMA_SHELL_NO_FRAMELESS` keep their names so existing setups still work.
- Theme-pack, profile and config-backup file formats keep their `rama-shell-*`
  identifiers so files exported from 1.0.x still import.

## Decisions

- The package is built from `src/rashell`.
- Existing implementation files were copied into the new package before any
  deletion so import behavior could be checked incrementally.
