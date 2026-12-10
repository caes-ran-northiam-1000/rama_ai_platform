"""Low-noise diagnostics for recoverable shell failures."""
from __future__ import annotations

import logging
from types import TracebackType

logger = logging.getLogger("rashell.diagnostics")


def debug_exception(context: str, error: BaseException) -> None:
    """Log a recovered exception with its traceback at debug level."""
    traceback = error.__traceback__
    logger.debug(
        "Recovered exception in %s (%s)",
        context,
        type(error).__name__,
        exc_info=(type(error), error, traceback) if isinstance(traceback, TracebackType) else None,
    )


__all__ = ["debug_exception", "logger"]
