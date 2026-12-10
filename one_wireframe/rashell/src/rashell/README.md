# Rashell

A themed desktop shell for PySide6 apps — **V5 is the new chrome and the
canonical package** (upgraded from `rama_shell_v4`).

## Layout

```
rashell/
├── shell/           # AppShell (main window), WidgetShell, traffic lights
├── chrome/          # title bar, left drawer, right side panel, main panel
├── app/             # entry points: make_shell(), run(), run_widget()
├── core/            # prefs, themes, colors, fonts, filters, runtime, events
├── settings/        # SettingsPage + declarative fields
├── style/           # UIStyle (QSS engine), tokens, palette, shell.qss
├── widgets/         # nav, selects, steppers, icons, tooltips, context panel
├── design_systems/  # material + fluent component kits
├── services/        # actions, command palette, log viewer, notifications,
│                    # plugins, profiles, theme editor, tray
├── platform/        # capability flags and native window backdrops
└── theming/         # motion and animation helpers
```

## The shell

The shell (`shell/main_window.py`) is a window with the **native title bar** (frameless
is opt-in) that **replaces the v4 chrome**: body card, workspace rail row with sliding pill, retractable
left drawer (Pinned/Recents) and right panel, draggable dividers, floating
panel toggle, native macOS shortcuts, and live light/dark theming.

It merges the whole v4 library: `Prefs`, `UIStyle`, all themes, the
`SettingsPage` (independent window), `SectionedNav`, widgets, and services —
with per-window runtime binding identical to `AppShell`.

Run it:

```bash
pip install PySide6
python -m rashell
```

## Library usage (unchanged API)

```python
from rashell import Toggle, Number, Choice, SettingsPage
```

`python -m rashell` launches the shell directly. Install from the project root with `pip install .`.
