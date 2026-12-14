# Launch Me - Rama Launchpad GUI

This folder contains all the files related to the Rama Launchpad GUI application.

## Files

- **launch_me.app** - macOS application bundle created from the AppleScript
- **launch_me.applescript** - Source AppleScript file used to build the .app bundle
- **launch_me.command** - Command-line fallback launcher (double-clickable .command file)
- **rama_launchpad** -> Symlink to `/Users/northiamran/Desktop/rama_ai_platform/tools/rama_launchpad`
  - The Python application that the GUI launches
  - `main.py` - Entry point for the Rama Launchpad GUI
  - `rama_launchpad_core/` - Core application code
  - `requirements.txt` - Python dependencies
  - `tests/` - Test files

## How it works

The `launch_me.app` is a macOS application built from `launch_me.applescript`. When launched:
1. It sets the RAMA_ROOT environment variable
2. It launches the Python script at `tools/rama_launchpad/main.py` (relative to the project root)
3. It runs in the background and logs output to `runtime/launch_me.log`

The `launch_me.command` file provides a fallback command-line launcher that can be double-clicked if the .app doesn't work.

## Building the .app

To rebuild the .app from the AppleScript:
```bash
osacompile -o launch_me.app launch_me.applescript
```
