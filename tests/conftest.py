"""Root test-suite shim: resurrect legacy `webapp.*` and bundle
`rama_data_analysis` imports after the webapp/ package was removed.

- webapp.accounts/communication/verification_delivery/evaluation now live in
  rama-platform/backend/rama_server/legacy/* — aliased here.
- webapp.source_loader / webapp.server (LocalModelService) were deleted with
  the old webapp; tests importing them are removed, not shimmed.
- rama_data_analysis lives inside the rama_data_workbench bundle.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# APPEND, never insert: rama_data_workbench vendors a divergent rama_slm/
# subset that must not shadow the canonical top-level package.
for p in (
    ROOT / "rama-platform" / "backend",
    ROOT / "rama-engine",
    ROOT / "one_wireframe",
    ROOT / "rama-data" / "rama_data_workbench",
):
    s = str(p)
    if s not in sys.path:
        sys.path.append(s)

try:
    from rama_server.legacy import accounts as _la
    from rama_server.legacy import communication as _lc
    from rama_server.legacy import evaluation as _le
    from rama_server.legacy import verification_delivery as _lvd

    webapp = types.ModuleType("webapp")
    webapp.__path__ = []
    sys.modules.setdefault("webapp", webapp)
    for name, mod in {
        "accounts": _la, "communication": _lc, "evaluation": _le,
        "verification_delivery": _lvd,
    }.items():
        sys.modules[f"webapp.{name}"] = mod
except Exception:
    pass  # backend not importable in this env — those tests fail loudly anyway
