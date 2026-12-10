# Changelog

## 1.2.0

- The window now uses the operating system's **native title bar** by default.
  Title, drag, snap, minimise/maximise/close and double-click zoom all come
  from the OS. The pill workspace rail is an ordinary toolbar row directly
  beneath it. `window_frame = "custom"` (Settings -> Appearance) still gives the
  frameless window; the setting remains restart-required.
- A 1.1.x install that still has `window_frame = custom` stored is moved to the
  native frame once (prefs schema 5). Choose "Custom frameless window" again to
  opt back in.
- The rail row is compact (52 px native, was 84 px) and no longer clips its
  contents. Tabs keep their natural width and scroll sideways (wheel or
  swipe) when the window is narrow; the selected tab is kept in view.
- Native mode no longer paints rounded outer window corners (the OS owns the
  window shape) and no longer creates the custom macOS traffic lights, which
  used to double up with the native ones.
- The native title text follows the page: `Settings - <app>`, or just `<app>`
  on Home (`dynamic_window_title`).
- Fixed: widgets added with `add_header_widget()` / `add_header_action()` were
  never shown when workspace tabs were enabled; they now sit at the right of the
  rail row, and the tabs stay centred.
- Fixed: the custom frame reserved the macOS traffic-light inset on Windows and
  Linux, which forced the tabs to overflow.
- New opt-in `AppShell.unified_titlebar` (macOS): draw the rail row inside the
  native title bar via the expanded client area. Off by default.
- Tests cover the native default, the custom opt-in, compact rail height, title
  following the page, header actions, scrolling tabs and the prefs migration.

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
