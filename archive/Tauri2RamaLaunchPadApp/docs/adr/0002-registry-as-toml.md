# ADR 0002: Registry as TOML data

Status: Accepted.

The app list is data, not code: `apps/registry/apps.toml`, validated by `apps.schema.json`
and bundled into the app. Placeholders (`${ROOT}`, `${PY}`, ...) are expanded at load time.
Users change the list through `~/.rama_launchpad/apps.json` (hide, override, add). Locked
fields (`key`, `kind`) cannot be overridden. See docs/registry.md.
