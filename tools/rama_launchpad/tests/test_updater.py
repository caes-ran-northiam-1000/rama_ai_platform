from __future__ import annotations

import hashlib

import pytest

from rama_launchpad_core.updater import (
    MAX_ASSET_BYTES,
    UpdateError,
    desktop_asset_name,
    desktop_platform_identity,
    read_checksum_manifest,
    stage_verified_asset,
    verify_asset,
)


def test_checksum_manifest_selects_exact_asset_name():
    digest = "a" * 64
    manifest = f"{digest}  RamaLaunchpad.exe\n{'b' * 64}  RamaLaunchpad.zip\n"
    assert read_checksum_manifest(manifest, "RamaLaunchpad.exe") == digest


def test_checksum_manifest_rejects_missing_asset():
    with pytest.raises(UpdateError, match="No SHA-256"):
        read_checksum_manifest(f"{'a' * 64}  another-package.zip\n", "RamaLaunchpad.zip")


def test_checksum_manifest_rejects_oversized_input():
    with pytest.raises(UpdateError, match="too large"):
        read_checksum_manifest("x" * (1024 * 1024 + 1), "RamaLaunchpad.zip")


def test_sha256_verification_accepts_only_exact_digest(tmp_path):
    asset = tmp_path / "RamaLaunchpad.zip"
    asset.write_bytes(b"Rama desktop package")
    expected = hashlib.sha256(b"Rama desktop package").hexdigest()
    assert verify_asset(asset, expected) is True
    assert verify_asset(asset, "0" * 64) is False
    with pytest.raises(UpdateError, match="64-character"):
        verify_asset(asset, "not-a-digest")


def test_stage_rejects_non_https_and_untrusted_hosts(tmp_path):
    digest = hashlib.sha256(b"not-downloaded").hexdigest()
    with pytest.raises(UpdateError, match="HTTPS"):
        stage_verified_asset("http://github.com/release.zip", digest, tmp_path / "stage.zip")
    with pytest.raises(UpdateError, match="trusted GitHub asset host"):
        stage_verified_asset("https://evil.example/release.zip", digest, tmp_path / "stage.zip")


def test_stage_rejects_invalid_size_limits(tmp_path):
    digest = hashlib.sha256(b"x").hexdigest()
    with pytest.raises(UpdateError, match="size limit"):
        stage_verified_asset("https://github.com/release.zip", digest, tmp_path / "stage.zip",
                             max_bytes=MAX_ASSET_BYTES + 1)


def test_automatic_asset_selection_matches_supported_platforms():
    assert desktop_platform_identity("Windows", "AMD64") == ("windows", "x86_64")
    assert desktop_platform_identity("Windows", "ARM64") == ("windows", "arm64")
    assert desktop_platform_identity("Linux", "x86_64") == ("linux", "x86_64")
    assert desktop_platform_identity("Linux", "aarch64") == ("linux", "arm64")
    assert desktop_platform_identity("Linux", "arm64") == ("linux", "arm64")
    assert desktop_platform_identity("Darwin", "arm64") == ("macos", "arm64")
    assert desktop_asset_name("Windows", "AMD64") == "RamaLaunchpad-windows-x64.zip"
    assert desktop_asset_name("Windows", "ARM64") == "RamaLaunchpad-windows-arm64.zip"
    assert desktop_asset_name("Linux", "x86_64") == "RamaLaunchpad-linux-x64.zip"
    assert desktop_asset_name("Linux", "aarch64") == "RamaLaunchpad-linux-arm64.zip"
    assert desktop_asset_name("Darwin", "arm64") == "RamaLaunchpad-macos-arm64.zip"
    with pytest.raises(UpdateError, match="No signed-by-checksum"):
        desktop_asset_name("Linux", "ppc64le")


