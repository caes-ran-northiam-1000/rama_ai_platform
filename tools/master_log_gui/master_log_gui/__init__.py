"""Master Log GUI — one window for Rama's backend + frontend activity (AI chat and RAG included)."""

__version__ = "0.3.0"


def __getattr__(name):  # lazy: importing the package must not require Qt
    if name in ("MasterLogWidget", "MasterLogWindow", "main"):
        from . import app
        return getattr(app, name)
    raise AttributeError(name)
