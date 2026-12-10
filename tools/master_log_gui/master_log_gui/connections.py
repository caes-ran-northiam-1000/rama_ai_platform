"""Named log connections: each is a (frontend, backend) URL pair, i.e. one
listened port pair. Several connections can stream into the same window."""

from __future__ import annotations

import json
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget)


@dataclass
class Connection:
    name: str
    fe: str
    be: str

    def to_dict(self) -> dict:
        return {"name": self.name, "fe": self.fe, "be": self.be}

    @staticmethod
    def from_dict(d: dict) -> "Connection":
        return Connection(str(d.get("name") or "conn"), str(d.get("fe") or ""), str(d.get("be") or ""))


def load_connections(settings) -> list[Connection]:
    """Saved connection list, or the legacy single fe/be pair."""
    raw = settings.value("connections")
    if raw:
        try:
            data = json.loads(str(raw))
            if isinstance(data, list) and data:
                return [Connection.from_dict(d) for d in data if isinstance(d, dict)]
        except (ValueError, TypeError):
            pass
    fe = str(settings.value("fe_url", "http://localhost:5173"))
    be = str(settings.value("be_url", "http://localhost:8798"))
    return [Connection("main", fe, be)]


def save_connections(settings, conns: list[Connection]) -> None:
    settings.setValue("connections", json.dumps([c.to_dict() for c in conns]))
    if conns:
        settings.setValue("fe_url", conns[0].fe)
        settings.setValue("be_url", conns[0].be)


class _ConnRow(QWidget):
    """One editable connection row: name, FE url, BE url, state, actions."""

    def __init__(self, conn: Connection, state_fn, parent=None):
        super().__init__(parent)
        self.conn = conn
        self.state_fn = state_fn
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.name = QLineEdit(conn.name)
        self.name.setMaximumWidth(120)
        self.fe = QLineEdit(conn.fe)
        self.be = QLineEdit(conn.be)
        self.state = QLabel("")
        self.state.setObjectName("faint")
        self.pause = QPushButton("Pause")
        self.pause.setCheckable(True)
        self.reconnect = QPushButton("Reconnect")
        lay.addWidget(self.name)
        lay.addWidget(self.fe, 2)
        lay.addWidget(self.be, 2)
        lay.addWidget(self.state)
        lay.addWidget(self.pause)
        lay.addWidget(self.reconnect)
        self._timer = None

    def set_state(self, text: str) -> None:
        self.state.setText(text)
        self.state.setToolTip(text)


class ConnectionsDialog(QDialog):
    """Edit the connection list; per-row Pause / Reconnect act immediately."""

    def __init__(self, conns: list[Connection], state_fn, pause_fn, reconnect_fn, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Connections")
        self.setMinimumSize(760, 320)
        self.conns = [Connection(c.name, c.fe, c.be) for c in conns]
        self.state_fn, self.pause_fn, self.reconnect_fn = state_fn, pause_fn, reconnect_fn
        lay = QVBoxLayout(self)
        note = QLabel("Each connection is a frontend + backend URL pair — typically the Vite dev "
                      "server and <code>rama_server</code> on one port pair. Rows from all "
                      "connections merge into the panes; filter with <code>conn:name</code>.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        lay.addWidget(note)
        self.rows: list[_ConnRow] = []
        self.list = QListWidget()
        self.list.setSpacing(4)
        for c in self.conns:
            self._add_row(c)
        lay.addWidget(self.list, 1)
        bar = QHBoxLayout()
        add = QPushButton("Add connection")
        add.clicked.connect(lambda: self._add_row(Connection(f"conn{len(self.rows) + 1}",
                                                            "http://localhost:5173",
                                                            "http://localhost:8798")))
        bar.addWidget(add)
        bar.addStretch(1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Apply & reconnect")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bar.addWidget(bb)
        lay.addLayout(bar)
        self._refresh_timer = self.startTimer(1500)

    def _add_row(self, conn: Connection) -> None:
        row = _ConnRow(conn, self.state_fn)
        row.pause.toggled.connect(lambda on, r=row: self.pause_fn(r.conn.name, on))
        row.reconnect.clicked.connect(lambda _c=False, r=row: self.reconnect_fn(r.conn.name))
        it = QListWidgetItem()
        it.setSizeHint(row.sizeHint())
        self.list.addItem(it)
        self.list.setItemWidget(it, row)
        self.rows.append(row)

    def timerEvent(self, e) -> None:  # noqa: N802
        if e.timerId() == self._refresh_timer:
            for r in self.rows:
                state, paused = self.state_fn(r.conn.name)
                r.set_state(("⏸ paused · " if paused else "") + state)
        super().timerEvent(e)

    def closeEvent(self, e) -> None:  # noqa: N802
        self.killTimer(self._refresh_timer)
        super().closeEvent(e)

    def connections(self) -> list[Connection]:
        out = []
        for r in self.rows:
            name = r.name.text().strip() or "conn"
            fe, be = r.fe.text().strip(), r.be.text().strip()
            if fe and be:
                out.append(Connection(name, fe, be))
        return out or [Connection("main", "http://localhost:5173", "http://localhost:8798")]
