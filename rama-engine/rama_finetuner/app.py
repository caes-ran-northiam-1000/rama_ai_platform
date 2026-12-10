"""Compatibility imports for the PySide6 Fine Tuner."""
from .core import PROJECT_ROOT
from .qt_app import (
    RamaFineTunerApp,
    main,
    parse_args,
    parse_evaluation_settings,
)

__all__ = [
    "PROJECT_ROOT",
    "RamaFineTunerApp",
    "main",
    "parse_args",
    "parse_evaluation_settings",
]

if __name__ == "__main__":
    raise SystemExit(main())