def test_automatic_update_only_selects_known_platform_assets(monkeypatch, tmp_path):
    import rama_launchpad_core.updater as updater

    monkeypatch.setattr(updater, "desktop_asset_name", lambda: "RamaLaunchpad-linux-x64.zip")
    monkeypatch.setattr(updater, "_github_release", lambda repository, channel: {
        "tag": "v1.2.3", "name": "Rama 1.2.3",
        "published_at": "2026-12-24T00:00:00Z",
        "html_url": "https://github.com/example/repo/releases/tag/v1.2.3",
        "assets": {
            "RamaLaunchpad-linux-x64.zip": {"name": "RamaLaunchpad-linux-x64.zip", "url": "https://github.com/example/repo/releases/download/v1.2.3/RamaLaunchpad-linux-x64.zip"},
            "SHA256SUMS.txt": {"name": "SHA256SUMS.txt", "url": "https://github.com/example/repo/releases/download/v1.2.3/SHA256SUMS.txt"},
        },
    })
    monkeypatch.setattr(updater, "fetch_checksum_manifest", lambda url: "a" * 64 + "  RamaLaunchpad-linux-x64.zip\n")
    monkeypatch.setattr(updater, "stage_verified_asset", lambda url, digest, destination: {
        "staged": True, "path": str(destination), "verified": True, "installed": False,
    })
    result = updater.update_to_latest("example/repo", "stable", tmp_path / "update.zip")
    assert result["tag"] == "v1.2.3"
    assert result["asset_name"] == "RamaLaunchpad-linux-x64.zip"
    assert result["verified"] is True
    assert result["installed"] is False


def test_automatic_update_requires_manifest(tmp_path, monkeypatch):
    import rama_launchpad_core.updater as updater

    monkeypatch.setattr(updater, "desktop_asset_name", lambda: "RamaLaunchpad-linux-x64.zip")
    monkeypatch.setattr(updater, "_github_release", lambda repository, channel: {
        "tag": "v1.2.3", "name": "", "published_at": None, "html_url": "",
        "assets": {"RamaLaunchpad-linux-x64.zip": {"url": "https://github.com/repo/package.zip"}},
    })
    with pytest.raises(UpdateError, match="SHA256SUMS.txt"):
        updater.update_to_latest("example/repo", "stable", tmp_path / "update.zip")


def _write_test_package(path, *, platform_name=None, architecture=None, include_descriptor=True):
    import json
    import zipfile
    import rama_launchpad_core.updater as updater

    host_platform, host_architecture = updater.desktop_platform_identity()
    app_name = "RamaLaunchpad.exe" if updater.platform.system() == "Windows" else "RamaLaunchpad"
    updater_name = "rama-launchpad-update.exe" if updater.platform.system() == "Windows" else "rama-launchpad-update"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(app_name, b"new-launchpad-binary")
        archive.writestr(updater_name, b"new-updater-binary")
        archive.writestr("README.md", b"Rama Launchpad")
        archive.writestr("pyproject.toml", b"[project]")
        archive.writestr("install.sh", b"#!/bin/sh\\necho install\\n")
        archive.writestr("uninstall.sh", b"#!/bin/sh\\necho uninstall\\n")
        if include_descriptor:
            archive.writestr("RAMA-PLATFORM.json", json.dumps({
                "schema_version": 1,
                "platform": platform_name or host_platform,
                "architecture": architecture or host_architecture,
                "asset_name": updater.desktop_asset_name(),
                "application": app_name,
                "updater": updater_name,
            }))
    return app_name, updater_name, hashlib.sha256(path.read_bytes()).hexdigest()


def test_install_verified_package_installs_only_expected_binaries(tmp_path):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "RamaLaunchpad.zip"
    app_name, updater_name, digest = _write_test_package(package)
    install_dir = tmp_path / "install"
    result = updater.install_verified_package(package, digest, install_dir)

    assert result["installed"] is True
    assert result["application_path"] == str(install_dir / app_name)
    assert (install_dir / app_name).read_bytes() == b"new-launchpad-binary"
    assert (install_dir / updater_name).read_bytes() == b"new-updater-binary"


