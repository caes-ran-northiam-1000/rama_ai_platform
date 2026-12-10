"""UI widgets for Rama Launchpad."""
try:
    from .common import _Page, _Dot, _Toast
    from .strip import _StackStrip
    from .rail import _Rail
    from .card import _AppCard

    __all__ = ["_Page", "_Dot", "_Toast", "_StackStrip", "_Rail", "_AppCard"]
except ImportError:
    # Provide stubs when PySide6 is not available
    __all__ = ["_Page", "_Dot", "_Toast", "_StackStrip", "_Rail", "_AppCard"]
    _Page = type("_Page", (), {})
    _Dot = type("_Dot", (), {})
    _Toast = type("_Toast", (), {})
    _StackStrip = type("_StackStrip", (), {})
    _Rail = type("_Rail", (), {})
    _AppCard = type("_AppCard", (), {})
