# rashell 1.2

Rashell is a themed PySide6 desktop shell. The generic shell starts with Home
and Settings tabs; applications add their own routes through `workspace_tabs`
or `WidgetShell.PAGES`. Native OS title-bar controls are used by default. The
custom frameless option is available on macOS, where Rashell supplies its own
window controls.

Workspace tabs support keyboard focus, arrow-key navigation, `Ctrl+1` through
`Ctrl+9`, and `Ctrl+Tab`. For a shared action registry, call
`shell.set_command_palette(registry)` to add the command search field and
`Ctrl+K` command palette.

Apps can enable close controls for selected routes with
`closable_workspace_tabs = ("document",)` on an `AppShell` subclass. Tabs can be
dragged to reorder by default; set `reorder_workspace_tabs = False` to disable
that behavior. Closing a non-core route removes its page, while Home and
Settings remain protected.

The Appearance settings include reduced motion, high contrast, and a
restart-required unified macOS title-bar option. Install a Qt `.qm` catalog
with `rashell.install_catalog(path, "ar")`; RTL locales automatically mirror
the application layout.

```bash
pip install PySide6
python -m rashell
```

The package exposes the established shell API from `rashell`, including
`AppShell`, `WidgetShell`, `run`, `make_shell`, themes, settings fields, and
design-system components. Apps can place controls beside the workspace row with
`add_rail_leading()` and `add_rail_trailing()`.

## Gallery and API reference

Run `python scripts/gallery.py --frame native --theme daylight` to browse the
available themes, component skins, and interactive reusable-widget samples,
including the pill scrollbar.
The `--frame custom` option is available on macOS. Regenerate the exported-symbol
API index with `python scripts/generate_api_docs.py`; the output is `docs/API.md`.

`PillScrollBar` is a `QScrollBar` drop-in with rounded track and thumb painting:
pass `PillScrollBar(Qt.Orientation.Vertical, scroll_area)` to
`scroll_area.setVerticalScrollBar()`.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

`scripts/smoke.py` imports every module and builds the shell offscreen.

## License

MIT. See [LICENSE](LICENSE).
