"""Feed: one connection to a Rama /api/logs endpoint (history + live tail + actions).

Runs on plain Python threads and talks to the GUI only through Qt signals.
Reconnects with back-off, falls back to 2 s polling when SSE keeps failing.
"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Signal

from .client import ApiError, LogClient, StreamIdle


class Feed(QObject):
    history = Signal(object)     # list[LogRow]  (initial / manual refresh)
    live = Signal(object)        # list[LogRow]  (SSE or poll)
    state = Signal(str, str)     # state, message   state: connecting|live|polling|offline|error|idle
    notice = Signal(str)
    purged = Signal(int)

    def __init__(self, name: str, url: str, conn: str = "", parent=None):
        super().__init__(parent)
        self.name = name
        self.conn = conn            # named connection; "" = the default pair
        self.url = url
        self.client = LogClient(url)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.enabled = True
        self.last_state = ("idle", "")
        self.last_beat = 0.0

    def _stamp(self, rows):
        if self.conn:
            for r in rows:
                r.conn = self.conn
        return rows

    # -- lifecycle ---------------------------------------------------------------
    def start(self) -> None:
        self.stop()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._stop, self.client),
                                        name=f"feed-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.client.close_stream()
        self._thread = None

    def set_url(self, url: str) -> None:
        self.stop()
        self.url = url
        self.client = LogClient(url)
        if self.enabled:
            self.start()

    def set_enabled(self, on: bool) -> None:
        """Pause/resume just this feed (per-connection control)."""
        self.enabled = on
        if on:
            self.start()
        else:
            self.stop()
            self._set("idle", "paused")

    def _set(self, state: str, msg: str = "") -> None:
        self.last_state = (state, msg)
        self.state.emit(state, msg)

    # -- supervisor loop -----------------------------------------------------------
    def _run(self, stop: threading.Event, client: LogClient) -> None:
        backoff, fails = 1.0, 0
        while not stop.is_set():
            try:
                self._set("connecting", "")
                client.ensure_session()
                self.history.emit(self._stamp(client.list_logs(limit=500)))
                if fails >= 3:
                    self._poll_for(stop, client, seconds=30)
                    fails = 2  # try SSE again, but fall back quickly if it still fails
                    continue
                client.stream(
                    lambda rows: self.live.emit(self._stamp(rows)), stop,
                    on_open=lambda: (self._set("live", ""), setattr(self, "last_beat", time.time())),
                    on_beat=lambda: setattr(self, "last_beat", time.time()),
                )
                fails, backoff = 0, 1.0
            except StreamIdle:
                fails, backoff = 0, 0.5  # quiet server, not a fault — reconnect right away
            except (ApiError, ConnectionError, OSError, ValueError) as e:
                if stop.is_set():
                    break
                fails += 1
                self._set("offline" if isinstance(e, (ConnectionError, OSError)) else "error", str(e)[:160])
            if stop.wait(backoff):
                break
            backoff = min(backoff * 2, 15.0)

    def _poll_for(self, stop: threading.Event, client: LogClient, seconds: float) -> None:
        seen: set = set()
        end = time.time() + seconds
        first = True
        while not stop.is_set() and time.time() < end:
            rows = list(client.poll_once(seen))
            if first:
                first = False  # rows from the first poll duplicate the history load
                self._set("polling", "stream unavailable — polling every 2 s")
            elif rows:
                self.live.emit(self._stamp(rows))
            stop.wait(2.0)

    # -- actions (each on its own short-lived thread) -----------------------------
    def refresh(self) -> None:
        def work():
            try:
                self.history.emit(self._stamp(self.client.list_logs(limit=500)))
            except Exception as e:  # noqa: BLE001
                self.notice.emit(f"{self.name}: refresh failed — {e}")
        threading.Thread(target=work, daemon=True).start()

    def export_csv(self, path: str) -> None:
        def work():
            try:
                blob = self.client.export_csv()
                with open(path, "wb") as f:
                    f.write(blob)
                self.notice.emit(f"Exported {len(blob):,} bytes → {path}")
            except Exception as e:  # noqa: BLE001
                self.notice.emit(f"Export failed — {e}")
        threading.Thread(target=work, daemon=True).start()

    def purge(self) -> None:
        def work():
            try:
                n = self.client.clear_own()
                self.notice.emit(f"Purged {n:,} rows on {self.name}")
                self.purged.emit(n)
            except Exception as e:  # noqa: BLE001
                self.notice.emit(f"Purge failed — {e}")
        threading.Thread(target=work, daemon=True).start()
