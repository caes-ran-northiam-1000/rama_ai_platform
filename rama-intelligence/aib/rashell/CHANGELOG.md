# Changelog

## 1.1.0

- The custom frameless window is now the default on every platform. There is
  no native title bar: the top rail is the title bar, it drags the window, and
  a resize grip sits in the bottom-right corner. Settings -> Appearance ->
  Window frame switches back to the native frame (restart required).
- Workspace tabs share one pill that slides to the selected tab (220 ms). The
  tab buttons no longer paint their own backgrounds. The slide is instant when
  Reduce motion is on.
- Rounded window corners come from the chrome surface on every platform. On
  Linux they need a compositing window manager to show the transparent corners.
- Keyring secrets are stored under the `rashell` service name. Secrets saved by
  1.0.x are read through a fallback and copied forward; legacy entries are not
  deleted on read.
- License changed to MIT.
- Scratch test scripts were replaced by pytest tests in `tests/`. Run them with
  `pip install -e ".[dev]"` and `pytest`. `scripts/smoke.py` still works alone.
- The source archive no longer includes `__pycache__`, `.pyc`, `.DS_Store` or
  `__MACOSX` files.
- The `window_frame` preference now defaults to `custom`. A value already saved
  as `native` stays native.

## 1.0.0

- Renamed the package to `rashell` and moved the former `rama_shell_v4`/`v5`
  code into `src/rashell`. The file mapping is in MIGRATION.md.
- Shell: top rail with pill workspace tabs, a retractable left drawer
  (Pinned/Recents), a right inspector panel with expand and collapse buttons,
  and native-style macOS traffic lights.
- Added navigation cards, visible right-drawer glyphs, and reference shell
  defaults.
- Services: command palette, log viewer, notifications, plugins, profiles,
  theme editor, and tray.
- Design-system kits for Material and Fluent components.
