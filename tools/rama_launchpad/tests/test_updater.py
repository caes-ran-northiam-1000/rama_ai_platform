from __future__ import annotations

import hashlib

import pytest

from rama_launchpad_core.updater import (
    MAX_ASSET_BYTES,
    UpdateError,
    desktop_asset_name,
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
    assert desktop_asset_name("Windows", "AMD64") == "RamaLaunchpad-windows-x64.zip"
    assert desktop_asset_name("Linux", "x86_64") == "RamaLaunchpad-linux-x64.zip"
    assert desktop_asset_name("Darwin", "arm64") == "RamaLaunchpad-macos-arm64.zip"
    with pytest.raises(UpdateError, match="No signed-by-checksum"):
        desktop_asset_name("Linux", "aarch64")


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
