# Registry

The registry is `apps/registry/apps.toml`. Each `[[app]]` table is one launch card.

## Fields

`key` (unique, `[A-Za-z0-9_-]`), `name`, `glyph`, `desc`, `kind`, `section`, `cmd` (argv list),
`cwd` (relative to the Rama root, or absolute), `env`, `url`, `probe` (HTTP GET, 2xx/3xx is ready),
`port`, `process_pattern` (regex over the full command line), `depends_on`, `external_stop`,
`stop` (false for open-only cards), `enabled` (false hides the card).

Kinds: `app` (GUI or CLI process), `web` (process plus browser tab), `service` (background
server), `terminal` (opens a terminal, macOS), `daemonload` (model load through the daemon),
`link` (open only).

## Placeholders

`${ROOT}` is the Rama checkout (Settings or `RAMA_ROOT`). `${PY}`, `${GUI_PY}`, `${ENGINE_PY}`,
`${PLATFORM_SERVER}`, `${TFCC_PY}`, `${NOTESIDE_PY}`, `${MAYA_PY}` are resolved to the first
existing interpreter. `${DESKTOP}`, `${HOME}`, `${NPM}`, and the `*_URL` values are also
available. `~/` expands to the home folder.

## User overlay

`~/.rama_launchpad/apps.json`:

```json
{
  "hidden": ["slm"],
  "overrides": { "rcs": { "name": "Coffee", "env": { "A": "1" } }, "vision": { "enabled": true, "probe": "http://127.0.0.1:8081/health" } },
  "add": [{ "key": "my-tool", "name": "My Tool", "kind": "app", "section": "Tools",
            "cmd": ["python3", "tool.py"], "cwd": "~/code/tool" }]
}
```

Invalid entries are skipped and reported as warnings. They never stop startup.
`key` and `kind` cannot be overridden.

## Vision card

Ships disabled, because the local vision server's port and model paths come from the
backend's own settings. Set `VISION_URL` and enable the card through the overlay once
those are confirmed for your checkout.

## Interpreter resolution

`GUI_PY` follows the same order as the Python app's `GUI_PY_CANDIDATES`: first
`/opt/anaconda3/bin/python3` if it exists, then the running Python (`python3` on PATH),
then the project venv (`PY`). The chosen candidate is recorded as `GUI_PY_SOURCE` and shown
in `rama-launchpad doctor` and in the Settings doctor panel. Each card also records which
placeholder its executable came from (`interpreter_from`), so a wrong interpreter is
visible at a glance.
