#!/usr/bin/env python3
"""Rama Launchpad Master Edition — compatibility entry point."""
from __future__ import annotations
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
def main() -> int:
    from rama_launchpad_core.ui.legacy_window import main as run
    return run()
if __name__ == "__main__":
    raise SystemExit(main())
