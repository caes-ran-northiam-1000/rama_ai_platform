from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("installer", "system_name", "machine"),
    [
        ("install-linux.sh", "Linux", "x86_64"),
        ("install-macos.sh", "Darwin", "arm64"),
    ],
)
def test_shell_installers_reject_a_package_for_another_platform(
    tmp_path: Path, installer: str, system_name: str, machine: str,
):
    if platform.system() == "Windows":
        pytest.skip("Bash installer host simulation runs on Unix; Windows has a native PowerShell test.")
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Bash is unavailable on this runner.")

    package_dir = tmp_path / "package"
    package_dir.mkdir()
    source_installer = Path(__file__).resolve().parents[1] / "installers" / installer
    target_installer = package_dir / installer
    shutil.copy2(source_installer, target_installer)
    target_installer.chmod(0o755)
    (package_dir / "RamaLaunchpad").write_bytes(b"app")
    (package_dir / "rama-launchpad-update").write_bytes(b"updater")
    (package_dir / "RAMA-PLATFORM.json").write_text(json.dumps({
        "schema_version": 1,
        "platform": "windows",
        "architecture": "x86_64",
        "asset_name": "RamaLaunchpad-windows-x64.zip",
        "application": "RamaLaunchpad.exe",
        "updater": "rama-launchpad-update.exe",
    }), encoding="utf-8")

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    uname = fake_bin / "uname"
    uname.write_text(
        "#!/bin/sh\n"
        f"case \"$1\" in -s) echo {system_name} ;; -m) echo {machine} ;; "
        "*) exit 2 ;; esac\n",
        encoding="utf-8",
    )
    uname.chmod(0o755)

    home = tmp_path / "home"
    home.mkdir()
    install_dir = tmp_path / "install"
    env = {
        **os.environ,
        "HOME": str(home),
        "RAMA_LAUNCHPAD_INSTALL_DIR": str(install_dir),
        "RAMA_LAUNCHPAD_APP_DIR": str(tmp_path / "RamaLaunchpad.app"),
        "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
    }
    result = subprocess.run(
        [bash, str(target_installer)],
        cwd=package_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "platform descriptor does not match" in output
    assert not install_dir.exists()
    assert not (tmp_path / "RamaLaunchpad.app").exists()


@pytest.mark.skipif(
    platform.system() != "Linux",
    reason="Linux ARM64 installer integration runs on a native Linux test host.",
)
def test_linux_installer_accepts_arm64_release_package(tmp_path: Path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("Bash is unavailable on this runner.")

    package_dir = tmp_path / "package"
    package_dir.mkdir()
    installer = Path(__file__).resolve().parents[1] / "installers" / "install-linux.sh"
    target_installer = package_dir / installer.name
    shutil.copy2(installer, target_installer)
    target_installer.chmod(0o755)
    (package_dir / "RamaLaunchpad").write_bytes(b"arm64-app")
    (package_dir / "rama-launchpad-update").write_bytes(b"arm64-updater")
    (package_dir / "uninstall.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (package_dir / "RAMA-PLATFORM.json").write_text(json.dumps({
        "schema_version": 1,
        "platform": "linux",
        "architecture": "arm64",
        "asset_name": "RamaLaunchpad-linux-arm64.zip",
        "application": "RamaLaunchpad",
        "updater": "rama-launchpad-update",
    }), encoding="utf-8")

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    uname = fake_bin / "uname"
    uname.write_text(
        "#!/bin/sh\n"
        'case "$1" in -s) echo Linux ;; -m) echo aarch64 ;; *) exit 2 ;; esac\n',
        encoding="utf-8",
    )
    uname.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    install_dir = tmp_path / "install"
    data_dir = tmp_path / "xdg-data"
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_DATA_HOME": str(data_dir),
        "RAMA_LAUNCHPAD_INSTALL_DIR": str(install_dir),
        "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
    }
    result = subprocess.run(
        [bash, str(target_installer)],
        cwd=package_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (install_dir / "RamaLaunchpad").read_bytes() == b"arm64-app"
    assert (install_dir / "rama-launchpad-update").read_bytes() == b"arm64-updater"
    assert (install_dir / "uninstall.sh").is_file()
    assert (home / ".local" / "bin" / "rama-launchpad").is_symlink()
    assert (data_dir / "applications" / "rama-launchpad.desktop").is_file()


@pytest.mark.skipif(
    platform.system() != "Windows"
    or platform.machine().casefold() not in {"arm64", "aarch64"}
    or not (shutil.which("pwsh") or shutil.which("powershell")),
    reason="A native Windows ARM64 runner and PowerShell are required.",
)
def test_windows_installer_accepts_windows_arm64_descriptor_before_copying(tmp_path: Path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    package_dir = tmp_path / "package"
    package_dir.mkdir()
    installer = Path(__file__).resolve().parents[1] / "installers" / "install-windows.ps1"
    target_installer = package_dir / installer.name
    shutil.copy2(installer, target_installer)
    (package_dir / "RAMA-PLATFORM.json").write_text(json.dumps({
        "schema_version": 1,
        "platform": "windows",
        "architecture": "arm64",
        "asset_name": "RamaLaunchpad-windows-arm64.zip",
        "application": "RamaLaunchpad.exe",
        "updater": "rama-launchpad-update.exe",
    }), encoding="utf-8")

    install_dir = tmp_path / "install"
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(target_installer), "-InstallDir", str(install_dir),
        ],
        cwd=package_dir,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "RamaLaunchpad.exe is missing" in output
    assert not install_dir.exists()


@pytest.mark.skipif(
    platform.system() != "Windows" or not (shutil.which("pwsh") or shutil.which("powershell")),
    reason="Windows PowerShell is required for this installer integration test.",
)
def test_windows_installer_rejects_a_package_for_another_platform(tmp_path: Path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    package_dir = tmp_path / "package"
    package_dir.mkdir()
    installer = Path(__file__).resolve().parents[1] / "installers" / "install-windows.ps1"
    target_installer = package_dir / installer.name
    shutil.copy2(installer, target_installer)
    (package_dir / "RamaLaunchpad.exe").write_bytes(b"app")
    (package_dir / "rama-launchpad-update.exe").write_bytes(b"updater")
    (package_dir / "RAMA-PLATFORM.json").write_text(json.dumps({
        "schema_version": 1,
        "platform": "linux",
        "architecture": "x86_64",
        "asset_name": "RamaLaunchpad-linux-x64.zip",
        "application": "RamaLaunchpad",
        "updater": "rama-launchpad-update",
    }), encoding="utf-8")

    install_dir = tmp_path / "install"
    result = subprocess.run(
        [
            shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(target_installer), "-InstallDir", str(install_dir),
        ],
        cwd=package_dir,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "Package platform descriptor does not match" in output
    assert not install_dir.exists()
