"""Details drawer and Settings page for Rama Launchpad."""
from __future__ import annotations
import json
import shlex
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout,
    QWidget,
)

from rama_launchpad_core.core.procs import tail_file
from rama_launchpad_core.core.settings import DATA_DIR
from rama_launchpad_core.ui.constants import LOG_DIR


def open_path(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _mono() -> QFont:
    f = QFont("Menlo"); f.setStyleHint(QFont.StyleHint.Monospace); f.setPointSizeF(10.0)
    return f


class DetailsDrawer(QFrame):
    """Everything about one app: live facts, controls and a log tail."""

    def __init__(self, shell) -> None:
        super().__init__()
        self.shell, self.key = shell, None
        self.setObjectName("lpPanel"); self.setMinimumWidth(340); self.setMaximumWidth(520)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.scroll = QScrollArea(); self.scroll.setObjectName("lpDrawerScroll")
        self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.viewport().setAutoFillBackground(False)
        content = QWidget(); v = QVBoxLayout(content)
        v.setContentsMargins(14, 12, 14, 12); v.setSpacing(8)
        self.scroll.setWidget(content); outer.addWidget(self.scroll)

        head = QHBoxLayout()
        self.title = QLabel("Details"); self.title.setObjectName("lpName")
        self.title.setStyleSheet("font-size:15px;")
        close = QPushButton("✕"); close.setObjectName("lpMore"); close.setFixedWidth(28)
        close.setToolTip("Close details (Esc)"); close.clicked.connect(shell.hide_details)
        head.addWidget(self.title, 1); head.addWidget(close); v.addLayout(head)
        self.state = QLabel(""); self.state.setObjectName("lpStatus"); self.state.setWordWrap(True)
        v.addWidget(self.state)
        self.description = QLabel("")
        self.description.setObjectName("lpDescription")
        self.description.setWordWrap(True)
        self.description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.description.setStyleSheet(
            "background:#fff;color:#212529;border:1px solid #e5e7eb;"
            "border-radius:8px;padding:10px;font-size:11px;")
        v.addWidget(self.description)

        grid = QGridLayout(); grid.setHorizontalSpacing(10); grid.setVerticalSpacing(4)
        self.vals: dict[str, QLabel] = {}
        for r, (k, label) in enumerate((
                ("pid", "PID"), ("uptime", "Uptime"), ("restarts", "Restarts"),
                ("exit", "Last exit"), ("kind", "Type"), ("url", "URL"),
                ("cwd", "Folder"), ("cmd", "Command"), ("env", "Environment"),
                ("log", "Log file"))):
            a = QLabel(label); a.setObjectName("lpSub"); a.setAlignment(Qt.AlignmentFlag.AlignTop)
            b = QLabel("—"); b.setWordWrap(True); b.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse)
            b.setStyleSheet("font-size:11px;")
            grid.addWidget(a, r, 0); grid.addWidget(b, r, 1); self.vals[k] = b
        grid.setColumnStretch(1, 1); v.addLayout(grid)

        self.auto = QCheckBox("Restart automatically after a crash")
        self.auto.toggled.connect(self._toggle_auto); v.addWidget(self.auto)

        row = QHBoxLayout(); row.setSpacing(6)
        self.b_go = QPushButton("Launch"); self.b_go.setObjectName("lpLaunch")
        self.b_stop = QPushButton("Stop"); self.b_stop.setObjectName("lpGhost")
        self.b_re = QPushButton("Restart"); self.b_re.setObjectName("lpGhost")
        self.b_go.clicked.connect(lambda: self._card().primary() if self._card() else None)
        self.b_stop.clicked.connect(lambda: self.shell.stop(self.key))
        self.b_re.clicked.connect(lambda: self.shell.restart(self.shell._spec(self.key)))
        for b in (self.b_go, self.b_stop, self.b_re):
            row.addWidget(b)
        row.addStretch(1); v.addLayout(row)

        row2 = QHBoxLayout(); row2.setSpacing(6)
        for text, fn in (("Copy command", self._copy_cmd), ("Open folder", self._open_cwd),
                         ("Log folder", lambda: open_path(self.shell.log_dir))):
            b = QPushButton(text); b.setObjectName("lpGhost"); b.clicked.connect(fn); row2.addWidget(b)
        row2.addStretch(1); v.addLayout(row2)

        lh = QHBoxLayout(); lt = QLabel("LOG TAIL"); lt.setObjectName("lpPanelTitle")
        self.follow = QCheckBox("Follow"); self.follow.setChecked(True)
        clear = QPushButton("Truncate"); clear.setObjectName("lpGhost")
        clear.setToolTip("Empty this app's log file"); clear.clicked.connect(self._truncate)
        lh.addWidget(lt); lh.addStretch(1); lh.addWidget(self.follow); lh.addWidget(clear)
        v.addLayout(lh)
        self.log = QPlainTextEdit(); self.log.setObjectName("lpLog"); self.log.setReadOnly(True)
        self.log.setFont(_mono()); self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setMinimumHeight(450)
        v.addWidget(self.log, 1)

        self._timer = QTimer(self); self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh_log)

    # -- binding ---------------------------------------------------------------
    def _card(self):
        return self.shell.cards.get(self.key)

    def show_app(self, key: str) -> None:
        self.key = key; self.show(); self._timer.start()
        self.auto.blockSignals(True)
        self.auto.setChecked(key in self.shell.settings["autorestart"])
        self.auto.blockSignals(False)
        self._last_log = None
        self.update_view(); self.refresh_log(force=True)

    def clear(self) -> None:
        self.key = None; self._timer.stop()

    def update_view(self) -> None:
        if not self.key:
            return
        sh = self.shell
        spec = sh._spec(self.key); snap = sh._snap.get(self.key, {})
        pm = sh.pm
        self.title.setText(f"{spec['glyph']}  {spec['name']}")
        self.description.setText(spec.get("desc", ""))
        self.state.setText(snap.get("text", "checking…")); self.state.setProperty("tone", snap.get("state", "off"))
        self.state.style().unpolish(self.state); self.state.style().polish(self.state)
        pids = snap.get("pids") or []
        owned = "owned" if snap.get("owned") else ("external" if pids else "")
        self.vals["pid"].setText(", ".join(map(str, pids)) + (f"  ({owned})" if owned else "") if pids else "—")
        up = sh._uptime(self.key)
        self.vals["uptime"].setText(up or "—")
        self.vals["restarts"].setText(str(pm.restart_counts.get(self.key, 0)))
        code = pm.last_exit.get(self.key)
        self.vals["exit"].setText("—" if code is None else str(code))
        self.vals["kind"].setText(spec["kind"] + (f" · {spec['section']}" if spec.get("section") else ""))
        self.vals["url"].setText(spec.get("url") or spec.get("probe") or "—")
        cmd = spec.get("cmd")
        self.vals["cwd"].setText(str(pm.cwd_for(spec)))
        self.vals["cmd"].setText(shlex.join(map(str, cmd)) if isinstance(cmd, list) else (cmd or "—"))
        env = spec.get("env") or {}
        self.vals["env"].setText("\n".join(f"{k}={str(v)[:80]}" for k, v in sorted(env.items())) or "—")
        self.vals["log"].setText(str(self.shell.log_dir / f"{self.key}.log"))
        card = self._card()
        self.b_go.setText(snap.get("btn", "Launch").replace("&", "&&")); self.b_go.setEnabled(bool(snap.get("can_launch", True)))
        self.b_go.setToolTip(snap.get("problem") or "")
        can_stop = bool(snap.get("can_stop"))
        self.b_stop.setEnabled(can_stop); self.b_re.setEnabled(can_stop and spec["kind"] != "daemonload")
        self.b_stop.setVisible(can_stop)
        self.b_re.setVisible(self.b_stop.isVisible())

    def refresh_log(self, force: bool = False) -> None:
        if not self.key or not self.isVisible():
            return
        path = self.shell.log_dir / f"{self.key}.log"
        try:
            st = path.stat(); sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            self.log.setPlainText("(no log yet — it is created on the first launch)"); self._last_log = None
            return
        if sig == getattr(self, "_last_log", None) and not force:
            return
        self._last_log = sig
        self.log.setPlainText(tail_file(path, self.shell.settings["tail_lines"]))
        if self.follow.isChecked():
            bar = self.log.verticalScrollBar(); bar.setValue(bar.maximum())

    # -- actions ---------------------------------------------------------------
    def _toggle_auto(self, on: bool) -> None:
        keys = set(self.shell.settings["autorestart"])
        (keys.add if on else keys.discard)(self.key)
        self.shell.settings.set("autorestart", keys)

    def _copy_cmd(self) -> None:
        QGuiApplication.clipboard().setText(self.vals["cmd"].text())
        self.shell.lp_say("Command copied", "ok")

    def _open_cwd(self) -> None:
        p = Path(self.vals["cwd"].text())
        if p.is_dir(): open_path(p)
        else: self.shell.lp_say(f"Folder not found: {p}", "warn")

    def _truncate(self) -> None:
        path = self.shell.log_dir / f"{self.key}.log"
        if path.exists() and QMessageBox.question(
                self, "Truncate log", f"Empty {path.name}?") == QMessageBox.StandardButton.Yes:
            try: path.write_bytes(b"")
            except OSError as exc: self.shell.lp_say(f"Could not truncate: {exc}", "err")
            self.refresh_log(force=True)


