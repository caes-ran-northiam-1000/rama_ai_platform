"""Alert rules: match incoming rows against a filter query and notify.

Rules persist in QSettings (JSON). Notifications try the system tray / OS
notification first, and always surface as an in-app toast via `alerted`.
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from .client import LogRow
from .query import Ctx, parse

_LEVEL_RANK = {"info": 0, "warning": 1, "error": 2}


@dataclass
class AlertRule:
    name: str
    query: str
    min_level: str = "warning"      # info | warning | error
    notify_os: bool = True          # also fire an OS notification
    cooldown_s: float = 60.0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    _last: float = field(default=0.0, repr=False)

    def matches(self, r: LogRow) -> bool:
        if _LEVEL_RANK.get(r.level, 0) < _LEVEL_RANK.get(self.min_level, 0):
            return False
        return parse(self.query).matches(r, Ctx())


class AlertEngine(QObject):
    alerted = Signal(object)   # dict(rule=AlertRule, row=LogRow)

    def __init__(self, settings: QSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.rules: list[AlertRule] = []
        self.load()

    # -- persistence ---------------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(str(self.settings.value("alert_rules", "[]")))
            self.rules = [AlertRule(**{k: v for k, v in d.items() if k in AlertRule.__dataclass_fields__})
                          for d in raw if isinstance(d, dict)]
        except (ValueError, TypeError):
            self.rules = []

    def save(self) -> None:
        data = [{k: getattr(r, k) for k in ("id", "name", "query", "min_level", "notify_os", "cooldown_s")}
                for r in self.rules]
        self.settings.setValue("alert_rules", json.dumps(data))

    # -- evaluation ------------------------------------------------------------
    def ingest(self, rows) -> None:
        if not self.rules or not rows:
            return
        now = time.time()
        for r in rows:
            for rule in self.rules:
                if now - rule._last < rule.cooldown_s:
                    continue
                try:
                    hit = rule.matches(r)
                except Exception:  # noqa: BLE001 - a bad rule must never break ingest
                    continue
                if hit:
                    rule._last = now
                    self.alerted.emit({"rule": rule, "row": r})
                    if rule.notify_os:
                        os_notify(f"Rama alert: {rule.name}", self._line(r))

    @staticmethod
    def _line(r: LogRow) -> str:
        method, target = r.display
        head = f"{method} {target}".strip() or r.action
        tail = f" [{r.status}]" if r.status is not None else ""
        return f"{head}{tail}"[:160]


def os_notify(title: str, body: str) -> None:
    """Best-effort OS notification (macOS osascript, else silent)."""
    try:
        subprocess.Popen(
            ["osascript", "-e",
             f'display notification {json.dumps(body)} with title {json.dumps(title)} sound name "Glass"'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        pass


# --------------------------------------------------------------------------- UI
class _RuleDialog(QDialog):
    def __init__(self, rule: AlertRule | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Alert rule" if rule is None else f"Edit: {rule.name}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(rule.name if rule else "")
        self.name.setPlaceholderText("e.g. 5xx spike")
        self.query = QLineEdit(rule.query if rule else "")
        self.query.setPlaceholderText('filter query, e.g.  status:5xx latency:>1s')
        self.level = QComboBox()
        self.level.addItems(["info", "warning", "error"])
        self.level.setCurrentText(rule.min_level if rule else "warning")
        self.os = QCheckBox("Also show an OS notification")
        self.os.setChecked(rule.notify_os if rule else True)
        self.cooldown = QSpinBox()
        self.cooldown.setRange(0, 3600)
        self.cooldown.setSuffix(" s")
        self.cooldown.setValue(int(rule.cooldown_s) if rule else 60)
        form.addRow("Name", self.name)
        form.addRow("Match rows", self.query)
        form.addRow("Minimum level", self.level)
        form.addRow(self.os)
        form.addRow("Cooldown", self.cooldown)
        lay.addLayout(form)
        note = QLabel("Uses the same filter syntax as the panes (status:5xx, cat:knowledge, …). "
                      "Fires once per cooldown window per rule.")
        note.setWordWrap(True)
        note.setObjectName("faint")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def rule(self) -> AlertRule:
        return AlertRule(name=self.name.text().strip() or "alert",
                         query=self.query.text().strip(),
                         min_level=self.level.currentText(),
                         notify_os=self.os.isChecked(),
                         cooldown_s=float(self.cooldown.value()))


class AlertRulesDialog(QDialog):
    def __init__(self, engine: AlertEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setWindowTitle("Alert rules")
        self.setMinimumSize(560, 380)
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        self._refresh()
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        for label, fn in (("Add…", self._add), ("Edit…", self._edit), ("Delete", self._delete)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

    def _refresh(self) -> None:
        self.list.clear()
        for r in self.engine.rules:
            it = QListWidgetItem(f"{r.name}   ·   {r.query or '(all rows)'}   ·   ≥{r.min_level} · {r.cooldown_s:g}s")
            it.setData(0x0100, r)  # Qt.UserRole
            self.list.addItem(it)

    def _selected(self) -> AlertRule | None:
        it = self.list.currentItem()
        return it.data(0x0100) if it else None

    def _add(self) -> None:
        d = _RuleDialog(None, self)
        if d.exec() == QDialog.DialogCode.Accepted and d.rule().query:
            self.engine.rules.append(d.rule())
            self.engine.save()
            self._refresh()

    def _edit(self) -> None:
        r = self._selected()
        if r is None:
            return
        d = _RuleDialog(r, self)
        if d.exec() == QDialog.DialogCode.Accepted:
            nr = d.rule()
            nr.id, nr._last = r.id, r._last
            self.engine.rules[self.engine.rules.index(r)] = nr
            self.engine.save()
            self._refresh()

    def _delete(self) -> None:
        r = self._selected()
        if r is not None:
            self.engine.rules.remove(r)
            self.engine.save()
            self._refresh()
