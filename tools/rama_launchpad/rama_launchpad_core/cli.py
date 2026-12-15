"""Headless command line: ``python main.py <list|status|start|stop> [KEY] [options]``.

Uses the same registry, probes, preflight checks and process manager as the GUI,
but never opens a window. Requires PySide6 only because the registry module is
shared with the GUI.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rama_launchpad_core.core.preflight import spec_problem
from rama_launchpad_core.core.probes import port_busy, probe_http
from rama_launchpad_core.core.procs import ProcessManager, ProcessTable
from rama_launchpad_core.core.settings import DATA_DIR


def _registry():
    try:
        from rama_launchpad_core.ui.window import build_registry
    except ImportError as exc:                  # pragma: no cover - environment dependent
        raise SystemExit(f"Launchpad CLI needs PySide6 installed ({exc})") from exc
    from rama_launchpad_core.config import discover_project_root
    return build_registry(discover_project_root(__file__))


def _manager(root: Path) -> ProcessManager:
    return ProcessManager(root, DATA_DIR / "logs", ProcessTable())


def _find(specs: list[dict], key: str) -> dict:
    for spec in specs:
        if spec["key"] == key:
            return spec
    raise SystemExit(f"unknown app '{key}' (try: list)")


def cmd_list(specs, args) -> int:
    for s in specs:
        print(f"{s['key']:<22} {s.get('kind', ''):<11} {s.get('section', ''):<14} {s.get('name', '')}")
    return 0


def _status_row(spec: dict, pm: ProcessManager) -> dict:
    url = spec.get("probe")
    ms = probe_http(url, 0.4) if url else None
    row = {"key": spec["key"], "name": spec["name"], "owned_pid": pm.pid(spec["key"]),
           "external_pids": pm.external_pids(spec) if spec.get("cmd") else [],
           "probe_ms": ms, "port": spec.get("port"),
           "port_busy": port_busy(spec["port"]) if spec.get("port") else None}
    return row


def cmd_status(specs, args) -> int:
    pm = _manager(Path(args.root))
    chosen = [_find(specs, k) for k in args.keys] or specs
    rows = [_status_row(s, pm) for s in chosen]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            state = "up" if (r["probe_ms"] is not None or r["owned_pid"] or r["external_pids"]) else "off"
            extra = f" port {r['port']}{' busy' if r['port_busy'] else ''}" if r["port"] else ""
            print(f"{r['key']:<22} {state:<4}{extra}  pid={r['owned_pid'] or '-'} "
                  f"external={r['external_pids'] or '-'}")
    return 0


def cmd_start(specs, args) -> int:
    spec = _find(specs, args.key)
    pm = _manager(Path(args.root))
    if (problem := spec_problem(spec, pm.cwd_for)):
        print(f"{spec['name']}: {problem}", file=sys.stderr)
        return 1
    managed = pm.launch(spec)
    print(f"started {spec['name']} pid={managed.proc.pid} (detached; log: {managed.log_path})")
    return 0


def cmd_stop(specs, args) -> int:
    spec = _find(specs, args.key)
    pm = _manager(Path(args.root))
    if args.external:
        pids = pm.external_pids(spec)
        if not pids:
            print(f"{spec['name']}: no external process found")
            return 0
        if not args.yes:
            print(f"{spec['name']}: would stop pid(s) {pids}; re-run with --yes to confirm", file=sys.stderr)
            return 1
        pm.stop_external(spec, args.grace)
        print(f"stopping {spec['name']} pid(s) {pids}")
        return 0
    print(f"{spec['name']}: not started by this CLI session; use --external to stop a process by pattern")
    return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py", description="Rama Launchpad command line")
    p.add_argument("--root", default=None, help="repository root (defaults to auto-discovery)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="list known apps")
    st = sub.add_parser("status", help="show running state")
    st.add_argument("keys", nargs="*")
    st.add_argument("--json", action="store_true")
    sa = sub.add_parser("start", help="start an app detached")
    sa.add_argument("key")
    so = sub.add_parser("stop", help="stop an app")
    so.add_argument("key")
    so.add_argument("--external", action="store_true", help="stop a process matched by pattern")
    so.add_argument("--yes", action="store_true", help="confirm the stop")
    so.add_argument("--grace", type=float, default=3.0)
    return p


COMMANDS = {"list": cmd_list, "status": cmd_status, "start": cmd_start, "stop": cmd_stop}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    from rama_launchpad_core.config import discover_project_root
    if args.root is None:
        args.root = str(discover_project_root(__file__))
    specs = _registry()
    return COMMANDS[args.command](specs, args)
