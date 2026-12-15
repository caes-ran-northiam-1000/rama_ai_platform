"""Pre-launch checks: can this spec start here right now? (No Qt.)"""
from __future__ import annotations

import os
import shutil
from pathlib import Path


def spec_problem(spec: dict, cwd_for) -> str | None:
    """Human-readable reason a spec cannot start, or None. ``cwd_for(spec)`` resolves its folder."""
    if spec.get("setup_problem"):
        return str(spec["setup_problem"])
    cmd = spec.get("cmd")
    if not isinstance(cmd, list) or not cmd:
        return None
    exe = str(cmd[0])
    if not (Path(exe).exists() if os.sep in exe else shutil.which(exe)):
        return f"{Path(exe).name} not found"
    if spec.get("cwd") and not cwd_for(spec).is_dir():
        return f"folder missing: {spec['cwd']}"
    config_path = (spec.get("env") or {}).get("RAMA_CONFIG")
    if config_path and not Path(config_path).is_file():
        return f"config file missing: {config_path}"
    port = spec.get("port")
    if port:
        from rama_launchpad_core.core.probes import port_busy, port_listeners
        if port_busy(port):
            owners = port_listeners(port)
            who = f" (pid {', '.join(map(str, owners))})" if owners else ""
            return f"port {port} is already in use{who}"
    return None
