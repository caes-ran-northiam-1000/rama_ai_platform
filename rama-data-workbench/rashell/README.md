# rashell

Rashell is a themed PySide6 desktop shell. Version 1.1 keeps the existing Rama
shell chrome, widgets, themes, settings, and service integrations in a
conventional `src/rashell` package. The window is frameless by default: the
top rail holds the workspace tabs and drags the window.

```bash
pip install PySide6
python -m rashell
```

The package exposes the established shell API from `rashell`, including
`AppShell`, `WidgetShell`, `run`, `make_shell`, themes, settings fields, and
design-system components.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

`scripts/smoke.py` imports every module and builds the shell offscreen.

## License

MIT. See [LICENSE](LICENSE).
