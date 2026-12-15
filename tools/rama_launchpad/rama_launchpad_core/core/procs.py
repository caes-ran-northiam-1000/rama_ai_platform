"""Process control: ownership-aware launch / stop / discovery. No Qt."""
from __future__ import annotations
import os
import re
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
            rows = []
            try:
                out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True,
                                     text=True, timeout=5).stdout
            except Exception:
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
    """Start time of ``pid`` as reported by ps (stable identity), or None if gone."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=3).stdout.strip()
    except Exception:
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
            proc = subprocess.Popen(
                spec["cmd"], cwd=str(self.cwd_for(spec)), env=self.build_env(spec),
                stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT,
                start_new_session=True)
        prev = self.managed.get(key)
        m = Managed(proc, time.time(), log, restarts=(prev.restarts if prev else 0))
        self.managed[key] = m
        self.table.invalidate()
        return m

    # -- stop
    @staticmethod
    def _signal_group(pid: int, sig: int) -> None:
        try:
            os.killpg(os.getpgid(pid), sig)
        except Exception:
            try: os.kill(pid, sig)
            except Exception: pass

    def stop_owned(self, key: str, grace: float = 3.0) -> bool:
        """TERM the process group, then KILL after ``grace`` seconds (non-blocking)."""
        m = self.managed.get(key)
        if not m or m.proc.poll() is not None:
            return False
        self._signal_group(m.proc.pid, signal.SIGTERM)

        def reaper(proc=m.proc):
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                self._signal_group(proc.pid, signal.SIGKILL)
                try: proc.wait(timeout=2)
                except Exception: pass
        threading.Thread(target=reaper, daemon=True, name=f"reap-{key}").start()
        return True

    def stop_external(self, spec: dict, grace: float = 3.0) -> list[int]:
        """TERM external matches, then KILL survivors after ``grace`` seconds.

        Each PID is recorded with its start time, and the KILL is sent only if
        the PID still belongs to that same process (guards against PID reuse).
        """
        pids = self.external_pids(spec)
        identities = {pid: process_start_time(pid) for pid in pids}
        for pid in pids:
            try: os.kill(pid, signal.SIGTERM)
            except Exception: pass

        def escalate():
            time.sleep(grace)
            for pid in pids:
                if identities.get(pid) is None:
                    continue
                if process_start_time(pid) != identities[pid]:
                    continue                 # gone, or the PID was reused by something else
                try: os.kill(pid, signal.SIGKILL)
                except Exception: pass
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
                if code != 0 and code not in (-signal.SIGTERM, -signal.SIGKILL):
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
