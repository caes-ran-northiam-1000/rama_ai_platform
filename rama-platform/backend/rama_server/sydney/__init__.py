"""Sydney overlay — feature-flagged upgrade layer for rama_server.

The core_rag/ and platform_hardening/ modules use flat intra-package imports
(``from sydney_retrieval import ...``) matching the upstream package layout.
This bootstrap puts those directories on sys.path so both package-style
(``rama_server.sydney.core_rag.x``) and flat test imports resolve.
"""
from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _sub in ("core_rag", "platform_hardening"):
    _p = str(_HERE / _sub)
    if _p not in sys.path:
        sys.path.append(_p)
