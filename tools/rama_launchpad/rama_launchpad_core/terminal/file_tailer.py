from pathlib import Path
from PySide6.QtCore import QObject, QTimer, Signal


def classify(line: str) -> str:
    upper = line.upper()
    if "ERROR" in upper or "TRACEBACK" in upper or "CRITICAL" in upper:
        return "ERROR"
    if "WARN" in upper:
        return "WARNING"
    return "INFO"


class LogFileTailer(QObject):
    """Polls appended ``*.log`` content; handles truncation, rotation and partial lines.

    Files present at start are followed from their end; files that appear later are
    read from the beginning so early output is not lost.
    """
    line_received = Signal(str, str, str)

    def __init__(self, directory, parent=None, interval_ms=650):
        super().__init__(parent)
        self.directory = Path(directory).expanduser()
        self._offsets: dict[Path, int] = {}
        self._partial: dict[Path, bytes] = {}
        self._primed = False
        self._timer = QTimer(self)
        self._timer.setInterval(max(200, int(interval_ms)))
        self._timer.timeout.connect(self.poll)

    def start(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self._timer.start()
        self.poll()

    def stop(self):
        self._timer.stop()

    def poll(self):
        if not self.directory.exists():
            return
        for path in sorted(self.directory.glob("*.log")):
            try:
                size = path.stat().st_size
                if path not in self._offsets:
                    self._offsets[path] = size if not self._primed else 0
                offset = self._offsets[path]
                if size < offset:                       # truncated / rotated
                    offset = 0
                    self._partial.pop(path, None)
                if size == offset:
                    self._offsets[path] = offset
                    continue
                with path.open("rb") as stream:
                    stream.seek(offset)
                    data = self._partial.pop(path, b"") + stream.read(512 * 1024)
                    self._offsets[path] = stream.tell()
                *complete, rest = data.split(b"\n")
                if rest:
                    if len(rest) > 64 * 1024:           # runaway line without newline
                        complete.append(rest); rest = b""
                    else:
                        self._partial[path] = rest
                for raw in complete:
                    line = raw.decode("utf-8", errors="replace").rstrip("\r")
                    if line.strip():
                        self.line_received.emit(path.stem, classify(line), line)
            except OSError:
                continue
        self._primed = True
