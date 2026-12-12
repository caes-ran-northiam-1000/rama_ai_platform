"""Low-cost, privacy-conscious host resource discovery for model routing."""
from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import re
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any


def _memory_bytes() -> dict[str, int | None]:
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("memory_load", ctypes.c_ulong),
                ("total_physical", ctypes.c_ulonglong),
                ("available_physical", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong),
                ("available_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("available_virtual", ctypes.c_ulonglong),
                ("available_extended_virtual", ctypes.c_ulonglong),
            ]

        try:
            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(status)):
                return {
                    "total_bytes": int(status.total_physical),
                    "available_bytes": int(status.available_physical),
                }
        except (AttributeError, OSError):
            pass
        return {"total_bytes": None, "available_bytes": None}

    try:
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        total = int(os.sysconf("SC_PHYS_PAGES")) * page_size
        available = int(os.sysconf("SC_AVPHYS_PAGES")) * page_size
        return {"total_bytes": total, "available_bytes": available}
    except (AttributeError, OSError, ValueError):
        return {"total_bytes": None, "available_bytes": None}


def _nvidia_devices() -> tuple[list[dict[str, Any]], str | None]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return [], None
    try:
        result = subprocess.run(
            [executable, "--query-gpu=name,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], f"nvidia-smi probe failed: {type(exc).__name__}"
    if result.returncode:
        return [], "nvidia-smi reported that CUDA devices are unavailable."
    devices = []
    for line in result.stdout.splitlines():
        name, separator, memory_mib = line.partition(",")
        if not separator or not name.strip():
            continue
        match = re.search(r"\d+", memory_mib)
        devices.append({
            "kind": "cuda",
            "name": name.strip()[:120],
            "available": True,
            "memory_bytes": int(match.group()) * 1024 * 1024 if match else None,
        })
    return devices, None


def _network_interface_count() -> int | None:
    try:
        interfaces = socket.if_nameindex()
    except OSError:
        return None
    return sum(
        1 for _index, name in interfaces
        if name.lower() not in {"lo", "lo0", "loopback"}
    )


def discover_host_resources() -> dict[str, Any]:
    """Return bounded host facts without exposing hostnames or probing the internet."""
    logical_cpus = os.cpu_count()
    try:
        allowed_cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        allowed_cpus = logical_cpus
    memory = _memory_bytes()
    try:
        disk = shutil.disk_usage(Path.cwd())
        disk_info: dict[str, int | None] = {
            "total_bytes": disk.total,
            "free_bytes": disk.free,
        }
    except OSError:
        disk_info = {"total_bytes": None, "free_bytes": None}
    devices, nvidia_error = _nvidia_devices()
    accelerators = [{
        "kind": "cpu",
        "name": platform.processor() or platform.machine() or "CPU",
        "available": True,
    }, *devices]

    system = platform.system()
    machine = platform.machine().lower()
    optional_runtimes = []
    for module_name, accelerator in (
            ("torch", "mps"),
            ("coremltools", "coreml"),
            ("torch_directml", "directml")):
        try:
            installed = importlib.util.find_spec(module_name) is not None
        except (ImportError, ValueError):
            installed = False
        if installed:
            optional_runtimes.append(accelerator)

    candidates = []
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        candidates.extend(["metal", "coreml"])
    if system == "Windows":
        candidates.append("directml")
    if system == "Linux":
        candidates.extend(["cuda", "rocm", "vulkan"])

    return {
        "platform": {
            "system": system,
            "release": platform.release(),
            "machine": platform.machine(),
        },
        "cpu": {
            "logical_count": logical_cpus,
            "available_count": allowed_cpus,
        },
        "memory": memory,
        "disk": {**disk_info, "scope": "application_working_directory"},
        "accelerators": accelerators,
        "accelerator_candidates": sorted(set(candidates)),
        "optional_runtime_packages": sorted(optional_runtimes),
        "network": {
            "non_loopback_interface_count": _network_interface_count(),
            "internet_connectivity": "not_probed",
        },
        "probe_warnings": [nvidia_error] if nvidia_error else [],
    }
