from __future__ import annotations

import pytest

from rama_launchpad_core.core.deps import venv_executable


def test_venv_executable_uses_posix_bin_layout(tmp_path):
    expected = tmp_path / "bin" / "python"
    assert venv_executable(tmp_path, "python", windows=False) == expected


def test_venv_executable_uses_windows_scripts_layout(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    expected = scripts / "python.exe"
    expected.touch()
    assert venv_executable(tmp_path, "python", windows=True) == expected


def test_venv_executable_prefers_windows_cmd_shim_when_no_exe(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    expected = scripts / "rama-launchpad-update.cmd"
    expected.touch()
    assert venv_executable(tmp_path, "rama-launchpad-update", windows=True) == expected


def test_venv_executable_rejects_path_traversal():
    with pytest.raises(ValueError):
        venv_executable("C:/venv", "../python", windows=True)
