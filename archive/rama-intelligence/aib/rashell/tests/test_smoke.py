import importlib.util
import pathlib

import pytest

pytest.importorskip("PySide6")

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_smoke_script_passes():
    spec = importlib.util.spec_from_file_location("smoke", ROOT / "scripts/smoke.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    assert smoke.main() == 0
