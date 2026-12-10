"""Import every rashell module and exercise the shell offscreen."""
from __future__ import annotations

import os
import pkgutil
import importlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import rashell


def main() -> int:
    failures: list[tuple[str, str]] = []
    for info in pkgutil.walk_packages(rashell.__path__, rashell.__name__ + "."):
        try:
            importlib.import_module(info.name)
        except Exception as exc:  # report every module, then fail clearly
            failures.append((info.name, f"{type(exc).__name__}: {exc}"))
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    window = rashell.make_shell(memory=True)
    window.show()
    app.processEvents()
    window.close()
    if failures:
        for name, error in failures:
            print(f"IMPORT FAIL {name}: {error}")
        return 1
    print("rashell smoke OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
