"""Centralized hardware detection."""
from __future__ import annotations

import platform
import sys


def detect() -> dict:
    info = {
        "os": platform.system(),
        "os_version": platform.release(),
        "python": sys.version.split()[0],
        "cpu_arch": platform.machine(),
        "ram_gb": None,
        "cuda": False,
        "cuda_device": None,
        "apple_silicon": False,
        "metal": False,
        "mps": False,
    }
    # RAM
    try:
        import psutil
        info["ram_gb"] = round(psutil.virtual_memory().total / 1e9, 1)
    except Exception:
        pass
    # Apple Silicon / Metal / MPS
    if info["os"] == "Darwin" and info["cpu_arch"] == "arm64":
        info["apple_silicon"] = True
        info["metal"] = True
    try:
        import torch
        info["mps"] = bool(torch.backends.mps.is_available())
        info["cuda"] = bool(torch.cuda.is_available())
        if info["cuda"]:
            info["cuda_device"] = torch.cuda.get_device_name(0)
    except Exception:
        pass
    return info


def engine_eligible(engine: str, hw: dict | None = None) -> tuple[bool, str]:
    """(allowed, reason) — platform gating."""
    hw = hw or detect()
    if engine == "mlx":
        if hw["apple_silicon"]:
            return True, "Apple Silicon detected"
        return False, "MLX requires Apple Silicon"
    return True, ""
