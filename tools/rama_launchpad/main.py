#!/usr/bin/env python3
"""Rama Launchpad — GUI by default; ``main.py list|status|start|stop`` runs the headless CLI."""
from __future__ import annotations
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

CLI_COMMANDS = {"list", "status", "start", "stop", "-h", "--help"}


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in CLI_COMMANDS:
        from rama_launchpad_core.cli import main as cli
        return cli(sys.argv[1:])
    from rama_launchpad_core.ui.legacy_window import main as run
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
