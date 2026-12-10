"""Qt worker and process lifecycle helpers."""
from __future__ import annotations

import os
import signal
import sys

from PySide6.QtCore import QObject, QProcess, QRunnable, QTimer, Signal

class Job(QRunnable):
    def __init__(self, job_id: int, fn, sink):
        super().__init__()
        self.job_id, self.fn, self.sink = job_id, fn, sink

    def run(self):
        try:
            result = self.fn()
        except Exception as exc:  # noqa: BLE001 - surfaced to GUI thread
            self.sink.emit(self.job_id, False, str(exc) or exc.__class__.__name__)
        else:
            self.sink.emit(self.job_id, True, result)


class ProcessRunner(QObject):
    """QProcess wrapper: line-buffered output, non-blocking stop, cancel flag."""
    output = Signal(str)
    finished = Signal(int, bool)   # exit_code, cancelled
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(self._error)
        self._buffer = ""
        self._cancelled = False
        self._paused = False
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self.proc.kill)

    def start(self, program: str, args: list[str]):
        self._buffer = ""
        self._cancelled = False
        self._paused = False
        self.proc.start(program, args)

    def is_running(self) -> bool:
        return self.proc.state() != QProcess.NotRunning

    def stop(self):
        if self.is_running():
            if self._paused:
                try:
                    self.resume()
                except ProcessLookupError:
                    self._paused = False
            self._cancelled = True
            self.proc.terminate()
            self._kill_timer.start(5000)

    def pause(self):
        if not self.is_running() or self._paused:
            return
        if sys.platform == "win32":
            raise RuntimeError("Pausing a generator process is not supported on Windows.")
        os.kill(int(self.proc.processId()), signal.SIGSTOP)
        self._paused = True

    def resume(self):
        if not self.is_running() or not self._paused:
            return
        if sys.platform == "win32":
            raise RuntimeError("Resuming a generator process is not supported on Windows.")
        os.kill(int(self.proc.processId()), signal.SIGCONT)
        self._paused = False

    def is_paused(self) -> bool:
        return self._paused

    def _emit_lines(self, flush: bool = False):
        text = self._buffer.replace("\r\n", "\n").replace("\r", "\n")
        parts = text.split("\n")
        self._buffer = "" if flush else parts.pop()
        for line in parts:
            if line.strip():
                self.output.emit(line)

    def _read(self):
        self._buffer += bytes(self.proc.readAll()).decode("utf-8", errors="replace")
        self._emit_lines()

    def _done(self, code, status):
        self._read()
        self._emit_lines(flush=True)
        self._kill_timer.stop()
        crashed = status == QProcess.CrashExit
        self._paused = False
        self.finished.emit(-1 if crashed else int(code), self._cancelled)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.failed.emit(self.proc.errorString())