class SettingsPage(QScrollArea):
    """Every tunable in one place; changes apply and persist immediately."""

    def __init__(self, shell) -> None:
        super().__init__()
        self.shell, st = shell, shell.settings
        self.setWidgetResizable(True); self.setFrameShape(QFrame.Shape.NoFrame)
        self.setObjectName("lpScroll"); self.viewport().setAutoFillBackground(False)
        body = QWidget(); body.setObjectName("lpHost"); self.setWidget(body)
        v = QVBoxLayout(body); v.setContentsMargins(26, 20, 26, 26); v.setSpacing(14)
        t = QLabel("Settings"); t.setObjectName("lpTitle"); v.addWidget(t)
        s = QLabel("Changes apply immediately and are saved to "
                   f"{st.path}"); s.setObjectName("lpSub"); s.setWordWrap(True); v.addWidget(s)

        def group(title):
            box = QFrame(); box.setObjectName("lpPanel")
            f = QFormLayout(box); f.setContentsMargins(16, 12, 16, 14); f.setSpacing(9)
            f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
            h = QLabel(title.upper()); h.setObjectName("lpPanelTitle"); f.addRow(h)
            v.addWidget(box); return f

        def combo(key, items):
            c = QComboBox(); c.setMaximumWidth(220); c.addItems(items); c.setCurrentText(str(st[key]))
            c.currentTextChanged.connect(lambda x, k=key: st.set(k, x)); return c

        def spin(key, lo, hi, step=1, suffix="", dec=None, scale=1):
            w = QDoubleSpinBox() if dec is not None else QSpinBox()
            if dec is not None: w.setDecimals(dec)
            w.setRange(lo, hi); w.setSingleStep(step); w.setSuffix(suffix); w.setMaximumWidth(220)
            w.setValue(st[key] / scale if scale != 1 else st[key])
            w.valueChanged.connect(lambda x, k=key: st.set(k, x * scale)); return w

        def check(key, text):
            c = QCheckBox(text); c.setChecked(bool(st[key]))
            c.toggled.connect(lambda x, k=key: st.set(k, x)); return c

        f = group("Appearance")
        f.addRow("Theme", combo("theme", ["light", "dark"]))
        cols = QComboBox(); cols.setMaximumWidth(220); cols.addItems(["Auto", "1", "2", "3", "4", "5"])
        cols.setCurrentIndex(int(st["columns"]))
        cols.currentIndexChanged.connect(lambda i: st.set("columns", i)); f.addRow("Card columns", cols)
        f.addRow("", check("animations", "Animate status dots and hover effects"))
        f.addRow("", check("intro_animation", "Fade cards in on start"))

        f = group("Monitoring")
        f.addRow("Refresh every", spin("probe_interval_s", 0.5, 60, 0.5, " s", dec=1))
        f.addRow("Health-probe timeout", spin("probe_timeout_ms", 100, 5000, 50, " ms"))

        f = group("Launching and stopping")
        f.addRow("", check("auto_open_browser", "Open the browser when a web app becomes ready"))
        f.addRow("Wait for readiness up to", spin("open_browser_timeout_s", 10, 600, 10, " s"))
        f.addRow("Graceful stop wait", spin("stop_grace_s", 0.5, 30, 0.5, " s", dec=1))
        f.addRow("Restart pause", spin("restart_delay_s", 0, 30, 0.5, " s", dec=1))
        f.addRow("Auto-restart limit", spin("autorestart_max", 1, 20, 1, " / 5 min"))
        f.addRow("", check("confirm_stop_all", "Confirm before “Stop all”"))

        f = group("Safety")
        f.addRow("", check("allow_external_stop",
                           "Allow stopping processes Launchpad did not start"))
        f.addRow("", check("confirm_external_stop", "Always confirm before doing so"))
        note = QLabel("When off, Stop only affects processes started from this window "
                      "(or launchd services). Matching is by exact script/module name."
                      ); note.setObjectName("lpSub"); note.setWordWrap(True); f.addRow(note)

        f = group("Logs")
        f.addRow("Detail log tail", spin("tail_lines", 50, 5000, 50, " lines"))
        f.addRow("Keep terminal history", spin("log_retention_rows", 1000, 1000000, 5000, " events"))

        f = group("Registry and data")
        info = QLabel(f"Rama root: {shell.root}\nLogs: {shell.log_dir}\nData: {DATA_DIR}")
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info.setObjectName("lpSub"); f.addRow(info)
        self.warn = QLabel(""); self.warn.setObjectName("lpStatus"); self.warn.setWordWrap(True)
        self.warn.setProperty("tone", "warn"); f.addRow(self.warn)
        row = QHBoxLayout()
        for text, fn in (("Edit apps.json…", self._edit_apps), ("Open data folder", lambda: open_path(DATA_DIR)),
                         ("Reload registry", shell.reload_registry), ("Reset settings", self._reset)):
            b = QPushButton(text); b.setObjectName("lpGhost"); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch(1); f.addRow(row)
        v.addStretch(1)
        self.set_warnings(shell.registry_warnings)

    def set_warnings(self, warnings: list[str]) -> None:
        self.warn.setText("\n".join("• " + w for w in warnings))
        self.warn.setVisible(bool(warnings))

    def _edit_apps(self) -> None:
        path = self.shell.overlay_path
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"hidden": [], "overrides": {}, "add": []}, indent=2), encoding="utf-8")
        open_path(path)
        self.shell.lp_say("Edit apps.json, save, then press “Reload registry”", "info")

    def _reset(self) -> None:
        if QMessageBox.question(self, "Reset settings", "Restore every setting to its default?"
                                ) == QMessageBox.StandardButton.Yes:
            self.shell.settings.reset()
            self.shell.lp_say("Settings reset — reopen Settings to see the defaults", "ok")
