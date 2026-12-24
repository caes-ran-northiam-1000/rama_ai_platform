"""Process control: ownership-aware launch / stop / discovery. No Qt."""
from __future__ import annotations
import os
import re
import json
import shutil
import shlex
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from rama_launchpad_core.core.logs import rotate_log


# ── process table ───────────────────────────────────────────────────────────
def parse_windows_process_rows(output: str, current_pid: int | None = None) -> list[tuple[int, list[str], str]]:
    """Normalize a PowerShell Win32_Process JSON snapshot."""
    try:
        payload = json.loads(output or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if isinstance(payload, dict):
        payload = [payload]
    if not isinstance(payload, list):
        return []
    rows: list[tuple[int, list[str], str]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("ProcessId") or item.get("processId") or 0)
        except (TypeError, ValueError):
            continue
        if pid <= 0 or pid == current_pid:
            continue
        command = str(item.get("CommandLine") or "").strip()
        name = str(item.get("Name") or "").strip()
        full = command or name
        if not full:
            continue
        try:
            argv = [part.strip('"') for part in shlex.split(full, posix=False)]
        except ValueError:
            argv = full.split()
        if not argv and name:
            argv = [name]
        if argv:
            rows.append((pid, argv, full))
    return rows

def build_process_command(command: list[str], *, windows: bool | None = None) -> list[str] | str:
    """Prepare a process argv, safely adapting Windows batch shims.

    CreateProcess cannot launch .cmd/.bat files directly. For those files we
    use COMSPEC with explicit quoting and reject cmd.exe metacharacters in all
    arguments. Normal executables continue to launch without a shell.
    """
    if not isinstance(command, list) or not command:
        raise ValueError("A non-empty process command list is required.")
    args = [str(value) for value in command]
    if any("\x00" in value or "\r" in value or "\n" in value for value in args):
        raise ValueError("Process command arguments cannot contain NUL or newlines.")
    is_windows = os.name == "nt" if windows is None else windows
    if not is_windows or not args[0].casefold().endswith((".cmd", ".bat")):
        return args
    forbidden = set("&|<>^%!")
    if any(any(char in forbidden for char in value) for value in args):
        raise ValueError("Windows batch commands cannot contain shell metacharacters.")
    command_line = subprocess.list2cmdline(args)
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    prefix = subprocess.list2cmdline([comspec, "/d", "/s", "/c"])
    # Pass a raw command-line string so CreateProcess does not escape the
    # nested quotes required by cmd.exe's /s /c parsing rules.
    return f'{prefix} "{command_line}"'

class ProcessTable:
    """One cached ``ps`` snapshot shared by every card (instead of a pgrep each)."""

    def __init__(self, ttl: float = 1.5) -> None:
        self.ttl = ttl
        self._at = 0.0
        self._rows: list[tuple[int, list[str], str]] = []
        self._lock = threading.Lock()

    def snapshot(self) -> list[tuple[int, list[str], str]]:
        with self._lock:
            if time.monotonic() - self._at < self.ttl:
                return self._rows
            rows: list[tuple[int, list[str], str]] = []
            if os.name == "nt":
                powershell = shutil.which("pwsh") or shutil.which("powershell")
                if powershell:
                    script = (
                        "Get-CimInstance Win32_Process | "
                        "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
                    )
                    try:
                        out = subprocess.run(
                            [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=8,
                        ).stdout
                        rows = parse_windows_process_rows(out, os.getpid())
                    except (OSError, subprocess.SubprocessError):
                        rows = []
            else:
                try:
                    out = subprocess.run(
                        ["ps", "-ww", "-axo", "pid=,command="], capture_output=True,
                        text=True, timeout=5,
                    ).stdout
                except (OSError, subprocess.SubprocessError):
                    out = ""
                me = os.getpid()
                for line in out.splitlines():
                    parts = line.strip().split(None, 1)
                    if len(parts) != 2 or not parts[0].isdigit():
                        continue
                    pid = int(parts[0])
                    if pid == me:
                        continue
                    try:
                        argv = shlex.split(parts[1])
                    except ValueError:
                        argv = parts[1].split()
                    rows.append((pid, argv, parts[1]))
            self._rows, self._at = rows, time.monotonic()
            return rows

    def invalidate(self) -> None:
        with self._lock:
            self._at = 0.0


def process_start_time(pid: int) -> str | None:
    """Stable process identity for safe delayed termination, or None if unavailable."""
    try:
        if os.name == "nt":
            powershell = shutil.which("pwsh") or shutil.which("powershell")
            if not powershell:
                return None
            script = (
                f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId = {int(pid)}' "
                "| Select-Object -First 1 -ExpandProperty CreationDate; "
                "if ($p) { $p.ToUniversalTime().ToString('o') }"
            )
            out = subprocess.run(
                [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
        else:
            out = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(int(pid))],
                capture_output=True, text=True, timeout=3,
            ).stdout.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return out or None

def derive_pattern(spec: dict) -> tuple[str, bool]:
    """(pattern, is_regex). Curated ``process_pattern`` is a regex over the full
    command line; derived ones match an exact argv token only."""
    explicit = spec.get("process_pattern")
    if explicit:
        return explicit, True
    cmd = spec.get("cmd") or []
    if not isinstance(cmd, list):
        return "", False
    for i, part in enumerate(cmd):
        if part == "-m" and i + 1 < len(cmd):
            return str(cmd[i + 1]), False
        if str(part).endswith(".py"):
            return Path(part).name, False
    return "", False


_SHELL_EDITORS = {"vim", "vi", "nvim", "nano", "emacs", "less", "more", "cat", "tail", "grep",
                  "rg", "code", "open", "git", "ssh", "tmux", "screen", "pgrep", "ps", "man"}


def match_external(spec: dict, table: ProcessTable, exclude: set[int] = frozenset()) -> list[int]:
    if spec.get("kind") in {"terminal", "link", "daemonload"}:
        return []
    pattern, is_regex = derive_pattern(spec)
    if not pattern:
        return []
    rx = re.compile(pattern) if is_regex else None
    hits = []
    for pid, argv, full in table.snapshot():
        if pid in exclude or not argv:
            continue
        if Path(argv[0]).name in _SHELL_EDITORS:
            continue
        if rx is not None:
            ok = bool(rx.search(full))
        else:
            ok = any(tok == pattern or tok.endswith("/" + pattern) for tok in argv[1:])
        if ok:
            hits.append(pid)
    return hits


# ── managed processes ─────────────────────────────────────────────────────────
@dataclass
class Managed:
    proc: subprocess.Popen
    started: float
    log_path: Path
    restarts: int = 0
    exit_code: int | None = None
    crash_times: deque = field(default_factory=lambda: deque(maxlen=50))
    stopping: bool = False


class ProcessManager:
    """Owns every child Launchpad starts. Stopping is ownership-aware."""

    def __init__(self, root: Path, log_dir: Path, table: ProcessTable | None = None) -> None:
        self.root, self.log_dir = Path(root), Path(log_dir)
        self.table = table or ProcessTable()
        self.managed: dict[str, Managed] = {}
        self.last_exit: dict[str, int] = {}
        self.restart_counts: dict[str, int] = {}
        self.max_log_bytes = 5 * 1024 * 1024
        self.log_keep = 3

    # -- queries
    def alive(self, key: str) -> bool:
        m = self.managed.get(key)
        return m is not None and m.proc.poll() is None

    def pid(self, key: str) -> int | None:
        m = self.managed.get(key)
        return m.proc.pid if m and m.proc.poll() is None else None

    def uptime(self, key: str) -> float | None:
        m = self.managed.get(key)
        return time.time() - m.started if m and m.proc.poll() is None else None

    def external_pids(self, spec: dict) -> list[int]:
        own = {m.proc.pid for m in self.managed.values() if m.proc.poll() is None}
        return match_external(spec, self.table, own)

    # -- launch
    def cwd_for(self, spec: dict) -> Path:
        cwd = spec.get("cwd")
        return (self.root / cwd) if cwd else self.root     # absolute cwd wins in pathlib

    def build_env(self, spec: dict) -> dict | None:
        if not spec.get("env"):
            return None
        env = dict(os.environ)
        env.update({k: str(v) for k, v in spec["env"].items()})
        return env

    def launch(self, spec: dict) -> Managed:
        key = spec["key"]
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log = self.log_dir / f"{key}.log"
        rotate_log(log, self.max_log_bytes, self.log_keep)
        with open(log, "ab") as lf:
            lf.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} launch: {spec['cmd']} ---\n".encode())
            lf.flush()
            launch_command = build_process_command(spec["cmd"])
            options = {
                "cwd": str(self.cwd_for(spec)), "env": self.build_env(spec),
                "stdin": subprocess.DEVNULL, "stdout": lf, "stderr": subprocess.STDOUT,
            }
            if os.name == "nt":
                options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                options["start_new_session"] = True
            proc = subprocess.Popen(launch_command, **options)
        previous = self.managed.get(key)
        managed = Managed(proc, time.time(), log,
                          restarts=(previous.restarts if previous else 0))
        self.managed[key] = managed
        self.table.invalidate()
        return managed

    # -- stop
    @staticmethod
    def _signal_group(pid: int, sig: int) -> None:
        if os.name == "nt":
            try:
                os.kill(pid, sig)
            except (OSError, ProcessLookupError):
                pass
            return
        try:
            os.killpg(os.getpgid(pid), sig)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, sig)
            except (OSError, ProcessLookupError):
                pass

    def stop_owned(self, key: str, grace: float = 3.0) -> bool:
        """Gracefully stop an owned process and its child tree."""
        managed = self.managed.get(key)
        if not managed or managed.proc.poll() is not None:
            return False
        managed.stopping = True
        if os.name == "nt":
            try:
                terminated = subprocess.run(
                    ["taskkill", "/PID", str(managed.proc.pid), "/T"],
                    capture_output=True, timeout=5,
                )
                if terminated.returncode != 0:
                    managed.proc.terminate()
            except (OSError, subprocess.SubprocessError):
                try:
                    managed.proc.terminate()
                except OSError:
                    return False

            def reaper(proc=managed.proc):
                try:
                    proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    try:
                        subprocess.run(
                            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                            capture_output=True, timeout=5,
                        )
                    except (OSError, subprocess.SubprocessError):
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    try:
                        proc.wait(timeout=2)
                    except (OSError, subprocess.SubprocessError):
                        pass
        else:
            self._signal_group(managed.proc.pid, signal.SIGTERM)

            def reaper(proc=managed.proc):
                try:
                    proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    self._signal_group(proc.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                    try:
                        proc.wait(timeout=2)
                    except (OSError, subprocess.SubprocessError):
                        pass
        threading.Thread(target=reaper, daemon=True, name=f"reap-{key}").start()
        return True

    def stop_external(self, spec: dict, grace: float = 3.0) -> list[int]:
        """Stop exact external matches and escalate only when identity is unchanged."""
        pids = self.external_pids(spec)
        identities = {pid: process_start_time(pid) for pid in pids}
        for pid in pids:
            if os.name == "nt":
                try:
                    result = subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T"],
                        capture_output=True, timeout=5,
                    )
                    if result.returncode != 0:
                        os.kill(pid, signal.SIGTERM)
                except (OSError, subprocess.SubprocessError, ProcessLookupError):
                    pass
            else:
                try:
                    os.kill(pid, signal.SIGTERM)
                except (OSError, ProcessLookupError):
                    pass

        def escalate():
            time.sleep(grace)
            for pid in pids:
                identity = identities.get(pid)
                if identity is None or process_start_time(pid) != identity:
                    continue
                if os.name == "nt":
                    try:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            capture_output=True, timeout=5,
                        )
                    except (OSError, subprocess.SubprocessError):
                        pass
                else:
                    try:
                        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
                    except (OSError, ProcessLookupError):
                        pass
        if pids:
            threading.Thread(target=escalate, daemon=True, name=f"kill-{spec['key']}").start()
        self.table.invalidate()
        return pids

    def forget(self, key: str) -> None:
        self.managed.pop(key, None)

    # -- crash bookkeeping
    def reap_crashes(self) -> list[tuple[str, int]]:
        """Return (key, exit_code) for managed processes that died unexpectedly."""
        crashed = []
        for key, m in list(self.managed.items()):
            code = m.proc.poll()
            if code is not None and m.exit_code is None:
                m.exit_code = code
                self.last_exit[key] = code
                if code != 0 and not m.stopping and code not in (-getattr(signal, 'SIGTERM', 15), -getattr(signal, 'SIGKILL', 9)):
                    crashed.append((key, code))
        return crashed

    def may_autorestart(self, key: str, limit: int, window: float = 300.0) -> bool:
        m = self.managed.get(key)
        if m is None:
            return False
        now = time.time()
        m.crash_times.append(now)
        recent = [t for t in m.crash_times if now - t <= window]
        return len(recent) <= limit

    def shutdown_all(self, grace: float = 2.0) -> None:
        for key in list(self.managed):
            self.stop_owned(key, grace)


def tail_file(path: Path, lines: int = 400, max_bytes: int = 256 * 1024) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            data = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(data.splitlines()[-lines:])
