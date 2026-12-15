"""Health probes (HTTP) run concurrently."""
from __future__ import annotations
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def probe_http(url: str, timeout: float = 0.4) -> int | None:
    """Round-trip ms when the URL answers 2xx/3xx, else None."""
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if 200 <= r.status < 400:
                return max(1, round((time.perf_counter() - t0) * 1000))
    except Exception:
        pass
    return None


def probe_many(urls: dict[str, str], timeout: float = 0.4) -> dict[str, int | None]:
    """key -> ms for all URLs in parallel; total wall time ≈ one timeout."""
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=min(16, len(urls))) as ex:
        futures = {k: ex.submit(probe_http, u, timeout) for k, u in urls.items()}
        return {k: f.result() for k, f in futures.items()}


def port_listeners(port: int) -> list[int]:
    """PIDs listening on a TCP port (macOS/Linux via ``lsof``); [] when unknown."""
    import shutil
    import subprocess
    if not shutil.which("lsof"):
        return []
    try:
        out = subprocess.run(["lsof", "-nP", "-t", f"-iTCP:{int(port)}", "-sTCP:LISTEN"],
                             capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    return sorted({int(x) for x in out.split() if x.isdigit()})


def port_busy(port: int, host: str = "127.0.0.1") -> bool:
    """True when something accepts connections on host:port."""
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, int(port))) == 0
