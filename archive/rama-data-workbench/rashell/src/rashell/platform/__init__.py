"""Platform integration: capability flags and native window backdrops.

Re-exported here so callers can write ``from rashell.platform import capabilities``.
"""

from rashell.platform.native import (
    Capabilities,
    apply_backdrop,
    capabilities,
    override_capabilities,
)

__all__ = ["Capabilities", "apply_backdrop", "capabilities", "override_capabilities"]