def test_install_verified_package_rejects_another_platform(tmp_path):
    import rama_launchpad_core.updater as updater

    host_platform, _ = updater.desktop_platform_identity()
    other_platform = "linux" if host_platform != "linux" else "windows"
    package = tmp_path / "wrong-platform.zip"
    _app, _updater, digest = _write_test_package(package, platform_name=other_platform)
    install_dir = tmp_path / "install"

    with pytest.raises(UpdateError, match="targets .* this host requires"):
        updater.install_verified_package(package, digest, install_dir)
    assert not install_dir.exists()


def test_install_verified_package_rejects_another_architecture(tmp_path):
    import rama_launchpad_core.updater as updater

    _host_platform, host_architecture = updater.desktop_platform_identity()
    other_architecture = "arm64" if host_architecture != "arm64" else "x86_64"
    package = tmp_path / "wrong-architecture.zip"
    _app, _updater, digest = _write_test_package(package, architecture=other_architecture)
    with pytest.raises(UpdateError, match="targets .* this host requires"):
        updater.install_verified_package(package, digest, tmp_path / "install")


def test_install_verified_package_rejects_missing_platform_descriptor(tmp_path):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "legacy-without-platform.json.zip"
    _app, _updater, digest = _write_test_package(package, include_descriptor=False)
    with pytest.raises(UpdateError, match="missing its required platform descriptor"):
        updater.install_verified_package(package, digest, tmp_path / "install")


def test_install_verified_package_keeps_previous_application_for_rollback(tmp_path):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "RamaLaunchpad.zip"
    app_name, updater_name, digest = _write_test_package(package)
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    (install_dir / app_name).write_bytes(b"old-launchpad-binary")
    (install_dir / updater_name).write_bytes(b"old-updater-binary")

    updater.install_verified_package(package, digest, install_dir)

    assert (install_dir / app_name).read_bytes() == b"new-launchpad-binary"
    assert (install_dir / (app_name + ".previous")).read_bytes() == b"old-launchpad-binary"
    # In source/test mode the updater executable is Python, so its companion is updated too.
    assert (install_dir / (updater_name + ".previous")).read_bytes() == b"old-updater-binary"


def test_install_verified_package_rejects_path_traversal(tmp_path):
    import zipfile
    import rama_launchpad_core.updater as updater

    package = tmp_path / "unsafe.zip"
    app_name = "RamaLaunchpad.exe" if updater.platform.system() == "Windows" else "RamaLaunchpad"
    updater_name = "rama-launchpad-update.exe" if updater.platform.system() == "Windows" else "rama-launchpad-update"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(app_name, b"app")
        archive.writestr(updater_name, b"updater")
        archive.writestr("../outside.txt", b"unsafe")
    digest = hashlib.sha256(package.read_bytes()).hexdigest()

    with pytest.raises(UpdateError, match="unsafe path"):
        updater.install_verified_package(package, digest, tmp_path / "install")
    assert not (tmp_path / "outside.txt").exists()


def test_install_verified_package_requires_matching_checksum(tmp_path):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "package.zip"
    _write_test_package(package)
    with pytest.raises(UpdateError, match="SHA-256 checksum"):
        updater.install_verified_package(package, "0" * 64, tmp_path / "install")


