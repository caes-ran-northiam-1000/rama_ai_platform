from __future__ import annotations

from types import SimpleNamespace

from rama_server.v5 import host_resources


def test_host_snapshot_contains_bounded_resource_facts(monkeypatch):
    gpu = {
        "kind": "cuda", "name": "Example GPU", "available": True,
        "memory_bytes": 4 * 1024**3,
    }
    monkeypatch.setattr(host_resources, "_nvidia_devices", lambda: ([gpu], None))
    monkeypatch.setattr(host_resources, "_network_interface_count", lambda: 2)

    snapshot = host_resources.discover_host_resources()

    assert snapshot["cpu"]["logical_count"] is not None
    assert snapshot["cpu"]["available_count"] is not None
    assert set(snapshot["memory"]) == {"total_bytes", "available_bytes"}
    assert snapshot["disk"]["scope"] == "application_working_directory"
    assert [device["kind"] for device in snapshot["accelerators"]] == [
        "cpu", "cuda",
    ]
    assert snapshot["network"] == {
        "non_loopback_interface_count": 2,
        "internet_connectivity": "not_probed",
    }
    assert "hostname" not in snapshot


def test_nvidia_probe_parses_name_and_device_memory(monkeypatch):
    monkeypatch.setattr(host_resources.shutil, "which", lambda _name: "/bin/nvidia-smi")
    monkeypatch.setattr(host_resources.subprocess, "run", lambda *_args, **_kwargs:
                        SimpleNamespace(returncode=0, stdout="GPU X, 8192\n"))

    devices, warning = host_resources._nvidia_devices()

    assert warning is None
    assert devices == [{
        "kind": "cuda",
        "name": "GPU X",
        "available": True,
        "memory_bytes": 8192 * 1024 * 1024,
    }]