def test_update_can_explicitly_apply_the_verified_package(tmp_path, monkeypatch):
    import rama_launchpad_core.updater as updater

    monkeypatch.setattr(updater, "desktop_asset_name", lambda: "RamaLaunchpad-linux-x64.zip")
    monkeypatch.setattr(updater, "_github_release", lambda repository, channel: {
        "tag": "v1.2.4", "name": "Rama 1.2.4",
        "published_at": "2026-12-24T00:00:00Z",
        "html_url": "https://github.com/example/repo/releases/tag/v1.2.4",
        "assets": {
            "RamaLaunchpad-linux-x64.zip": {
                "name": "RamaLaunchpad-linux-x64.zip",
                "url": "https://github.com/example/repo/releases/download/v1.2.4/RamaLaunchpad-linux-x64.zip",
            },
            "SHA256SUMS.txt": {
                "name": "SHA256SUMS.txt",
                "url": "https://github.com/example/repo/releases/download/v1.2.4/SHA256SUMS.txt",
            },
        },
    })
    monkeypatch.setattr(updater, "fetch_checksum_manifest", lambda url: "a" * 64 + "  RamaLaunchpad-linux-x64.zip\n")
    monkeypatch.setattr(updater, "stage_verified_asset", lambda url, digest, destination: {
        "staged": True, "path": str(destination), "verified": True, "installed": False,
    })
    captured = {}
    def fake_install(path, digest, install_dir):
        captured.update(path=path, digest=digest, install_dir=install_dir)
        return {"installed": True, "application_path": "/opt/rama/RamaLaunchpad"}
    monkeypatch.setattr(updater, "install_verified_package", fake_install)

    result = updater.update_to_latest(
        "example/repo", "stable", tmp_path / "update.zip",
        install=True, install_dir=tmp_path / "install",
    )
    assert result["installed"] is True
    assert captured["path"] == tmp_path / "update.zip"
    assert captured["digest"] == "a" * 64
    assert captured["install_dir"] == tmp_path / "install"


def test_install_verified_package_refuses_to_replace_running_application(tmp_path, monkeypatch):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "RamaLaunchpad.zip"
    app_name, updater_name, digest = _write_test_package(package)
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    installed_app = install_dir / app_name
    installed_app.write_bytes(b"currently-running-application")
    monkeypatch.setattr(updater, "_application_is_running", lambda executable: True)

    with pytest.raises(UpdateError, match="Close Rama Launchpad"):
        updater.install_verified_package(package, digest, install_dir)
    assert installed_app.read_bytes() == b"currently-running-application"


def test_installed_updater_helper_is_not_replaced_by_itself(tmp_path, monkeypatch):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "RamaLaunchpad.zip"
    app_name, updater_name, digest = _write_test_package(package)
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    updater_path = install_dir / updater_name
    updater_path.write_bytes(b"currently-running-updater")
    monkeypatch.setattr(updater, "_application_is_running", lambda executable: False)
    monkeypatch.setattr(updater.sys, "executable", str(updater_path))

    result = updater.install_verified_package(package, digest, install_dir)

    assert result["installed"] is True
    if updater.platform.system() == "Windows":
        assert result["updater_updated"] is False
        assert result["updater_update_skipped"] is True
        assert updater_path.read_bytes() == b"currently-running-updater"
    else:
        assert result["updater_updated"] is True
        assert result["updater_update_skipped"] is False
        assert updater_path.read_bytes() == b"new-updater-binary"
    assert (install_dir / app_name).read_bytes() == b"new-launchpad-binary"


def test_install_verified_package_rolls_back_app_if_updater_replace_fails(tmp_path, monkeypatch):
    import rama_launchpad_core.updater as updater

    package = tmp_path / "RamaLaunchpad.zip"
    app_name, updater_name, digest = _write_test_package(package)
    install_dir = tmp_path / "install"
    install_dir.mkdir()
    app_target = install_dir / app_name
    updater_target = install_dir / updater_name
    app_target.write_bytes(b"old-application")
    updater_target.write_bytes(b"old-updater")
    monkeypatch.setattr(updater, "_application_is_running", lambda executable: False)
    replace = updater._replace_installed_file

    def fail_updater(staged, target):
        if target.name == updater_name:
            raise UpdateError("simulated helper replacement failure")
        return replace(staged, target)

    monkeypatch.setattr(updater, "_replace_installed_file", fail_updater)
    with pytest.raises(UpdateError, match="simulated helper replacement failure"):
        updater.install_verified_package(package, digest, install_dir)

    assert app_target.read_bytes() == b"old-application"
    assert updater_target.read_bytes() == b"old-updater"
